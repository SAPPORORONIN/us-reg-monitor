"""CPSC recall API adapter (https://www.saferproducts.gov/RestWebServices/Recall, no key).

Alerts only: statistics and defect classification live in the separate CPSC recall dashboard project.
The API returns HTTP 200 with [] when nothing matches, so an unfiltered sanity query is always run.
"""
from __future__ import annotations

import datetime as dt
import time

from ..config import Scope
from ..events import change_event_id, date_entry, diff_fields, make_event
from ..http import BudgetExceeded, FetchError, HttpClient
from ..relevance import score_recall
from ..store import Store
from ..util import iso, parse_date, sha256, utcnow
from .base import RunResult, missing_fields

SOURCE = "cpsc_recall"
REQUIRED = ["RecallID", "RecallNumber", "RecallDate", "LastPublishDate", "Title", "URL", "Products"]
# Every field that can carry an expansion or correction of a recall (2026-12-25: Products[].Model/Description,
# ProductUPCs, Injuries, Distributors, RemedyOptions, ConsumerContact and SoldAtLabel are returned by the API too).
FINGERPRINT_FIELDS = ["recall_number", "recall_date", "title", "description", "url", "products", "upcs", "hazards",
                      "remedies", "remedy_options", "injuries", "manufacturers", "retailers", "importers", "distributors",
                      "manufacturer_countries", "consumer_contact", "sold_at_label"]
# A change in any of these widens the set of affected units, so an update to a P1 recall stays P1.
EXPANSION_FIELDS = ("products", "upcs")


def _names(items) -> list[str]:
    return [i.get("Name") or i.get("Country") or "" for i in items or [] if isinstance(i, dict)]


def normalize(r: dict) -> dict:
    return {
        "recall_id": r.get("RecallID"),
        "recall_number": str(r.get("RecallNumber")),
        "recall_date": (r.get("RecallDate") or "")[:10],
        "last_publish_date": (r.get("LastPublishDate") or "")[:10],
        "title": r.get("Title"),
        "description": r.get("Description"),
        "url": r.get("URL"),
        "products": [{"name": p.get("Name"), "type": p.get("Type") or "", "category_id": p.get("CategoryID") or "",
                      "units": p.get("NumberOfUnits"), "model": p.get("Model") or "", "description": p.get("Description") or ""}
                     for p in r.get("Products") or [] if isinstance(p, dict)],
        "upcs": sorted(str(u.get("UPC")) for u in r.get("ProductUPCs") or [] if isinstance(u, dict) and u.get("UPC")),
        "hazards": _names(r.get("Hazards")),
        "remedies": _names(r.get("Remedies")),
        "remedy_options": [o.get("Option") or "" for o in r.get("RemedyOptions") or [] if isinstance(o, dict)],
        "injuries": _names(r.get("Injuries")),
        "distributors": _names(r.get("Distributors")),
        "consumer_contact": r.get("ConsumerContact") or "",
        "sold_at_label": r.get("SoldAtLabel") or "",
        "manufacturers": _names(r.get("Manufacturers")),
        "retailers": _names(r.get("Retailers")),
        "importers": _names(r.get("Importers")),
        "manufacturer_countries": _names(r.get("ManufacturerCountries")),
    }


def fingerprint_view(f: dict) -> dict:
    return {k: f.get(k) for k in FINGERPRINT_FIELDS}


def relevance_for(scope: Scope, f: dict):
    text = " ".join([f.get("title") or ""] + [p.get("name") or "" for p in f["products"]])
    desc = " ".join([f.get("description") or ""] + [p.get("description") or "" for p in f["products"]])
    return score_recall(scope, product_types=[p["type"] for p in f["products"]], text=text, description=desc)


def _expanded(diff: list[dict]) -> bool:
    """Did units, models, product rows or UPCs change? (names / types alone are edits, not expansions)"""
    for d in diff or []:
        if d["field"] == "upcs":
            return True
        if d["field"] == "products":
            key = lambda rows: [(p.get("units"), p.get("model")) for p in rows or []]  # noqa: E731
            if len(d["before"] or []) != len(d["after"] or []) or key(d["before"]) != key(d["after"]):
                return True
    return False


