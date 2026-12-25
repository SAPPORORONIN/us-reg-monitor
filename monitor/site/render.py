"""Render the dashboard model to a static site (batch 3a): pre-rendered HTML that reads fully without JavaScript,
one stylesheet, one small script (filters, filter state in the URL #, "how long ago" and the stale-source warning),
and a few JSON files. Nothing on the pages loads from another host (Content-Security-Policy says so too).

Every text is HTML-escaped; every outside link goes through model.safe_url (official hosts and this repo's issues).
Same data in, same bytes out: no clock, sorted keys.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import shutil
from html.parser import HTMLParser
from pathlib import Path

from .model import CATEGORY_EXTRA, SOURCES, safe_url

ASSETS = Path(__file__).parent / "assets"
NAV = [("index.html", "首页"), ("events.html", "事件"), ("calendar.html", "日历"), ("recalls.html", "召回"),
       ("cfr.html", "CFR 条文"), ("health.html", "系统健康"), ("scope.html", "关注范围")]
WEEKDAY = "一二三四五六日"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'none'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
URL_LABEL = {"html": "官方原文", "pdf": "PDF", "api": "API"}
SITE_TITLE = "美国消费品法规变更监测"
OLD_TAG = ' <span class="tag warn">旧召回重新发布</span>'


def e(value) -> str:
    """Escape any value for HTML text or a quoted attribute."""
    return html.escape("" if value is None else str(value), quote=True)


def link(url: str | None, text: str, repo: str) -> str:
    safe = safe_url(url, repo)
    if not safe:
        return ""
    return f'<a href="{e(safe)}" rel="noopener noreferrer">{e(text)}</a>'


def attrs(**kv) -> str:
    """data-* attributes; list values are space separated (filters match any of them)."""
    out = []
    for k, v in kv.items():
        if isinstance(v, (list, tuple, set)):
            v = " ".join(str(x) for x in v)
        out.append(f' data-{k.replace("_", "-")}="{e(v)}"')
    return "".join(out)


def sev_badge(sev: str) -> str:
    return f'<span class="sev sev-{e(sev.lower())}">{e(sev)}</span>'


def cats(labels: list[str]) -> str:
    return " ".join(f'<span class="cat">{e(c)}</span>' for c in labels) or ""


def issue_link(n: int | None, repo: str) -> str:
    return link(f"https://github.com/{repo}/issues/{n}", f"#{n}", repo) if n else ""


# ---------------------------------------------------------------- frame
def frame(model: dict, page: str, title: str, body: str, depth: int = 0) -> str:
    up = "../" * depth
    on = ' class="on"'
    nav = " ".join(f'<a href="{up}{href}"{on if href == page else ""}>{e(lab)}</a>' for href, lab in NAV)
    meta = model["meta"]
    banner = []
    for s in model["sources"]:
        when = s["last_success_display"] or "从未成功"
        banner.append(f'<span class="src"{attrs(ts=s["last_success_at"] or "", limit=s["watchdog_hours"], display=when)}>'
                      f'<span class="dot"></span>{e(s["label"])} <span class="ago">上次成功 {e(when)}</span>'
                      f'<span class="lim">（超过 {s["watchdog_hours"]:g} 小时变红）</span></span>')
    commit = meta.get("commit")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{CSP}">
<meta name="referrer" content="no-referrer">
<title>{e(title)} · {SITE_TITLE}</title>
<link rel="stylesheet" href="{up}assets/site.css">
<script src="{up}assets/site.js" defer></script>
</head>
<body>
<header>
<div class="brand"><a href="{up}index.html">{SITE_TITLE}</a></div>
<nav>{nav}</nav>
<div class="health-bar" id="health-bar">{" · ".join(banner)} · <span class="gen">数据生成于 {e(meta["generated_display"] or "未知")}（新加坡时间）</span></div>
</header>
<main>
<h1>{e(title)}</h1>
{body}
</main>
<footer>
<p>本页由程序从官方公开数据（Federal Register、eCFR、CPSC 召回接口）自动生成，不构成法律意见，以官方原文为准。页面不加载任何外部资源。</p>
<p>数据截至最近一次运行 {e(meta["generated_display"] or "未知")}（新加坡时间）{f" · 构建自提交 {e(commit[:7])}" if commit else ""} · 共 {meta["event_count"]} 条事件、{meta["record_count"]} 条官方记录。</p>
</footer>
</body>
</html>
"""


# ---------------------------------------------------------------- shared pieces
def key_dates(dates: list[dict], skip=("published",)) -> str:
    return "<br>".join(f'{e(d["label"])} {e(d["value"])}' for d in dates if d["kind"] not in skip)


def url_links(urls: dict, repo: str) -> str:
    return " ".join(x for x in (link(urls.get(k), URL_LABEL.get(k, k), repo) for k in ("html", "pdf", "api")) if x)


