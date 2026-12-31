"""GitHub issues: Chinese rendering, labels, de-duplication by a hidden record marker, and a gated publisher.

Nothing is sent to GitHub unless ISSUES_ENABLED=true (a repository variable passed in by the workflow).
Without it, `publish` only writes previews to out/issues-preview/.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import urllib.request
from pathlib import Path

from .fr_rules import SHORT_TAG, WITHDRAWAL_TYPES, dates_in_text
from .status import STATUS_ZH, fr_status, link_dfr_actions
from .store import Store
from .util import append_jsonl, iso, parse_date, read_json, read_jsonl, safe_name, utcnow

MARKER = "<!-- record: {} -->"
EVENT_MARKER = "<!-- event: {} -->"
HEALTH_MARKER = "<!-- health -->"
DASHBOARD_MARKER = "<!-- dashboard -->"  # the watchdog's own issue for a stale dashboard (batch 3a)
MONTHLY_MARKER = "<!-- monthly: {} -->"  # one monthly summary issue per month (batch 3b, monitor/summary.py)
SUMMARY_HEALTH_MARKER = "<!-- summary-health -->"  # the watchdog's own issue for a missing or failed monthly summary
_MONTHLY_RE = re.compile(r"<!-- monthly: (\d{4}-\d{2}) -->")
BODY_LIMIT = 65536   # GitHub's limit for an issue or comment body (characters)
TITLE_LIMIT = 256
_MARKER_RE = re.compile(r"<!-- record: (\S+) -->")
CAT_LABEL = {"apparel": "cat:apparel", "home_textiles": "cat:home-textiles", "accessories": "cat:accessories",
             "textile_toys": "cat:textile-toys"}
CAT_ZH = {"apparel": "服装", "home_textiles": "家纺", "accessories": "配饰", "textile_toys": "纺织玩具"}
SRC_LABEL = {"federal_register": "src:fr", "ecfr": "src:ecfr", "calendar": "src:calendar"}
TYPE_LABEL = {"fr.direct_final_rule": "type:dfr", "fr.dfr_withdrawal": "type:dfr", "fr.dfr_confirmation": "type:dfr",
              "fr.dfr_status_changed": "type:dfr", "fr.final_rule": "type:final", "fr.interim_final_rule": "type:final",
              "fr.rule_withdrawal": "type:final", "fr.effective_date_delay": "type:final",
              "fr.proposed_rule": "type:proposed", "fr.anprm": "type:proposed", "fr.notice_of_availability": "type:proposed",
              "fr.list_update": "type:list"}
LABEL_COLORS = {"src": "1d76db", "type": "5319e7", "cat": "0e8a16", "sev": "b60205", "jur": "fbca04", "monitor": "ededed",
                "health": "d93f0b", "summary": "0052cc"}
PUBLISH_WINDOW_DAYS = 14
AUTOCLOSE_MARKER = "<!-- autoclose: {} {} -->"
AUTOCLOSE_PREFIX = "<!-- autoclose: "
# Rule types whose effective_on is the date the rule itself takes effect (a delay notice's effective_on is not).
CLOSE_ON_EFFECTIVE_TYPES = {"fr.final_rule", "fr.interim_final_rule", "fr.direct_final_rule", "fr.dfr_confirmation"}
# A later document on the same docket that makes the stored effective date or the rule's fate uncertain.
# fr.correction: a correction may change the effective date and the FR API does not write it back to the original.
CLOSE_BLOCKING_TYPES = {"fr.effective_date_delay", "fr.rule_withdrawal", "fr.dfr_withdrawal", "fr.comment_period_change",
                        "fr.correction"}
# eCFR alerts about a rule that a person should look at before its issue goes away.
CLOSE_BLOCKING_ECFR = {"ecfr.expected_change_missing", "ecfr.pending_amendment_removed"}


# ---------------- rendering ----------------
def _d(ev: dict, key: str) -> str | None:
    v = (ev.get("dates") or {}).get(key)
    return v.get("value") if v else None


def issue_title(ev: dict) -> str:
    sev = ev["severity"]
    agency = "/".join(ev.get("agency") or []) or "eCFR"
    if ev["source"]["adapter"] == "ecfr":
        refs = ev.get("cfr_refs") or []
        where = f"{refs[0]['title']} CFR {refs[0].get('section') or refs[0]['part']}" if refs else ev.get("title") or ev["record_id"]
        return f"[{sev}][eCFR] {where} | {ev.get('type_label_zh')} | {_d(ev, 'amended')}"[:TITLE_LIMIT]
    tag = SHORT_TAG.get(ev.get("document_type") or ev["event_type"], "FR")
    cfr = " ".join(f"{c['title']} CFR {c['part']}" for c in ev.get("cfr_refs") or [])
    head = f"[{sev}][{agency}][{tag}]" + (f" {cfr}" if cfr else "")
    bits = [head, ev["title"]]
    if _d(ev, "dfr_withdrawal_deadline"):
        bits.append(f"撤回截止 {_d(ev, 'dfr_withdrawal_deadline')}")
    elif _d(ev, "comment_close"):
        bits.append(f"意见截止 {_d(ev, 'comment_close')}")
    if _d(ev, "effective"):
        bits.append(f"生效 {_d(ev, 'effective')}")
    head_len = len(" | ".join(b for b in bits[2:] if b))
    if head_len:  # keep the dates visible: shorten the official title rather than cut them off
        room = TITLE_LIMIT - len(head) - head_len - 6
        if len(bits[1] or "") > room > 20:
            bits[1] = bits[1][:room - 1] + "…"
    return " | ".join(b for b in bits if b)[:TITLE_LIMIT]


def labels(ev: dict) -> list[str]:
    out = ["monitor", SRC_LABEL.get(ev["source"]["adapter"], "src:other"), f"sev:{ev['severity'].lower()}", "jur:federal"]
    t = TYPE_LABEL.get(ev.get("document_type") or ev["event_type"]) or TYPE_LABEL.get(ev["event_type"])
    if t:
        out.append(t)
    out += [CAT_LABEL[c] for c in ev.get("categories") or [] if c in CAT_LABEL]
    return sorted(set(out))


def _date_lines(ev: dict) -> list[str]:
    names = {"published": "发布", "effective": "生效", "comment_close": "意见截止（comments_close_on）",
             "dfr_withdrawal_deadline": "DFR 撤回截止", "ibr_approval": "引用标准批准", "amended": "条文版本日期"}
    out = []
    for k, label in names.items():
        v = (ev.get("dates") or {}).get(k)
        if not v:
            continue
        line = f"- **{label}**：{v['value']}（出处：`{v['from']}`）"
        if v.get("excerpt"):
            line += f"\n  > {v['excerpt']}"
        out.append(line)
    return out


def _fit(lines: list[str], tail: list[str]) -> str:
    """Join and keep the result under GitHub's body limit; the markers in `tail` always survive."""
    body, end = "\n".join(lines), "\n".join(tail)
    if len(body) + len(end) + 1 <= BODY_LIMIT:
        return body + "\n" + end
    note = "\n\n…（正文过长，已截断；完整内容见官方链接和 data/events）\n"
    return body[:BODY_LIMIT - len(end) - len(note) - 1] + note + end