def build_event(scope: Scope, f: dict, fp: str, *, kind: str, diff, backfill: bool, previous_fp: str | None = None, seq: int | None = None) -> dict:
    rid = f"cpsc-recall:{f['recall_number']}"
    rel = relevance_for(scope, f)
    sev = {"A": "P1", "B": "P2"}.get(rel.tier, "P3")
    if kind == "published":
        eid, et = f"{rid}/published", "recall.published"
    else:
        eid, et = change_event_id(rid, "content", fp, previous_fp, seq), "recall.updated"
        if sev == "P1" and not _expanded(diff):
            sev = "P2"  # an edit to a recall already announced goes to the weekly summary; an expansion stays P1
    return make_event(
        event_id=eid, record_id=rid, event_type=et, severity=sev,
        source={"adapter": SOURCE, "native_id": f["recall_number"], "fetched_at": iso(utcnow()),
                "api_url": f"https://www.saferproducts.gov/RestWebServices/Recall?format=json&RecallNumber={f['recall_number']}"},
        jurisdiction="US-federal", agency=["CPSC"], title=f.get("title") or "", summary_official=f.get("description"),
        dates={"recall": date_entry(f.get("recall_date"), "RecallDate"), "published": date_entry(f.get("last_publish_date"), "LastPublishDate")},
        cfr_refs=[], docket_ids=[], official_urls={"html": f.get("url"), "api": f"https://www.saferproducts.gov/RestWebServices/Recall?format=json&RecallNumber={f['recall_number']}"},
        content_fingerprint=fp, fingerprint_fields=FINGERPRINT_FIELDS, categories=rel.categories, relevance=rel.to_dict(scope),
        status="published", diff=diff or None, backfill=backfill,
        extra={"type_label_zh": "召回" if kind == "published" else "召回记录更新",
               "recall": {"number": f["recall_number"], "hazards": f["hazards"], "remedies": f["remedies"],
                          "products": [p["name"] for p in f["products"]], "product_types": [p["type"] for p in f["products"]],
                          "units": [p["units"] for p in f["products"]]}})