def filter_bar(table: str, groups: list[tuple[str, str, list[dict]]], *, relevance=True, toggles=()) -> str:
    """groups: (name, label, [{value, label, count}]). All boxes start unticked (= no filter on that dimension)."""
    parts = [f'<form class="filters" data-filter-for="{e(table)}">']
    if relevance:
        parts.append('<fieldset class="rel"><legend>显示</legend>'
                     '<label><input type="radio" name="rel" value="rel" checked> 只看相关（P1、P2 和有品类的）</label>'
                     '<label><input type="radio" name="rel" value="all"> 全部</label></fieldset>')
    for name, label, opts in groups:
        boxes = "".join(f'<label><input type="checkbox" name="{e(name)}" value="{e(o["value"])}"> {e(o["label"])}'
                        f' <span class="n">{o["count"]}</span></label>' for o in opts if o["count"])
        if boxes:
            parts.append(f'<details><summary>{e(label)}</summary><div class="opts">{boxes}</div></details>')
    for name, label, checked in toggles:
        parts.append(f'<label class="tog"><input type="checkbox" name="{e(name)}" value="1"{" checked" if checked else ""}> {e(label)}</label>')
    parts.append(f'<span class="count" data-count-for="{e(table)}"></span></form>')
    if relevance or toggles:
        parts.append('<p class="nojs">（没开 JavaScript 时只显示默认视图：只看相关、隐藏旧召回；切换和筛选要开 JavaScript。）</p>')
    else:
        parts.append('<p class="nojs">（没开 JavaScript 时显示全部条目，筛选不起作用。）</p>')
    return "".join(parts)


def event_row(ev: dict, repo: str, depth: int = 0, *, default_filter: bool = False) -> str:
    """default_filter: the row sits in a filterable table whose default view is 只看相关; rows that view hides are
    rendered hidden already, so the page looks the same with and without the script (JAX 2026-12-25 08:09Z)."""
    up = "../" * depth
    cite = " · ".join(x for x in [", ".join(ev["cfr"]), ", ".join(ev["dockets"]),
                                   (ev["fr_citation"] or "") + (f"–{ev['fr_pages'][1]}" if ev.get("fr_pages") and len(ev["fr_pages"]) == 2 and ev["fr_pages"][1] != ev["fr_pages"][0] else "")] if x)
    key = next((d["value"] for d in ev["dates"] if d["kind"] in ("effective", "comment_close", "dfr_withdrawal_deadline")), "")
    rules = "".join(f'<li>{e(r.get("rule"))}：{e(r.get("field"))} = {e(r.get("matched"))}（{e(r.get("config_ref"))}，{e(r.get("tier"))} 级）</li>'
                    for r in ev["rules_fired"])
    a = attrs(sev=ev["severity"], cat=ev["categories"], agency=ev["agency"], source=ev["source"], group=ev["type_group"],
              status=ev["status"], jur=ev["jurisdiction"], rel=int(ev["relevant"]), issue=int(bool(ev["issue"])),
              backfill=int(ev["backfill"]), future=int(ev["has_future_date"]), first=ev["first_seen"], keydate=key or "9999")
    cite_html = f'<br><span class="muted">{e(cite)}</span>' if cite else ""
    tags = []
    if ev["backfill"]:
        tags.append('<span class="tag">首跑补抓</span>')
    if ev.get("recall") and ev["recall"]["old_republished"]:
        tags.append('<span class="tag warn">旧召回重新发布</span>')
    hide = ' class="hidden"' if default_filter and not ev["relevant"] else ""
    return (f'<tr{a}{hide}><td>{e(ev["first_seen"])}</td><td>{sev_badge(ev["severity"])}</td>'
            f'<td>{e(ev["type_label"])}<br><span class="muted">{e(ev["status_label"])}</span></td>'
            f'<td><a href="{up}{e(ev["page"])}">{e(ev["title"])}</a> {"".join(tags)}'
            f'{cite_html}'
            f'<details class="why"><summary>依据：{e(ev["tier"] or "无")} 级</summary><p>{e(ev["explanation"])}</p>'
            f'{f"<ul>{rules}</ul>" if rules else ""}</details></td>'
            f'<td>{cats(ev["category_labels"])}</td><td>{key_dates(ev["dates"])}</td>'
            f'<td>{url_links(ev["urls"], repo)} {issue_link(ev["issue"], repo)}</td></tr>')


EVENT_HEAD = "<tr><th>首次发现</th><th>级别</th><th>类型 · 当前状态</th><th>标题（官方原文）</th><th>品类</th><th>关键日期</th><th>链接</th></tr>"


