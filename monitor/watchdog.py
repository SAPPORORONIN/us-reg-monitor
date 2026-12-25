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
from .issues import health_body, publish_health
from .store import Store
from .util import iso, read_json, utcnow

SOURCE_KEYS = {"federal_register": "federal_register", "ecfr": "ecfr", "cpsc_recall": "cpsc_recall"}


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