def run(scope: Scope, store: Store, http: HttpClient, today: dt.date, run_id: str) -> RunResult:
    cfg = scope.sources["cpsc_recall"]
    base = cfg["base_url"]
    result = RunResult(SOURCE, run_id)
    state = store.state(SOURCE)
    result.backfill = not state.get("last_success_at")
    cursor = parse_date(state.get("cursor_date"))
    since = (cursor - dt.timedelta(days=cfg["overlap_days"])) if cursor else today - dt.timedelta(days=cfg["backfill_days"])

    rows = http.get_json(base, {"format": "json", "LastPublishDateStart": since.isoformat()})
    if not isinstance(rows, list):
        result.fail("业务查询返回的不是 JSON 数组（来源可能改版）")
        rows = []
    result.records_seen = len(rows)

    s_since = today - dt.timedelta(days=cfg["sanity_days"])
    min_count = cfg.get("sanity_min_count", 1)

    def judge(sanity):
        rows_ = sanity if isinstance(sanity, list) else []
        newest_ = max((parse_date(r.get("LastPublishDate")) for r in rows_ if parse_date(r.get("LastPublishDate"))), default=None)
        lag_ = (today - newest_).days if newest_ else None
        bad = []
        if not rows_:
            bad.append(f"合理性查询为 0：{s_since} 至 {today} 没有任何召回，接口可能异常（API 无结果时也返回 200 和 []）")
        elif len(rows_) < min_count:
            bad.append(f"合理性查询只返回 {len(rows_)} 条，少于 {min_count} 条：{s_since} 至 {today}，接口可能只回了部分结果")
        if newest_ is None or lag_ > cfg["freshness_days"]:
            bad.append(f"新鲜度告警：最新召回发布日 {newest_}，已 {lag_} 天（阈值 {cfg['freshness_days']}）")
        return rows_, newest_, lag_, bad

    # One bad answer (0 rows, too few rows, or a stale newest date) is retried once after a short pause: the API now and
    # then returns a single old record and is fine a few seconds later. Two bad answers in a row are a failure.
    query = {"format": "json", "RecallDateStart": s_since.isoformat(), "RecallDateEnd": today.isoformat()}
    s_rows, newest, lag, bad = judge(http.get_json(base, query))
    attempts = 1
    if bad:
        result.warnings.append("合理性查询第一次不通过，已重试：" + "；".join(bad))
        getattr(http, "sleep", time.sleep)(cfg.get("sanity_retry_seconds", 5))
        s_rows, newest, lag, bad = judge(http.get_json(base, query))
        attempts = 2
    count = len(s_rows)
    result.sanity = {"query": f"{s_since} 至 {today} 全部召回", "count": count, "min_count": min_count,
                     "ok": count >= max(min_count, 1), "attempts": attempts}
    result.freshness = {"newest_last_publish_date": newest.isoformat() if newest else None, "days_behind": lag,
                        "threshold": cfg["freshness_days"], "ok": newest is not None and lag <= cfg["freshness_days"]}
    for msg in bad:
        result.fail(msg)

    can = cfg["canary"]
    try:
        crow = http.get_json(base, {"format": "json", "RecallNumber": can["recall_number"]})
        ok = isinstance(crow, list) and len(crow) == 1 and can["expect_title_contains"] in (crow[0].get("Title") or "") \
            and not missing_fields(crow[0], REQUIRED)
        result.canary = {"recall_number": can["recall_number"], "ok": ok}
        if not ok:
            result.fail(f"金丝雀召回 {can['recall_number']} 取回结果不符（来源可能改版）")
    except BudgetExceeded:
        raise
    except FetchError as exc:
        result.canary = {"recall_number": can["recall_number"], "ok": False, "error": str(exc)}
        result.fail(f"金丝雀召回取不到：{exc}")

    broken = [r.get("RecallNumber") for r in rows if missing_fields(r, REQUIRED)]
    if broken:
        result.fail(f"字段契约失败：{len(broken)} 条召回缺必填字段，例如 {broken[:3]}")
    if not result.ok and (broken or not result.sanity["ok"] or not result.canary.get("ok")):
        result.quarantined = str(store.quarantine(SOURCE, run_id, {"since": since.isoformat(), "problems": result.problems, "rows": rows}))
        return result

    # Events first, snapshot after: a record whose event could not be built keeps its old snapshot.
    events, to_commit = [], []
    for r in rows:
        f = normalize(r)
        rid = f"cpsc-recall:{f['recall_number']}"
        res = store.compare(SOURCE, rid, f, {"api": base})
        if res.status == "same":
            continue
        try:
            fp = sha256(fingerprint_view(f))
            ev = None
            if res.status == "new":
                ev = build_event(scope, f, fp, kind="published", diff=None, backfill=result.backfill)
            else:
                before = fingerprint_view(res.previous["fields"])
                diff = diff_fields(before, fingerprint_view(f))
                if diff:
                    ev = build_event(scope, f, fp, kind="changed", diff=diff, backfill=result.backfill, previous_fp=sha256(before), seq=res.seq)
        except Exception as exc:  # noqa: BLE001
            result.fail(f"{rid} 事件生成失败（快照未写入，下次重试）：{type(exc).__name__}: {exc}")
            continue
        if ev is not None:
            events.append(ev)
            if res.status == "new":
                result.new_records += 1
            else:
                result.changed_records += 1
        to_commit.append(res)
    result.events = store.add_events(events)
    for res in to_commit:
        store.commit(SOURCE, res)
    if result.ok:  # a stale or failing source keeps the old cursor
        state["cursor_date"] = today.isoformat()
        state["last_success_at"] = iso(utcnow())
        store.save_state(SOURCE, state)
    return result
