"""Monthly summary (batch 3b, JAX 2026-12-25 07:30Z: monthly instead of weekly).

One GitHub issue a month, at the start of the month, listing:
  1. the P2 events first seen in the previous month (P1 already opened or commented an issue the moment it was seen);
  2. the key dates of the next 90 days, as of the day the summary is built (the same calendar as calendar/upcoming.json);
plus a short line on how the scheduled runs went that month. When both lists are empty, nothing is sent.

What is left out on purpose, so the summary neither repeats nor drops anything:
  - P1 events: they have their own issue (and their T-30/T-7/T-1 reminders as comments there);
  - P2 events that already went out as a comment on a P1 rule's issue (e.g. an eCFR change confirming a P1 rule);
    they are counted and named in one line, not listed again;
  - P3 events: they stay in data/ and on the dashboard only.
P1 records in the 90-day list point to their existing issue instead of getting a new one.

The summary is idempotent per month: the issue carries <!-- monthly: YYYY-MM -->, and a month that already has one is
never sent again. Every real run (not a preview) writes data/summary/<YYYY-MM>.json with what happened; the watchdog
reads those files, so a summary that never ran, or failed, is reported (see monitor/watchdog.py summary_state).
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from . import calendar as cal_mod
from .issues import CAT_ZH, MONTHLY_MARKER, _fit
from .status import STATUS_ZH, fr_status, link_dfr_actions
from .store import Store
from .util import iso, parse_date, read_json, read_jsonl, utcnow, write_json

SUMMARY_LABELS = ["monitor", "summary"]
# statuses written to data/summary/<month>.json; the watchdog accepts the first four as "this month is done"
DONE_STATUSES = {"created", "exists", "skipped_empty", "preview_issues_disabled"}
ERROR_STATUS = "error"
SGT = dt.timezone(dt.timedelta(hours=8))


def previous_month(today: dt.date) -> str:
    first = today.replace(day=1)
    return (first - dt.timedelta(days=1)).strftime("%Y-%m")


def month_bounds(month: str) -> tuple[dt.date, dt.date]:
    """First day of `month` and first day of the next month."""
    start = dt.date.fromisoformat(f"{month}-01")
    nxt = (start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return start, nxt


def valid_month(month: str) -> bool:
    try:
        month_bounds(month)
    except ValueError:
        return False
    return len(month) == 7


def _published_elsewhere(store: Store) -> dict[str, int]:
    """event_id -> issue number, for events that already went out on an issue (as the issue itself or a comment)."""
    out: dict[str, int] = {}
    for r in read_jsonl(store.root / "outbox" / "published.jsonl"):
        if r.get("issue") and r.get("action") in ("create", "comment", "already_published"):
            out[r["event_id"]] = r["issue"]
    return out


def _records_with_issue(store: Store) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in read_jsonl(store.root / "outbox" / "published.jsonl"):
        if r.get("action") == "create" and r.get("issue"):
            out.setdefault(r.get("record_id") or r["event_id"].split("/")[0], r["issue"])
    return out


def _val(ev: dict, key: str) -> str | None:
    v = (ev.get("dates") or {}).get(key)
    return v.get("value") if v else None


def _event_row(ev: dict, fr_now: dict[str, str]) -> dict:
    urls = ev.get("official_urls") or {}
    refs = ev.get("cfr_refs") or []
    status = fr_now.get(ev["record_id"]) or ev.get("status")
    return {
        "event_id": ev["event_id"], "record_id": ev["record_id"], "adapter": ev["source"]["adapter"],
        "first_seen_at": ev["first_seen_at"], "backfill": bool(ev.get("backfill")),
        "type_zh": ev.get("type_label_zh") or ev["event_type"], "title": ev.get("title") or "",
        "agency": list(ev.get("agency") or []),
        "cfr": [f"{c['title']} CFR {c.get('section') or c['part']}" for c in refs],
        "docket_ids": list(ev.get("docket_ids") or []), "fr_citation": ev.get("fr_citation"),
        "categories": list(ev.get("categories") or []), "tier": (ev.get("relevance") or {}).get("tier"),
        "unclassified": any(h.get("rule") == "R3_cpsc_rule_unmatched" for h in (ev.get("relevance") or {}).get("rules_fired") or []),
        "status_zh": STATUS_ZH.get(status, status) if status else None,
        "published": _val(ev, "published"), "effective": _val(ev, "effective"), "comment_close": _val(ev, "comment_close"),
        "dfr_withdrawal_deadline": _val(ev, "dfr_withdrawal_deadline"), "amended": _val(ev, "amended"),
        "related": list(ev.get("related") or []), "notes": [n for n in ev.get("notes") or [] if "只作参考" not in n],
        "url": urls.get("html") or urls.get("current"),
    }


def _health_month(store: Store, month: str) -> dict:
    """Runs per source in `month` (data/health/runs-<month>.jsonl), and how many did not pass."""
    out: dict[str, dict] = {}
    for r in read_jsonl(store.root / "health" / f"runs-{month}.jsonl"):
        src = r.get("source")
        if src not in ("federal_register", "ecfr"):
            continue  # retired sources (CPSC recalls, removed 2026-12-25)
        row = out.setdefault(src, {"runs": 0, "failed": 0, "first": None, "last": None})
        row["runs"] += 1
        if not r.get("ok"):
            row["failed"] += 1
        at = r.get("run_at")
        row["first"] = min(filter(None, [row["first"], at])) if at else row["first"]
        row["last"] = max(filter(None, [row["last"], at])) if at else row["last"]
    return out


def build_summary(store: Store, month: str, today: dt.date, window_days: int = 90) -> dict:
    """Everything the monthly issue shows, as data. No side effects."""
    start, nxt = month_bounds(month)
    fr = list(store.iter_latest("federal_register"))
    links = link_dfr_actions(fr)
    fr_now = {rec["record_id"]: fr_status(rec["fields"], today, links.get(rec["record_id"])) for rec in fr}
    sent = _published_elsewhere(store)
    p2, already = [], []
    for ev in store.iter_events():
        if ev["severity"] != "P2" or ev["source"]["adapter"] == "calendar":
            continue
        seen = parse_date(ev.get("first_seen_at"))
        if not seen or not (start <= seen < nxt):
            continue
        row = _event_row(ev, fr_now)
        if ev["event_id"] in sent:
            already.append({**row, "issue": sent[ev["event_id"]]})
        else:
            p2.append(row)
    p2.sort(key=lambda r: (r["backfill"], r["first_seen_at"], r["record_id"], r["event_id"]))
    already.sort(key=lambda r: (r["first_seen_at"], r["event_id"]))
    cal = cal_mod.build(store, today, window_days)
    with_issue = _records_with_issue(store)
    upcoming = [{**e, "issue": with_issue.get(e["record_id"])} for e in cal["upcoming"]]
    overdue = [{**e, "issue": with_issue.get(e["record_id"])} for e in cal["past_deadline_unconfirmed"]]
    return {"month": month, "built_at": iso(utcnow()), "today": today.isoformat(), "window_end": cal["window_end"],
            "p2": p2, "p2_already_on_issue": already, "upcoming": upcoming, "past_deadline_unconfirmed": overdue,
            "health": _health_month(store, month),
            "empty": not p2 and not upcoming and not overdue}


# ---------------- rendering ----------------
def summary_title(s: dict) -> str:
    return (f"[月度汇总] {s['month']}：上月 P2 {len(s['p2'])} 条，未来 90 天关键日期 {len(s['upcoming'])} 个"
            + (f"，撤回截止已过待确认 {len(s['past_deadline_unconfirmed'])} 条" if s["past_deadline_unconfirmed"] else ""))


def _issue_ref(n: int | None) -> str:
    return f"#{n}" if n else "—"


def _p2_lines(r: dict) -> list[str]:
    where = "、".join(r["cfr"]) or "—"
    head = f"- **{r['type_zh']}** · {'、'.join(r['agency']) or 'eCFR'} · {where}"
    lines = [head, f"  - 官方英文标题：{r['title']}"]
    facts = []
    if r["fr_citation"]:
        facts.append(f"FR 引用 {r['fr_citation']}")
    for key, label in (("published", "发布"), ("amended", "条文版本日期"), ("comment_close", "意见截止"),
                       ("dfr_withdrawal_deadline", "DFR 撤回截止"), ("effective", "生效")):
        if r[key]:
            facts.append(f"{label} {r[key]}")
    if r["status_zh"]:
        facts.append(f"状态：{r['status_zh']}")
    if facts:
        lines.append("  - " + "；".join(facts))
    cats = "、".join(CAT_ZH.get(c, c) for c in r["categories"]) or "未归类"
    lines.append(f"  - 相关品类：{cats}；相关度 {r['tier'] or '—'} 级；案卷号：{'、'.join(r['docket_ids']) or '—'}")
    if r["related"]:
        lines.append("  - 关联 FR 记录：" + "、".join(f"`{x}`" for x in r["related"]))
    lines += [f"  - 说明：{n}" for n in r["notes"]]
    if r["url"]:
        lines.append(f"  - 官方链接：{r['url']}")
    lines.append(f"  - 记录：`{r['record_id']}`（首次入库 {r['first_seen_at']}）")
    return lines


def summary_body(s: dict, repo: str | None = None) -> str:
    built = dt.datetime.fromisoformat(s["built_at"].replace("Z", "+00:00")).astimezone(SGT)
    lines = [f"**{s['month']} 月度汇总**（生成于 {built:%Y-%m-%d %H:%M} 新加坡时间）", "",
             "P1 照旧在发现时立即开 issue，不在这里重复；这里只列上个月新出现的 P2 变更，和从今天起未来 90 天的关键日期。"
             "官方英文标题和链接照原文，日期都来自 Federal Register 或 eCFR 原始字段。", ""]
    normal = [r for r in s["p2"] if not r["backfill"]]
    back = [r for r in s["p2"] if r["backfill"]]
    lines.append(f"## 一、上月 P2 变更（{len(s['p2'])} 条）")
    if not s["p2"]:
        lines.append("上个月没有新的 P2 变更。")
    if normal:
        unc = [r for r in normal if r["unclassified"]]
        rest = [r for r in normal if not r["unclassified"]]
        if rest:
            lines += ["", f"### 命中关注范围（{len(rest)} 条）"]
            for r in rest:
                lines += _p2_lines(r)
        if unc:
            lines += ["", f"### 未归类：CPSC 规则类文件，没有命中关注范围（{len(unc)} 条，请扫一眼）"]
            for r in unc:
                lines += _p2_lines(r)
    if back:
        lines += ["", f"### 首跑补入的历史记录（{len(back)} 条）",
                  "这些文件发布在监测上线之前，是首次运行（回看 90 天，加上生效日或意见截止在以后的补抓）一次性入库的；"
                  "按已定规则补历史的 P2 不开 issue，此前只能在看板上看到，这里列一次。"]
        for r in back:
            lines += _p2_lines(r)
    if s["p2_already_on_issue"]:
        lines += ["", "另有 " + str(len(s["p2_already_on_issue"])) + " 条 P2 已作为评论发在对应 P1 规则的 issue 上，这里不再重复："
                  + "、".join(f"`{r['event_id']}`（{_issue_ref(r['issue'])}）" for r in s["p2_already_on_issue"])]
    lines += ["", f"## 二、未来 90 天关键日期（{s['today']} 至 {s['window_end']}，{len(s['upcoming'])} 个）"]
    if not s["upcoming"]:
        lines.append("未来 90 天没有关键日期。")
    for e in s["upcoming"]:
        where = " ".join(e["cfr"]) or e["record_id"]
        issue = f"；已有 issue {_issue_ref(e['issue'])}（T-30、T-7、T-1 提醒发在那里）" if e.get("issue") else (
            "；P2 记录，不开 issue，只在这里和日历里提醒" if e["severity"] == "P2" else "")
        lines.append(f"- **{e['date']}** {e['kind_zh']}（还有 {e['days_until']} 天）· [{e['severity']}] {where} · "
                     f"{e['document_type']} · 状态：{e['status_zh']}{issue}")
        lines.append(f"  - 官方英文标题：{e['title']}")
        if e.get("note"):
            lines.append(f"  - 说明：{e['note']}")
        if e.get("url"):
            lines.append(f"  - 官方链接：{e['url']}")
    if s["past_deadline_unconfirmed"]:
        lines += ["", f"### 撤回截止已过、FR 上未见撤回通知，待按期生效（{len(s['past_deadline_unconfirmed'])} 条）"]
        for e in s["past_deadline_unconfirmed"]:
            lines.append(f"- {' '.join(e['cfr']) or e['record_id']}：撤回截止 {e['date']}，生效 {e.get('effective') or '—'}"
                         f"；最近核对 {e.get('last_checked') or '—'}；issue {_issue_ref(e.get('issue'))}")
            lines.append(f"  - 官方英文标题：{e['title']}")
    lines += ["", f"## 三、{s['month']} 定时运行情况"]
    names = {"federal_register": "Federal Register", "ecfr": "eCFR"}
    if not s["health"]:
        lines.append(f"{s['month']} 没有运行记录。")
    for src, h in sorted(s["health"].items()):
        lines.append(f"- {names.get(src, src)}：运行 {h['runs']} 次，未通过 {h['failed']} 次（{h['first']} 至 {h['last']}）")
    lines += ["", "当前健康状态以健康 issue 和看板「系统健康」页为准；本节只是上月的次数统计。"]
    tail = ["", f"<sub>月份 {s['month']} · 生成 {s['built_at']} · 数据：data/events、calendar（按生成当天重算）</sub>",
            MONTHLY_MARKER.format(s["month"])]
    return _fit(lines, tail)


# ---------------- publishing ----------------
def summary_record_path(store: Store, month: str) -> Path:
    return store.root / "summary" / f"{month}.json"


def run_summary(store: Store, month: str, today: dt.date, *, client=None, preview_dir: Path | None = None,
                record: bool = True, issues_enabled: bool = False) -> dict:
    """Build the month's summary and send it (client given), or write a preview (no client).

    record=False (a manual preview run) writes nothing under data/, so a trial never counts as the month's summary.
    With record=True the outcome goes to data/summary/<month>.json:
      created / exists (an issue with this month's marker was already there) / skipped_empty /
      preview_issues_disabled (a real run while ISSUES_ENABLED is off: preview only) / error (with the message)."""
    s = build_summary(store, month, today)
    title, body = summary_title(s), summary_body(s)
    counts = {"p2": len(s["p2"]), "p2_already_on_issue": len(s["p2_already_on_issue"]), "upcoming": len(s["upcoming"]),
              "past_deadline_unconfirmed": len(s["past_deadline_unconfirmed"])}
    out = {"month": month, "run_at": iso(utcnow()), "counts": counts, "issue": None}
    if preview_dir:
        preview_dir.mkdir(parents=True, exist_ok=True)
        text = (f"# （空月，不会发）{title}\n\n" if s["empty"] else f"# {title}\n\n标签：{', '.join(SUMMARY_LABELS)}\n\n") + body
        (preview_dir / f"monthly-{month}.md").write_text(text + "\n", encoding="utf-8")
    if s["empty"]:
        out["status"] = "skipped_empty"
    elif client is None:
        out["status"] = "preview_issues_disabled" if record and not issues_enabled else "preview"
    else:
        try:
            existing = client.find_issues().get(f"__monthly__:{month}")
            if existing:
                out.update(status="exists", issue=existing["number"])
            else:
                client.ensure_labels(set(SUMMARY_LABELS))
                created = client.create_issue(title, body, SUMMARY_LABELS)
                out.update(status="created", issue=created["number"])
        except Exception as exc:  # noqa: BLE001 - recorded, and the command exits non-zero
            out.update(status=ERROR_STATUS, error=f"{type(exc).__name__}: {exc}"[:500])
    if record and out["status"] != "preview":
        prev = read_json(summary_record_path(store, month)) or {}
        if prev.get("status") in ("created", "exists") and out["status"] not in ("created", "exists"):
            # the month was already sent; a later run that could not see the issue must not overwrite that fact
            out["kept_previous_record"] = True
        else:
            write_json(summary_record_path(store, month), out)
    return out
