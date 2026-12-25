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

from .fr_rules import SHORT_TAG
from .status import STATUS_ZH, fr_status, link_dfr_actions
from .store import Store
from .util import append_jsonl, iso, parse_date, read_json, read_jsonl, safe_name, utcnow

MARKER = "<!-- record: {} -->"
EVENT_MARKER = "<!-- event: {} -->"
HEALTH_MARKER = "<!-- health -->"
BODY_LIMIT = 65536   # GitHub's limit for an issue or comment body (characters)
TITLE_LIMIT = 256
_MARKER_RE = re.compile(r"<!-- record: (\S+) -->")
CAT_LABEL = {"apparel": "cat:apparel", "home_textiles": "cat:home-textiles", "accessories": "cat:accessories",
             "textile_toys": "cat:textile-toys"}
CAT_ZH = {"apparel": "服装", "home_textiles": "家纺", "accessories": "配饰", "textile_toys": "纺织玩具"}
SRC_LABEL = {"federal_register": "src:fr", "ecfr": "src:ecfr", "cpsc_recall": "src:cpsc-recall", "calendar": "src:calendar"}
TYPE_LABEL = {"fr.direct_final_rule": "type:dfr", "fr.dfr_withdrawal": "type:dfr", "fr.dfr_confirmation": "type:dfr",
              "fr.dfr_status_changed": "type:dfr", "fr.final_rule": "type:final", "fr.interim_final_rule": "type:final",
              "fr.rule_withdrawal": "type:final", "fr.effective_date_delay": "type:final",
              "fr.proposed_rule": "type:proposed", "fr.anprm": "type:proposed", "fr.notice_of_availability": "type:proposed",
              "fr.list_update": "type:list", "recall.published": "type:recall", "recall.updated": "type:recall"}
LABEL_COLORS = {"src": "1d76db", "type": "5319e7", "cat": "0e8a16", "sev": "b60205", "jur": "fbca04", "monitor": "ededed",
                "health": "d93f0b"}
PUBLISH_WINDOW_DAYS = 14


# ---------------- rendering ----------------
def _d(ev: dict, key: str) -> str | None:
    v = (ev.get("dates") or {}).get(key)
    return v.get("value") if v else None


def issue_title(ev: dict) -> str:
    sev = ev["severity"]
    agency = "/".join(ev.get("agency") or []) or "eCFR"
    if ev["source"]["adapter"] == "cpsc_recall":
        return f"[{sev}][CPSC][召回] {ev['recall']['number']} | {ev['title']}"[:TITLE_LIMIT]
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
             "dfr_withdrawal_deadline": "DFR 撤回截止", "ibr_approval": "引用标准批准", "amended": "条文版本日期",
             "recall": "召回日期"}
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
    if ev.get("recall"):
        r = ev["recall"]
        lines.append("**产品**：" + "；".join(p or "—" for p in r["products"]))
        if r["hazards"]:
            lines.append("**危害（官方原文）**：" + "；".join(r["hazards"]))
        if r["remedies"]:
            lines.append("**补救措施**：" + "、".join(r["remedies"]))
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
    """Return issue/comment actions for events not yet published. P2/P3 go to the weekly summary (later batch).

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
        return [{"kind": a["kind"], "event_id": a["event"]["event_id"], "record_id": a["record_id"], "dry_run": True} for a in actions]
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
            row = {"event_id": ev["event_id"], "action": "already_published", "issue": number, "at": iso(utcnow())}
        else:
            body = comment_body(ev)
            client.comment(number, body)
            comments_cache[number] += "\n" + body
            if existing.get("state") == "closed" and ev["severity"] == "P1":
                client.set_state(number, "open")
                existing["state"] = "open"
            row = {"event_id": ev["event_id"], "action": "comment", "issue": number, "at": iso(utcnow())}
    else:
        if a["kind"] == "comment" and ev["severity"] != "P1":
            # A P2 follow-up (e.g. eCFR confirming a rule) waits for its record's issue instead of opening one.
            return {"event_id": ev["event_id"], "action": "waiting_for_issue", "record_id": a["record_id"]}
        # A P1 follow-up whose record never got an issue opens one under the TARGET record's marker, so the next
        # run finds it and does not open a second one.
        created = client.create_issue(issue_title(ev), issue_body(ev, a["calendar"], a["record_id"]), labels(ev))
        issues[a["record_id"]] = created
        comments_cache[created["number"]] = ""
        row = {"event_id": ev["event_id"], "action": "create", "issue": created["number"], "at": iso(utcnow())}
    append_jsonl(store.root / "outbox" / "published.jsonl", [row])
    return row


def health_state(store: Store, now: dt.datetime, max_age_minutes: int = 90) -> dict:
    """Overall health = the latest status of EVERY source (data/health/latest.json), not just the sources of this run.

    eCFR runs once a day and FR/recalls twice, so a run that only covers FR and recalls must not close an issue that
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