# ---------------------------------------------------------------- pages
def page_index(model: dict) -> str:
    repo, h = model["meta"]["repo"], model["headline"]
    cards = f"""<section class="cards">
<a class="card" href="calendar.html"><b>{h["p1_follow_up"]}</b><span>P1 待跟进</span></a>
<a class="card" href="calendar.html"><b>{h["next_30_days"]}</b><span>未来 30 天关键日期</span></a>
<a class="card" href="calendar.html#past"><b>{h["past_deadline"]}</b><span>已过截止待确认</span></a>
<a class="card" href="events.html#rel=all&amp;status=comment_open"><b>{h["comment_open"]}</b><span>意见征询中</span></a>
</section>
<p class="note">「P1 待跟进」口径：{e(h["p1_follow_up_rule"])}</p>"""
    recent = "".join(event_row(ev, repo) for ev in model["recent_p1"]) or '<tr><td colspan="7">最近 30 天没有新的 P1。</td></tr>'
    up = "".join(f'<tr><td>{e(c["date"])}</td><td>{e(c["kind_zh"])}</td><td>{sev_badge(c["severity"])}</td>'
                 f'<td>{_rec_link(c)} <span class="muted">{e(" ".join(c.get("cfr") or []))}</span></td>'
                 f'<td>还有 {c["days_until"]} 天</td><td>{link(c.get("url"), "官方原文", repo)} {issue_link(c.get("issue"), repo)}</td></tr>'
                 for c in model["calendar"]["upcoming"]) or '<tr><td colspan="6">未来 90 天没有关键日期。</td></tr>'
    labels = model["labels"]
    def cell(c, s, n):
        return f'<a href="events.html#rel=rel&amp;cat={e(c)}&amp;sev={e(s)}">{n}</a>' if n else "–"
    rows = "".join(f'<tr><th>{e(labels[c])}</th>' + "".join(
        f'<td>{cell(c, s, n)}</td>' for s, n in model["matrix"][c].items()) + "</tr>"
        for c in model["matrix"])
    src = "".join(f'<tr><td>{e(s["label"])}</td><td>{e(s["last_success_display"] or "从未成功")}</td><td>{e(s["records_seen"])}</td>'
                  f'<td>{_retries_cell(s)}</td><td>{_ok(s["canary_ok"])}</td></tr>' for s in model["sources"])
    body = f"""{cards}
<h2>近期 P1（最近 30 天首次发现，最多 10 条）</h2>
<div class="tw"><table>{EVENT_HEAD}{recent}</table></div>
<h2>未来 90 天关键日期</h2>
<div class="tw"><table><tr><th>日期</th><th>种类</th><th>级别</th><th>记录</th><th>距今</th><th>链接</th></tr>{up}</table></div>
<p><a href="calendar.html#past">已过截止待确认：{h["past_deadline"]} 条</a></p>
<h2>按品类 × 级别（相关事件：P1、P2 和有品类的）</h2>
<div class="tw"><table class="matrix"><tr><th></th><th>P1</th><th>P2</th><th>P3</th></tr>{rows}</table></div>
<h2>各来源</h2>
<div class="tw"><table><tr><th>来源</th><th>最近成功（新加坡时间）</th><th>本次条数</th><th>近 7 天重试</th><th>金丝雀</th></tr>{src}</table></div>
<p><a href="health.html">系统健康详情</a></p>"""
    return frame(model, "index.html", "首页", body)


def _rec_link(c: dict) -> str:
    title = e(c.get("title") or c["record_id"])
    return f'<a href="{e(c["page"])}">{title}</a>' if c.get("page") else title


def _ok(v) -> str:
    return {True: '<span class="ok">通过</span>', False: '<span class="bad">不通过</span>'}.get(v, "未记录")


def _retries_cell(s: dict) -> str:
    if s["retries_7d"] is None:
        return '<span class="muted">未记录</span>'
    part = "" if s["retries_7d_recorded"] == s["retries_7d_runs"] else f'（{s["retries_7d_runs"] - s["retries_7d_recorded"]} 次运行未记录）'
    return f'{s["retries_7d"]}{part}'


def page_events(model: dict) -> str:
    f = model["facets"]
    bar = filter_bar("ev", [("cat", "品类", f["category"]), ("sev", "级别", f["severity"]), ("agency", "机构", f["agency"]),
                            ("source", "来源", f["source"]), ("group", "事件类型", f["type_group"]), ("status", "当前状态", f["status"]),
                            ("jur", "辖区", f["jurisdiction"])],
                     toggles=[("only-issue", "只看有 issue 的", False), ("hide-backfill", "隐藏首跑补抓", False),
                              ("only-future", "只看有日期在今天以后的", False)])
    rows = "".join(event_row(ev, model["meta"]["repo"], default_filter=True) for ev in model["events"])
    shown = sum(1 for ev in model["events"] if ev["relevant"])
    bar = bar.replace('<span class="count" data-count-for="ev"></span>',
                      f'<span class="count" data-count-for="ev">显示 {shown} 条（共 {len(model["events"])} 条）</span>')
    body = f"""{bar}
<p class="sort">排序：<button type="button" data-sort="ev" data-key="default">级别 + 首次发现</button>
<button type="button" data-sort="ev" data-key="keydate">关键日期</button></p>
<div class="tw"><table id="ev" data-filter-table>{EVENT_HEAD}{rows}</table></div>"""
    return frame(model, "events.html", "事件", body)