def issue_body(ev: dict, calendar_entries: list[dict] | None = None, record_id: str | None = None) -> str:
    """record_id: the record whose issue this is (an eCFR event opened on its FR rule's issue uses the FR record)."""
    urls = ev.get("official_urls") or {}
    lines = [f"**{ev.get('type_label_zh', ev['event_type'])}** · {ev['severity']} · 状态：{STATUS_ZH.get(ev.get('status'), ev.get('status') or '—')}", ""]
    lines.append(f"**官方英文标题**：{ev['title']}")
    if ev.get("official_action"):
        lines.append(f"**官方 action 原文**：{ev['official_action']}")
    lines.append(f"**机构**：{'、'.join(ev.get('agency') or []) or '—'}")
    if ev.get("cfr_refs"):
        lines.append("**CFR**：" + "、".join(f"{c['title']} CFR {c.get('section') or c['part']}" for c in ev["cfr_refs"]))
    if ev.get("docket_ids"):
        lines.append("**案卷号**：" + "、".join(ev["docket_ids"]))
    if ev.get("fr_citation"):
        pages = ev.get("fr_pages") or []
        lines.append(f"**FR 引用**：{ev['fr_citation']}（页 {pages[0]}–{pages[1]}）" if len(pages) == 2 and pages[0] else f"**FR 引用**：{ev['fr_citation']}")
    if ev.get("categories"):
        lines.append("**相关品类**：" + "、".join(CAT_ZH.get(c, c) for c in ev["categories"]))
    dl = _date_lines(ev)
    if dl:
        lines += ["", "### 关键日期", *dl]
    if calendar_entries:
        lines += ["", "### 未来 90 天日历"]
        lines += [f"- {e['date']} {e['kind_zh']}（还有 {e['days_until']} 天）" for e in calendar_entries]
    lines += ["", "### 为什么判为相关", ev["relevance"].get("explanation") or "—"]
    if ev.get("notes"):
        lines += ["", "### 需要注意", *[f"- {n}" for n in ev["notes"]]]
    if ev.get("summary_official"):
        lines += ["", "### 官方摘要（原文）", "> " + ev["summary_official"].replace("\n", "\n> ")]
    links = [f"- [{k}]({v})" for k, v in urls.items() if v]
    if links:
        lines += ["", "### 官方链接", *links]
    if calendar_entries is not None and (record_id or ev["record_id"]) != ev["record_id"]:
        lines += ["", f"本 issue 跟踪 `{record_id}`；首个事件来自 `{ev['record_id']}`。"]
    tail = ["", f"<sub>事件 ID：`{ev['event_id']}` · 指纹：`{(ev.get('content_fingerprint') or '')[:23]}` · 抓取：{ev['source'].get('fetched_at')}</sub>",
            EVENT_MARKER.format(ev["event_id"]), MARKER.format(record_id or ev["record_id"])]
    return _fit(lines, tail)


