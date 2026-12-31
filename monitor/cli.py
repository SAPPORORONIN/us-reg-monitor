"""Command line: python -m monitor <command>.

  run [--sources fr,ecfr]          fetch, write records/events/health, rebuild calendar; exit 2 if any source is unhealthy
  calendar                          rebuild calendar/upcoming.json and .ics from stored data
  publish                           open/update GitHub issues (only with ISSUES_ENABLED=true), else write previews
  check-config [--online]           validate scope config and the 101 handbook data (handbook/); --online also checks
                                    every CFR part exists in eCFR
  check-handbook                    validate the 101 handbook data only (also part of check-config) and print its size
  site [--out site] [--check]       build the static dashboard from data/ (no network); --check runs the self-check
  summary [--month YYYY-MM] [--mode preview|publish]
                                    monthly summary of the previous month (P2 + next 90 days' key dates); preview
                                    writes out/summary-preview/ only and records nothing; publish opens the issue
                                    (only with ISSUES_ENABLED=true) and writes data/summary/<month>.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import traceback
from pathlib import Path

from . import calendar as cal_mod
from .adapters import ecfr, federal_register
from .adapters.base import RunResult
from .config import ROOT, ConfigError, load_scope
from .http import BudgetExceeded, HttpClient
from .issues import client_from_env, health_state, publish
from .store import Store
from .util import iso, today as today_fn, utcnow

ADAPTERS = {"fr": federal_register, "ecfr": ecfr}
# Source names that used to exist. Asking for one is an error that says why (CPSC recalls: removed 2026-12-25 by JAX).
RETIRED_NAMES = {"recall": "CPSC 召回已于 2026-12-25 从本仓库移除（JAX 定案：召回提醒和统计交给 CPSC 召回看板项目）"}


DEFAULT_BUDGET_SECONDS = 20 * 60  # the workflow job is killed at 30 min; leave time for publish and the data commit


def run_sources(names: list[str], *, data_dir: Path, calendar_dir: Path, scope=None, http_factory=HttpClient,
                today: dt.date | None = None, budget_seconds: float | None = None) -> tuple[list[dict], list[RunResult]]:
    """Run the adapters in order under one shared time budget. When the budget runs out, the remaining requests fail
    fast with BudgetExceeded; every source still gets a health row and the calendar is still rebuilt."""
    scope = scope or load_scope()
    budget = DEFAULT_BUDGET_SECONDS if budget_seconds is None else budget_seconds
    deadline = time.monotonic() + budget
    store = Store(data_dir)
    today = today or today_fn()
    run_id = iso(utcnow())
    rows, results = [], []
    # FR first: eCFR links its changes to stored FR documents.
    for name in sorted(names, key=["fr", "ecfr"].index):
        mod = ADAPTERS[name]
        http = http_factory()
        if hasattr(http, "deadline"):
            http.deadline = deadline
        try:
            res = mod.run(scope, store, http, today, f"{run_id}-{name}")
        except Exception as exc:  # noqa: BLE001 - any crash must still leave a health record and a non-zero exit
            res = RunResult(mod.SOURCE, f"{run_id}-{name}")
            if isinstance(exc, BudgetExceeded):
                res.fail(f"整轮时限（{budget:.0f} 秒）已到，本来源没跑完：{exc}")
            else:
                res.fail(f"运行异常：{type(exc).__name__}: {exc}")
            res.warnings.append(traceback.format_exc(limit=3)[-1500:])
        rows.append(res.health_row(http))
        results.append(res)
    store.write_health(rows)
    cal = cal_mod.build(store, today)
    store.add_events(cal_mod.reminder_events(store, cal))
    cal_mod.write(cal, calendar_dir)
    return rows, results


def refresh_calendar(store: Store, cal_dir: Path) -> dict:
    """Rebuild the calendar from stored records, add any due reminder events, and write the files."""
    cal = cal_mod.build(store, today_fn())
    store.add_events(cal_mod.reminder_events(store, cal))
    cal_mod.write(cal, cal_dir)
    return cal


def check_config(online: bool) -> list[str]:
    problems = []
    try:
        scope = load_scope()
    except ConfigError as exc:
        return [str(exc)]
    # 101 handbook data (handbook/): schema, references, counts, link whitelist, monitor status vs this scope
    from .handbook.validate import validate as validate_handbook
    problems += [f"101 手册：{p}" for p in validate_handbook(scope=scope)]
    if online:
        http = HttpClient()
        titles = http.get_json(f"{scope.sources['ecfr']['base_url']}/titles.json")
        asof = {t["number"]: t["up_to_date_as_of"] for t in titles["titles"]}
        for title, part in scope.unique_cfr_parts():
            data = http.get_json(f"{scope.sources['ecfr']['base_url']}/structure/{asof[title]}/title-{title}.json", {"part": part})
            node = _find_part(data, part)
            if not node:
                problems.append(f"{title} CFR {part} 在 eCFR 当前目录里找不到")
            elif node.get("reserved"):
                problems.append(f"{title} CFR {part} 在 eCFR 里是保留（Reserved）部分")
        slugs = {a["slug"] for a in http.get_json(f"{scope.sources['federal_register']['base_url']}/agencies.json")}
        for code, slug in scope.agencies.items():
            if slug not in slugs:
                problems.append(f"FR 机构 slug 不存在：{code} = {slug}")
    return problems


def _find_part(node: dict, part: str) -> dict | None:
    if node.get("type") == "part" and node.get("identifier") == part:
        return node
    for c in node.get("children") or []:
        hit = _find_part(c, part)
        if hit:
            return hit
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="monitor")
    ap.add_argument("--data-dir", default=str(ROOT / "data"))
    ap.add_argument("--calendar-dir", default=str(ROOT / "calendar"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--sources", default="fr,ecfr")
    r.add_argument("--budget-seconds", type=float, default=DEFAULT_BUDGET_SECONDS,
                   help="整轮时限（秒）；到时不再发请求，照常写健康记录")
    sub.add_parser("calendar")
    p = sub.add_parser("publish")
    p.add_argument("--preview-dir", default=str(ROOT / "out" / "issues-preview"))
    p.add_argument("--max-age-minutes", type=int, default=90,
                   help="本次运行的健康记录最长多久以前写的还算数；更早就当本次运行失败")
    w = sub.add_parser("watchdog")
    w.add_argument("--max-hours", type=float, default=36, help="最近一次运行（任何来源）超过这么多小时就告警")
    w.add_argument("--skip-dashboard", action="store_true", help="不检查线上看板的 build.json")
    w.add_argument("--skip-summary", action="store_true", help="不检查月度汇总记录")
    sm = sub.add_parser("summary", help="月度汇总：上月 P2 + 未来 90 天关键日期")
    sm.add_argument("--month", default="", help="汇总哪个月（YYYY-MM）；不填 = 上个月")
    sm.add_argument("--mode", choices=["preview", "publish"], default="preview",
                    help="preview：只写 out/summary-preview/，不开 issue、不写 data/；publish：开 issue（需 ISSUES_ENABLED=true）并写 data/summary/")
    sm.add_argument("--preview-dir", default=str(ROOT / "out" / "summary-preview"))
    st = sub.add_parser("site")
    st.add_argument("--out", default=str(ROOT / "site"))
    st.add_argument("--commit", default=None, help="构建所用的提交号（写进 data/build.json）")
    st.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY") or "SAPPORORONIN/us-reg-monitor")
    st.add_argument("--check", action="store_true", help="构建后跑自检（链接白名单、无外部资源、内部链接、无 consumer_contact）")
    sub.add_parser("check-handbook", help="只校验 101 手册数据（handbook/），并打印规模")
    c = sub.add_parser("check-config")
    c.add_argument("--online", action="store_true")
    args = ap.parse_args(argv)
    data_dir, cal_dir = Path(args.data_dir), Path(args.calendar_dir)

    if args.cmd == "run":
        names = [s.strip() for s in args.sources.split(",") if s.strip()]
        retired = [n for n in names if n in RETIRED_NAMES]
        if retired:
            ap.error("；".join(f"{n}：{RETIRED_NAMES[n]}" for n in retired) + "。可用来源：fr,ecfr")
        bad = [n for n in names if n not in ADAPTERS]
        if bad:
            ap.error(f"unknown sources {bad}")
        rows, _ = run_sources(names, data_dir=data_dir, calendar_dir=cal_dir, budget_seconds=args.budget_seconds)
        for row in rows:
            print(json.dumps({k: row[k] for k in ("source", "ok", "records_seen", "new_records", "changed_records",
                                                   "events_written", "problems")}, ensure_ascii=False))
        return 0 if all(r["ok"] for r in rows) else 2
    if args.cmd == "calendar":
        store = Store(data_dir)
        cal = refresh_calendar(store, cal_dir)
        print(f"upcoming {len(cal['upcoming'])}, past-deadline {len(cal['past_deadline_unconfirmed'])}")
        return 0
    if args.cmd == "publish":
        store = Store(data_dir)
        # never trust calendar/upcoming.json here: a run that crashed half-way may have left an old one
        cal = refresh_calendar(store, cal_dir)
        health = health_state(store, utcnow(), args.max_age_minutes)
        client = client_from_env()
        log = publish(store, cal, today_fn(), health, client=client,
                      preview_dir=None if client else Path(args.preview_dir))
        print(json.dumps(log, ensure_ascii=False, indent=1))
        if not health["all_ok"]:
            print("健康检查未通过：" + json.dumps(health["problems"], ensure_ascii=False))
        return 0
    if args.cmd == "watchdog":
        from .watchdog import dashboard_state, publish_dashboard, publish_watchdog, watchdog_state
        scope, store = load_scope(), Store(data_dir)
        state = watchdog_state(store, scope, max_hours=args.max_hours)
        dash = dashboard_state(store, scope, HttpClient()) if not args.skip_dashboard else {"ok": True, "problems": [], "warnings": ["跳过看板检查"]}
        from .watchdog import publish_summary_health, summary_state
        summ = summary_state(store, scope) if not args.skip_summary else {"ok": True, "problems": [], "warnings": ["跳过月度汇总检查"]}
        client = client_from_env()
        if client is not None:
            print(json.dumps(publish_watchdog(client, state), ensure_ascii=False))
            if not args.skip_dashboard:
                print(json.dumps(publish_dashboard(client, dash), ensure_ascii=False))
            if not args.skip_summary:
                print(json.dumps(publish_summary_health(client, summ), ensure_ascii=False))
        print(json.dumps(state["problems"], ensure_ascii=False) if state["problems"] else "看门狗：所有来源都在按时运行")
        for w in dash["warnings"]:
            print("看板检查警告：" + w)
        print("看板检查问题：" + json.dumps(dash["problems"], ensure_ascii=False) if dash["problems"] else "看板检查：没有问题")
        for w in summ["warnings"]:
            print("月度汇总检查警告：" + w)
        print("月度汇总检查问题：" + json.dumps(summ["problems"], ensure_ascii=False) if summ["problems"] else "月度汇总检查：没有问题")
        return 0 if state["all_ok"] and dash["ok"] and summ["ok"] else 1
    if args.cmd == "summary":
        from .summary import ERROR_STATUS, previous_month, run_summary, valid_month
        month = args.month or previous_month(today_fn())
        if not valid_month(month):
            ap.error(f"--month 应写成 YYYY-MM：{month!r}")
        if month >= today_fn().strftime("%Y-%m"):
            ap.error(f"{month} 还没过完，只能汇总已经结束的月份")
        store = Store(data_dir)
        publish_mode = args.mode == "publish"
        client = client_from_env() if publish_mode else None
        out = run_summary(store, month, today_fn(), client=client, preview_dir=Path(args.preview_dir),
                          record=publish_mode, issues_enabled=client is not None)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 1 if out["status"] == ERROR_STATUS else 0
    if args.cmd == "site":
        from .site.model import build_model
        from .site.render import build_site, check_site
        model = build_model(data_dir, cal_dir, repo=args.repo, commit=args.commit)
        files = build_site(model, Path(args.out), cal_dir)
        print(f"看板：{len(files)} 个文件写入 {args.out}（数据截至 {model['meta']['generated_at']}）")
        if args.check:
            problems = check_site(Path(args.out), args.repo)
            for pr in problems:
                print("看板自检问题：" + pr)
            if problems:
                return 1
            print("看板自检通过")
        return 0
    if args.cmd == "check-handbook":
        from .handbook.data import load_handbook
        from .handbook.validate import stats, validate
        hb = load_handbook()
        problems = validate(hb)
        print("101 手册规模：" + json.dumps(stats(hb), ensure_ascii=False, sort_keys=True))
        for pr in problems:
            print("101 手册问题：" + pr)
        print("101 手册数据校验通过" if not problems else f"{len(problems)} 个问题")
        return 0 if not problems else 1
    if args.cmd == "check-config":
        problems = check_config(args.online)
        for pr in problems:
            print("配置问题：" + pr)
        print("配置检查通过" if not problems else f"{len(problems)} 个问题")
        return 0 if not problems else 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