def page_calendar(model: dict) -> str:
    repo, cal, labels = model["meta"]["repo"], model["calendar"], model["labels"]
    months, cur = [], None
    kinds = {}
    for c in cal["upcoming"]:
        d = dt.date.fromisoformat(c["date"])
        if (d.year, d.month) != cur:
            cur = (d.year, d.month)
            months.append(f'<tr class="month"><th colspan="7">{d.year} 年 {d.month} 月</th></tr>')
        kinds[c["kind"]] = c["kind_zh"]
        cl = [labels.get(x, x) for x in c.get("categories") or []]
        a = attrs(kind=c["kind"], sev=c["severity"], cat=c.get("categories") or ["out_of_scope"], rel=1)
        months.append(f'<tr{a}><td>{d.day} 周{WEEKDAY[d.weekday()]}</td><td>{e(c["kind_zh"])}</td><td>{sev_badge(c["severity"])}</td>'
                      f'<td>{_rec_link(c)}<br><span class="muted">{e(c.get("document_type"))} · {e(" ".join(c.get("cfr") or []))} · {e(c.get("status_zh"))}</span></td>'
                      f'<td>{cats(cl)}</td><td>还有 {c["days_until"]} 天</td><td>{link(c.get("url"), "官方原文", repo)} {issue_link(c.get("issue"), repo)}</td></tr>')
    opts = lambda key, items: [{"value": k, "label": v, "count": sum(1 for c in cal["upcoming"] if (c.get(key) == k if key != "categories" else k in (c.get("categories") or ["out_of_scope"])))} for k, v in items]
    bar = filter_bar("cal", [("kind", "日期种类", opts("kind", sorted(kinds.items()))),
                             ("sev", "级别", opts("severity", [("P1", "P1"), ("P2", "P2")])),
                             ("cat", "品类", opts("categories", [(k, labels[k]) for k in labels]))], relevance=False)
    past = "".join(f'<tr><td>{e(c["date"])}</td><td>{e(c["kind_zh"])}</td><td>{sev_badge(c["severity"])}</td>'
                   f'<td>{_rec_link(c)}<br><span class="muted">{e(" ".join(c.get("cfr") or []))} · {e(c.get("status_zh"))}</span></td>'
                   f'<td>生效 {e(c.get("effective"))}</td><td>上次核对 {e(_disp(c.get("last_checked")))}</td>'
                   f'<td>{link(c.get("url"), "官方原文", repo)} {issue_link(c.get("issue"), repo)}</td></tr>'
                   for c in cal["past_deadline"]) or '<tr><td colspan="7">没有。</td></tr>'
    body = f"""<p>未来 90 天（{e(model["meta"]["today"])} 至 {e(cal.get("window_end"))}）。<a href="calendar/upcoming.ics">订阅日历（.ics）</a> · <a href="calendar/upcoming.json">下载 JSON</a></p>
{bar}
<div class="tw"><table id="cal" data-filter-table><tr><th>日</th><th>种类</th><th>级别</th><th>记录</th><th>品类</th><th>距今</th><th>链接</th></tr>{"".join(months) or '<tr><td colspan="7">未来 90 天没有关键日期。</td></tr>'}</table></div>
<h2 id="past">已过截止待确认</h2>
<p class="note">DFR 撤回截止已过，Federal Register 上还没看到撤回通知，规则按期生效前需要人核对一次。</p>
<div class="tw"><table><tr><th>截止日</th><th>种类</th><th>级别</th><th>记录</th><th>生效日</th><th>核对</th><th>链接</th></tr>{past}</table></div>"""
    return frame(model, "calendar.html", "日历", body)


def _disp(ts):
    from .model import to_display
    return to_display(ts) or "未记录"


def page_recalls(model: dict) -> str:
    repo = model["meta"]["repo"]
    recs = [ev for ev in model["events"] if ev["recall"]]
    rows = []
    for ev in recs:
        r = ev["recall"]
        a = attrs(sev=ev["severity"], cat=ev["categories"], rel=int(ev["relevant"]), old=int(r["old_republished"]),
                  first=ev["first_seen"], keydate=r["recall_date"] or "")
        hits = "; ".join(f'{x.get("field")} = {x.get("matched")}' for x in ev["rules_fired"])
        hide = ' class="hidden"' if not ev["relevant"] or r["old_republished"] else ""
        rows.append(f'<tr{a}{hide}><td>{e(r["recall_date"])}</td><td>{e(r["published"])}</td><td>{sev_badge(ev["severity"])}</td>'
                    f'<td><a href="{e(ev["page"])}">{e("; ".join(r["products"]) or ev["title"])}</a>'
                    f'{OLD_TAG if r["old_republished"] else ""}'
                    f'<br><span class="muted">危害：{e(" ".join(r["hazards"]))}</span>'
                    f'<br><span class="muted">补救：{e(" ".join(r["remedies"]))}</span></td>'
                    f'<td>{e("; ".join(r["units"]))}</td>'
                    f'<td>{cats(ev["category_labels"])}<br><span class="muted">{e(hits)}</span></td>'
                    f'<td>{link(ev["urls"].get("html"), "CPSC 原文", repo)} {issue_link(ev["issue"], repo)}</td></tr>')
    f = model["facets"]
    cat_opts = [{"value": o["value"], "label": o["label"], "count": sum(1 for ev in recs if o["value"] in ev["categories"])} for o in f["category"]]
    sev_opts = [{"value": s, "label": s, "count": sum(1 for ev in recs if ev["severity"] == s)} for s in ("P1", "P2", "P3")]
    bar = filter_bar("rc", [("cat", "品类", cat_opts), ("sev", "级别", sev_opts)],
                     toggles=[("hide-old", "隐藏旧召回重新发布（召回日比 CPSC 发布日早一年以上）", True)])
    shown = sum(1 for ev in recs if ev["relevant"] and not ev["recall"]["old_republished"])
    bar = bar.replace('<span class="count" data-count-for="rc"></span>',
                      f'<span class="count" data-count-for="rc">显示 {shown} 条（共 {len(recs)} 条）</span>')
    body = f"""<p class="note">只列召回和相关度依据，不做缺陷统计（统计在另一个项目的 CPSC 召回看板）。不显示企业联系方式，详情以 CPSC 原文为准。</p>
{bar}
<div class="tw"><table id="rc" data-filter-table><tr><th>召回日</th><th>发布日</th><th>级别</th><th>产品 · 危害 · 补救（官方原文）</th><th>数量</th><th>品类 · 依据</th><th>链接</th></tr>{"".join(rows)}</table></div>"""
    return frame(model, "recalls.html", "召回", body)