def comment_body(ev: dict) -> str:
    et = ev["event_type"]
    if et.startswith("date."):
        r = ev["reminder"]
        return (f"⏰ **{r['threshold']} 提醒**：{r['kind_zh']} {r['date']}，还有 {r['days_until']} 天。"
                f"当前状态：{STATUS_ZH.get(ev.get('status'), ev.get('status'))}。\n\n<sub>`{ev['event_id']}`</sub>\n"
                + EVENT_MARKER.format(ev["event_id"]))
    lines = [f"**{ev.get('type_label_zh', et)}**（{ev['severity']}）"]
    if ev.get("notes"):
        lines += [f"- {n}" for n in ev["notes"]]
    for d in ev.get("diff") or []:
        if d["field"] == "text_diff":
            lines += ["", "```diff", str(d["after"])[:3000], "```"]
        else:
            lines.append(f"- `{d['field']}`：{json.dumps(d['before'], ensure_ascii=False)[:300]} → {json.dumps(d['after'], ensure_ascii=False)[:300]}")
    if ev.get("status"):
        lines.append(f"- 状态：{STATUS_ZH.get(ev['status'], ev['status'])}")
    url = (ev.get("official_urls") or {}).get("html")
    if url:
        lines.append(f"- 官方链接：{url}")
    return _fit(lines, [f"\n<sub>`{ev['event_id']}`</sub>", EVENT_MARKER.format(ev["event_id"])])


# ---------------- deciding what to publish ----------------
def live_records(store: Store, today: dt.date) -> set[str]:
    """FR records that still matter: any key date today or later (no 90-day limit), or a DFR whose withdrawal
    deadline passed with no withdrawal seen yet. Withdrawn DFRs are not live."""
    fr = list(store.iter_latest("federal_register"))
    links = link_dfr_actions(fr)
    live = set()
    for rec in fr:
        f = rec["fields"]
        status = fr_status(f, today, links.get(rec["record_id"]))
        if status == "dfr_withdrawn":
            continue
        dates = [f.get("effective_on"), f.get("comments_close_on"), (f.get("dfr_withdrawal_deadline") or {}).get("value"),
                 f.get("ibr_approval")]
        if status == "dfr_deadline_passed_no_withdrawal_seen" or any((parse_date(d) or dt.date.min) >= today for d in dates):
            live.add(rec["record_id"])
    return live


