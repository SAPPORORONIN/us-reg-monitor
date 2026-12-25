"""Monitor flags on regulation cards (JAX 2026-12-25 机制定案).

The monitor only flags a card; it never rewrites the card text. A flag says the card body may need a rewrite batch:
  proposed    「拟议中，未生效」           proposed rule / ANPRM: the card body stays as it is
  published   「已发布，X 日生效，待更新」  final / interim final / direct final rule, correction, eCFR pending amendment,
                                          effective date still ahead (or not stated)
  in_effect   「已生效，待更新」（优先处理） the effective date has passed, or eCFR shows the changed text
A flag carries the official link, the change type (拟议 / 终版 / 生效 / eCFR 条文变更) and the key dates.

How an event lands on a card (deterministic, by number only, never by words):
  - FR / eCFR event cfr_refs (title, part)   -> cards with a CFR key on that part (a key that names a section, e.g.
                                               40 CFR 721.10536, only matches eCFR records of that section)
  - FR event docket_ids                      -> cards with that docket key
  - FR document number                       -> cards with that FR document key
  - watch list rule (watch.fr_lists.<id>)    -> cards with that fr_list key
  U.S.C., public law and text keys have no source yet, so nothing lands on them (see the gap table).
  A match only through a broad CFR part (weak key, e.g. 19 CFR 12, 40 CFR 751) is listed as related, not flagged:
  those parts carry many changes that have nothing to do with the card; a person decides.

Not flagged (shown on the card as related monitor activity, with the reason): notices, meetings, notices of
availability, requests for information, list updates, comment period changes, withdrawals, a withdrawn DFR, eCFR
versions without a text change. A list update changes the list, not the regulation text.

Clearing: handbook/flag-acks.json lists (reg_id, record_id, stage, batch) after a reviewed rewrite batch went live.
An ack clears that record's flag on that card at the acked stage or an earlier one; when the record moves on
(proposed -> published -> in_effect) the flag comes back at the new stage.
"""
from __future__ import annotations

import datetime as dt

from ..status import fr_status, link_dfr_actions
from ..store import Store
from ..util import parse_date
from .data import Handbook, key_label

STAGES = {
    "proposed": {"rank": 1, "change": "拟议", "label": "拟议中，未生效"},
    "published": {"rank": 2, "change": "终版", "label": "已发布，{date}生效，待更新"},
    "in_effect": {"rank": 3, "change": "生效", "label": "已生效，待更新"},
}
PROPOSAL_TYPES = {"fr.proposed_rule", "fr.anprm"}
FINAL_TYPES = {"fr.final_rule", "fr.interim_final_rule", "fr.correction", "fr.effective_date_delay",
               "fr.dfr_confirmation", "fr.rule_other"}
ECFR_IN_EFFECT = {"ecfr.section_amended", "ecfr.section_added", "ecfr.section_removed"}
ECFR_PENDING = {"ecfr.pending_amendment_noted"}
NOT_FLAGGED_REASON = {
    "fr.list_update": "清单更新：改的是清单，不是法规条文",
    "fr.notice": "通知：不改法规条文",
    "fr.notice_of_availability": "公告可供查阅（征求意见）：不改法规条文",
    "fr.meeting": "会议通知：不改法规条文",
    "fr.rfi": "征求信息：不改法规条文",
    "fr.presidential": "总统文件：按其后的规则文件标记",
    "fr.comment_period_change": "意见期变更：拟议本身已另行标记",
    "fr.dfr_withdrawal": "DFR 撤回：原规则不生效，卡片不用改",
    "fr.rule_withdrawal": "规则撤回：卡片不用改",
    "fr.proposed_rule_withdrawal": "拟议撤回：拟议内容本来就不写进正文",
    "ecfr.pending_amendment_removed": "eCFR 删掉了待生效修订链接（条文没变）",
    "ecfr.version_no_text_change": "eCFR 新版本，条文没变",
    "ecfr.expected_change_missing": "生效日已到但 eCFR 条文未变：监测另有提醒，卡片待条文变了再标",
}


def stage_label(stage: str, effective: str | None) -> str:
    if stage == "published":
        return STAGES[stage]["label"].format(date=f"{effective} " if effective else "（生效日未注明）")
    return STAGES[stage]["label"]


