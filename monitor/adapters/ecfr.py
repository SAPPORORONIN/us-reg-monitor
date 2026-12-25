"""eCFR versioner API adapter (https://www.ecfr.gov/api/versioner/v1, no key; /full needs compression).

Baseline: the first run stores every in-scope section's version list without raising events.
Afterwards, when a section's latest version date changes, the adapter fetches the section text at the old and
new dates and classifies the change:
  ecfr.pending_amendment_noted  text unchanged, eCFR only added "Link to an amendment published at X FR Y"
  ecfr.section_amended          the regulatory text itself changed
  ecfr.section_removed / ecfr.section_added
It also raises ecfr.expected_change_missing when an FR rule's effective date has passed but no section of that
part shows a new version on that date.
"""
from __future__ import annotations

import datetime as dt
import difflib
import html
import re

from ..config import Scope
from ..events import date_entry, make_event
from ..fr_rules import RULE_TYPES, parse_fr_citation
from ..http import BudgetExceeded, FetchError, HttpClient
from ..relevance import Hit, Relevance
from ..status import fr_status, link_dfr_actions
from ..store import Store
from ..util import iso, parse_date, sha256, utcnow
from .base import RunResult, missing_fields

SOURCE = "ecfr"
VERSION_REQUIRED = ["identifier", "date", "name", "part", "type", "removed"]
FINGERPRINT_FIELDS = ["name", "latest_date", "removed", "version_dates"]
_XREF = re.compile(r"<XREF\b[^>]*>(.*?)</XREF>", re.S)
_TAG = re.compile(r"<[^>]+>")