def close_candidates(store: Store, today: dt.date) -> dict[str, dict]:
    """FR rule records whose monitoring issue can be closed, with the reason and the official basis.

    withdrawn: a withdrawal document on the same docket has been published (the DFR link of status.py).
    withdrawal_notice: that withdrawal document's own issue; it closes together with the rule's issue.
    in_effect: the effective date has passed (today is after it) and nothing is pending:
      - no other key date (comment deadline, DFR deadline, IBR approval) is today or later;
      - no later delay / withdrawal / comment-period / correction document on the same docket, and no corrections
        listed on the rule itself;
      - no date in its `dates` text is today or later, and the text has no relative date ("18 months after ...")
        or stray month / year that cannot be read as a full date;
      - no eCFR "expected change missing" or "pending amendment removed" alert for the rule;
      - for every CFR part of the rule that eCFR is tracked for, a section has a version dated on the effective date
        (eCFR has caught up and the text really changed that day).
    Anything else (proposed rules, notices, eCFR-only issues) is never closed automatically."""
    fr = list(store.iter_latest("federal_register"))
    links = link_dfr_actions(fr)
    ecfr_dates: dict[tuple[int, str], set[str]] = {}
    for rec in store.iter_latest("ecfr"):
        f = rec["fields"]
        ecfr_dates.setdefault((int(f["title"]), str(f["part"])), set()).update(f.get("version_dates") or [])
    blocked_by_ecfr = set()
    for ev in store.iter_events():
        if ev["event_type"] in CLOSE_BLOCKING_ECFR:
            blocked_by_ecfr.add(ev["record_id"])
            blocked_by_ecfr.update(ev.get("related") or [])
    by_docket: dict[str, list[dict]] = {}
    for rec in fr:
        for d in rec["fields"].get("docket_ids") or []:
            by_docket.setdefault(d, []).append(rec)
    out: dict[str, dict] = {}
    for rec in fr:
        rid, f = rec["record_id"], rec["fields"]
        status = fr_status(f, today, links.get(rid))
        if status == "dfr_withdrawn":
            notices = [o for o in links.get(rid, []) if o["fields"].get("event_type") in WITHDRAWAL_TYPES
                       and o.get("link") == "cited"]
            out[rid] = {"reason": "withdrawn", "status": status, "notice_records": [o["record_id"] for o in notices],
                        "withdrawals": [_doc_basis(o["fields"]) for o in notices]}
            # the withdrawal notice's own issue closes together with the rule's (JAX 2026-12-25)
            for o in notices:
                c = out.setdefault(o["record_id"], {"reason": "withdrawal_notice", "status": "published", "rules": [],
                                                    "withdrawal": _doc_basis(o["fields"])})
                if c["reason"] == "withdrawal_notice":
                    c["rules"].append({"record_id": rid, **_doc_basis(f)})
            continue
        eff = parse_date(f.get("effective_on"))
        if f.get("event_type") not in CLOSE_ON_EFFECTIVE_TYPES or not eff or today <= eff:
            continue
        if status not in ("in_effect", "dfr_confirmed"):
            continue
        others = [f.get("comments_close_on"), (f.get("dfr_withdrawal_deadline") or {}).get("value"), f.get("ibr_approval")]
        if any((parse_date(d) or dt.date.min) >= today for d in others):
            continue
        pub = f.get("publication_date") or ""
        later = [o for d in f.get("docket_ids") or [] for o in by_docket.get(d, [])
                 if o["record_id"] != rid and o["fields"].get("event_type") in CLOSE_BLOCKING_TYPES
                 and (o["fields"].get("publication_date") or "") >= pub]
        if later or rid in blocked_by_ecfr or f.get("corrections") or f.get("correction_of"):
            continue
        # a later date written in the dates text (compliance date, reporting period ...) or text that cannot be read
        # with certainty is a pending item too
        written, unsure = dates_in_text(f.get("dates_text"))
        if unsure or any(d >= today for d in written):
            continue
        tracked = [(t, p) for t, p in f.get("cfr_refs") or [] if (int(t), str(p)) in ecfr_dates]
        if any(eff.isoformat() not in ecfr_dates[(int(t), str(p))] for t, p in tracked):
            continue
        out[rid] = {"reason": "in_effect", "status": status, "effective": eff.isoformat(),
                    "document_number": f.get("document_number"), "citation": f.get("citation"),
                    "html_url": f.get("html_url"), "ecfr_confirmed": [f"{t} CFR {p}" for t, p in tracked],
                    "cfr": [f"{t} CFR {p}" for t, p in f.get("cfr_refs") or []]}
    return out


def _doc_basis(f: dict) -> dict:
    return {k: f.get(k) for k in ("document_number", "action", "publication_date", "citation", "html_url")}


def _doc_line(w: dict) -> str:
    return (f"FR {w['document_number']}（{w.get('action') or '—'}，{w.get('publication_date')} 发布"
            + (f"，{w['citation']}" if w.get("citation") else "") + "）" + (f" {w['html_url']}" if w.get("html_url") else ""))


def _issue_ref(issues: dict | None, record_id: str) -> str:
    it = (issues or {}).get(record_id)
    return f"#{it['number']}" if it and it.get("number") else "（没有单独的 issue）"