def page_cfr(model: dict) -> str:
    rows = []
    for p in model["cfr_parts"]:
        why = "<br>".join(f'{e(w["category"])}：{e(w["why"])}{"（宽口径，只算 B 级）" if w["match"] == "weak" else ""}' for w in p["why"])
        secs = "".join(f'<tr><td>§ {e(s["section"])}</td><td>{e(s["name"])}</td><td>{e(s["latest_date"])}</td>'
                       f'<td>{e(", ".join(s["version_dates"]))}</td><td>{"已删除" if s["removed"] else ""}</td></tr>' for s in p["sections"])
        rel = " ".join(f'<a href="r/{e(_slug(r))}.html">{e(r)}</a>' for r in p["related"])
        rows.append(f'<tr><td><a href="{e(safe_url(p["url"]) or "")}" rel="noopener noreferrer">{e(p["name"])}</a></td><td>{why}</td>'
                    f'<td>{e(p["latest_date"] or "未记录")}</td><td>{p["section_count"]}</td><td>{len(p["related"])}</td></tr>'
                    f'<tr class="sub"><td colspan="5"><details><summary>各小节和相关记录</summary>'
                    f'{f"<p>相关记录：{rel}</p>" if rel else ""}'
                    f'<table><tr><th>小节</th><th>名称（eCFR）</th><th>最近修订</th><th>版本日期</th><th></th></tr>{secs}</table></details></td></tr>')
    body = f"""<p class="note">关注范围内的 CFR 部分（来自 scope/categories.toml），每个部分的小节和版本日期来自 eCFR 版本接口的最近一次快照。部分名称请看 eCFR 原文链接。</p>
<div class="tw"><table><tr><th>部分</th><th>纳入理由（配置）</th><th>最近修订</th><th>小节数</th><th>相关事件记录</th></tr>{"".join(rows)}</table></div>"""
    return frame(model, "cfr.html", "CFR 条文", body)


def _slug(record_id: str) -> str:
    from .model import record_page
    return record_page(record_id)[2:-5]


def page_health(model: dict) -> str:
    srcs = "".join(f'<tr><td>{e(s["label"])}</td><td>{_ok(s["ok"])}</td>'
                   f'<td><span class="ts"{attrs(ts=s["last_success_at"] or "", limit=s["watchdog_hours"], display=s["last_success_display"] or "从未成功")}>{e(s["last_success_display"] or "从未成功")}</span></td>'
                   f'<td>{s["watchdog_hours"]:g} 小时</td><td>{s["runs_this_month"]}</td><td>{s["failures_this_month"]}</td>'
                   f'<td>{_retries_cell(s)}</td><td>{_ok(s["canary_ok"])}</td><td>{e(s["freshness"])}</td><td>{e(s["schedule"])}</td></tr>'
                   for s in model["sources"])
    days = sorted({d for s in model["sources"] for d, _ in s["retries_daily"]}, reverse=True)
    daily = "".join("<tr><td>" + e(d) + "</td>" + "".join(
        f'<td>{"未记录" if dict(s["retries_daily"]).get(d, "-") is None else e(dict(s["retries_daily"]).get(d, "–"))}</td>'
        for s in model["sources"]) + "</tr>" for d in days)
    runs = "".join(f'<tr><td>{e(r["run_display"])}</td><td>{e(r["source_label"])}</td><td>{_ok(r["ok"])}</td><td>{e(r["records_seen"])}</td>'
                   f'<td>{e(r["new_records"])}</td><td>{e(r["changed_records"])}</td><td>{e(r["http_calls"])} / {e(r["http_errors"])}</td>'
                   f'<td>{"未记录" if r["retries"] is None else e(r["retries"])}</td>'
                   f'<td>{"<br>".join(e(p) for p in r["problems"] + r["warnings"])}</td></tr>' for r in model["runs"])
    q = "".join(f"<li>{e(x)}</li>" for x in model["quarantine"]) or "<li>隔离区是空的。</li>"
    head = "".join(f"<th>{e(s['label'])}</th>" for s in model["sources"])
    body = f"""<div class="tw"><table><tr><th>来源</th><th>最近状态</th><th>上次成功（新加坡时间）</th><th>超时阈值</th><th>本月运行</th><th>本月失败</th><th>近 7 天重试</th><th>金丝雀</th><th>新鲜度</th><th>运行频率</th></tr>{srcs}</table></div>
<p class="note">超时阈值来自 scope/sources.toml 的 watchdog_hours，和看门狗用同一个数。重试次数 = HTTP 重试 + 召回三个请求多试的次数；批 3a 之前的运行没有记录这两个字段，显示「未记录」。</p>
<h2>每天重试次数（最近 30 天，新加坡日期）</h2>
<div class="tw"><table><tr><th>日期</th>{head}</tr>{daily or '<tr><td colspan="4">没有运行记录。</td></tr>'}</table></div>
<h2>最近 20 次运行</h2>
<div class="tw"><table><tr><th>时间</th><th>来源</th><th>结果</th><th>条数</th><th>新增</th><th>变化</th><th>HTTP 调用 / 错误</th><th>重试</th><th>问题和警告（原文）</th></tr>{runs}</table></div>
<h2>隔离区</h2>
<ul>{q}</ul>
<p>来源出故障时监测会开带 health 标签的 issue：{link(f"https://github.com/{model['meta']['repo']}/issues?q=label%3Ahealth", "查看健康 issue", model["meta"]["repo"])}</p>"""
    return frame(model, "health.html", "系统健康", body)