def section_text(xml: str) -> tuple[str, list[str]]:
    """Plain text without the eCFR amendment-link notes, plus the list of those notes."""
    notes = [re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", n))).strip() for n in _XREF.findall(xml)]
    body = _XREF.sub(" ", xml)
    body = re.sub(r"<\?xml[^>]*\?>", " ", body)
    text = re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", body))).strip()
    return text, notes


_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _version_type_problems(v: dict) -> list[str]:
    """Field types of one version entry; a wrong type is reported (and the run quarantined), never a crash."""
    out = []
    d = v.get("date")
    if not (isinstance(d, str) and _DATE_RE.fullmatch(d) and parse_date(d)):
        out.append(f"date={d!r}")
    if not isinstance(v.get("removed"), bool):
        out.append(f"removed={v.get('removed')!r}")
    for k in ("identifier", "name", "part", "type"):
        if not isinstance(v.get(k), str):
            out.append(f"{k} 不是字符串")
    return out


def section_url(title: int, section: str, date: str | None = None) -> str:
    if date:
        return f"https://www.ecfr.gov/on/{date}/title-{title}/section-{section}"
    return f"https://www.ecfr.gov/current/title-{title}/section-{section}"


def relevance_for_part(scope: Scope, title: int, part: str) -> Relevance:
    rel = Relevance()
    for e in scope.cfr_index().get((title, part), []):
        cats = list(scope.common_applies_to) if e.category == "common" else [e.category]
        rel.add(Hit("R1w_cfr_part_weak" if e.match == "weak" else "R1_cfr_part", "section", f"{title} CFR {part}",
                    f"scope/categories.toml#categories.{e.category}.cfr", cats, "B" if e.match == "weak" else "A"))
    return rel


def _fr_by_page(fr_latest: list[dict], volume: int, page: int) -> list[dict]:
    out = []
    for r in fr_latest:
        f = r["fields"]
        try:
            if int(f.get("volume") or 0) == volume and int(f["start_page"]) <= page <= int(f["end_page"]):
                out.append(r)
        except (TypeError, ValueError, KeyError):
            continue
    return out


def _fr_for_part(fr_latest: list[dict], title: int, part: str) -> list[dict]:
    return [r for r in fr_latest if [title, part] in r["fields"].get("cfr_refs", []) and r["fields"].get("event_type") in RULE_TYPES]


def _event(scope, *, record_id, event_id, event_type, severity, title_num, part, section, name, date, rel, related,
           diff, notes, fp, extra=None):
    return make_event(
        event_id=event_id, record_id=record_id, event_type=event_type, severity=severity,
        source={"adapter": SOURCE, "native_id": f"{title_num}/{section}", "fetched_at": iso(utcnow()),
                "api_url": f"https://www.ecfr.gov/api/versioner/v1/versions/title-{title_num}.json?part={part}"},
        jurisdiction="US-federal", agency=[], title=name, summary_official=None,
        dates={"amended": date_entry(date, "content_versions.date")},
        cfr_refs=[{"title": title_num, "part": part, "section": section}], docket_ids=[],
        official_urls={"html": section_url(title_num, section, date), "current": section_url(title_num, section)},
        content_fingerprint=fp, fingerprint_fields=FINGERPRINT_FIELDS, categories=rel.categories,
        relevance=rel.to_dict(scope), status=None, related=related, diff=diff, backfill=False,
        extra={"notes": notes, "type_label_zh": {
            "ecfr.pending_amendment_noted": "eCFR 标注待生效修订", "ecfr.section_amended": "CFR 条文已修改",
            "ecfr.pending_amendment_removed": "eCFR 删掉了待生效修订链接",
            "ecfr.version_no_text_change": "eCFR 新版本，条文和链接都没变",
            "ecfr.section_removed": "CFR 条文删除", "ecfr.section_added": "CFR 新增条文",
            "ecfr.expected_change_missing": "意外：生效日已到但条文未变"}.get(event_type, event_type), **(extra or {})})


def run(scope: Scope, store: Store, http: HttpClient, today: dt.date, run_id: str) -> RunResult:
    cfg = scope.sources["ecfr"]
    base = cfg["base_url"]
    result = RunResult(SOURCE, run_id)
    state = store.state(SOURCE)
    result.backfill = not state.get("last_success_at")
    parts = scope.unique_cfr_parts()
    titles_needed = sorted({t for t, _ in parts})

    # 1) titles: freshness + sanity
    titles = http.get_json(f"{base}/titles.json")
    tmap = {t.get("number"): t for t in (titles.get("titles") or [])} if isinstance(titles, dict) else {}
    result.sanity = {"query": "titles.json 标题数", "count": len(tmap), "ok": len(tmap) >= 40}
    if len(tmap) < 40:
        result.fail(f"合理性查询异常：titles.json 只返回 {len(tmap)} 个标题")
    fresh = {}
    for t in titles_needed:
        info = tmap.get(t) or {}
        asof = parse_date(info.get("up_to_date_as_of"))
        lag = (today - asof).days if asof else None
        fresh[str(t)] = {"up_to_date_as_of": info.get("up_to_date_as_of"), "days_behind": lag,
                         "ok": asof is not None and lag <= cfg["freshness_days"]}
        if not fresh[str(t)]["ok"]:
            result.fail(f"新鲜度告警：eCFR 第 {t} 编 up_to_date_as_of = {info.get('up_to_date_as_of')}（阈值 {cfg['freshness_days']} 天）")
    result.freshness = fresh

    # 2) canary
    can = cfg["canary"]
    try:
        cv = http.get_json(f"{base}/versions/title-{can['title']}.json", {"part": str(can["part"])})
        dates = [v.get("date") for v in cv.get("content_versions", []) if v.get("identifier") == can["section"]]
        ok = can["expect_version_date"] in dates
        result.canary = {"section": f"{can['title']} CFR {can['section']}", "ok": ok, "version_dates": dates}
        if not ok:
            result.fail(f"金丝雀小节 {can['section']} 的版本列表里找不到 {can['expect_version_date']}（来源可能改版）")
    except BudgetExceeded:
        raise
    except FetchError as exc:
        result.canary = {"ok": False, "error": str(exc)}
        result.fail(f"金丝雀小节取不到：{exc}")

    # 3) version lists per in-scope part
    sections: dict[str, dict] = {}
    empty_parts, broken, fetched_parts = [], [], set()
    for title, part in parts:
        try:
            data = http.get_json(f"{base}/versions/title-{title}.json", {"part": part})
        except BudgetExceeded:
            raise  # stop the whole source, do not record a failure for every remaining part
        except FetchError as exc:
            result.fail(f"{title} CFR {part} 版本列表取不到：{exc}")
            continue
        versions = data.get("content_versions") if isinstance(data, dict) else None
        if not versions:
            empty_parts.append(f"{title}/{part}")
            continue
        fetched_parts.add(f"{title}/{part}")
        for v in versions:
            miss = missing_fields(v, VERSION_REQUIRED) or _version_type_problems(v)
            if miss:
                broken.append((title, part, v.get("identifier"), miss))
                continue
            if v.get("type") != "section":
                continue
            key = f"{title}/{v['identifier']}"
            sec = sections.setdefault(key, {"title": title, "part": part, "section": v["identifier"], "versions": []})
            sec["versions"].append(v)
    if empty_parts:
        result.fail(f"范围内 CFR 部分没有任何版本记录（接口异常或部分已撤销）：{empty_parts}")
    if broken:
        result.fail(f"字段契约失败：{len(broken)} 条版本记录缺必填字段，例如 {broken[0]}")
    result.records_seen = len(sections)
    if broken or not result.canary.get("ok") or not result.sanity.get("ok"):
        result.quarantined = str(store.quarantine(SOURCE, run_id, {"problems": result.problems, "sections": list(sections)}))
        return result

    # Baseline is per CFR part: a part seen for the first time (first run, a part that failed on the first run, or a
    # part added to the scope later) is stored silently. Without this a recovered or newly added part would report
    # every one of its sections as "added".
    baselined = set(state.get("baselined_parts") or [])
    fr_latest = list(store.iter_latest("federal_register"))
    events, to_commit = [], []
    for key, sec in sorted(sections.items()):
        vs = sorted(sec["versions"], key=lambda v: v["date"])
        last = vs[-1]
        fields = {"title": sec["title"], "part": sec["part"], "section": sec["section"], "name": last["name"].strip(),
                  "latest_date": last["date"], "removed": bool(last.get("removed")),
                  "version_dates": sorted({v["date"] for v in vs})}
        rid = f"ecfr:{key}"
        res = store.compare(SOURCE, rid, fields, {"api": f"{base}/versions/title-{sec['title']}.json?part={sec['part']}"})
        if res.status == "same":
            continue
        part_key = f"{sec['title']}/{sec['part']}"
        try:
            ev = _section_event(scope, http, base, rid, key, sec, fields, res, part_key in baselined, fr_latest, result)
        except _NotYet:
            continue  # full text not available this run: keep the old snapshot so the change is seen again
        except BudgetExceeded:
            raise
        except Exception as exc:  # noqa: BLE001
            result.fail(f"{key} 事件生成失败（快照未写入，下次重试）：{type(exc).__name__}: {exc}")
            continue
        if ev is not None:
            events.append(ev)
        to_commit.append(res)

    # 4) expected change missing: FR rule effective on D (recently passed) but no section of the part has a version on D
    links = link_dfr_actions(fr_latest)
    by_part_dates: dict[tuple[int, str], set[str]] = {}
    for sec in sections.values():
        by_part_dates.setdefault((sec["title"], sec["part"]), set()).update(v["date"] for v in sec["versions"])
    for rec in fr_latest:
        f = rec["fields"]
        eff = parse_date(f.get("effective_on"))
        if f.get("event_type") not in RULE_TYPES or f.get("event_type") in ("fr.dfr_withdrawal", "fr.rule_withdrawal", "fr.proposed_rule",
                                                                              "fr.anprm", "fr.notice_of_availability",
                                                                              "fr.comment_period_change", "fr.proposed_rule_withdrawal"):
            continue
        if not eff:
            continue
        if fr_status(f, today, links.get(rec["record_id"])) in ("dfr_withdrawn",):
            continue
        for t, p in f.get("cfr_refs", []):
            if (t, p) not in by_part_dates:
                continue
            # Judge only dates eCFR has already caught up to: the effective date must be at least one day before the
            # title's up_to_date_as_of (one day of grace for same-day loading), and within the 10 days before it.
            asof = parse_date((tmap.get(t) or {}).get("up_to_date_as_of"))
            if not asof or not (asof - dt.timedelta(days=10) <= eff <= asof - dt.timedelta(days=1)):
                continue
            if eff.isoformat() in by_part_dates[(t, p)]:
                continue
            rel = relevance_for_part(scope, t, p)
            events.append(_event(scope, record_id=rec["record_id"], event_id=f"{rec['record_id']}/ecfr-missing:{t}/{p}:{eff}",
                                 event_type="ecfr.expected_change_missing", severity="P1", title_num=t, part=p,
                                 section=p, name=f"{t} CFR Part {p}", date=eff.isoformat(), rel=rel,
                                 related=[rec["record_id"]], diff=None, fp=sha256([t, p, str(eff)]),
                                 notes=[f"FR {f.get('document_number')} 写明 {eff} 生效，但 eCFR 第 {t} 编第 {p} 部分没有该日的新版本"
                                        f"（eCFR 该编已更新到 {asof}）"]))
    result.events = store.add_events(events)
    for res in to_commit:
        store.commit(SOURCE, res)
    state["baselined_parts"] = sorted(baselined | fetched_parts)
    if result.ok:  # partial failures (a part's version list, a section's text) do not count as a successful run
        state["last_success_at"] = iso(utcnow())
        state["cursor_date"] = today.isoformat()
    store.save_state(SOURCE, state)
    return result


class _NotYet(Exception):
    """The section's full text could not be fetched this run; the change is retried next run."""


def _section_event(scope, http, base, rid, key, sec, fields, res, part_baselined, fr_latest, result):
    rel = relevance_for_part(scope, sec["title"], sec["part"])
    fp = res.current["fingerprint"]
    if res.status == "new":
        result.new_records += 1
        if not part_baselined:
            return None  # baseline: store silently
        return _event(scope, record_id=rid, event_id=f"{rid}/added:{fields['latest_date']}",
                      event_type="ecfr.section_added", severity="P2", title_num=sec["title"], part=sec["part"],
                      section=sec["section"], name=fields["name"], date=fields["latest_date"], rel=rel,
                      related=[], diff=None, notes=[], fp=fp)
    result.changed_records += 1
    pf = res.previous["fields"]
    if pf.get("latest_date") == fields["latest_date"] and pf.get("removed") == fields["removed"]:
        return None  # only the heading text or an older version changed; snapshot kept
    old_date, new_date = pf.get("latest_date"), fields["latest_date"]
    if fields["removed"]:
        return _event(scope, record_id=rid, event_id=f"{rid}/removed:{new_date}", event_type="ecfr.section_removed",
                      severity="P1", title_num=sec["title"], part=sec["part"], section=sec["section"],
                      name=fields["name"], date=new_date, rel=rel, related=[],
                      diff=[{"field": "removed", "before": False, "after": True}], notes=[], fp=fp)
    try:
        old_xml = http.get_text(f"{base}/full/{old_date}/title-{sec['title']}.xml", {"part": sec["part"], "section": sec["section"]})
        new_xml = http.get_text(f"{base}/full/{new_date}/title-{sec['title']}.xml", {"part": sec["part"], "section": sec["section"]})
    except BudgetExceeded:
        raise
    except FetchError as exc:
        result.changed_records -= 1
        result.fail(f"{key} 条文取不到（新版本未写入快照，下次重试）：{exc}")
        raise _NotYet from exc
    last = max(sec["versions"], key=lambda v: v["date"])
    return classify_change(scope, rid, sec, fields, old_date, new_date, old_xml, new_xml, rel, fr_latest, fp,
                           version_flags={"substantive": last.get("substantive"), "removed": last.get("removed")})


def _related_by_notes(notes: list[str], fr_latest: list[dict]) -> list[str]:
    related: list[str] = []
    for n in notes:
        cit = parse_fr_citation(n)
        if cit:
            related += [r["record_id"] for r in _fr_by_page(fr_latest, *cit) if r["record_id"] not in related]
    return related


def classify_change(scope, rid, sec, fields, old_date, new_date, old_xml, new_xml, rel, fr_latest, fp,
                    version_flags: dict | None = None) -> dict:
    """Decide from the text and the amendment-link notes themselves. eCFR's `substantive` flag is kept only as a
    reference: it is true even for the 2026-11-18 version of 1263.3, which only added a link."""
    old_text, old_notes = section_text(old_xml)
    new_text, new_notes = section_text(new_xml)
    added_notes = [n for n in new_notes if n not in old_notes]
    removed_notes = [n for n in old_notes if n not in new_notes]
    t, p, s = sec["title"], sec["part"], sec["section"]
    notes: list[str] = []
    note_diff = [{"field": "amendment_notes", "before": old_notes, "after": new_notes}] if (added_notes or removed_notes) else []
    if old_text == new_text and removed_notes:
        # The text stayed; a pending-amendment link went away. That is what eCFR does when the amending rule is
        # withdrawn or postponed, so it is reported on its own and never as "text changed unexpectedly".
        event_type, severity = "ecfr.pending_amendment_removed", "P1"
        related = _related_by_notes(removed_notes, fr_latest)
        notes.append("条文本身没变，eCFR 删掉了待生效修订链接：" + "；".join(removed_notes))
        if added_notes:
            notes.append("同时新增了链接：" + "；".join(added_notes))
        notes.append("这通常意味着相关规则被撤回或推迟，请到 FR 核对")
        diff = note_diff
    elif old_text == new_text and added_notes:
        related = _related_by_notes(added_notes, fr_latest)
        event_type = "ecfr.pending_amendment_noted"
        severity = "P2" if related else "P1"
        notes.append("条文本身没变，eCFR 加了待生效修订链接：" + "；".join(added_notes))
        if not related:
            notes.append("意外：没在已入库的 FR 文件里找到这个页码对应的文件")
        diff = note_diff
    elif old_text == new_text:
        event_type, severity, related = "ecfr.version_no_text_change", "P3", []
        notes.append("eCFR 出了新的版本日期，但归一化后的条文和待生效修订链接都没变，按无实质变化处理")
        diff = []
    else:
        event_type = "ecfr.section_amended"
        cands = _fr_for_part(fr_latest, t, p)
        related = [r["record_id"] for r in cands if r["fields"].get("effective_on") == new_date]
        severity = "P2" if related else "P1"
        notes.append("条文已改，和 FR 文件的生效日对上了（如期）" if related else "意外：条文变了，但没找到生效日是这一天的 FR 规则")
        if added_notes:
            notes.append("同一版本还新增了待生效修订链接：" + "；".join(added_notes))
            related += [r for r in _related_by_notes(added_notes, fr_latest) if r not in related]
        if removed_notes:
            notes.append("同一版本删掉了待生效修订链接：" + "；".join(removed_notes))
        udiff = "\n".join(difflib.unified_diff(old_text.split(". "), new_text.split(". "), old_date, new_date, lineterm="", n=0))
        diff = [{"field": "text_sha256", "before": sha256(old_text.encode()), "after": sha256(new_text.encode())},
                {"field": "text_diff", "before": None, "after": udiff[:4000]}] + note_diff
    if version_flags and version_flags.get("substantive") is not None:
        notes.append(f"eCFR 版本记录 substantive = {version_flags['substantive']}（只作参考，判定看条文和链接本身）")
    return _event(scope, record_id=rid, event_id=f"{rid}/{event_type.split('.')[-1]}:{new_date}", event_type=event_type,
                  severity=severity, title_num=t, part=p, section=s, name=fields["name"], date=new_date, rel=rel,
                  related=related, diff=diff or None, notes=notes, fp=fp,
                  extra={"previous_version_date": old_date, "ecfr_version_flags": version_flags})