def close_comment(record_id: str, c: dict, issues: dict | None = None) -> str:
    if c["reason"] == "withdrawn":
        lines = ["🔒 **自动关闭：规则已撤回。**", "", "依据（FR 已发布的撤回文件）："]
        for w, nrid in zip(c["withdrawals"], c.get("notice_records") or [None] * len(c["withdrawals"])):
            ref = f"；撤回通知的 issue：{_issue_ref(issues, nrid)}，一并自动关闭" if nrid and (issues or {}).get(nrid) else ""
            lines.append(f"- {_doc_line(w)}{ref}")
    elif c["reason"] == "withdrawal_notice":
        lines = ["🔒 **自动关闭：本撤回通知对应的原规则已标记为撤回，两个 issue 一并关闭。**", "",
                 f"- 本通知：{_doc_line(c['withdrawal'])}", "- 被撤回的原规则："]
        lines += [f"  - {_doc_line(r)}；原规则的 issue：{_issue_ref(issues, r['record_id'])}" for r in c["rules"]]
    else:
        lines = [f"🔒 **自动关闭：规则已于 {c['effective']} 生效，没有待确认事项。**", "",
                 f"- 生效日：{c['effective']}（出处：FR {c['document_number']} 的 `effective_on`"
                 + (f"，{c['citation']}" if c.get("citation") else "") + "）" + (f" {c['html_url']}" if c.get("html_url") else "")]
        if c["ecfr_confirmed"]:
            lines.append(f"- eCFR 已有 {c['effective']} 的新版本：{'、'.join(c['ecfr_confirmed'])}")
        else:
            lines.append(f"- 本规则涉及的 CFR 部分（{'、'.join(c['cfr']) or '无'}）不在 eCFR 监测范围内，只按日期判断")
        lines.append("- 其他关键日期和 dates 原文里写的日期都已过去；同案卷没有后续的推迟生效、撤回、意见期变更或更正文件；"
                     "没有 eCFR 意外提醒")
    lines += ["", "以后这条记录如有 P1 跟进，会自动重开本 issue；重开后不会再自动关闭，请人工处理。", "",
              AUTOCLOSE_MARKER.format(record_id, c["reason"])]
    return "\n".join(lines)


def _reminder_still_due(ev: dict, cal: dict, today: dt.date) -> dict | None:
    """A reminder is sent only if its date is still in the current calendar and not past; days are recomputed now."""
    r = ev.get("reminder") or {}
    d = parse_date(r.get("date"))
    if not d or d < today:
        return None
    if not any(e["record_id"] == ev["record_id"] and e["kind"] == r.get("kind") and e["date"] == r.get("date")
               for e in cal["upcoming"]):
        return None  # the date moved or the record was withdrawn
    fresh = dict(ev)
    fresh["reminder"] = dict(r, days_until=(d - today).days)
    return fresh


def plan_actions(store: Store, cal: dict, today: dt.date) -> list[dict]:
    """Return issue/comment actions for events not yet published. P2 goes to the monthly summary (monitor/summary.py); P3 stays in data/.

    The outbox (data/outbox/published.jsonl) is only a cache; `publish` also checks the issue itself for the
    event's marker before posting, so a lost outbox does not repeat anything."""
    done = {r["event_id"] for r in read_jsonl(store.root / "outbox" / "published.jsonl")}
    live = live_records(store, today)
    cal_by_record: dict[str, list[dict]] = {}
    for e in cal["upcoming"]:
        cal_by_record.setdefault(e["record_id"], []).append(e)
    events = list(store.iter_events())
    p1_records = {e["record_id"] for e in events if e["severity"] == "P1"}
    actions = []
    for ev in events:
        if ev["event_id"] in done:
            continue
        adapter = ev["source"]["adapter"]
        target = ev["record_id"]
        if adapter == "ecfr" and ev.get("related"):
            target = next((r for r in ev["related"] if r in p1_records), target)
        seen = parse_date(ev["first_seen_at"])
        # The 14-day window keeps a late switch-on of ISSUES_ENABLED from flooding old news, but a record that still
        # has a date ahead is never old news.
        if seen and (today - seen).days > PUBLISH_WINDOW_DAYS and target not in live and adapter != "calendar":
            continue
        if adapter == "calendar":
            ev = _reminder_still_due(ev, cal, today)
            if ev is None:
                continue
        if ev["severity"] != "P1":
            # A P2 eCFR change that confirms a P1 FR rule is still worth a comment on that rule's issue.
            if not (adapter == "ecfr" and target != ev["record_id"]):
                continue
        if ev.get("backfill") and adapter != "calendar" and target not in live:
            continue  # history from the first run: only records that still have dates ahead get an issue
        is_primary = ev["event_id"].endswith("/published") or (adapter == "ecfr" and target == ev["record_id"])
        actions.append({"event": ev, "record_id": target, "kind": "issue" if is_primary else "comment",
                        "calendar": cal_by_record.get(target, [])})
    # primary events first, so a comment finds the issue its record's own event creates in the same run
    actions.sort(key=lambda a: 0 if a["kind"] == "issue" else 1)
    return actions


