"""Command line: python -m monitor <command>.

  run [--sources fr,ecfr,recall]   fetch, write records/events/health, rebuild calendar; exit 2 if any source is unhealthy
  calendar                          rebuild calendar/upcoming.json and .ics from stored data
  publish                           open/update GitHub issues (only with ISSUES_ENABLED=true), else write previews
  check-config [--online]           validate scope config; --online also checks every CFR part exists in eCFR
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import traceback
from pathlib import Path

from . import calendar as cal_mod
from .adapters import cpsc_recall, ecfr, federal_register
from .adapters.base import RunResult
from .config import ROOT, ConfigError, load_scope
from .http import HttpClient
from .issues import client_from_env, health_state, publish
from .store import Store
from .util import iso, today as today_fn, utcnow

ADAPTERS = {"fr": federal_register, "ecfr": ecfr, "recall": cpsc_recall}


def run_sources(names: list[str], *, data_dir: Path, calendar_dir: Path, scope=None, http_factory=HttpClient,
                today: dt.date | None = None) -> tuple[list[dict], list[RunResult]]:
    scope = scope or load_scope()
    store = Store(data_dir)
    today = today or today_fn()
    run_id = iso(utcnow())
    rows, results = [], []
    # FR first: eCFR links its changes to stored FR documents.
    for name in sorted(names, key=["fr", "ecfr", "recall"].index):
        mod = ADAPTERS[name]
        http = http_factory()
        try:
            res = mod.run(scope, store, http, today, f"{run_id}-{name}")
        except Exception as exc:  # noqa: BLE001 - any crash must still leave a health record and a non-zero exit
            res = RunResult(mod.SOURCE, f"{run_id}-{name}")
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
    r.add_argument("--sources", default="fr,ecfr,recall")
    sub.add_parser("calendar")
    p = sub.add_parser("publish")
    p.add_argument("--preview-dir", default=str(ROOT / "out" / "issues-preview"))
    p.add_argument("--max-age-minutes", type=int, default=90,
                   help="本次运行的健康记录最长多久以前写的还算数；更早就当本次运行失败")
    c = sub.add_parser("check-config")
    c.add_argument("--online", action="store_true")
    args = ap.parse_args(argv)
    data_dir, cal_dir = Path(args.data_dir), Path(args.calendar_dir)

    if args.cmd == "run":
        names = [s.strip() for s in args.sources.split(",") if s.strip()]
        bad = [n for n in names if n not in ADAPTERS]
        if bad:
            ap.error(f"unknown sources {bad}")
        rows, _ = run_sources(names, data_dir=data_dir, calendar_dir=cal_dir)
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
    if args.cmd == "check-config":
        problems = check_config(args.online)
        for pr in problems:
            print("配置问题：" + pr)
        print("配置检查通过" if not problems else f"{len(problems)} 个问题")
        return 0 if not problems else 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