WEAK_ONLY_REASON = ("只经宽口径 CFR 部分命中（该部分管很多与本卡无关的内容，如 19 CFR 12 的文物进口、40 CFR 751 的其他化学品）："
                    "不自动标记，请人看是否涉及本卡")


def _index(hb: Handbook) -> dict:
    """Matching tables. A label that ends in （弱匹配） marks a broad CFR part (weak key)."""
    idx = {"part": {}, "section": {}, "docket": {}, "fr_doc": {}, "fr_list": {}}
    for reg in hb.regs:
        for k in reg["monitor_keys"]:
            kind = k["kind"]
            if kind == "cfr":
                if k.get("section"):
                    idx["section"].setdefault((k["title"], k["section"]), []).append((reg["id"], key_label(k)))
                else:
                    idx["part"].setdefault((k["title"], str(k["part"])), []).append((reg["id"], key_label(k)))
            elif kind in ("docket", "fr_doc", "fr_list"):
                idx[kind].setdefault(k["id"], []).append((reg["id"], key_label(k)))
    return idx


def _cfr_pairs(refs) -> list[tuple[int, str]]:
    out = []
    for r in refs or []:
        if isinstance(r, dict):
            out.append((int(r.get("title")), str(r.get("part"))))
        elif isinstance(r, (list, tuple)) and len(r) == 2:
            out.append((int(r[0]), str(r[1])))
    return out


def match_event(idx: dict, ev: dict, section: str | None = None) -> dict[str, list[str]]:
    """reg_id -> the keys that matched (labels)."""
    hits: dict[str, list[str]] = {}

    def add(pairs, why=None):
        for rid, label in pairs:
            hits.setdefault(rid, [])
            if (why or label) not in hits[rid]:
                hits[rid].append(why or label)

    for t, p in _cfr_pairs(ev.get("cfr_refs")):
        add(idx["part"].get((t, p), []))
        if section:
            add(idx["section"].get((t, section), []))
    for d in ev.get("docket_ids") or []:
        add(idx["docket"].get(d, []))
    rid = ev.get("record_id") or ""
    if rid.startswith("fr:"):
        add(idx["fr_doc"].get(rid[3:], []))
    for rule in (ev.get("relevance") or {}).get("rules_fired") or []:
        ref = str(rule.get("config_ref") or "")
        if "#watch.fr_lists." in ref:
            add(idx["fr_list"].get(ref.split("#watch.fr_lists.", 1)[1], []))
    return hits


def fr_stage(fields: dict, today: dt.date, linked) -> tuple[str | None, str | None]:
    """(stage, reason when not flagged) for an FR record's latest snapshot."""
    et = fields.get("event_type")
    eff = parse_date(fields.get("effective_on"))
    if et in PROPOSAL_TYPES:
        return "proposed", None
    if et == "fr.direct_final_rule":
        st = fr_status(fields, today, linked)
        if st == "dfr_withdrawn":
            return None, "DFR 已撤回：原规则不生效，卡片不用改"
        return ("in_effect" if st == "in_effect" else "published"), None
    if et in FINAL_TYPES:
        return ("in_effect" if eff and today >= eff else "published"), None
    return None, NOT_FLAGGED_REASON.get(et, "不是规则类文件：不标记")