def page_scope(model: dict) -> str:
    sc = model["scope"]
    blocks = []
    for c in sc["categories"]:
        cfr = "".join(f'<li>{e(x["name"])}：{e(x["why"])}{"（宽口径，只算 B 级）" if x["match"] == "weak" else ""}</li>' for x in c["cfr"])
        rows = [("关键词", c["keywords"]), ("强关键词（召回标题或产品名命中升到 A）", c["strong_keywords"]),
                ("只对 FR 生效的关键词", c["fr_keywords"]), ("只看召回标题和产品名的关键词", c["recall_title_keywords"]),
                ("召回产品类型", c["recall_product_types"])]
        extra = "".join(f'<p><b>{e(lab)}</b>：{e("、".join(v))}</p>' for lab, v in rows if v)
        tier = f'<p>召回产品类型命中时的相关度：{e(c["recall_type_tier"])} 级</p>' if c["recall_product_types"] else ""
        blocks.append(f'<section class="scope"><h2>{e(c["label"])}</h2><ul>{cfr}</ul>{extra}{tier}</section>')
    srcs = "".join(f'<tr><td>{e(s["label"])}</td><td>{e(s["schedule"])}</td><td>{e(s["watchdog_hours"])} 小时</td>'
                   f'<td>{link(s["base_url"], s["base_url"], model["meta"]["repo"]) or e(s["base_url"])}</td></tr>' for s in sc["sources"])
    lists = "".join(f'<li>{e(w["label"])}（机构 {e(w["agency"])}，直接定为 {e(w["severity"])}）</li>' for w in sc["fr_lists"])
    body = f"""<p class="note">本页全部从 scope/categories.toml 和 scope/sources.toml 生成。任何一条事件都能在这里查到它为什么被抓、为什么是这个级别。</p>
<h2>分级规则</h2>
<ul>
<li><b>P1</b>：A 级相关的规则类文件、清单更新、日期提醒和 A 级召回，开 GitHub issue。</li>
<li><b>P2</b>：B 级相关，或 C 级（CPSC 规则类文件但没有命中范围，「未归类」），进汇总。</li>
<li><b>P3</b>：没有命中任何规则，只入库可查。</li>
<li><b>A 级</b>：重点案卷、范围内 CFR 部分（强口径）、清单类通知、召回产品类型或强关键词；<b>B 级</b>：宽口径 CFR 部分、机构在范围内且命中关键词、召回描述里命中关键词；<b>C 级</b>：CPSC 规则类文件、没有命中范围。命中排除词时，靠文字匹配的命中降一级。</li>
</ul>
<p>以上为概括，每条事件页面上的「为什么判为相关」写明了实际命中的规则、字段、值和配置位置。</p>
<h2>来源和运行频率</h2>
<div class="tw"><table><tr><th>来源</th><th>频率</th><th>看门狗阈值</th><th>接口</th></tr>{srcs}</table></div>
<p>范围内机构：{e("、".join(sc["common_agencies"]))}。重点案卷：{e("、".join(sc["watch_dockets"]))}。州来源（以后接入）先记下：{e("、".join(sc["watch_states"]))}。</p>
<p>清单类通知：</p><ul>{lists}</ul>
<p>排除词（命中只降一级，不删除）：{e("、".join(sc["exclusions"]))}</p>
{"".join(blocks)}
<h2>免责声明</h2>
<p>本页由程序从官方公开数据自动生成，相关度和级别是按上面的确定性规则算出的，可能有误命中或漏网，不构成法律意见，以官方原文为准。</p>"""
    return frame(model, "scope.html", "关注范围", body)


