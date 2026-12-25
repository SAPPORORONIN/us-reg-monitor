"""Dashboard data model (batch 3a): reads data/, calendar/, scope/ and the issue outbox into one structure.

Read-only and deterministic: no network, nothing written, no wall clock. The reference time is the last run recorded
in data/health/last_run.json, so building twice from the same data gives the same model (and the same pages).
The monthly summary and the export (batch 3b) are meant to reuse this model.
"""
from __future__ import annotations

import datetime as dt
import difflib
import functools
import re
import tomllib
import urllib.parse
from collections import Counter
from pathlib import Path

from ..adapters.base import retries_of
from ..calendar import SEV_RANK
from ..config import CATEGORY_IDS, ROOT, Scope, load_scope
from ..fr_rules import EVENT_LABEL_ZH
from ..status import STATUS_ZH, fr_status, link_dfr_actions
from ..store import Store
from ..util import read_json, read_jsonl, safe_name

DEFAULT_REPO = "SAPPORORONIN/us-reg-monitor"
DISPLAY_TZ = dt.timezone(dt.timedelta(hours=8))  # shown as 新加坡时间 (UTC+8)
SOURCES = {"federal_register": "Federal Register", "ecfr": "eCFR"}  # CPSC recalls removed 2026-12-25 (JAX)
# Only official sources (and this repository's own issues) are ever linked. Anything else is dropped.
ALLOWED_HOSTS = ("federalregister.gov", "govinfo.gov", "ecfr.gov", "cpsc.gov", "regulations.gov")
CATEGORY_EXTRA = {"uncategorized": "未归类（C 级）", "out_of_scope": "范围外（只入库）"}
# Event type -> group shown in the type filter. Unknown types go to "other" and are never filtered away.
TYPE_GROUPS = {
    "rulemaking": ("规则制定", ("fr.proposed_rule", "fr.anprm", "fr.final_rule", "fr.interim_final_rule",
                             "fr.direct_final_rule", "fr.dfr_withdrawal", "fr.dfr_confirmation", "fr.correction",
                             "fr.effective_date_delay", "fr.comment_period_change", "fr.rule_withdrawal",
                             "fr.proposed_rule_withdrawal", "fr.rule_other")),
    "text_change": ("条文变更", ("ecfr.",)),
    "date_reminder": ("日期提醒", ("date.",)),
    "list_update": ("清单更新", ("fr.list_update",)),
    "notice": ("通知与会议", ("fr.notice", "fr.notice_of_availability", "fr.meeting", "fr.rfi", "fr.presidential")),
}
OTHER_GROUP = ("other", "其他")
# Statuses that end a record's open questions (used by the "P1 待跟进" count)
CLOSED_STATUSES = {"dfr_withdrawn", "in_effect"}
KEY_DATES = ("effective", "comment_close", "dfr_withdrawal_deadline", "ibr_approval")
DATE_LABEL = {"published": "发布", "effective": "生效", "comment_close": "意见截止",
              "dfr_withdrawal_deadline": "DFR 撤回截止", "ibr_approval": "引用标准批准", "compliance": "合规日",
              "amended": "修订日"}
LONG_TEXT = 160  # longer string fields get a word-by-word comparison in the history view


# Relevance explanations are this program's own words, stored with each event. FR events written before the CPSC
# recall source was removed (2026-12-25) still name the recall product type in the exclusion rule's wording; the
# dashboard shows the current wording. Display only: data/ is not rewritten, tier and rules are unchanged.
OLD_WORDING = {"（案卷、强 CFR、清单、召回产品类型不降）": "（案卷、强 CFR、清单不降）"}


def current_wording(text):
    if not isinstance(text, str):
        return text
    for old, new in OLD_WORDING.items():
        text = text.replace(old, new)
    return text