def build_flags(hb: Handbook, store: Store, today: dt.date, safe_url=lambda u: u) -> dict[str, dict]:
    """reg_id -> {"flags": [...], "cleared": [...], "related": [...]}; every card gets an entry (maybe empty)."""
    idx = _index(hb)
    out = {r["id"]: {"flags": [], "cleared": [], "related": []} for r in hb.regs}
    fr_latest = {rec["record_id"]: rec for rec in store.iter_latest("federal_register")}
    ecfr_latest = {rec["record_id"]: rec for rec in store.iter_latest("ecfr")}
    links = link_dfr_actions(list(fr_latest.values()))
    acks: dict[tuple[str, str], int] = {}
    for a in hb.acks:
        key = (a["reg_id"], a["record_id"])
        acks[key] = max(acks.get(key, 0), STAGES[a["stage"]]["rank"])

    # one entry per (card, record): the record's current state decides the stage, its events give the matched keys
    by_record: dict[str, list[dict]] = {}
    for ev in store.iter_events():
        by_record.setdefault(ev["record_id"], []).append(ev)
    for rid in sorted(by_record):
        evs = sorted(by_record[rid], key=lambda e: (e.get("first_seen_at") or "", e["event_id"]))
        src = "ecfr" if rid.startswith("ecfr:") else "federal_register"
        rec = (ecfr_latest if src == "ecfr" else fr_latest).get(rid)
        fields = (rec or {}).get("fields") or {}
        section = str(fields.get("section")) if src == "ecfr" and fields.get("section") else None
        hits: dict[str, list[str]] = {}
        for ev in evs:
            for reg_id, why in match_event(idx, ev, section).items():
                hits.setdefault(reg_id, [])
                hits[reg_id] += [w for w in why if w not in hits[reg_id]]
        if not hits:
            continue
        main = evs[-1]
        if src == "federal_register":
            stage, reason = fr_stage(fields or {"event_type": main.get("event_type")}, today, links.get(rid))
            effective = fields.get("effective_on")
            change = None
        else:
            types = {e.get("event_type") for e in evs}
            if types & ECFR_IN_EFFECT:
                stage, reason = "in_effect", None
                main = [e for e in evs if e.get("event_type") in ECFR_IN_EFFECT][-1]
            elif types & ECFR_PENDING:
                stage, reason = "published", None
                main = [e for e in evs if e.get("event_type") in ECFR_PENDING][-1]
            else:
                stage, reason = None, NOT_FLAGGED_REASON.get(main.get("event_type"), "eCFR 没有条文变化：不标记")
            effective = ((main.get("dates") or {}).get("effective") or {}).get("value")
            change = "eCFR 条文变更"
        urls = main.get("official_urls") or {}
        url = safe_url(urls.get("html")) or safe_url(urls.get("pdf"))
        dates = []
        if src == "federal_register" and fields:
            # the record's latest snapshot (the event keeps the dates it was first seen with)
            for kind, label, key in (("published", "发布", "publication_date"), ("comment_close", "意见截止", "comments_close_on"),
                                     ("effective", "生效", "effective_on")):
                if fields.get(key):
                    dates.append({"kind": kind, "label": label, "value": str(fields[key])[:10]})
        else:
            for kind, label in (("published", "发布"), ("comment_close", "意见截止"), ("effective", "生效"), ("amended", "修订日")):
                d = (main.get("dates") or {}).get(kind)
                if isinstance(d, dict) and d.get("value"):
                    dates.append({"kind": kind, "label": label, "value": str(d["value"])[:10]})
        for reg_id, why in hits.items():
            weak_only = all(w.endswith("（弱匹配）") for w in why)
            item = {"reg_id": reg_id, "record_id": rid, "title": main.get("title") or rid, "event_type": main.get("event_type"),
                    "type_label": main.get("type_label_zh") or main.get("event_type"), "matched_by": why, "url": url,
                    "dates": dates, "first_seen_at": evs[0].get("first_seen_at"), "severity": main.get("severity")}
            if stage is None or weak_only:
                out[reg_id]["related"].append(dict(item, reason=reason if stage is None else WEAK_ONLY_REASON,
                                                   would_be=stage_label(stage, effective) if stage else None))
                continue
            item.update(stage=stage, stage_rank=STAGES[stage]["rank"], stage_label=stage_label(stage, effective),
                        change_type=change or STAGES[stage]["change"], effective=effective)
            if acks.get((reg_id, rid), 0) >= STAGES[stage]["rank"]:
                out[reg_id]["cleared"].append(item)
            else:
                out[reg_id]["flags"].append(item)
    for entry in out.values():
        entry["flags"].sort(key=lambda f: (-f["stage_rank"], f["record_id"]))
        entry["related"].sort(key=lambda f: (f.get("first_seen_at") or "", f["record_id"]), reverse=True)
    return out


def flag_summary(flags: dict[str, dict]) -> dict:
    counts = {s: 0 for s in STAGES}
    cards = {s: [] for s in STAGES}
    for reg_id, entry in sorted(flags.items()):
        for f in entry["flags"]:
            counts[f["stage"]] += 1
            if reg_id not in cards[f["stage"]]:
                cards[f["stage"]].append(reg_id)
    return {"counts": counts, "cards": cards, "flagged_cards": sorted({r for e in cards.values() for r in e})}
