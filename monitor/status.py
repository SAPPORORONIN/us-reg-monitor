"""Derived status of FR records (DFR withdrawn / awaiting / in effect ...) from stored snapshots."""
from __future__ import annotations

import datetime as dt

from .fr_rules import WITHDRAWAL_TYPES
from .util import parse_date

STATUS_ZH = {
    "dfr_open_for_adverse_comment": "DFR 重大反对意见期内",
    "dfr_deadline_passed_no_withdrawal_seen": "撤回截止已过，FR 上未见撤回通知，待按期生效",
    "dfr_withdrawn": "已撤回",
    "dfr_confirmed": "已确认生效",
    "pending_effective": "已发布，待生效",
    "in_effect": "已生效",
    "comment_open": "意见征询中",
    "comment_closed": "意见期已结束",
    "published": "已发布",
}


def link_dfr_actions(fr_latest: list[dict]) -> dict[str, list[dict]]:
    """Map DFR record_id -> later withdrawal/confirmation documents sharing a docket number."""
    by_docket: dict[str, list[dict]] = {}
    for rec in fr_latest:
        f = rec["fields"]
        if f.get("event_type") in WITHDRAWAL_TYPES | {"fr.dfr_confirmation"}:
            for d in f.get("docket_ids", []):
                by_docket.setdefault(d, []).append(rec)
    links: dict[str, list[dict]] = {}
    for rec in fr_latest:
        f = rec["fields"]
        if f.get("event_type") != "fr.direct_final_rule":
            continue
        pub = f.get("publication_date") or ""
        found = []
        for d in f.get("docket_ids", []):
            for other in by_docket.get(d, []):
                of = other["fields"]
                if (of.get("publication_date") or "") >= pub and other["record_id"] not in [x["record_id"] for x in found]:
                    found.append(other)
        if found:
            links[rec["record_id"]] = found
    return links


def fr_status(fields: dict, today: dt.date, linked: list[dict] | None = None) -> str:
    et = fields.get("event_type")
    eff = parse_date(fields.get("effective_on"))
    if et == "fr.direct_final_rule":
        for other in linked or []:
            ot = other["fields"].get("event_type")
            if ot in WITHDRAWAL_TYPES:
                return "dfr_withdrawn"
            if ot == "fr.dfr_confirmation":
                return "dfr_confirmed"
        deadline = parse_date((fields.get("dfr_withdrawal_deadline") or {}).get("value")) or parse_date(fields.get("comments_close_on"))
        if eff and today >= eff:
            return "in_effect"
        if deadline and today > deadline:
            return "dfr_deadline_passed_no_withdrawal_seen"
        return "dfr_open_for_adverse_comment"
    if et in ("fr.final_rule", "fr.interim_final_rule", "fr.dfr_confirmation", "fr.effective_date_delay"):
        if eff and today < eff:
            return "pending_effective"
        if eff:
            return "in_effect"
    close = parse_date(fields.get("comments_close_on"))
    if close:
        return "comment_open" if today <= close else "comment_closed"
    return "published"