@functools.lru_cache(maxsize=None)
def _handbook_links() -> tuple[tuple[str, ...], frozenset[str]]:
    """101 handbook: official hosts and deep handbook URLs listed in handbook/sources.toml (validated: .gov hosts only,
    deep handbooks only the owner's GitHub repositories)."""
    try:
        src = tomllib.loads((ROOT / "handbook" / "sources.toml").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return (), frozenset()
    hosts = tuple(str(h["host"]).lower() for h in src.get("official_hosts", []) if str(h.get("host", "")).endswith(".gov"))
    deep = frozenset(str(d["url"]) for d in src.get("deep_handbooks", [])
                     if re.fullmatch(r"https://github\.com/SAPPORORONIN/[A-Za-z0-9._-]+", str(d.get("url", ""))))
    return hosts, deep


def safe_url(url: str | None, repo: str = DEFAULT_REPO) -> str | None:
    """https and an official host (or this repository's issues, or a 101 handbook host / deep handbook), else None."""
    if not url or not isinstance(url, str):
        return None
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (p.hostname or "").lower()
    if p.scheme != "https" or p.username or p.password or p.port:
        return None
    hb_hosts, hb_deep = _handbook_links()
    if any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS + hb_hosts):
        return url
    if url in hb_deep:
        return url
    if host == "github.com" and not p.fragment:
        if re.fullmatch(rf"/{re.escape(repo)}/issues/\d+", p.path, re.I) and not p.query:
            return url
        if p.path.lower() == f"/{repo}/issues".lower() and p.query == "q=label%3Ahealth":  # the health issue list
            return url
    return None


def to_display(ts: str | None) -> str | None:
    """'2026-12-25T05:35:18Z' -> '2026-12-25 13:35' (UTC+8)."""
    if not ts:
        return None
    try:
        t = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t.astimezone(DISPLAY_TZ).strftime("%Y-%m-%d %H:%M")


def type_group(event_type: str) -> tuple[str, str]:
    for gid, (label, members) in TYPE_GROUPS.items():
        for m in members:
            if event_type == m or (m.endswith(".") and event_type.startswith(m)):
                return gid, label
    return OTHER_GROUP


def record_page(record_id: str) -> str:
    return f"r/{safe_name(record_id).lower()}.html"


def _cfr_strings(refs) -> list[str]:
    out = []
    for r in refs or []:
        if isinstance(r, dict):
            out.append(f"{r.get('title')} CFR {r.get('part')}")
        elif isinstance(r, (list, tuple)) and len(r) == 2:
            out.append(f"{r[0]} CFR {r[1]}")
    return out


def _key_dates(dates: dict) -> list[dict]:
    out = []
    for kind in ("published", "effective", "comment_close", "dfr_withdrawal_deadline", "ibr_approval",
                 "compliance", "amended"):
        d = (dates or {}).get(kind)
        if isinstance(d, dict) and d.get("value"):
            out.append({"kind": kind, "label": DATE_LABEL[kind], "value": str(d["value"])[:10], "from": d.get("from")})
    return out


def word_diff(before: str, after: str) -> list[list[str]]:
    """[[op, text], ...] with op in eq / del / ins, word by word."""
    a, b = re.findall(r"\S+|\s+", before or ""), re.findall(r"\S+|\s+", after or "")
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            out.append(["eq", "".join(a[i1:i2])])
        else:
            if i2 > i1:
                out.append(["del", "".join(a[i1:i2])])
            if j2 > j1:
                out.append(["ins", "".join(b[j1:j2])])
    return out


def snapshot_history(rows: list[dict]) -> list[dict]:
    """One entry per stored snapshot; from the second on, the fields that changed against the previous one."""
    out = []
    for i, row in enumerate(rows):
        entry = {"fetched_at": row.get("fetched_at"), "fetched_display": to_display(row.get("fetched_at")),
                 "fingerprint": row.get("fingerprint"), "first": i == 0, "changes": []}
        if i:
            before, after = rows[i - 1].get("fields") or {}, row.get("fields") or {}
            for key in sorted(set(before) | set(after)):
                if before.get(key) == after.get(key):
                    continue
                b, a = before.get(key), after.get(key)
                ch = {"field": key, "before": b, "after": a}
                if isinstance(b, str) and isinstance(a, str) and max(len(a), len(b)) > LONG_TEXT:
                    ch["words"] = word_diff(b, a)
                entry["changes"].append(ch)
        out.append(entry)
    return out


def _category_keys(ev: dict) -> list[str]:
    cats = [c for c in ev.get("categories") or [] if c in CATEGORY_IDS]
    if cats:
        return cats
    return ["uncategorized" if (ev.get("relevance") or {}).get("tier") == "C" else "out_of_scope"]


