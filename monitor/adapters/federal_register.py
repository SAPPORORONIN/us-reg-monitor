"""Federal Register API adapter (https://www.federalregister.gov/api/v1, no key)."""
from __future__ import annotations

import datetime as dt
import urllib.parse

from ..config import Scope
from ..events import change_event_id, date_entry, diff_fields, make_event
from ..fr_rules import EVENT_LABEL_ZH, RULE_TYPES, classify, normalize_docket, parse_dfr_deadline, parse_ibr_date
from ..http import BudgetExceeded, FetchError, HttpClient
from ..relevance import score_fr
from ..status import fr_status, link_dfr_actions
from ..store import Store
from ..util import business_days_between, iso, parse_date, sha256, utcnow
from .base import RunResult, missing_fields

SOURCE = "federal_register"
API_FIELDS = ["document_number", "type", "action", "title", "abstract", "agencies", "cfr_references", "docket_ids",
              "regulation_id_numbers", "dates", "effective_on", "comments_close_on", "publication_date", "citation",
              "start_page", "end_page", "volume", "html_url", "pdf_url", "json_url", "correction_of", "corrections",
              "significant", "subtype"]
REQUIRED = ["document_number", "type", "title", "publication_date", "agencies", "html_url"]
FINGERPRINT_FIELDS = ["type", "action", "title", "abstract", "agency_codes", "cfr_refs", "docket_ids", "rin",
                      "dates_text", "effective_on", "comments_close_on", "publication_date", "citation", "start_page",
                      "end_page", "correction_of", "corrections"]


def _search_params(since: dt.date, per_page: int, extra: list[tuple[str, str]]) -> list[tuple[str, str]]:
    params = [("per_page", str(per_page)), ("order", "newest"),
              ("conditions[publication_date][gte]", since.isoformat())]
    params += [("fields[]", f) for f in API_FIELDS]
    return params + extra