def page_record(model: dict, rec: dict) -> str:
    repo = model["meta"]["repo"]
    cite = (rec["fr_citation"] or "") + (f"–{rec['fr_pages'][1]}" if rec.get("fr_pages") and len(rec["fr_pages"]) == 2 and rec["fr_pages"][1] != rec["fr_pages"][0] else "")
    meta = " · ".join(e(x) for x in [", ".join(rec["agency"]), rec["type_label"], rec["severity"], "、".join(rec["category_labels"]),
                                       f'状态：{rec["status_label"]}'] if x)
    meta2 = " · ".join(e(x) for x in [cite, ", ".join(rec["cfr"]), ", ".join(rec["dockets"])] if x)
    dates = "".join(f'<li>{e(d["label"])} {e(d["value"])} <span class="muted">（取自 {e(d["from"])}）</span></li>' for d in rec["dates"]) or "<li>没有日期字段。</li>"
    rules = "".join(f'<tr><td>{e(r.get("rule"))}</td><td>{e(r.get("field"))}</td><td>{e(r.get("matched"))}</td>'
                    f'<td>{e("、".join(model["labels"].get(c, c) for c in r.get("categories") or []))}</td><td>{e(r.get("config_ref"))}</td><td>{e(r.get("tier"))}</td></tr>'
                    for r in rec["rules_fired"])
    evs = "".join(f'<li>{e(_disp(x["first_seen_at"]))} {sev_badge(x["severity"])} {e(x["type_label"])}'
                  f'{"（首跑补抓）" if x["backfill"] else ""} {issue_link(x["issue"], repo) if x["issue"] else ""}'
                  f'{_diff_inline(x["diff"])}</li>' for x in rec["events"])
    hist = []
    for h in rec["history"]:
        if h["first"]:
            hist.append(f'<li>{e(h["fetched_display"])} 首次入库（指纹 {e((h["fingerprint"] or "")[:19])}…）</li>')
            continue
        ch = "".join(f'<tr><td>{e(c["field"])}</td>' + (
            f'<td colspan="2">{_words(c["words"])}</td>' if c.get("words") else
            f'<td>{e(_short(c["before"]))}</td><td>{e(_short(c["after"]))}</td>') + "</tr>" for c in h["changes"])
        hist.append(f'<li>{e(h["fetched_display"])} 有变化：<table><tr><th>字段</th><th>旧值</th><th>新值</th></tr>{ch}</table></li>')
    if len(rec["history"]) == 1:
        hist.append("<li>之后没有变化。</li>")
    recall = ""
    if rec.get("recall"):
        r = rec["recall"]
        items = [("召回编号", r["number"]), ("召回日", r["recall_date"]), ("发布日（LastPublishDate）", r["published"]),
                 ("产品", "; ".join(r["products"])), ("产品类型", "; ".join(x for x in r["product_types"] if x)),
                 ("危害", " ".join(r["hazards"])), ("补救", " ".join(r["remedies"])), ("数量", "; ".join(r["units"]))]
        recall = ("<h2>召回内容（官方原文）</h2>" + (f'<p class="tag warn">旧召回重新发布：召回日比发布日早一年以上</p>' if r["old_republished"] else "")
                  + "<dl>" + "".join(f"<dt>{e(k)}</dt><dd>{e(v) or '–'}</dd>" for k, v in items) + "</dl>"
                  + '<p class="muted">不显示企业联系方式，请看 CPSC 原文。</p>')
    closed = ""
    if rec.get("auto_closed"):
        c = rec["auto_closed"]
        closed = f'<p>issue {issue_link(c.get("issue"), repo)} 已由监测自动关闭（{e(_disp(c.get("at")))}，原因：{e(c.get("reason"))}）。</p>'
    body = f"""<p>{meta}</p>
<p>{meta2}{" · " if meta2 else ""}{url_links(rec["urls"], repo)}{" · issue " + issue_link(rec["issue"], repo) if rec["issue"] else ""}</p>
{closed}
<h2>关键日期</h2><ul>{dates}</ul>
{f'<h2>官方摘要（英文原文）</h2><p class="summary">{e(rec["summary"])}</p>' if rec.get("summary") else ""}
{recall}
<h2>为什么判为相关</h2>
<p>{e(rec["explanation"]) or "没有命中任何相关度规则。"}</p>
{f'<div class="tw"><table><tr><th>规则</th><th>字段</th><th>命中值</th><th>品类</th><th>配置位置</th><th>级别</th></tr>{rules}</table></div>' if rules else ""}
<h2>本记录的事件</h2><ul>{evs}</ul>
<h2>历史快照</h2><ul>{"".join(hist) or "<li>没有快照。</li>"}</ul>"""
    return frame(model, rec["page"], rec["title"] or rec["record_id"], body, depth=1)


def _short(v) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, sort_keys=True)
    return s if len(s) <= 400 else s[:400] + "…"