def _outbox(data_dir: Path) -> tuple[dict[str, int], list[dict]]:
    """record_id -> issue number (outbox/published.jsonl: create / comment rows), plus the auto-close log
    (outbox/closed.jsonl, written by issues.auto_close). Whether an issue is open now is not in the data."""
    issues, closes = {}, []
    for row in read_jsonl(data_dir / "outbox" / "published.jsonl"):
        rid = row.get("record_id") or str(row.get("event_id") or "").split("/", 1)[0]
        if row.get("issue") and row.get("action") in ("create", "comment", "already_published"):
            issues.setdefault(rid, int(row["issue"]))
    for row in read_jsonl(data_dir / "outbox" / "closed.jsonl"):
        if row.get("action") == "auto_close" and row.get("issue") and row.get("record_id"):
            closes.append(row)
    return issues, closes


def _health_rows(data_dir: Path) -> list[dict]:
    """Run rows of the sources shown on the dashboard (rows of a removed source, e.g. CPSC recalls before 2026-12-25,
    stay in data/health/ but are not shown)."""
    rows = []
    for path in sorted((data_dir / "health").glob("runs-*.jsonl")):
        rows.extend(r for r in read_jsonl(path) if r.get("source") in SOURCES)
    return sorted(rows, key=lambda r: (r.get("run_at") or "", r.get("source") or ""))


