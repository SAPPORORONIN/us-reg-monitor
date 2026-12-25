"""90-day key-date calendar (JSON + ICS) and T-30/T-7/T-1 reminder events."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from .events import make_event
from .fr_rules import EVENT_LABEL_ZH
from .status import STATUS_ZH, fr_status, link_dfr_actions
from .store import Store
from .util import iso, parse_date, utcnow, write_json

KIND_ZH = {
    "effective": "生效日",
    "comment_close": "意见截止",
    "dfr_withdrawal_deadline": "DFR 撤回截止（重大反对意见截止）",
    "ibr_approval": "引用标准（IBR）批准日",
}
SEV_RANK = {"P1": 1, "P2": 2, "P3": 3}
REMINDER_DAYS = (30, 7, 1)


def record_severity(store: Store) -> dict[str, dict]:
    """Highest severity and categories seen per record across all its events."""
    out: dict[str, dict] = {}
    for ev in store.iter_events():
        rid = ev["record_id"]
        cur = out.setdefault(rid, {"severity": "P3", "categories": []})
        if SEV_RANK[ev["severity"]] < SEV_RANK[cur["severity"]]:
            cur["severity"] = ev["severity"]
        for c in ev.get("categories") or []:
            if c not in cur["categories"]:
                cur["categories"].append(c)
    return out


def build(store: Store, today: dt.date, window_days: int = 90) -> dict:
    fr = list(store.iter_latest("federal_register"))
    links = link_dfr_actions(fr)
    sev = record_severity(store)
    end = today + dt.timedelta(days=window_days)
    upcoming, overdue = [], []
    for rec in fr:
        f = rec["fields"]
        rid = rec["record_id"]
        info = sev.get(rid, {"severity": "P3", "categories": []})
        if info["severity"] not in ("P1", "P2"):
            continue
        status = fr_status(f, today, links.get(rid))
        if status == "dfr_withdrawn":
            continue
        dfr = (f.get("dfr_withdrawal_deadline") or {}).get("value") if f.get("event_type") == "fr.direct_final_rule" else None
        dates = {"effective": f.get("effective_on"), "comment_close": f.get("comments_close_on"),
                 "dfr_withdrawal_deadline": dfr, "ibr_approval": f.get("ibr_approval")}
        merged_note = {}
        if dfr and dates["comment_close"] == dfr:
            dates["comment_close"] = None
            merged_note["dfr_withdrawal_deadline"] = "FR API 的 comments_close_on 也是这一天"
        if dates["ibr_approval"] and dates["ibr_approval"] == dates["effective"]:
            dates["ibr_approval"] = None
            merged_note["effective"] = "同日引用标准（IBR）获批"
        base = {"record_id": rid, "title": f.get("title"), "agency": f.get("agency_codes"),
                "document_type": EVENT_LABEL_ZH.get(f.get("event_type"), f.get("event_type")),
                "cfr": [f"{t} CFR {p}" for t, p in f.get("cfr_refs", [])], "docket_ids": f.get("docket_ids"),
                "url": f.get("html_url"), "severity": info["severity"], "categories": info["categories"],
                "status": status, "status_zh": STATUS_ZH.get(status, status)}
        for kind, value in dates.items():
            d = parse_date(value)
            if not d:
                continue
            entry = {**base, "date": d.isoformat(), "kind": kind, "kind_zh": KIND_ZH[kind],
                     "days_until": (d - today).days, "note": merged_note.get(kind)}
            if today <= d <= end:
                upcoming.append(entry)
        if status == "dfr_deadline_passed_no_withdrawal_seen":
            overdue.append({**base, "date": dfr or f.get("comments_close_on"), "kind": "dfr_withdrawal_deadline",
                            "kind_zh": KIND_ZH["dfr_withdrawal_deadline"], "effective": f.get("effective_on"),
                            "last_checked": (store.health_latest().get("federal_register") or {}).get("last_success_at")})
    upcoming.sort(key=lambda e: (e["date"], SEV_RANK[e["severity"]], e["record_id"]))
    overdue.sort(key=lambda e: e["date"] or "")
    return {"generated_at": iso(utcnow()), "today": today.isoformat(), "window_end": end.isoformat(),
            "upcoming": upcoming, "past_deadline_unconfirmed": overdue}


def to_ics(cal: dict) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//reg-change-monitor//calendar//ZH", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:法规关键日期（未来 90 天）"]
    stamp = cal["generated_at"].replace("-", "").replace(":", "")
    for e in cal["upcoming"]:
        d = e["date"].replace("-", "")
        nxt = (dt.date.fromisoformat(e["date"]) + dt.timedelta(days=1)).strftime("%Y%m%d")
        summary = f"[{e['severity']}] {e['kind_zh']}：{' '.join(e['cfr']) or e['record_id']} {e['title']}"
        desc = f"{e['document_type']}；状态：{e['status_zh']}；{e['url'] or ''}"
        lines += ["BEGIN:VEVENT", f"UID:{e['record_id']}-{e['kind']}@reg-change-monitor", f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{d}", f"DTEND;VALUE=DATE:{nxt}", "SUMMARY:" + _ics_escape(summary),
                  "DESCRIPTION:" + _ics_escape(desc)]
        if e.get("url"):
            lines.append("URL:" + e["url"])
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


def _ics_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    out, cur = [], ""
    for ch in line:
        if len((cur + ch).encode("utf-8")) > 73:
            out.append(cur)
            cur = " " + ch
        else:
            cur += ch
    out.append(cur)
    return "\r\n".join(out)


def write(cal: dict, out_dir: Path) -> None:
    write_json(out_dir / "upcoming.json", cal)
    (out_dir / "upcoming.ics").write_text(to_ics(cal), encoding="utf-8", newline="")


def reminder_events(store: Store, cal: dict) -> list[dict]:
    """One reminder per (record, kind) at the nearest threshold reached: T-30, T-7, T-1. P1 records only."""
    out = []
    for e in cal["upcoming"]:
        if e["severity"] != "P1" or e["kind"] == "ibr_approval" or e["days_until"] < 0:
            continue
        reached = [n for n in REMINDER_DAYS if e["days_until"] <= n]
        if not reached:
            continue
        n = min(reached)
        # the date is part of the ID: when a date moves, the new date gets its own T-30/T-7/T-1 reminders
        eid = f"{e['record_id']}/reminder:{e['kind']}:{e['date']}:T-{n}"
        if store.has_event(eid):
            continue
        out.append(make_event(
            event_id=eid, record_id=e["record_id"], event_type=f"date.{e['kind']}_approaching", severity="P1",
            source={"adapter": "calendar", "native_id": e["record_id"], "fetched_at": iso(utcnow())},
            jurisdiction="US-federal", agency=e["agency"] or [], title=e["title"] or "", summary_official=None,
            dates={e["kind"] if e["kind"] in ("effective", "comment_close", "dfr_withdrawal_deadline") else "effective":
                   {"value": e["date"], "from": "calendar"}},
            cfr_refs=[], docket_ids=e["docket_ids"] or [], official_urls={"html": e["url"]}, content_fingerprint="",
            fingerprint_fields=[], categories=e["categories"], relevance={"tier": None, "rules_fired": [], "explanation": "日期提醒"},
            status=e["status"], extra={"reminder": {"kind": e["kind"], "kind_zh": e["kind_zh"], "date": e["date"],
                                                   "threshold": f"T-{n}", "days_until": e["days_until"]},
                                       "type_label_zh": "日期提醒"}))
    return out