def _words(ops) -> str:
    return "".join({"eq": "{}", "del": "<del>{}</del>", "ins": "<ins>{}</ins>"}[op].format(e(t)) for op, t in ops)


def _diff_inline(diff) -> str:
    if not diff:
        return ""
    return "<ul>" + "".join(f'<li>{e(d.get("field"))}：{e(_short(d.get("before")))} → {e(_short(d.get("after")))}</li>' for d in diff) + "</ul>"


# ---------------------------------------------------------------- JSON
def build_json(model: dict) -> dict:
    meta = model["meta"]
    return {"format": "us-reg-monitor/dashboard-build", "format_version": 1, "data_as_of": meta["generated_at"],
            "run_id": meta["run_id"], "commit": meta.get("commit"), "event_count": meta["event_count"],
            "record_count": meta["record_count"],
            "sources": {s["key"]: {"last_success_at": s["last_success_at"], "watchdog_hours": s["watchdog_hours"]} for s in model["sources"]},
            "note": "看板界面用，不承诺稳定；对外导出在批 3b（export/）。"}


def index_json(model: dict) -> dict:
    keep = ("event_id", "record_id", "page", "event_type", "type_group", "severity", "title", "agency", "source", "categories",
            "tier", "status", "cfr", "dockets", "fr_citation", "dates", "urls", "issue", "first_seen_at", "backfill", "relevant")
    return {"data_as_of": model["meta"]["generated_at"], "events": [{k: ev[k] for k in keep} for ev in model["events"]],
            "headline": {k: v for k, v in model["headline"].items()}}


def _dump(obj) -> str:
    # < > & as \u escapes: the JSON stays valid and can never be read as markup
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=1)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026") + "\n"


# ---------------------------------------------------------------- build
def build_site(model: dict, out: Path, calendar_dir: Path | None = None) -> list[Path]:
    """Write the whole site into `out` (emptied first). Returns the files written, sorted."""
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    (out / "r").mkdir(parents=True)
    (out / "assets").mkdir()
    (out / "data").mkdir()
    (out / "calendar").mkdir()
    pages = {"index.html": page_index, "events.html": page_events, "calendar.html": page_calendar,
             "recalls.html": page_recalls, "cfr.html": page_cfr, "health.html": page_health, "scope.html": page_scope}
    for name, fn in pages.items():
        _write(out / name, fn(model))
    for rec in model["records"].values():
        _write(out / rec["page"], page_record(model, rec))
    for name in ("site.css", "site.js"):
        _write(out / "assets" / name, (ASSETS / name).read_text(encoding="utf-8"))
    _write(out / "data" / "build.json", _dump(build_json(model)))
    _write(out / "data" / "index.json", _dump(index_json(model)))
    if calendar_dir:
        for name in ("upcoming.ics", "upcoming.json"):
            src = Path(calendar_dir) / name
            if src.exists():
                (out / "calendar" / name).write_bytes(src.read_bytes())
    _write(out / ".nojekyll", "")
    return sorted(p for p in out.rglob("*") if p.is_file())


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


class _Refs(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[str, str]] = []  # (tag, url)
        self.scripts = 0

    def handle_starttag(self, tag, attrs_):
        a = dict(attrs_)
        if tag == "script":
            self.scripts += 1
        for k in ("href", "src", "action", "srcset", "poster", "data"):
            if a.get(k) is not None:
                self.refs.append((tag, a[k]))


def check_site(out: Path, repo: str | None = None) -> list[str]:
    """Build self-check (also run in the pages workflow): outside links only to official hosts over https, no
    resource from another host, every inside link resolves, no consumer_contact anywhere, every page carries the CSP."""
    from .model import DEFAULT_REPO
    repo = repo or DEFAULT_REPO
    out = Path(out)
    problems = []
    if not (out / "index.html").exists():
        return [f"{out}/index.html 不存在"]
    for p in sorted(out.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(out)
        text = p.read_text(encoding="utf-8") if p.suffix in (".html", ".json", ".js", ".css", ".ics") else ""
        if "consumer_contact" in text:
            problems.append(f"{rel}：出现了 consumer_contact")
        if p.suffix != ".html":
            continue
        if CSP not in text:
            problems.append(f"{rel}：缺 Content-Security-Policy")
        parser = _Refs()
        parser.feed(text)
        for tag, url in parser.refs:
            if re.match(r"[A-Za-z][A-Za-z0-9+.-]*:|//", url):
                if tag != "a":
                    problems.append(f"{rel}：<{tag}> 从外部加载 {url}")
                elif not safe_url(url, repo):
                    problems.append(f"{rel}：链接不在白名单 {url}")
                continue
            path = url.split("#", 1)[0].split("?", 1)[0]
            if path and not (p.parent / path).resolve().is_file():
                problems.append(f"{rel}：内部链接找不到 {url}")
        if parser.scripts != 1:
            problems.append(f"{rel}：脚本标签 {parser.scripts} 个（应只有 assets/site.js 一个）")
    return problems


__all__ = ["build_site", "build_json", "check_site", "CATEGORY_EXTRA", "SOURCES"]