def _ts(value: str | None) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def build_model(data_dir: Path | None = None, calendar_dir: Path | None = None, scope: Scope | None = None,
                repo: str = DEFAULT_REPO, commit: str | None = None, handbook_dir: Path | None = None) -> dict:
    data_dir = Path(data_dir or ROOT / "data")
    calendar_dir = Path(calendar_dir or ROOT / "calendar")
    scope = scope or load_scope()
    store = Store(data_dir)
    last_run = read_json(data_dir / "health" / "last_run.json", {}) or {}
    ref_ts = last_run.get("run_at")
    ref = _ts(ref_ts)
    today = ref.date() if ref else dt.date(1970, 1, 1)
    labels = {c.id: c.label for c in scope.categories.values()} | CATEGORY_EXTRA

    # ---- records and current status ----
    latest: dict[str, dict] = {}
    for src in SOURCES:
        for rec in store.iter_latest(src):
            latest[rec["record_id"]] = {**rec, "source": src}
    fr_latest = [r for r in latest.values() if r["source"] == "federal_register"]
    links = link_dfr_actions(fr_latest)

    def current_status(rid: str, fallback: str) -> str:
        rec = latest.get(rid)
        if rec and rec["source"] == "federal_register":
            return fr_status(rec["fields"], today, links.get(rid))
        return fallback

    issues, closes = _outbox(data_dir)
    closed_issue = {c["record_id"]: c for c in closes}

    # ---- events ----
    events = []
    for ev in store.iter_events():
        et = ev.get("event_type") or "unknown"
        gid, glabel = type_group(et)
        rid = ev["record_id"]
        status = current_status(rid, ev.get("status") or "published")
        rel = ev.get("relevance") or {}
        dates = ev.get("dates") or {}
        urls = {k: safe_url(v, repo) for k, v in sorted((ev.get("official_urls") or {}).items())}
        cats = _category_keys(ev)
        key_dates = _key_dates(dates)
        future = [d for d in key_dates if d["kind"] in KEY_DATES and d["value"] >= today.isoformat()]
        events.append({
            "event_id": ev["event_id"], "record_id": rid, "page": record_page(rid), "event_type": et,
            "type_label": ev.get("type_label_zh") or EVENT_LABEL_ZH.get(et) or et,
            "type_group": gid, "type_group_label": glabel, "severity": ev.get("severity") or "P3",
            "title": ev.get("title") or "",
            "summary": ev.get("summary_official"),
            "agency": list(ev.get("agency") or []), "source": (ev.get("source") or {}).get("adapter") or "",
            "jurisdiction": ev.get("jurisdiction") or "", "categories": cats,
            "category_labels": [labels.get(c, c) for c in cats], "tier": rel.get("tier"),
            "explanation": current_wording(rel.get("explanation") or ""), "rules_fired": rel.get("rules_fired") or [],
            "excluded_by": rel.get("excluded_by"), "status": status, "status_label": STATUS_ZH.get(status, status),
            "cfr": _cfr_strings(ev.get("cfr_refs")), "dockets": list(ev.get("docket_ids") or []),
            "fr_citation": ev.get("fr_citation"), "fr_pages": ev.get("fr_pages"), "dates": key_dates,
            "has_future_date": bool(future), "urls": {k: v for k, v in urls.items() if v},
            "issue": issues.get(rid), "first_seen_at": ev.get("first_seen_at"),
            "first_seen": (to_display(ev.get("first_seen_at")) or "")[:10], "backfill": bool(ev.get("backfill")),
            "relevant": ev.get("severity") in ("P1", "P2") or (ev.get("categories") or []) != [],
            "published": (dates.get("published") or {}).get("value"), "diff": ev.get("diff"),
        })
    # severity, then newest first, then event id (stable sorts, last key first)
    events.sort(key=lambda e: e["event_id"])
    events.sort(key=lambda e: e["first_seen_at"] or "", reverse=True)
    events.sort(key=lambda e: SEV_RANK.get(e["severity"], 9))

    # ---- one page per record that has events ----
    records: dict[str, dict] = {}
    for e in events:
        rec = records.setdefault(e["record_id"], {"record_id": e["record_id"], "page": e["page"], "events": []})
        rec["events"].append(e)
    for rid, rec in records.items():
        evs = sorted(rec["events"], key=lambda e: (e["first_seen_at"] or "", e["event_id"]))
        rec["events"] = evs
        top = min(evs, key=lambda e: SEV_RANK.get(e["severity"], 9))
        src_rec = latest.get(rid)
        hist = store.history(src_rec["source"], rid) if src_rec else []
        main = next((e for e in evs if e["event_type"] == top["event_type"]), evs[0])
        rec.update({"title": main["title"], "severity": top["severity"], "status": main["status"],
                    "status_label": main["status_label"], "agency": main["agency"], "type_label": main["type_label"],
                    "categories": sorted({c for e in evs for c in e["categories"]}, key=_cat_order),
                    "cfr": main["cfr"], "dockets": main["dockets"], "fr_citation": main["fr_citation"],
                    "fr_pages": main["fr_pages"], "urls": main["urls"], "dates": main["dates"], "summary": main["summary"],
                    "explanation": main["explanation"], "rules_fired": main["rules_fired"], "tier": main["tier"],
                    "issue": issues.get(rid), "auto_closed": closed_issue.get(rid),
                    "history": snapshot_history(hist), "source": src_rec["source"] if src_rec else main["source"]})
        rec["category_labels"] = [labels.get(c, c) for c in rec["categories"]]

    # ---- calendar ----
    cal = read_json(calendar_dir / "upcoming.json", {}) or {}
    upcoming = [dict(e, url=safe_url(e.get("url"), repo), page=record_page(e["record_id"]) if e["record_id"] in records else None,
                     issue=issues.get(e["record_id"]), days_until=(dt.date.fromisoformat(e["date"]) - today).days)
                for e in cal.get("upcoming") or []]
    overdue = [dict(e, url=safe_url(e.get("url"), repo), page=record_page(e["record_id"]) if e["record_id"] in records else None,
                    issue=issues.get(e["record_id"])) for e in cal.get("past_deadline_unconfirmed") or []]

    # ---- headline numbers ----
    p1_follow = sorted(rid for rid, rec in records.items()
                       if rec["severity"] == "P1" and rec["status"] not in CLOSED_STATUSES
                       and latest.get(rid, {}).get("source") == "federal_register"
                       and any(d["kind"] in KEY_DATES and d["value"] >= today.isoformat() for d in rec["dates"]))
    comment_open = sorted(rid for rid, rec in records.items() if rec["status"] == "comment_open")
    headline = {
        "p1_follow_up": len(p1_follow), "p1_follow_up_records": p1_follow,
        "p1_follow_up_rule": "最高级别为 P1 的 Federal Register 记录中，当前状态不是「已撤回」「已生效」，并且至少有一个今天或以后的关键日期"
                             "（生效日、意见截止、DFR 撤回截止、引用标准批准日）。不是 GitHub issue 开着的数量：issue 开关状态不在数据里。",
        "next_30_days": sum(1 for e in upcoming if 0 <= e["days_until"] <= 30),
        "past_deadline": len(overdue), "comment_open": len(comment_open),
    }
    recent_p1 = [e for e in events if e["severity"] == "P1" and ref and _ts(e["first_seen_at"])
                 and (ref - _ts(e["first_seen_at"])).days <= 30][:10]

    # ---- category x severity matrix (relevant events: P1, P2 or any category) ----
    matrix = {c: Counter() for c in list(CATEGORY_IDS) + ["uncategorized"]}
    for e in events:
        if not e["relevant"]:
            continue
        for c in e["categories"]:
            if c in matrix:
                matrix[c][e["severity"]] += 1

    # ---- facets for filters ----
    def facet(key, label_of=None, multi=False):
        cnt = Counter()
        for e in events:
            for v in (e[key] if multi else [e[key]]):
                cnt[v] += 1
        return [{"value": v, "label": label_of(v) if label_of else v, "count": n} for v, n in sorted(cnt.items(), key=lambda x: str(x[0]))]

    group_labels = {g: lab for g, (lab, _) in TYPE_GROUPS.items()} | {OTHER_GROUP[0]: OTHER_GROUP[1]}
    facets = {
        "category": [{"value": c, "label": labels[c], "count": sum(1 for e in events if c in e["categories"])}
                     for c in list(CATEGORY_IDS) + ["uncategorized", "out_of_scope"]],
        "severity": [{"value": s, "label": s, "count": sum(1 for e in events if e["severity"] == s)} for s in ("P1", "P2", "P3")],
        "agency": facet("agency", multi=True),
        "source": facet("source", lambda v: SOURCES.get(v, v)),
        "type_group": [{"value": g, "label": group_labels[g], "count": sum(1 for e in events if e["type_group"] == g)}
                       for g in list(TYPE_GROUPS) + [OTHER_GROUP[0]]],
        "status": facet("status", lambda v: STATUS_ZH.get(v, v)),
        "jurisdiction": facet("jurisdiction", lambda v: {"US-federal": "联邦"}.get(v, v)),
    }

    # ---- health ----
    runs = _health_rows(data_dir)
    latest_health = store.health_latest()
    month = (ref_ts or "")[:7]
    sources = []
    for key, label in SOURCES.items():
        mine = [r for r in runs if r.get("source") == key]
        cfg = scope.sources.get(key, {})
        last = mine[-1] if mine else {}
        recent = [r for r in mine if ref and _ts(r.get("run_at")) and (ref - _ts(r["run_at"])).total_seconds() <= 7 * 86400]
        recorded = [retries_of(r) for r in recent if retries_of(r) is not None]
        daily: dict[str, int | None] = {}
        for r in mine:
            if ref and _ts(r.get("run_at")) and (ref - _ts(r["run_at"])).days < 30:
                day = (to_display(r["run_at"]) or "")[:10]
                n = retries_of(r)
                if n is None:
                    daily.setdefault(day, None)
                else:
                    daily[day] = (daily.get(day) or 0) + n
        st = latest_health.get(key) or {}
        sources.append({
            "key": key, "label": label, "watchdog_hours": float(cfg.get("watchdog_hours", 36)),
            "schedule": cfg.get("schedule_note") or "", "last_success_at": st.get("last_success_at"),
            "last_success_display": to_display(st.get("last_success_at")), "last_run_at": st.get("last_run_at"),
            "ok": st.get("ok"), "problems": st.get("problems") or [],
            "runs_this_month": sum(1 for r in mine if (r.get("run_at") or "").startswith(month)),
            "failures_this_month": sum(1 for r in mine if (r.get("run_at") or "").startswith(month) and not r.get("ok")),
            "retries_7d": sum(recorded) if recorded else None, "retries_7d_recorded": len(recorded),
            "retries_7d_runs": len(recent), "retries_daily": sorted(daily.items()),
            "canary_ok": (last.get("canary") or {}).get("ok"), "freshness": _freshness_text(key, last.get("freshness") or {}),
            "records_seen": last.get("records_seen"), "sanity_attempts": (last.get("sanity") or {}).get("attempts"),
        })
    run_rows = [{"run_at": r.get("run_at"), "run_display": to_display(r.get("run_at")), "source": r.get("source"),
                 "source_label": SOURCES.get(r.get("source"), r.get("source")), "ok": r.get("ok"),
                 "records_seen": r.get("records_seen"), "new_records": r.get("new_records"),
                 "changed_records": r.get("changed_records"), "http_calls": r.get("http_calls"),
                 "http_errors": len(r.get("http_errors") or []), "retries": retries_of(r),
                 "problems": r.get("problems") or [], "warnings": [w for w in r.get("warnings") or [] if "Traceback" not in w]}
                for r in reversed(runs[-20:])]
    quarantine = sorted(str(p.relative_to(data_dir)) for p in (data_dir / "quarantine").rglob("*.json")) \
        if (data_dir / "quarantine").exists() else []

    # ---- CFR parts in scope ----
    by_part: dict[tuple[int, str], list[dict]] = {}
    for rec in latest.values():
        if rec["source"] == "ecfr":
            f = rec["fields"]
            by_part.setdefault((int(f.get("title")), str(f.get("part"))), []).append(f)
    cfr_index = scope.cfr_index()
    cfr_parts = []
    for key in scope.unique_cfr_parts():
        secs = sorted(by_part.get(key, []), key=lambda f: _section_key(f.get("section")))
        entries = cfr_index.get(key, [])
        name = f"{key[0]} CFR {key[1]}"
        related = sorted({e["record_id"] for e in events if name in e["cfr"]})
        cfr_parts.append({
            "title": key[0], "part": key[1], "name": name,
            "why": [{"category": labels.get(x.category, "通用") if x.category != "common" else "通用", "why": x.why,
                     "match": x.match} for x in entries],
            "sections": [{"section": f.get("section"), "name": f.get("name"), "latest_date": f.get("latest_date"),
                          "version_dates": f.get("version_dates") or [], "removed": bool(f.get("removed"))} for f in secs],
            "section_count": sum(1 for f in secs if not f.get("removed")),
            "latest_date": max((f.get("latest_date") or "" for f in secs), default="") or None,
            "related": related, "url": f"https://www.ecfr.gov/current/title-{key[0]}/part-{key[1]}",
        })

    # ---- 101 handbook (static data in handbook/) + monitor flags on its cards ----
    from ..handbook.data import load_handbook
    from ..handbook.flags import build_flags
    from .handbook import handbook_view
    hb = load_handbook(handbook_dir) if handbook_dir else load_handbook()
    hb_flags = build_flags(hb, store, today, safe_url=lambda u: safe_url(u, repo))
    handbook = handbook_view(hb, hb_flags, records)
    for p in cfr_parts:
        p["cards"] = handbook["cfr_cards"].get(p["name"], [])
    for rid, rec in records.items():
        rec["cards"] = handbook["by_record"].get(rid, [])

    return {
        "handbook": handbook,
        "meta": {"generated_at": ref_ts, "generated_display": to_display(ref_ts), "today": today.isoformat(),
                 "run_id": last_run.get("run_id"), "repo": repo, "commit": commit, "event_count": len(events),
                 "record_count": len(records)},
        "labels": labels, "events": events, "records": records, "headline": headline, "recent_p1": recent_p1,
        "matrix": {c: {s: matrix[c][s] for s in ("P1", "P2", "P3")} for c in matrix},
        "calendar": {"upcoming": upcoming, "past_deadline": overdue, "window_end": cal.get("window_end")},
        "facets": facets, "sources": sources, "runs": run_rows, "quarantine": quarantine, "cfr_parts": cfr_parts,
        "scope": _scope_view(scope), "auto_closed": closes,
    }


