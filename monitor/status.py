"""Derived status of FR records (DFR withdrawn / awaiting / in effect ...) from stored snapshots."""
from __future__ import annotations

import datetime as dt
import re

from .fr_rules import WITHDRAWAL_TYPES
from .util import parse_date

STATUS_ZH = {
    "dfr_open_for_adverse_comment": "DFR 重大反对意见期内",
    "dfr_deadline_passed_no_withdrawal_seen": "撤回截止已过，FR 上未见撤回通知，待按期生效",
    "dfr_withdrawn": "已撤回",
    "dfr_withdrawal_unconfirmed": "同案卷有撤回文件但未引用本 DFR，待人工核对",
    "dfr_confirmed": "已确认生效",
    "pending_effective": "已发布，待生效",
    "in_effect": "已生效",
    "comment_open": "意见征询中",
    "comment_closed": "意见期已结束",
    "published": "已发布",
}


_FR_CITE = re.compile(r"\b(\d{1,3})\s+FR\s+(\d{1,6})\b")


def cites_document(text: str, target: dict) -> bool:
    """Does `text` (a withdrawal or confirmation's dates + abstract) refer to `target` by FR volume and page (any page
    in its range, e.g. "91 FR 45992") or by its document number?"""
    if not text:
        return False
    num = target.get("document_number")
    if num and num in text:
        return True
    vol = target.get("volume")
    if vol is None:
        m = _FR_CITE.search(target.get("citation") or "")
        vol = int(m.group(1)) if m else None
    first = target.get("start_page")
    last = target.get("end_page") or first
    if vol is None or first is None:
        return False
    return any(int(v) == int(vol) and int(first) <= int(pg) <= int(last) for v, pg in _FR_CITE.findall(text))


def link_dfr_actions(fr_latest: list[dict]) -> dict[str, list[dict]]:
    """Map DFR record_id -> withdrawal/confirmation documents that refer to it.

    CPSC reuses one docket for years, so a shared docket is only a candidate. A later document on the same docket is
    linked as "cited" when its dates or abstract cite the DFR (FR volume + page, or document number). A withdrawal on
    the docket that cites no DFR at all but was published before the DFR's effective date is linked as "unconfirmed": not a
    withdrawal, a question for a person (status dfr_withdrawal_unconfirmed). Anything else is not linked.
    Each returned entry is a copy of the stored record with an extra key "link": "cited" | "unconfirmed"."""
    by_docket: dict[str, list[dict]] = {}
    for rec in fr_latest:
        f = rec["fields"]
        if f.get("event_type") in WITHDRAWAL_TYPES | {"fr.dfr_confirmation"}:
            for d in f.get("docket_ids", []):
                by_docket.setdefault(d, []).append(rec)
    dfrs = [r for r in fr_latest if r["fields"].get("event_type") == "fr.direct_final_rule"]
    text_of = lambda of: " ".join(x for x in (of.get("dates_text"), of.get("abstract")) if x)
    # a withdrawal that cites some other DFR is about that one, never "unconfirmed" for the rest of the docket
    cites_some_dfr = {o["record_id"] for docs in by_docket.values() for o in docs
                      if any(cites_document(text_of(o["fields"]), d["fields"]) for d in dfrs)}
    links: dict[str, list[dict]] = {}
    for rec in dfrs:
        f = rec["fields"]
        pub = f.get("publication_date") or ""
        eff = f.get("effective_on") or ""
        found, seen = [], set()
        for d in f.get("docket_ids", []):
            for other in by_docket.get(d, []):
                of = other["fields"]
                opub = of.get("publication_date") or ""
                if opub < pub or other["record_id"] in seen or other["record_id"] == rec["record_id"]:
                    continue
                if cites_document(text_of(of), f):
                    kind = "cited"
                elif of.get("event_type") in WITHDRAWAL_TYPES and eff and opub < eff and other["record_id"] not in cites_some_dfr:
                    kind = "unconfirmed"
                else:
                    continue
                seen.add(other["record_id"])
                found.append({**other, "link": kind})
        if found:
            links[rec["record_id"]] = found
    return links


def fr_status(fields: dict, today: dt.date, linked: list[dict] | None = None) -> str:
    et = fields.get("event_type")
    eff = parse_date(fields.get("effective_on"))
    if et == "fr.direct_final_rule":
        cited = [o for o in linked or [] if o.get("link", "cited") == "cited"]
        if any(o["fields"].get("event_type") in WITHDRAWAL_TYPES for o in cited):
            return "dfr_withdrawn"
        if any(o["fields"].get("event_type") == "fr.dfr_confirmation" for o in cited):
            return "dfr_confirmed"
        if any(o.get("link") == "unconfirmed" for o in linked or []):
            return "dfr_withdrawal_unconfirmed"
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
