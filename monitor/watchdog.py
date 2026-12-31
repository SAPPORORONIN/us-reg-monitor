"""Watchdog: is the scheduled monitor still running at all?

The monitor's own health checks only run when the monitor runs. If the scheduled workflow stops (disabled, skipped
because the default branch is wrong, GitHub not firing it), nothing inside it can say so. This check runs from a
separate workflow and looks only at what the monitor last wrote to data/health/.

It cannot help when GitHub disables ALL scheduled workflows of the repository (for example after 60 days without
activity in a public repository): then this one is disabled too. That case is covered outside the repository; see
docs/decisions.md.
"""
from __future__ import annotations

import datetime as dt

from .config import Scope
from .http import BudgetExceeded, FetchError
from .issues import DASHBOARD_MARKER, SUMMARY_HEALTH_MARKER, health_body, publish_health
from .store import Store
from .util import iso, read_json, utcnow

SOURCE_KEYS = {"federal_register": "federal_register", "ecfr": "ecfr"}  # CPSC recalls removed 2026-12-25


def _ts(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def watchdog_state(store: Store, scope: Scope, max_hours: float = 36) -> dict:
    now = utcnow()
    latest = store.health_latest()
    last_run = read_json(store.root / "health" / "last_run.json")
    problems: dict[str, list[str]] = {}
    run_at = _ts((last_run or {}).get("run_at"))
    if run_at is None or (now - run_at).total_seconds() > max_hours * 3600:
        problems["(定时任务)"] = [f"超过 {max_hours:.0f} 小时没有任何运行记录（最近一次：{(last_run or {}).get('run_at', '无')}）；"
                               "定时任务可能被停用、默认分支不是 main，或 GitHub 没有触发"]
    for src in SOURCE_KEYS:
        limit = float(scope.sources.get(src, {}).get("watchdog_hours", max_hours))
        ok_at = _ts((latest.get(src) or {}).get("last_success_at"))
        if ok_at is None or (now - ok_at).total_seconds() > limit * 3600:
            problems[src] = [f"超过 {limit:.0f} 小时没有成功运行（最近成功：{(latest.get(src) or {}).get('last_success_at', '从未成功')}）"]
    return {"checked_at": iso(now), "last_run": last_run, "sources": latest, "problems": problems, "all_ok": not problems,
            "watchdog": True}


def publish_watchdog(client, state: dict) -> list[dict]:
    """Open or comment on the same health issue the monitor uses. The watchdog never closes it: closing is left to
    the monitor's own next healthy run."""
    if state["all_ok"]:
        return []
    issues = client.find_issues()
    state = dict(state)
    body = "**看门狗告警**\n\n" + health_body(state)
    existing = issues.get("__health__")
    if existing:
        if existing.get("state") == "closed":
            client.set_state(existing["number"], "open")
        client.comment(existing["number"], body)
        return [{"watchdog": "commented", "issue": existing["number"]}]
    created = client.create_issue("[health] 监测系统运行异常（看门狗）", body, ["monitor", "health"])
    return [{"watchdog": "created", "issue": created["number"]}]


def dashboard_state(store: Store, scope: Scope, http) -> dict:
    """Is the live dashboard keeping up with the data? (batch 3a, step 5)

    Reads the published data/build.json once and compares its data_as_of with the last run recorded in this
    repository (data/health/last_run.json). Behind by more than [dashboard].max_lag_hours (24) -> a problem.
    A 404 depends on [dashboard].expect_live: true (the site should be up; Pages switched off or the deployment
    deleted) -> a problem; false (Pages not switched on yet) -> a warning only. Any other failure to read it
    (network, 5xx, not JSON, no data_as_of) is a problem."""
    cfg = scope.sources.get("dashboard") or {}
    url, max_lag = cfg.get("build_json_url"), float(cfg.get("max_lag_hours", 24))
    expect_live = bool(cfg.get("expect_live", False))
    last_run = read_json(store.root / "health" / "last_run.json") or {}
    data_at = _ts(last_run.get("run_at"))
    st = {"checked_at": iso(utcnow()), "url": url, "max_lag_hours": max_lag, "repo_data_as_of": last_run.get("run_at"),
          "live_data_as_of": None, "lag_hours": None, "problems": [], "warnings": [], "expect_live": expect_live}
    if not url:
        st["warnings"].append("sources.toml 没有配置 [dashboard] build_json_url，跳过看板检查")
    else:
        try:
            live = http.get_json(url)
        except BudgetExceeded:
            raise
        except FetchError as exc:
            live = None
            if exc.status == 404 and expect_live:
                st["problems"].append(f"线上看板不见了（{url} 返回 404）：Pages 可能被关掉或部署被删。看 Settings › Pages 是否还是 "
                                      "GitHub Actions 方式，再到 Actions › pages 手动运行一次")
            elif exc.status == 404:
                st["warnings"].append(f"看板还没开（{url} 返回 404）：只记警告，不告警。开启办法见 README「静态看板」")
            else:
                st["problems"].append(f"取不到线上看板的 build.json（{url}）：{exc}")
        if live is not None:
            live_at = _ts(live.get("data_as_of")) if isinstance(live, dict) and isinstance(live.get("data_as_of"), str) else None
            if live_at is None:
                st["problems"].append(f"线上看板的 build.json 不是预期格式，找不到 data_as_of（{url}）")
            else:
                st["live_data_as_of"] = iso(live_at)
                if data_at is not None:
                    lag = (data_at - live_at).total_seconds() / 3600
                    st["lag_hours"] = round(lag, 1)
                    if lag > max_lag:
                        st["problems"].append(
                            f"看板落后数据 {lag:.0f} 小时：线上看板的数据截至 {iso(live_at)}，仓库里最近一次运行是 "
                            f"{last_run.get('run_at')}（阈值 {max_lag:.0f} 小时）。看 Actions › pages 最近的运行是否失败，"
                            "或 Settings › Pages 是否还是 GitHub Actions 方式")
    st["ok"] = not st["problems"]
    return st


def dashboard_body(st: dict) -> str:
    lines = ["**看门狗：看板检查**", "", f"检查时间：{st['checked_at']}", f"线上 build.json：{st['url']}",
             f"线上看板数据截至：{st['live_data_as_of'] or '—'}；仓库最近一次运行：{st['repo_data_as_of'] or '—'}"
             f"；阈值 {st['max_lag_hours']:.0f} 小时"]
    if st["problems"]:
        lines += ["", "问题："] + [f"- {p}" for p in st["problems"]]
    else:
        lines += ["", "已恢复：线上看板跟上了数据。"]
    lines += ["", DASHBOARD_MARKER]
    return "\n".join(lines)


def publish_dashboard(client, st: dict) -> list[dict]:
    """The dashboard has its own health issue: the monitor closes the source health issue when every source is
    healthy, which says nothing about the dashboard. The watchdog opens, comments, reopens and closes this one."""
    issues = client.find_issues()
    existing = issues.get("__dashboard__")
    if st["problems"]:
        if existing:
            if existing.get("state") == "closed":
                client.set_state(existing["number"], "open")
            client.comment(existing["number"], dashboard_body(st))
            return [{"dashboard": "commented", "issue": existing["number"]}]
        created = client.create_issue("[health] 看板停更或取不到（看门狗）", dashboard_body(st), ["monitor", "health"])
        return [{"dashboard": "created", "issue": created["number"]}]
    if existing and existing.get("state") == "open":
        client.comment(existing["number"], dashboard_body(st))
        client.set_state(existing["number"], "closed")
        return [{"dashboard": "closed", "issue": existing["number"]}]
    return []


# ---------------- monthly summary (batch 3b) ----------------
def summary_state(store: Store, scope: Scope, now: dt.datetime | None = None) -> dict:
    """Did every month from [summary].first_month get its monthly summary run?

    Month M is due once the first day of M+1 (00:00 UTC) plus [summary].grace_hours has passed. A due month is fine
    when data/summary/<M>.json exists with a done status (created, exists, skipped_empty, preview_issues_disabled);
    no file, an unknown status, or status error is a problem. A preview run (manual trial) writes no file, so it
    never counts. No [summary] section in sources.toml -> nothing is checked (warning only)."""
    from .summary import DONE_STATUSES, month_bounds, summary_record_path
    now = now or utcnow()
    cfg = scope.sources.get("summary")
    st = {"checked_at": iso(now), "problems": [], "warnings": [], "months_checked": []}
    if not cfg:
        st["warnings"].append("sources.toml 没有 [summary]，跳过月度汇总检查")
        st["ok"] = True
        return st
    grace = dt.timedelta(hours=float(cfg.get("grace_hours", 48)))
    month = cfg["first_month"]
    while True:
        _, nxt = month_bounds(month)
        due = dt.datetime.combine(nxt, dt.time(0, 0), tzinfo=dt.timezone.utc) + grace
        if now < due:
            break
        st["months_checked"].append(month)
        rec = read_json(summary_record_path(store, month))
        if not rec:
            st["problems"].append(f"{month} 的月度汇总没有运行记录（data/summary/{month}.json 不存在，应在 {iso(due)} 前写好）："
                                  "看 Actions › summary 是否运行、是否失败；也可以手动运行 summary 并选 publish 补发")
        elif rec.get("status") not in DONE_STATUSES:
            st["problems"].append(f"{month} 的月度汇总上次运行没有完成（状态 {rec.get('status')}；{rec.get('error') or '无错误信息'}；"
                                  f"{rec.get('run_at')}）：修好后手动运行 summary 并选 publish 补发")
        elif rec.get("status") == "preview_issues_disabled":
            st["warnings"].append(f"{month} 的月度汇总只生成了预览（当时 ISSUES_ENABLED 没开）")
        month = nxt.strftime("%Y-%m")
    st["ok"] = not st["problems"]
    return st


def summary_health_body(st: dict) -> str:
    lines = ["**看门狗：月度汇总检查**", "", f"检查时间：{st['checked_at']}",
             f"检查的月份：{'、'.join(st['months_checked']) or '—'}"]
    if st["problems"]:
        lines += ["", "问题："] + [f"- {p}" for p in st["problems"]]
    else:
        lines += ["", "已恢复：每个到期的月份都有月度汇总记录。"]
    lines += ["", SUMMARY_HEALTH_MARKER]
    return "\n".join(lines)


def publish_summary_health(client, st: dict) -> list[dict]:
    """A missing or failed monthly summary gets its own health issue (same reason as the dashboard's: the monitor
    closes the source health issue whenever every source is healthy). The watchdog opens, comments, reopens and
    closes it."""
    issues = client.find_issues()
    existing = issues.get("__summary_health__")
    if st["problems"]:
        if existing:
            if existing.get("state") == "closed":
                client.set_state(existing["number"], "open")
            client.comment(existing["number"], summary_health_body(st))
            return [{"summary_health": "commented", "issue": existing["number"]}]
        created = client.create_issue("[health] 月度汇总没有按时完成（看门狗）", summary_health_body(st), ["monitor", "health"])
        return [{"summary_health": "created", "issue": created["number"]}]
    if existing and existing.get("state") == "open":
        client.comment(existing["number"], summary_health_body(st))
        client.set_state(existing["number"], "closed")
        return [{"summary_health": "closed", "issue": existing["number"]}]
    return []