def _cat_order(c: str) -> int:
    order = list(CATEGORY_IDS) + ["uncategorized", "out_of_scope"]
    return order.index(c) if c in order else len(order)


def _section_key(s) -> tuple:
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", str(s or "0")))


def _freshness_text(key: str, f: dict) -> str:
    if not f:
        return "未记录"
    if key == "federal_register":
        return f"全库最新发布 {f.get('newest_publication_date')}（落后 {f.get('business_days_behind')} 个工作日，阈值 {f.get('threshold')}）"
    parts = [f"{t} 编 {v.get('up_to_date_as_of')}（落后 {v.get('days_behind')} 天）" for t, v in sorted(f.items()) if isinstance(v, dict)]
    return "；".join(parts) or "未记录"


def _scope_view(scope: Scope) -> dict:
    cats = []
    for c in [scope.common] + list(scope.categories.values()):
        cats.append({"id": c.id, "label": c.label, "cfr": [{"name": f"{e.title} CFR {e.part}", "why": e.why, "match": e.match} for e in c.cfr],
                     "keywords": list(c.keywords), "fr_keywords": list(c.fr_keywords)})
    src = scope.sources
    return {"categories": cats, "common_agencies": list(scope.common_agencies), "exclusions": list(scope.exclusions),
            "watch_dockets": list(scope.watch_dockets), "watch_states": list(scope.watch_states),
            "fr_lists": [{"label": w.label, "agency": w.agency, "severity": w.severity} for w in scope.fr_lists],
            "sources": [{"key": k, "label": SOURCES[k], "schedule": src[k].get("schedule_note", ""),
                         "watchdog_hours": src[k].get("watchdog_hours"), "base_url": src[k].get("base_url")} for k in SOURCES],
            "fr_queries": [{"id": q.get("id"), "agencies": q.get("agencies"), "term": q.get("term")} for q in src["federal_register"].get("queries", [])]}