# ---------------- GitHub client ----------------
class GitHub:
    def __init__(self, repo: str, token: str, api: str = "https://api.github.com"):
        self.repo, self.token, self.api = repo, token, api

    def _req(self, method: str, path: str, body: dict | None = None):
        req = urllib.request.Request(f"{self.api}/repos/{self.repo}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                                              "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "reg-change-monitor"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else None

    def find_issues(self) -> dict[str, dict]:
        found, page = {}, 1
        while True:
            rows = self._req("GET", f"/issues?state=all&labels=monitor&per_page=100&page={page}") or []
            for it in rows:
                m = _MARKER_RE.search(it.get("body") or "")
                if m:
                    found.setdefault(m.group(1), it)
                if HEALTH_MARKER in (it.get("body") or ""):
                    found.setdefault("__health__", it)
                if DASHBOARD_MARKER in (it.get("body") or ""):
                    found.setdefault("__dashboard__", it)
                if SUMMARY_HEALTH_MARKER in (it.get("body") or ""):
                    found.setdefault("__summary_health__", it)
                mm = _MONTHLY_RE.search(it.get("body") or "")
                if mm:
                    found.setdefault(f"__monthly__:{mm.group(1)}", it)
            if len(rows) < 100:
                return found
            page += 1

    def ensure_labels(self, names: set[str]) -> None:
        existing, page = set(), 1
        while True:
            rows = self._req("GET", f"/labels?per_page=100&page={page}") or []
            existing |= {r["name"] for r in rows}
            if len(rows) < 100:
                break
            page += 1
        for n in sorted(names - existing):
            self._req("POST", "/labels", {"name": n, "color": LABEL_COLORS.get(n.split(":")[0], "c5def5")})

    def create_issue(self, title: str, body: str, labels: list[str]) -> dict:
        return self._req("POST", "/issues", {"title": title, "body": body, "labels": labels})

    def comment(self, number: int, body: str) -> dict:
        return self._req("POST", f"/issues/{number}/comments", {"body": body})

    def list_comments(self, number: int) -> list[dict]:
        out, page = [], 1
        while True:
            rows = self._req("GET", f"/issues/{number}/comments?per_page=100&page={page}") or []
            out += rows
            if len(rows) < 100:
                return out
            page += 1

    def set_state(self, number: int, state: str) -> dict:
        return self._req("PATCH", f"/issues/{number}", {"state": state})


def publish(store: Store, cal: dict, today: dt.date, health: dict | None, *, client=None,
            preview_dir: Path | None = None) -> list[dict]:
    """Apply planned actions. With no client, write previews only and record nothing as published.

    Health is handled first and on its own; each action is tried on its own, so one failing event (a 422, a body
    GitHub refuses) is logged and retried next run while the rest go out."""
    actions = plan_actions(store, cal, today)
    log: list[dict] = []
    if client is None:
        if preview_dir:
            preview_dir.mkdir(parents=True, exist_ok=True)
            for a in actions:
                ev = a["event"]
                text = (f"# {issue_title(ev)}\n\n标签：{', '.join(labels(ev))}\n\n{issue_body(ev, a['calendar'], a['record_id'])}"
                        if a["kind"] == "issue" else f"# 评论 → {a['record_id']}\n\n{comment_body(ev)}")
                (preview_dir / f"{safe_name(ev['event_id'])}.md").write_text(text + "\n", encoding="utf-8")
            if health is not None:
                (preview_dir / "health.md").write_text(health_body(health) + "\n", encoding="utf-8")
        out = [{"kind": a["kind"], "event_id": a["event"]["event_id"], "record_id": a["record_id"], "dry_run": True} for a in actions]
        # issues that would be auto-closed: candidates whose record has an issue according to the outbox
        with_issue = _records_with_issue(store)
        for rid, c in close_candidates(store, today).items():
            if rid not in with_issue:
                continue
            if c["reason"] == "withdrawal_notice" and not any(r["record_id"] in with_issue for r in c["rules"]):
                continue
            if preview_dir:
                refs = {r: {"number": n} for r, n in with_issue.items()}
                (preview_dir / f"close-{safe_name(rid)}.md").write_text(f"# 自动关闭 → {rid}\n\n{close_comment(rid, c, refs)}\n", encoding="utf-8")
            out.append({"kind": "close", "record_id": rid, "reason": c["reason"], "issue": with_issue[rid], "dry_run": True})
        return out
    issues = client.find_issues()
    if health is not None:
        try:
            log += publish_health(client, issues.get("__health__"), health)
        except Exception as exc:  # noqa: BLE001 - must not stop the event queue
            log.append({"health": "error", "error": f"{type(exc).__name__}: {exc}"})
    try:
        client.ensure_labels({lab for a in actions for lab in labels(a["event"])} | {"monitor", "health"})
    except Exception as exc:  # noqa: BLE001
        log.append({"labels": "error", "error": f"{type(exc).__name__}: {exc}"})
    comments_cache: dict[int, str] = {}
    for a in actions:
        ev = a["event"]
        try:
            row = _apply(client, store, issues, comments_cache, a)
        except Exception as exc:  # noqa: BLE001
            log.append({"event_id": ev["event_id"], "record_id": a["record_id"], "error": f"{type(exc).__name__}: {exc}"[:500]})
            continue
        if row:
            log.append(row)
    # auto-close (L5) after the follow-ups went out, so the last comments explain what happened before the close
    unsettled = {r.get("record_id") for r in log if "error" in r or r.get("action") == "waiting_for_issue"}
    log += auto_close(client, store, issues, comments_cache, today, skip=unsettled)
    return log


def _records_with_issue(store: Store) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in read_jsonl(store.root / "outbox" / "published.jsonl"):
        if r.get("action") == "create" and r.get("issue"):
            out.setdefault(r.get("record_id") or r["event_id"].split("/")[0], r["issue"])
    return out


def auto_close(client, store: Store, issues: dict, comments_cache: dict, today: dt.date, *, skip=frozenset()) -> list[dict]:
    """Close the open monitoring issue of every record in close_candidates(), with a comment giving the reason.

    Only issues found by their record marker are touched (the health issue and issues people opened have none).
    An issue that was auto-closed before and has been reopened (by a P1 follow-up or by a person) is left alone.
    A record whose follow-up failed to post in this run waits for the next run."""
    log = []
    cands = close_candidates(store, today)
    # rules first: a withdrawal notice closes only once every rule it withdraws that has an issue is closed
    for rid, c in sorted(cands.items(), key=lambda kv: kv[1]["reason"] == "withdrawal_notice"):
        it = issues.get(rid)
        if not it or rid == "__health__" or it.get("state") != "open" or rid in skip:
            continue
        if c["reason"] == "withdrawal_notice":
            rule_issues = [issues.get(r["record_id"]) for r in c["rules"] if issues.get(r["record_id"])]
            if not rule_issues or any(ri.get("state") != "closed" for ri in rule_issues):
                continue
        try:
            number = it["number"]
            if number not in comments_cache:
                comments_cache[number] = "\n".join(cm.get("body") or "" for cm in client.list_comments(number))
            if AUTOCLOSE_PREFIX in comments_cache[number] or AUTOCLOSE_PREFIX in (it.get("body") or ""):
                continue
            body = close_comment(rid, c, issues)
            client.comment(number, body)
            comments_cache[number] += "\n" + body
            client.set_state(number, "closed")
            it["state"] = "closed"
        except Exception as exc:  # noqa: BLE001 - one failing close must not stop the others
            log.append({"record_id": rid, "action": "auto_close", "error": f"{type(exc).__name__}: {exc}"[:500]})
            continue
        row = {"action": "auto_close", "record_id": rid, "issue": number, "reason": c["reason"], "at": iso(utcnow())}
        append_jsonl(store.root / "outbox" / "closed.jsonl", [row])
        log.append(row)
    return log


def _apply(client, store: Store, issues: dict, comments_cache: dict, a: dict) -> dict | None:
    ev = a["event"]
    marker = EVENT_MARKER.format(ev["event_id"])
    existing = issues.get(a["record_id"])
    if existing:
        number = existing["number"]
        if number not in comments_cache:
            comments_cache[number] = "\n".join(c.get("body") or "" for c in client.list_comments(number))
        if marker in (existing.get("body") or "") or marker in comments_cache[number]:
            row = {"event_id": ev["event_id"], "action": "already_published", "issue": number, "record_id": a["record_id"],
                   "at": iso(utcnow())}
        else:
            body = comment_body(ev)
            client.comment(number, body)
            comments_cache[number] += "\n" + body
            if existing.get("state") == "closed" and ev["severity"] == "P1":
                client.set_state(number, "open")
                existing["state"] = "open"
            row = {"event_id": ev["event_id"], "action": "comment", "issue": number, "record_id": a["record_id"], "at": iso(utcnow())}
    else:
        if a["kind"] == "comment" and ev["severity"] != "P1":
            # A P2 follow-up (e.g. eCFR confirming a rule) waits for its record's issue instead of opening one.
            return {"event_id": ev["event_id"], "action": "waiting_for_issue", "record_id": a["record_id"]}
        # A P1 follow-up whose record never got an issue opens one under the TARGET record's marker, so the next
        # run finds it and does not open a second one.
        created = client.create_issue(issue_title(ev), issue_body(ev, a["calendar"], a["record_id"]), labels(ev))
        issues[a["record_id"]] = created
        comments_cache[created["number"]] = ""
        row = {"event_id": ev["event_id"], "action": "create", "issue": created["number"], "record_id": a["record_id"],
               "at": iso(utcnow())}
    append_jsonl(store.root / "outbox" / "published.jsonl", [row])
    return row


def health_state(store: Store, now: dt.datetime, max_age_minutes: int = 90) -> dict:
    """Overall health = the latest status of EVERY source (data/health/latest.json), not just the sources of this run.

    eCFR runs once a day and FR twice, so a run that only covers FR must not close an issue that
    eCFR opened. The run that just finished must also have written data/health/last_run.json; if it is missing or
    older than `max_age_minutes`, that counts as a failure (the run crashed before recording anything)."""
    latest = store.health_latest()
    last_run = read_json(store.root / "health" / "last_run.json")
    problems: dict[str, list[str]] = {src: list(e.get("problems") or ["上次运行未通过"]) for src, e in latest.items() if not e.get("ok")}
    run_at = None
    if last_run and last_run.get("run_at"):
        run_at = dt.datetime.fromisoformat(last_run["run_at"].replace("Z", "+00:00"))
    if run_at is None or (now - run_at).total_seconds() > max_age_minutes * 60:
        problems["(本次运行)"] = [f"没有找到本次运行写下的健康记录（上次记录：{last_run.get('run_at') if last_run else '无'}），运行可能中途崩溃"]
    return {"checked_at": iso(now), "last_run": last_run, "sources": latest, "problems": problems, "all_ok": not problems}


def health_body(health: dict) -> str:
    lr = health.get("last_run") or {}
    lines = ["## 系统健康", "", f"本次运行：{lr.get('run_at', '—')}（来源：{', '.join(lr.get('sources') or []) or '—'}）", "",
             "各来源最近一次运行："]
    for src, e in sorted(health["sources"].items()):
        mark = "正常" if e.get("ok") else "**异常**"
        lines.append(f"- `{src}`：{mark}；最近运行 {e.get('last_run_at', '—')}；最近成功 {e.get('last_success_at', '从未成功')}；"
                     f"条数 {e.get('records_seen', '—')}")
        if not e.get("ok"):
            lines += [f"  - {p}" for p in e.get("problems") or []]
    if "(本次运行)" in health["problems"]:
        lines += [f"- **本次运行**：{health['problems']['(本次运行)'][0]}"]
    if health["problems"]:
        lines += ["", "仍未恢复：" + "、".join(f"`{k}`" for k in health["problems"]),
                  "出故障的来源没有把数据并入正式记录（原始响应在 data/quarantine/）。"]
    lines += ["", HEALTH_MARKER]
    return "\n".join(lines)


def publish_health(client, existing: dict | None, health: dict) -> list[dict]:
    if not health["all_ok"]:
        if existing:
            if existing.get("state") == "closed":
                client.set_state(existing["number"], "open")
            client.comment(existing["number"], health_body(health))
            return [{"health": "commented", "issue": existing["number"], "unhealthy": sorted(health["problems"])}]
        created = client.create_issue("[health] 监测系统运行异常", health_body(health), ["monitor", "health"])
        return [{"health": "created", "issue": created["number"], "unhealthy": sorted(health["problems"])}]
    if existing and existing.get("state") == "open":
        client.comment(existing["number"], "已恢复：所有来源最近一次运行都通过检查。\n\n" + health_body(health))
        client.set_state(existing["number"], "closed")
        return [{"health": "closed", "issue": existing["number"]}]
    return []


def client_from_env() -> GitHub | None:
    if os.environ.get("ISSUES_ENABLED", "").lower() != "true":
        return None
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        raise RuntimeError("ISSUES_ENABLED=true but GITHUB_REPOSITORY / GITHUB_TOKEN missing")
    return GitHub(repo, token)