def _horizon_params(cond: str, day: dt.date, per_page: int, extra: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Catch-up query: no publication-date bound, only `conditions[<cond>][gte]=today` plus the normal query's scope."""
    params = [("per_page", str(per_page)), ("order", "newest"), (f"conditions[{cond}][gte]", day.isoformat())]
    params += [("fields[]", f) for f in API_FIELDS]
    return params + extra


def horizon_key(qid: str, cond: str, extra: list[tuple[str, str]]) -> str:
    """Stable key of one catch-up query. It carries a hash of the query's scope, so editing a query's agencies or term
    (same id) counts as a new query and gets its own catch-up."""
    return f"{qid}|{cond}|{sha256(sorted(extra))[:12]}"


def build_queries(scope: Scope) -> list[tuple[str, list[tuple[str, str]]]]:
    out = []
    for q in scope.sources["federal_register"].get("queries", []):
        extra = [("conditions[agencies][]", scope.agencies[c]) for c in q.get("agencies", [])]
        if q.get("term"):
            extra.append(("conditions[term]", q["term"]))
        out.append((q["id"], extra))
    for title, part in scope.unique_cfr_parts():
        out.append((f"cfr_{title}_{part}", [("conditions[cfr][title]", str(title)), ("conditions[cfr][part]", part)]))
    for d in scope.watch_dockets:
        out.append((f"docket_{d}", [("conditions[docket_id]", d)]))
    return out


def normalize(doc: dict, scope: Scope) -> dict:
    """Keep only substantive fields; page_views and similar noise never enter the fingerprint."""
    slug_map = scope.slug_to_code()
    agency_codes, agency_names = [], []
    for a in doc.get("agencies") or []:
        slug = a.get("slug") or ""
        agency_codes.append(slug_map.get(slug, slug or a.get("raw_name", "")))
        agency_names.append(a.get("name") or a.get("raw_name") or slug)
    cfr_refs = sorted({(int(c["title"]), str(c["part"])) for c in doc.get("cfr_references") or [] if c.get("title") and c.get("part")})
    dockets = sorted({normalize_docket(d) for d in doc.get("docket_ids") or [] if d})
    event_type = classify(doc.get("type"), doc.get("action"), doc.get("title"))
    for lw in scope.fr_lists:
        if lw.agency in agency_codes and lw.title_regex.search(doc.get("title") or ""):
            event_type = lw.event_type
    dfr = parse_dfr_deadline(doc.get("dates")) if event_type == "fr.direct_final_rule" else None
    ibr = parse_ibr_date(doc.get("dates"))
    return {
        "document_number": doc["document_number"],
        "type": doc.get("type"),
        "action": doc.get("action"),
        "event_type": event_type,
        "title": doc.get("title"),
        "abstract": doc.get("abstract"),
        "agency_codes": agency_codes,
        "agency_names": agency_names,
        "cfr_refs": [list(r) for r in cfr_refs],
        "docket_ids": dockets,
        "rin": sorted(doc.get("regulation_id_numbers") or []),
        "dates_text": doc.get("dates"),
        "effective_on": doc.get("effective_on"),
        "comments_close_on": doc.get("comments_close_on"),
        "dfr_withdrawal_deadline": {"value": dfr[0].isoformat(), "excerpt": dfr[1]} if dfr else None,
        "ibr_approval": ibr.isoformat() if ibr else None,
        "publication_date": doc.get("publication_date"),
        "citation": doc.get("citation"),
        "volume": doc.get("volume"),
        "start_page": doc.get("start_page"),
        "end_page": doc.get("end_page"),
        "correction_of": doc.get("correction_of"),
        "corrections": doc.get("corrections") or [],
        "html_url": doc.get("html_url"),
        "pdf_url": doc.get("pdf_url"),
        "json_url": doc.get("json_url") or f"https://www.federalregister.gov/api/v1/documents/{doc['document_number']}.json",
    }


def fingerprint_view(fields: dict) -> dict:
    return {k: fields.get(k) for k in FINGERPRINT_FIELDS}


def severity_for(scope: Scope, fields: dict, rel_tier: str | None, rules: list[str]) -> str:
    et = fields["event_type"]
    for lw in scope.fr_lists:
        if et == lw.event_type and lw.agency in fields["agency_codes"] and lw.title_regex.search(fields["title"] or ""):
            return lw.severity
    if rel_tier == "A":
        return "P1" if et in RULE_TYPES else "P2"
    if rel_tier == "B":
        return "P2"
    if rel_tier == "C":
        return "P2" if "R3_cpsc_rule_unmatched" in rules else "P3"
    return "P3"


def relevance_for(scope: Scope, fields: dict):
    rel = score_fr(scope, agency_codes=fields["agency_codes"], cfr_refs=[tuple(r) for r in fields["cfr_refs"]],
                   dockets=fields["docket_ids"], title=fields["title"] or "", abstract=fields["abstract"] or "",
                   is_rule_type=fields["event_type"] in RULE_TYPES)
    for lw in scope.fr_lists:
        if fields["event_type"] == lw.event_type and lw.agency in fields["agency_codes"] and lw.title_regex.search(fields["title"] or ""):
            from ..relevance import Hit
            rel.add(Hit("R6_watch_list", "title", lw.label, f"scope/categories.toml#watch.fr_lists.{lw.id}", lw.categories, "A"))
    return rel


def event_dates(fields: dict) -> dict:
    dfr = fields.get("dfr_withdrawal_deadline")
    is_dfr = fields["event_type"] == "fr.direct_final_rule"
    return {
        "published": date_entry(fields.get("publication_date"), "publication_date"),
        "effective": date_entry(fields.get("effective_on"), "effective_on"),
        # For a DFR the FR API puts the adverse-comment deadline in comments_close_on; we keep both views.
        "comment_close": date_entry(fields.get("comments_close_on"), "comments_close_on"),
        "dfr_withdrawal_deadline": date_entry(dfr["value"], "dates (text)", dfr["excerpt"]) if (is_dfr and dfr) else None,
        "ibr_approval": date_entry(fields.get("ibr_approval"), "dates (text)"),
    }


def build_event(scope: Scope, fields: dict, fp: str, *, kind: str, today: dt.date, linked: list[dict] | None,
                diff: list[dict] | None, backfill: bool, record_id: str, previous_fp: str | None = None, seq: int | None = None) -> dict:
    rel = relevance_for(scope, fields)
    rules = [h.rule for h in rel.hits]
    sev = severity_for(scope, fields, rel.tier, rules)
    if kind == "published":
        event_id, event_type = f"{record_id}/published", fields["event_type"]
    else:
        event_id, event_type = change_event_id(record_id, "content", fp, previous_fp, seq), "fr.document_changed"
        changed = {d["field"] for d in diff or []}
        if sev == "P1" and not changed & {"effective_on", "comments_close_on", "dates_text", "type", "action", "cfr_refs"}:
            sev = "P2"  # only date / type / CFR changes on a key document are urgent
    notes = []
    if fields["event_type"] == "fr.direct_final_rule" and fields.get("dfr_withdrawal_deadline") and fields.get("comments_close_on") \
            and fields["dfr_withdrawal_deadline"]["value"] != fields["comments_close_on"]:
        notes.append("dates 原文里的撤回截止日和 comments_close_on 不一致，请人工核对")
    if fields["event_type"] == "fr.direct_final_rule" and not fields.get("dfr_withdrawal_deadline"):
        notes.append("没能从 dates 原文解析出重大反对意见截止日，请人工核对")
    if "partial withdrawal" in (fields.get("action") or "").lower():
        notes.append("action 同时写了 partial withdrawal（部分撤回）")
    return make_event(
        event_id=event_id, record_id=record_id, event_type=event_type, severity=sev,
        source={"adapter": SOURCE, "native_id": fields["document_number"], "api_url": fields["json_url"], "fetched_at": iso(utcnow())},
        jurisdiction="US-federal", agency=fields["agency_codes"], title=fields["title"] or "",
        summary_official=fields.get("abstract"), dates=event_dates(fields),
        cfr_refs=[{"title": t, "part": p} for t, p in fields["cfr_refs"]], docket_ids=fields["docket_ids"],
        official_urls={"html": fields.get("html_url"), "pdf": fields.get("pdf_url"), "api": fields["json_url"]},
        content_fingerprint=fp, fingerprint_fields=FINGERPRINT_FIELDS, categories=rel.categories,
        relevance=rel.to_dict(scope), status=fr_status(fields, today, linked),
        related=[x["record_id"] for x in linked or []], diff=diff or None, backfill=backfill,
        extra={"document_type": fields["event_type"], "type_label_zh": EVENT_LABEL_ZH.get(fields["event_type"], fields["event_type"]),
               "fr_citation": fields.get("citation"), "fr_pages": [fields.get("start_page"), fields.get("end_page")],
               "rin": fields.get("rin") or None, "notes": notes, "official_action": fields.get("action")},
    )


def _paginate(http: HttpClient, base: str, params: list[tuple[str, str]], max_pages: int, result: RunResult, qid: str) -> list[dict]:
    url = base + "/documents.json?" + urllib.parse.urlencode(params, doseq=True)
    docs: list[dict] = []
    for page in range(max_pages):
        data = http.get_json(url)
        if not isinstance(data, dict) or "results" not in data and data.get("count") not in (0, None):
            raise FetchError(url, 200, "unexpected response shape (no 'results')")
        docs.extend(data.get("results") or [])
        url = data.get("next_page_url")
        if not url:
            break
    else:
        # Truncated results are incomplete data: fail and quarantine, never advance the cursor past documents not read.
        result.truncated.append(qid)
        result.fail(f"{qid}: 超过 {max_pages} 页上限，剩余结果没有取到（FR API 只能翻前 2000 条）；本次不并入、不推进游标")
    return docs


def run(scope: Scope, store: Store, http: HttpClient, today: dt.date, run_id: str) -> RunResult:
    cfg = scope.sources["federal_register"]
    base = cfg["base_url"]
    result = RunResult(SOURCE, run_id)
    state = store.state(SOURCE)
    result.backfill = not state.get("last_success_at")
    cursor = parse_date(state.get("cursor_date"))  # date of the last successful run
    since = (cursor - dt.timedelta(days=cfg["overlap_days"])) if cursor else today - dt.timedelta(days=cfg["backfill_days"])

    # 1) business queries
    docs: dict[str, dict] = {}
    matched_by: dict[str, list[str]] = {}
    for qid, extra in build_queries(scope):
        for d in _paginate(http, base, _search_params(since, cfg["per_page"], extra), cfg["max_pages"], result, qid):
            num = d.get("document_number")
            if num:
                docs[num] = d
                matched_by.setdefault(num, []).append(qid)
    # 1a) catch-up (L1): rules published before the window whose effective date or comment deadline is still ahead.
    #     Each (query, condition) runs once, the first time it is seen (first run, or a query / CFR part / agency
    #     added to the config later). It is marked done only when the whole run passes, so a failure retries it.
    done = dict(state.get("horizon_done") or {})
    horizon_ran: list[str] = []
    for qid, extra in build_queries(scope):
        for cond in cfg.get("horizon_conditions", []):
            key = horizon_key(qid, cond, extra)
            if key in done:
                continue
            hq = f"horizon_{cond}:{qid}"
            for d in _paginate(http, base, _horizon_params(cond, today, cfg["per_page"], extra), cfg["max_pages"], result, hq):
                num = d.get("document_number")
                if num:
                    docs.setdefault(num, d)
                    matched_by.setdefault(num, []).append(hq)
            horizon_ran.append(key)
    horizon_only = {num for num, qs in matched_by.items() if all(q.startswith("horizon_") for q in qs)}
    result.horizon = {"queries_run": len(horizon_ran),
                      "documents": sum(1 for qs in matched_by.values() if any(q.startswith("horizon_") for q in qs)),
                      "only_from_catch_up": len(horizon_only)}
    # 1b) refresh documents that still have live dates, whatever their publication date, so a later change to
    #     effective_on / comments_close_on on an old document is still seen.
    tracked = []
    for rec in store.iter_latest(SOURCE):
        f = rec["fields"]
        live = [parse_date(f.get("effective_on")), parse_date(f.get("comments_close_on"))]
        if f.get("event_type") in RULE_TYPES and any(d and d >= today - dt.timedelta(days=7) for d in live) \
                and f["document_number"] not in docs:
            tracked.append(f["document_number"])
    for i in range(0, len(tracked), 20):
        chunk = ",".join(tracked[i:i + 20])
        data = http.get_json(f"{base}/documents/{chunk}.json", [("fields[]", f) for f in API_FIELDS])
        rows = data.get("results", [data]) if isinstance(data, dict) else []
        for d in rows:
            if d.get("document_number"):
                docs[d["document_number"]] = d
                matched_by.setdefault(d["document_number"], []).append("tracked_live_dates")
    result.records_seen = len(docs)

    # 2) sanity: unfiltered recent volume must be > 0 (an empty business query is normal, an empty sanity query is not)
    s_since = today - dt.timedelta(days=cfg["sanity_days"])
    sanity = http.get_json(base + "/documents.json", [("per_page", "1"), ("order", "newest"),
                           ("conditions[publication_date][gte]", s_since.isoformat()),
                           ("fields[]", "publication_date"), ("fields[]", "document_number")])
    count = int(sanity.get("count") or 0) if isinstance(sanity, dict) else 0
    result.sanity = {"query": f"全库 {s_since} 起发布量", "count": count, "ok": count > 0}
    if count <= 0:
        result.fail(f"合理性查询为 0：{s_since} 起全库没有任何 FR 文件，接口可能异常")

    # 3) freshness: newest published FR document across the whole register
    newest_any = None
    if isinstance(sanity, dict) and sanity.get("results"):
        newest_any = parse_date(sanity["results"][0].get("publication_date"))
    lag = business_days_between(newest_any, today) if newest_any else None
    fresh_ok = newest_any is not None and lag <= cfg["freshness_business_days"]
    result.freshness = {"newest_publication_date": newest_any.isoformat() if newest_any else None,
                        "business_days_behind": lag, "threshold": cfg["freshness_business_days"], "ok": fresh_ok}
    if not fresh_ok:
        result.fail(f"新鲜度告警：FR 最新发布日 {newest_any}，落后 {lag} 个工作日（阈值 {cfg['freshness_business_days']}）")

    # 4) canary: a known document's fixed fields must parse exactly as verified from the official original
    can = cfg["canary"]
    try:
        cdoc = http.get_json(f"{base}/documents/{can['document_number']}.json")
        exp = can["expect"]
        got = {k: cdoc.get(k) for k in ("type", "action", "start_page", "end_page", "effective_on", "comments_close_on",
                                         "docket_ids")}
        got["cfr_part"] = next((str(c.get("part")) for c in cdoc.get("cfr_references") or []), None)
        got["agency_slug"] = next((a.get("slug") for a in cdoc.get("agencies") or [] if isinstance(a, dict)), None)
        bad = {k: (exp[k], got.get(k)) for k in exp if got.get(k) != exp[k]}
        miss = missing_fields(cdoc, REQUIRED)
        result.canary = {"document_number": can["document_number"], "ok": not bad and not miss, "mismatch": bad, "missing": miss}
        if bad or miss:
            result.fail(f"金丝雀文件 {can['document_number']} 字段不符或缺失（来源可能改版）：{bad or miss}")
    except BudgetExceeded:
        raise
    except FetchError as exc:
        result.canary = {"document_number": can["document_number"], "ok": False, "error": str(exc)}
        result.fail(f"金丝雀文件取不到：{exc}")

    # 5) field contract on every business record
    broken = {num: missing_fields(d, REQUIRED) for num, d in docs.items() if missing_fields(d, REQUIRED)}
    if broken:
        result.fail(f"字段契约失败：{len(broken)} 条记录缺必填字段，例如 {next(iter(broken.items()))}")

    if not result.ok and (broken or result.truncated or not result.sanity.get("ok") or not result.canary.get("ok")):
        result.quarantined = str(store.quarantine(SOURCE, run_id, {"since": since.isoformat(), "problems": result.problems,
                                                                    "documents": list(docs.values())}))
        return result  # nothing is merged into records when the source looks broken

    # 6) compare with stored snapshots and build events. Events are written FIRST and a record's new snapshot is
    #    committed only after its event exists: if building fails, the old snapshot stays and the change is seen again.
    normalized = {num: normalize(d, scope) for num, d in docs.items()}
    pending = []
    for num, fields in normalized.items():
        rid = f"fr:{num}"
        res = store.compare(SOURCE, rid, fields, {"matched_queries": sorted(matched_by.get(num, []))})
        if res.status != "same":
            pending.append((rid, fields, res))
    view = {r["record_id"]: r for r in store.iter_latest(SOURCE)}
    view.update({rid: res.current for rid, _, res in pending})
    latest_all = list(view.values())
    links = link_dfr_actions(latest_all)
    events, to_commit = [], []
    for rid, fields, res in pending:
        try:
            fp = sha256(fingerprint_view(fields))
            if res.status == "new":
                # a record that only the catch-up query found is history, like the first run's backfill: it gets an
                # issue only if it still has a date ahead (issues.plan_actions / live_records)
                ev = build_event(scope, fields, fp, kind="published", today=today, linked=links.get(rid), diff=None,
                                 backfill=result.backfill or fields["document_number"] in horizon_only, record_id=rid)
            else:
                before = fingerprint_view(res.previous["fields"]) if res.previous else None
                diff = diff_fields(before, fingerprint_view(fields))
                ev = None
                if diff:  # an empty diff means only a non-substantive field (e.g. URL) changed: snapshot, no event
                    prev_fp = sha256(before) if before else None
                    ev = build_event(scope, fields, fp, kind="changed", today=today, linked=links.get(rid), diff=diff,
                                     backfill=result.backfill, record_id=rid, previous_fp=prev_fp, seq=res.seq)
        except Exception as exc:  # noqa: BLE001 - one bad record must not lose the others, and must be reported
            result.fail(f"{rid} 事件生成失败（快照未写入，下次重试）：{type(exc).__name__}: {exc}")
            continue
        if ev is not None:
            events.append(ev)
            if res.status == "new":
                result.new_records += 1
            else:
                result.changed_records += 1
        to_commit.append(res)
    # 7) a withdrawal / confirmation updates the DFR it refers to
    for dfr_id, acts in links.items():
        for act in acts:
            suffix = "" if act.get("link", "cited") == "cited" else "-unconfirmed"
            ev_id = f"{dfr_id}/status:{act['fields']['event_type'].split('.')[-1]}{suffix}:{act['fields']['document_number']}"
            if store.has_event(ev_id) or any(e["event_id"] == ev_id for e in events):
                continue
            try:
                dfr_fields = view[dfr_id]["fields"]
                base_ev = build_event(scope, dfr_fields, sha256(fingerprint_view(dfr_fields)), kind="published", today=today,
                                      linked=acts, diff=None, backfill=result.backfill, record_id=dfr_id)
            except Exception as exc:  # noqa: BLE001
                result.fail(f"{ev_id} 状态事件生成失败：{type(exc).__name__}: {exc}")
                continue
            base_ev.update({"event_id": ev_id, "event_type": "fr.dfr_status_changed", "severity": "P1",
                            "status": fr_status(dfr_fields, today, acts)})
            base_ev["notes"] = base_ev.get("notes", []) + [
                f"相关文件 {act['fields']['document_number']}（{act['fields'].get('action')}，{act['fields'].get('publication_date')}）"]
            if suffix:
                base_ev["notes"].append(f"同案卷的撤回文件 {act['fields']['document_number']} 的 dates 和 abstract 都没有引用本 DFR"
                                        "（FR 卷页或文件号），不算撤回、不自动关闭，请人工核对它撤回的是哪份规则")
            events.append(base_ev)
    result.events = store.add_events(events)
    for res in to_commit:
        store.commit(SOURCE, res)

    # 8) the cursor and last_success_at only move when every check passed (a stale or failing source keeps the
    #    old cursor, so the next healthy run looks back far enough to pick up what was missed)
    if result.ok:
        state["cursor_date"] = today.isoformat()
        state["last_success_at"] = iso(utcnow())
        state["last_since"] = since.isoformat()
        if horizon_ran:
            done.update({k: today.isoformat() for k in horizon_ran})
            state["horizon_done"] = done
        store.save_state(SOURCE, state)
    return result
