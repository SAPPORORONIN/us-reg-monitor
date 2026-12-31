"""101 handbook pages (part of the one dashboard: 101 = what applies, monitor = what changed).

Every table is generated from handbook/ (monitor.handbook.data); nothing is written by hand. Same constraints as the
monitor pages: pre-rendered HTML that reads fully without JavaScript, no library, no request to another host, every
text escaped, every outside link through model.safe_url (official hosts from handbook/sources.toml).

Step 1 shows the skeleton data (core obligation in one sentence, applicability strength, monitor status and flags).
Step 2 adds the card bodies from handbook/cards/<REG>.toml batch by batch (applicability and boundary conditions per
strength, core obligations, testing / certification / labeling points, current status next to the live monitor flags,
pending changes kept apart from current law, what could not be found, the source register); a card not filled yet says so.
The closing batch (2026-12-30) adds the 查不到清单 page: every not_found item of every card, grouped by layer and by the
why code its writer set, and the 待核实 cells one by one (handbook/unverified.toml); a regulation listed in
sources.toml [[no_body]] says why it has no body instead of "not filled yet".
"""
from __future__ import annotations

import re
from collections import Counter

from ..handbook.data import (APPLIES, CATEGORIES, CATEGORY_LABEL, CELL_INFO, CHANNELS, EVIDENCE, LAYERS, MARKERS,
                             MATERIAL_TRIGGER, MONITOR_STATUS, NOT_FOUND_WHY, PENDING_STAGES, UNVERIFIED, Handbook, cfr_link_keys,
                             key_label)
from ..handbook.flags import STAGES, flag_summary

HB = "handbook/"
FOOTER = ("101 手册的数据来自骨架研究（只用官方原文，每部法规的证据写在卡片上；查不到的写「待核实」，不等于不适用）。"
          "监测标记由程序按 CFR 编号、案卷号自动生成，只标记，不改写卡片正文。不构成法律意见，以官方原文为准。")
SCOPE_LABEL = {v: CATEGORY_LABEL[k] for k, v in CATEGORIES.items()}
SHORT_FLAG = {"proposed": "拟议中", "published": "已发布待生效", "in_effect": "已生效待更新"}
CELL_ORDER = ("explicit", "presumed", "catch_all", UNVERIFIED, MATERIAL_TRIGGER, "not_applicable")


# ---------------------------------------------------------------- paths
def reg_page(rid: str) -> str:
    return f"{HB}reg/{rid}.html"


def sub_page(sid: str) -> str:
    return f"{HB}sub/{sid}.html"


def cat_page(code: str) -> str:
    return f"{HB}{code}.html"


SUBNAV = [(f"{HB}index.html", "总览"), (cat_page("AP"), "服装"), (cat_page("HT"), "家纺"), (cat_page("AC"), "配饰"),
          (cat_page("TY"), "纺织玩具"), (f"{HB}regs.html", "法规清单"), (f"{HB}matrix.html", "适用矩阵"),
          (f"{HB}crosscut.html", "横切层"), (f"{HB}materials.html", "材料触发"), (f"{HB}california.html", "加州清单"),
          (f"{HB}notfound.html", "查不到清单"), (f"{HB}gaps.html", "缺口表")]
# Groups on the 查不到清单 page (state groups first: JAX 2026-12-30 asked for 州层、材料层 and the rest)
NF_GROUPS = (("state", "州层（8 个群）"), ("material", "材料层"), ("crosscut", "联邦横切层"), ("specific", "联邦专属层"))
# Subcategory ids written in a not_found text (e.g. 「HT-10」「AP-01–05」「HT-01/02/04–09」), shown as written
CELL_REF = re.compile(r"(?:AP|HT|AC|TY)-\d{2}(?:[/–～-]\d{2})*")


def nf_group(reg: dict) -> str:
    return "state" if reg["id"].startswith("S-") else reg["layer"]


# ---------------------------------------------------------------- view model
def handbook_view(hb: Handbook, flags: dict, records: dict) -> dict:
    """Everything the pages need, derived from handbook/ and the monitor flags. Deterministic."""
    cat_of = {s["id"]: s["category"] for s in hb.subcategories}
    regs = []
    for r in hb.regs:
        cells = {c["subcat_id"]: c for c in hb.matrix if c["reg_id"] == r["id"]}
        f = flags.get(r["id"], {"flags": [], "cleared": [], "related": []})
        for item in f["flags"] + f["cleared"] + f["related"]:
            item["page"] = records[item["record_id"]]["page"] if item["record_id"] in records else None
        regs.append({**r, "cells": cells, "flags": f["flags"], "cleared": f["cleared"], "related": f["related"],
                     "page": reg_page(r["id"]), "key_labels": [key_label(k) for k in r["monitor_keys"]],
                     "link_keys": {"cfr": cfr_link_keys(r["monitor_keys"]), "categories": list(r["category_tags"])},
                     "materials": [m for m in hb.material_links if m["reg_id"] == r["id"]],
                     "status_label": MONITOR_STATUS[r["monitor_status"]]["label"],
                     "card": hb.cards.get(r["id"]),
                     "applies_to": [s for s, c in sorted(cells.items()) if c["strength"] in APPLIES]})
    by_record: dict[str, list[dict]] = {}
    for r in regs:
        for item in r["flags"] + r["cleared"] + r["related"]:
            by_record.setdefault(item["record_id"], []).append(
                {"reg_id": r["id"], "name": r["name"], "page": r["page"], "stage_label": item.get("stage_label"),
                 "flagged": item in r["flags"], "cleared": item in r["cleared"], "reason": item.get("reason")})
    cfr_cards: dict[str, list[str]] = {}
    for r in regs:
        for k in r["monitor_keys"]:
            if k["kind"] == "cfr" and not k.get("section"):
                cfr_cards.setdefault(f"{k['title']} CFR {k['part']}", [])
                if r["id"] not in cfr_cards[f"{k['title']} CFR {k['part']}"]:
                    cfr_cards[f"{k['title']} CFR {k['part']}"].append(r["id"])
    return {
        "meta": dict(hb.sources.get("meta", {})), "categories": hb.categories, "subcategories": hb.subcategories,
        "materials": hb.materials, "regs": regs, "reg_by_id": {r["id"]: r for r in regs}, "cat_of": cat_of,
        "material_links": hb.material_links, "california": hb.california.get("laws", []),
        "flag_summary": flag_summary(flags), "by_record": by_record,
        "cfr_cards": cfr_cards,
        "filled": [r["id"] for r in regs if r["card"]],
        "no_body": {nb["id"]: nb["why"] for nb in hb.sources.get("no_body", [])},
        "not_found": [{"reg_id": r["id"], "group": nf_group(r), "index": i, **it,
                       "cells": CELL_REF.findall(it["what"])}
                      for r in regs if r["card"] for i, it in enumerate(r["card"].get("not_found", []))],
        "unverified": [{**u, "note": hb.cell(u["reg_id"], u["subcat_id"])["note"] if hb.cell(u["reg_id"], u["subcat_id"]) else ""}
                       for u in hb.unverified],
        "category_pages": dict(hb.category_pages),
        "counts": {"cells": Counter(c["strength"] for c in hb.matrix), "status": Counter(r["monitor_status"] for r in hb.regs),
                   "layer": Counter(r["layer"] for r in hb.regs), "state_groups": sum(1 for r in hb.regs if r["id"].startswith("S-")),
                   "boundary": sum(1 for c in hb.matrix if "boundary" in c["markers"])},
    }


# ---------------------------------------------------------------- pieces
def _r():
    from . import render
    return render


def cell_badge(c: dict | None, *, with_note: bool = True) -> str:
    e = _r().e
    if not c:
        return '<span class="st st-missing">？</span>'
    info = CELL_INFO[c["strength"]]
    mark = "".join(MARKERS[m]["symbol"] for m in c["markers"])
    title = f'{info["label"]}{"（边界）" if c["markers"] else ""}' + (f'：{c["note"]}' if with_note and c["note"] else "")
    return f'<span class="st st-{e(c["strength"])}" title="{e(title)}">{e(info["short"])}{e(mark)}</span>'


def status_badge(status: str) -> str:
    e = _r().e
    s = MONITOR_STATUS[status]
    return f'<span class="ms ms-{e(status)}">{e(s["symbol"])} {e(s["label"])}</span>'


def flag_badges(reg: dict, up: str) -> str:
    e = _r().e
    out = []
    for stage in ("in_effect", "published", "proposed"):
        n = sum(1 for f in reg["flags"] if f["stage"] == stage)
        if n:
            out.append(f'<a class="fl fl-{stage}" href="{up}{e(reg["page"])}#flags">{e(SHORT_FLAG[stage])}'
                       f'{"" if n == 1 else f" ×{n}"}</a>')
    return " ".join(out)


def reg_link(reg: dict, up: str, *, name=True) -> str:
    e = _r().e
    text = f'{reg["id"]} {reg["name"]}' if name else reg["id"]
    return f'<a href="{up}{e(reg["page"])}">{e(text)}</a>'


def legend() -> str:
    e = _r().e
    rows = "".join(f'<li>{cell_badge({"strength": k, "markers": [], "note": ""})} {e(v["label"])}{_legend_note(k)}</li>'
                   for k, v in CELL_INFO.items())
    rows += f'<li><span class="st st-explicit">明†</span> {e(MARKERS["boundary"]["label"])}</li>'
    st = "".join(f"<li>{status_badge(k)}</li>" for k in MONITOR_STATUS)
    fl = "".join(f'<li><span class="fl fl-{k}">{e(v["label"].replace("{date}", "X 日"))}</span>（变化类型：{e(v["change"])}）</li>'
                 for k, v in STAGES.items())
    return f"""<details class="legend"><summary>图例：适用强度、监测状态、监测标记</summary>
<div class="legend-cols"><div><b>适用强度</b><ul>{rows}</ul></div>
<div><b>监测状态</b><ul>{st}</ul><p class="note">「来源已接，只缺配置」：FR 查询已经能抓到这类文件，CFR 部分还没写进监测范围（JAX 2026-12-25 定案保留这一档）。</p></div>
<div><b>监测标记</b><ul>{fl}</ul><p class="note">只标记，不改写正文；按批次改写并复核上线后清除。拟议内容不写进正文当现行要求。另有 eCFR 条文变更。</p></div></div>
</details>"""


def _legend_note(k: str) -> str:
    return {"presumed": "（条文没点名，落入通用定义，或只在作某种声明时适用）",
            "catch_all": "（报告义务、一般禁止等对一切受管产品适用的条款）",
            "not_applicable": "（含条文明文排除的，依据里写出排除条款）",
            MATERIAL_TRIGGER: "（条文没点名这个子品类，产品含某种材料、部件或化学物质时才适用；材料轴见材料触发表）",
            UNVERIFIED: "（本批没读到决定性原文，不等于不适用）",
            "explicit": "（条文按名称列出这个子品类或它所属的类别）"}.get(k, "")


def subnav(page: str, depth: int) -> str:
    e = _r().e
    up = "../" * depth
    return '<nav class="subnav">' + " ".join(
        f'<a href="{up}{href}"{" class=\"on\"" if href == page else ""}>{e(lab)}</a>' for href, lab in SUBNAV) + "</nav>"


def hb_frame(model: dict, page: str, title: str, body: str, depth: int, *, wide: bool = False) -> str:
    r = _r()
    view = model["handbook"]
    step = view["meta"].get("step", "")
    up = "../" * depth
    nf = (f' <a href="{up}{HB}notfound.html">查不到清单</a>：查不到 {len(view["not_found"])} 处、'
          f'待核实 {view["counts"]["cells"].get(UNVERIFIED, 0)} 格。')
    head = f'<p class="note step">{r.e(step)}{nf}</p>'
    return r.frame(model, page, title, head + body, depth=depth, footer=FOOTER, subnav=subnav(page, depth), wide=wide)


def anchor(aid: str) -> str:
    """An empty jump target placed just before a heading that has no id (the heading itself stays as it was)."""
    return f'<span class="anchor" id="{_r().e(aid)}"></span>'


def with_toc(body: str, items: list[tuple[str, str]]) -> str:
    """Page upgrade 2026-12-31 (JAX: 加「本页目录」): the page body beside a list of jump links to its sections.
    items: (anchor id, label). Wide screens show the list at the right and keep it in view; narrow screens show it
    as a row of links above the body. The labels repeat the section headings; nothing else is added."""
    e = _r().e
    links = "".join(f'<a href="#{e(i)}">{e(lab)}</a>' for i, lab in items)
    return (f'<div class="withtoc"><nav class="toc" aria-label="本页目录"><b>本页目录</b>{links}</nav>'
            f'<div class="doc">{body}</div></div>')


def _cell_rows(view: dict, reg_ids_cells: list[tuple[dict, dict]], up: str, *, show_layer=True) -> str:
    e = _r().e
    rows = []
    for reg, c in reg_ids_cells:
        rows.append(f'<tr><td>{reg_link(reg, up)}</td>{"<td>" + e(LAYERS[reg["layer"]]) + "</td>" if show_layer else ""}'
                    f'<td>{cell_badge(c, with_note=False)}</td><td>{e(c["note"])}</td>'
                    f'<td>{status_badge(reg["monitor_status"])} {flag_badges(reg, up)}</td></tr>')
    return "".join(rows)


# ---------------------------------------------------------------- pages
def page_index(model: dict) -> str:
    r, view = _r(), model["handbook"]
    e = r.e
    c, meta = view["counts"], view["meta"]
    fs = view["flag_summary"]
    n_regs, n_state = len(view["regs"]), c["state_groups"]
    cells = c["cells"]
    no_body_note = "".join(f"；{rid} 不写正文" for rid in view["no_body"])
    cards = f"""<section class="cards">
<a class="card" href="regs.html"><b>{n_regs}</b><span>部法规（联邦 {n_regs - n_state}，州层群 {n_state}）</span></a>
<a class="card" href="matrix.html"><b>{len(view["subcategories"])}</b><span>个子品类（4 个类目）</span></a>
<a class="card" href="matrix.html"><b>{sum(cells.values())}</b><span>格适用矩阵</span></a>
<a class="card" href="gaps.html"><b>{c["status"].get("config_only", 0) + c["status"].get("no_source", 0)}</b><span>部不在监测范围（缺口表）</span></a>
<a class="card" href="regs.html"><b>{len(view["filled"])}</b><span>张法规卡已填正文（共 {n_regs} 张{no_body_note}）</span></a>
<a class="card" href="notfound.html"><b>{len(view["not_found"])}</b><span>处查不到、{cells.get(UNVERIFIED, 0)} 格待核实（查不到清单）</span></a>
<a class="card" href="#flags"><b>{len(fs["flagged_cards"])}</b><span>张法规卡有监测标记</span></a>
</section>"""
    dist = "、".join(f'{CELL_INFO[k]["label"]} {cells.get(k, 0)}' for k in CELL_ORDER)
    status = "、".join(f'{v["label"]} {c["status"].get(k, 0)}' for k, v in MONITOR_STATUS.items())
    layers = "、".join(f'{v} {c["layer"].get(k, 0)}' for k, v in LAYERS.items())
    cats = []
    for cat in view["categories"]:
        subs = "".join(f'<li><a href="sub/{e(s["id"])}.html">{e(s["id"])} {e(s["name"])}</a> <span class="muted">{e(s["boundary"])}</span></li>'
                       for s in view["subcategories"] if s["category"] == cat["code"])
        cats.append(f'<section class="hbcat"><h3><a href="{e(cat["code"])}.html">{e(cat["label"])}（{e(cat["code"])}）</a></h3><ul>{subs}</ul></section>')
    flag_rows = []
    for reg in view["regs"]:
        for f in reg["flags"]:
            flag_rows.append(f'<tr><td>{reg_link(reg, "../")}</td><td><span class="fl fl-{e(f["stage"])}">{e(f["stage_label"])}</span></td>'
                             f'<td>{e(f["change_type"])}</td><td>{_record_ref(f, "../")}</td><td>{e(_dates(f["dates"]))}</td>'
                             f'<td>{e("、".join(f["matched_by"]))}</td></tr>')
    flag_rows.sort(key=lambda row: 0 if "fl-in_effect" in row else 1 if "fl-published" in row else 2)
    body = f"""<p>这本 101 手册回答「这个产品应该遵守什么」：服装、家纺、配饰、纺织玩具四个类目，每个类目涉及哪些美国法律法规、每部法规适用于哪些子品类。
它和监测是同一个看板的两部分：监测回答「什么变了、什么时候生效」，变化按 CFR 编号、案卷号落到对应的法规卡上（只标记，不改写正文）。
「出过什么事」的历史证据在另一个项目（cpsc-cases），本手册只给每张法规卡预留联动键（CFR 编号 + 品类标签），不做联动。</p>
<p class="note">{e(meta.get("state_layer_note", ""))}</p>
{cards}
<p class="note">矩阵各格：{e(dist)}；其中边界格（†）{c["boundary"]} 个。法规按层：{e(layers)}。监测状态：{e(status)}。</p>
{legend()}
<h2>四个类目、{len(view["subcategories"])} 个子品类</h2>
<p class="note">子品类按法规适用边界（年龄、用途、材料）划分，不按零售货架划分；材料和构造（羊毛、电池、磁铁、PFAS 处理等）单独成一条轴，见<a href="materials.html">材料触发</a>。</p>
<div class="hbcats">{"".join(cats)}</div>
<h2 id="flags">监测标记（{len(flag_rows)} 条，落在 {len(fs["flagged_cards"])} 张卡上）</h2>
<p class="note">已生效的排在最前（优先处理）。标记规则：按编号落卡，拟议、终版、生效三档；宽口径 CFR 部分命中、通知类文件不标记，列在卡片的「相关监测动态」里。</p>
<div class="tw"><table><tr><th>法规卡</th><th>标记</th><th>变化类型</th><th>监测记录</th><th>关键日期</th><th>按什么编号落卡</th></tr>{"".join(flag_rows) or '<tr><td colspan="6">目前没有标记。</td></tr>'}</table></div>
<h2>填卡经过</h2>
<details><summary>第二步各批次（A 批到 C-1260 短卡批）</summary><p>{e(meta.get("history", ""))}</p></details>
<h2>数据来源</h2>
<ul><li>{e(meta.get("skeleton", ""))}</li><li>转换自：{e(meta.get("imported_from", ""))}（{e(meta.get("imported_on", ""))}，数据版本 {e(meta.get("source_version", "未记录"))}，各文件 sha256 记在 handbook/sources.toml）</li>
<li>数据文件在仓库 handbook/ 目录，是这些页面唯一的数据来源；每次推送 CI 都校验（id 唯一、引用存在、强度合法、监测编号格式、链接白名单、法规与矩阵双向计数、监测状态与监测配置一致）。</li></ul>"""
    return hb_frame(model, f"{HB}index.html", "101 手册", body, depth=1)


def _dates(dates: list[dict]) -> str:
    return "；".join(f'{d["label"]} {d["value"]}' for d in dates)


def _record_ref(f: dict, up: str) -> str:
    r = _r()
    e = r.e
    text = f'{f["record_id"]}：{f["title"]}'
    inner = f'<a href="{up}{e(f["page"])}">{e(text)}</a>' if f.get("page") else e(text)
    off = r.link(f.get("url"), "官方原文", "") if f.get("url") else ""
    return f"{inner} {off}"


def page_category(model: dict, cat: dict) -> str:
    r, view = _r(), model["handbook"]
    e = r.e
    up = "../"
    subs = [s for s in view["subcategories"] if s["category"] == cat["code"]]
    sub_rows = "".join(f'<tr><td><a href="sub/{e(s["id"])}.html">{e(s["id"])}</a></td><td>{e(s["name"])}</td><td>{e(s["boundary"])}</td>'
                       f'<td>{sum(1 for g in view["regs"] if g["cells"][s["id"]]["strength"] in APPLIES)}</td></tr>' for s in subs)
    # specific + material layers: a row when some cell in this category says something (applies, 待核实, or a reason)
    rows = []
    for reg in view["regs"]:
        if reg["layer"] == "crosscut":
            continue
        cs = [reg["cells"][s["id"]] for s in subs]
        if not any(c["strength"] in APPLIES + (UNVERIFIED,) or (c["strength"] == "not_applicable" and c["note"]) for c in cs):
            continue
        filled = "正文已填" if reg["card"] else "不写正文" if reg["id"] in view["no_body"] else "正文待填"
        rows.append(f'<tr><th>{reg_link(reg, up)}<br><span class="muted">{e(LAYERS[reg["layer"]])} · {e(filled)} · {status_badge(reg["monitor_status"])}</span></th>'
                    + "".join(f"<td>{cell_badge(c)}</td>" for c in cs) + f'<td>{flag_badges(reg, up)}</td></tr>')
    head = "".join(f'<th><a href="sub/{e(s["id"])}.html" title="{e(s["name"])}">{e(s["id"])}</a></th>' for s in subs)
    notes = []
    for reg in view["regs"]:
        if reg["layer"] == "crosscut":
            continue
        items = [f'{s["id"]} {CELL_INFO[reg["cells"][s["id"]]["strength"]]["short"]}：{reg["cells"][s["id"]]["note"]}'
                 for s in subs if reg["cells"][s["id"]]["note"] and reg["cells"][s["id"]]["strength"] != MATERIAL_TRIGGER]
        if items and any(reg["cells"][s["id"]]["strength"] != MATERIAL_TRIGGER for s in subs):
            notes.append(f'<li><b>{e(reg["id"])}</b>：{e("；".join(items))}</li>')
    cross = []
    for reg in view["regs"]:
        if reg["layer"] != "crosscut":
            continue
        cnt = Counter(reg["cells"][s["id"]]["strength"] for s in subs)
        summary = " ".join(f'{CELL_INFO[k]["short"]}{cnt[k]}' for k in CELL_ORDER if cnt.get(k))
        cross.append(f'<tr><td>{reg_link(reg, up)}</td><td>{e(summary)}</td><td>{status_badge(reg["monitor_status"])} {flag_badges(reg, up)}</td></tr>')
    body = f"""{anchor("sec-subs")}<h2>子品类</h2>
<div class="tw"><table><tr><th>编号</th><th>子品类</th><th>适用边界</th><th>适用的法规数（明文、推定、兜底）</th></tr>{sub_rows}</table></div>
{anchor("sec-matrix")}<h2>专属层和材料层（按子品类）</h2>
<p class="note">材料层法规只在有点名或明文排除的格子时列在这里，其余见<a href="materials.html">材料触发</a>。鼠标停在格子上看依据；依据全文在表下。</p>
{legend()}
<div class="tw mxwrap"><table class="hbmx mx"><thead><tr><th>法规</th>{head}<th>监测标记</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>
<details><summary>格子依据</summary><ul>{"".join(notes)}</ul></details>
{anchor("sec-cross")}<h2>横切层（跨品类，在<a href="crosscut.html">横切层</a>单列，不在这里重复）</h2>
<div class="tw"><table><tr><th>法规</th><th>本类目各子品类的强度个数</th><th>监测</th></tr>{"".join(cross)}</table></div>
{category_extra(model, cat, subs)}"""
    toc = [("sec-subs", "子品类"), ("sec-matrix", "专属层和材料层"), ("sec-cross", "横切层")]
    if view["category_pages"].get(cat["code"]):
        toc += [("quickref", "子品类速查"), ("misclass", "常见误判"), ("sources", "本页来源登记")]
    return hb_frame(model, cat_page(cat["code"]), f'{cat["label"]}（{cat["code"]}）', with_toc(body, toc), depth=1)


def _strength_groups(view: dict, sub: dict, up: str) -> str:
    """Specific- and material-layer regulations of one subcategory, grouped by strength (from the matrix)."""
    e = _r().e
    parts = []
    for k in CELL_ORDER:
        if k == "not_applicable":
            continue
        regs = [g for g in view["regs"] if g["layer"] != "crosscut" and g["cells"][sub["id"]]["strength"] == k]
        if not regs:
            continue
        if k == MATERIAL_TRIGGER:
            inner = "、".join(reg_link(g, up, name=False) for g in regs)
        else:
            inner = "、".join(reg_link(g, up) for g in regs)
        parts.append(f'{cell_badge({"strength": k, "markers": [], "note": ""}, with_note=False)} {inner}')
    return "<br>".join(parts) or '<span class="muted">没有</span>'


def category_extra(model: dict, cat: dict, subs: list[dict]) -> str:
    """Quick reference per subcategory, common misclassifications and the page's source register (step 2,
    handbook/categories/<CAT>.toml). Strengths come from the matrix; the file only adds points and misclassifications."""
    r, view = _r(), model["handbook"]
    e, repo = r.e, model["meta"]["repo"]
    up = "../"
    page = view["category_pages"].get(cat["code"])
    if not page:
        return ('<h2>子品类速查和常见误判</h2>'
                '<p class="note">本类目的子品类速查要点和常见误判还没有写，排在本类目的填卡批次（101 第二步分批填）。'
                '上面的表已经按矩阵列出每个子品类适用的法规。</p>')
    notes = {it["subcat"]: it for it in page["quickref"]}
    quick = "".join(
        f'<tr><td><a href="sub/{e(s["id"])}.html">{e(s["id"])}</a> {e(s["name"])}</td>'
        f'<td>{_strength_groups(view, s, up)}</td>'
        f'<td>{e(notes[s["id"]]["text"]) + " " + _refs(notes[s["id"]]["sources"]) if s["id"] in notes else ""}</td></tr>'
        for s in subs)
    mis_items = []
    for it in page["misclass"]:
        subs_l = "、".join(f'<a href="sub/{e(x)}.html">{e(x)}</a>' for x in it["subcats"])
        regs_l = "、".join(reg_link(view["reg_by_id"][x], up, name=False) for x in it["regs"] if x in view["reg_by_id"])
        rel = f"相关子品类：{subs_l}" + (f"；相关法规卡：{regs_l}" if regs_l else "")
        mis_items.append(f'<li><b>{e(it["title"])}</b><br>{e(it["text"])} {_refs(it["sources"])}<br>'
                         f'<span class="muted">{rel}</span></li>')
    mis = "".join(mis_items)
    return f"""<h2 id="quickref">子品类速查</h2>
<p class="note">{e(page["batch"])}，{e(page["updated_on"])} 填。中间一栏从矩阵自动生成（专属层和材料层，按强度分开；材料层只列编号，横切层见上表和<a href="crosscut.html">横切层</a>）；右边一栏是要点，每句后面的［S1］指向本页来源登记。</p>
<div class="tw"><table><tr><th>子品类</th><th>专属层、材料层法规（按强度）</th><th>要点</th></tr>{quick}</table></div>
<h2 id="misclass">常见误判</h2>
<ul class="misclass">{mis}</ul>
<h3 id="sources">本页来源登记（{len(page["sources"])} 条）</h3>
<div class="tw"><table>{SOURCE_HEAD}{_source_rows(page["sources"], repo)}</table></div>"""


def page_subcategory(model: dict, sub: dict) -> str:
    r, view = _r(), model["handbook"]
    e = r.e
    up = "../../"
    groups = {k: [] for k in CELL_ORDER}
    for reg in view["regs"]:
        c = reg["cells"][sub["id"]]
        groups[c["strength"]].append((reg, c))
    parts = []
    for k in CELL_ORDER:
        items = groups[k]
        if k == "not_applicable":
            with_note = [(g, c) for g, c in items if c["note"]]
            rest = [g for g, c in items if not c["note"]]
            parts.append(f'<section class="panel"><h2>{e(CELL_INFO[k]["label"])}（{len(items)} 部）</h2>'
                         f'<p class="note">有依据（含明文排除）的 {len(with_note)} 部列出；其余 {len(rest)} 部没写依据，折叠在下面。</p>'
                         f'<div class="tw"><table><tr><th>法规</th><th>层</th><th>强度</th><th>依据</th><th>监测</th></tr>{_cell_rows(view, with_note, up)}</table></div>'
                         f'<details><summary>其余 {len(rest)} 部</summary><p>{"、".join(reg_link(g, up) for g in rest)}</p></details></section>')
            continue
        if not items:
            continue
        parts.append(f'<section class="panel"><h2>{e(CELL_INFO[k]["label"])}（{len(items)} 部）</h2>'
                     f'<div class="tw"><table><tr><th>法规</th><th>层</th><th>强度</th><th>依据</th><th>监测</th></tr>{_cell_rows(view, items, up)}</table></div></section>')
    cat = next(c for c in view["categories"] if c["code"] == sub["category"])
    body = f"""<p>类目：<a href="../{e(cat["code"])}.html">{e(cat["label"])}</a>。适用边界：{e(sub["boundary"])}</p>
{legend()}
{"".join(parts)}"""
    return hb_frame(model, sub_page(sub["id"]), f'{sub["id"]} {sub["name"]}', body, depth=2)


def page_reg(model: dict, reg: dict) -> str:
    r, view = _r(), model["handbook"]
    e, repo = r.e, model["meta"]["repo"]
    up = "../../"
    facts = [("引用", e(reg["citation"])), ("主管机构", e(reg["agency"])), ("层级", e(reg["level"])),
             ("层", e(LAYERS[reg["layer"]])), ("核心义务（一句话）", e(reg["core_obligation"])),
             ("官方原文", "<br>".join(r.link(u, u, repo) or e(u) for u in [reg["official_url"]] + reg["other_official_urls"])),
             ("证据", e(reg["evidence"]))]
    if reg["state_members"]:
        facts.append(("成员州（州层不完整）", e(reg["state_members"])))
    facts_html = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in facts)
    keys = "".join(f"<li>{e(x)}</li>" for x in reg["key_labels"])
    gap = f'<p>扩监测需要什么：{e(reg["monitor_gap_need"])}（扩不扩等批准，见<a href="../gaps.html">缺口表</a>）</p>' if reg["monitor_gap_need"] else ""

    def flag_row(f, cleared=False):
        return (f'<tr><td><span class="fl fl-{e(f["stage"])}">{e(f["stage_label"])}</span>{"（已按批次清除）" if cleared else ""}</td>'
                f'<td>{e(f["change_type"])}</td><td>{_record_ref(f, up)}</td><td>{e(_dates(f["dates"]))}</td><td>{e("、".join(f["matched_by"]))}</td></tr>')
    flags = "".join(flag_row(f) for f in reg["flags"]) or '<tr><td colspan="5">没有待更新的标记。</td></tr>'
    cleared = "".join(flag_row(f, True) for f in reg["cleared"])
    related = "".join(f'<li>{_record_ref(f, up)} <span class="muted">{e(f["type_label"])} · {e(_dates(f["dates"]))} · 按 {e("、".join(f["matched_by"]))}：{e(f["reason"])}</span></li>'
                      for f in reg["related"])
    if reg["monitor_status"] == "in_scope":
        flag_note = "监测发现与本卡编号相关的规则类变化时，自动在这里标记；正文不改，按批次改写复核后清除。"
    else:
        flag_note = "本卡的监测编号还不在监测范围里，监测不会主动发现它的变化（见缺口表）；下面只列碰巧按编号落到本卡的记录。"
    # applicability by category
    blocks = []
    for cat in view["categories"]:
        rows = []
        for s in view["subcategories"]:
            if s["category"] != cat["code"]:
                continue
            c = reg["cells"][s["id"]]
            rows.append(f'<tr><td><a href="../sub/{e(s["id"])}.html">{e(s["id"])} {e(s["name"])}</a></td><td>{cell_badge(c, with_note=False)}</td><td>{e(c["note"])}</td></tr>')
        blocks.append(f'<h3>{e(cat["label"])}</h3><div class="tw"><table><tr><th>子品类</th><th>强度</th><th>依据</th></tr>{"".join(rows)}</table></div>')
    mats = "".join(f'<li>{e(m["material_id"])} {e(next((x["name"] for x in view["materials"] if x["id"] == m["material_id"]), ""))}：'
                   f'{cell_badge(m, with_note=False)} {e(m["note"])}</li>' for m in reg["materials"])
    lk = reg["link_keys"]
    body = f"""<div class="tw facts-card"><table class="facts">{facts_html}</table></div>
{card_body(model, reg)}
{anchor("sec-monitor")}<h2>监测</h2>
<p>监测状态：{status_badge(reg["monitor_status"])}</p>
<p>监测编号（原文：{e(reg["monitor_key_text"])}）：</p><ul>{keys}</ul>
{gap}
<h2 id="flags">监测标记</h2>
<p class="note">{e(flag_note)}</p>
<div class="tw"><table><tr><th>标记</th><th>变化类型</th><th>监测记录</th><th>关键日期</th><th>按什么编号落卡</th></tr>{flags}{cleared}</table></div>
{f'<h3>相关监测动态（不标记）</h3><ul>{related}</ul>' if related else ""}
{anchor("sec-applies")}<h2>适用子品类</h2>
{legend()}
{"".join(blocks)}
{f'{anchor("sec-materials")}<h2>材料/构造触发</h2><ul>{mats}</ul>' if mats else ""}
{anchor("sec-linkkeys")}<h2>联动键（为 cpsc-cases 预留，本批不联动）</h2>
<ul><li>CFR 编号：{e("、".join(lk["cfr"]) or "（本卡没有 CFR 编号）")}</li><li>品类标签：{e("、".join(f"{c}（{SCOPE_LABEL[c]}）" for c in lk["categories"]))}</li></ul>"""
    toc = [("body", "正文")]
    if reg["card"]:
        toc += [("sources", "来源登记")]
    toc += [("sec-monitor", "监测"), ("flags", "监测标记"), ("sec-applies", "适用子品类")]
    if mats:
        toc.append(("sec-materials", "材料/构造触发"))
    toc.append(("sec-linkkeys", "联动键"))
    return hb_frame(model, reg["page"], f'{reg["id"]} {reg["name"]}', with_toc(body, toc), depth=2)


def _refs(ids: list[str]) -> str:
    e = _r().e
    return " ".join(f'<a class="ref" href="#src-{e(i)}">［{e(i)}］</a>' for i in ids)


def _flag_line(reg: dict) -> str:
    e = _r().e
    if reg["flags"]:
        items = "；".join(f'<span class="fl fl-{e(f["stage"])}">{e(f["stage_label"])}</span>（{e(f["record_id"])}）' for f in reg["flags"])
        return f'<p>监测标记：{items}。正文还没按这项变化改写，以监测标记和官方原文为准，<a href="#flags">看监测标记</a>。</p>'
    if reg["monitor_status"] == "in_scope":
        return '<p class="note">监测标记：目前没有待更新的标记（本卡编号在监测范围里，变化会自动标在<a href="#flags">这里</a>）。</p>'
    return ('<p class="note">监测标记：目前没有标记；本卡编号还不在监测范围里，监测不会主动发现它的变化'
            '（见<a href="../gaps.html">缺口表</a>）。</p>')


def _sub_links(ids: list[str]) -> str:
    e = _r().e
    return "、".join(f'<a href="../sub/{e(x)}.html">{e(x)}</a>' for x in ids)


def _source_rows(sources: list[dict], repo: str) -> str:
    r = _r()
    e = r.e
    return "".join(
        f'<tr id="src-{e(s["id"])}"><td>{e(s["id"])}</td><td>{r.link(s["url"], s["title"], repo) or e(s["title"])}</td>'
        f'<td>{e(s["accessed"])}</td><td>{e(s["kind"])}<br><span class="muted">{e(EVIDENCE[s["kind"]])}</span></td>'
        f'<td>{e(s["channel"])}<br><span class="muted">{e(CHANNELS[s["channel"]])}</span></td><td>{e(s.get("note", ""))}</td></tr>'
        for s in sources)


SOURCE_HEAD = "<tr><th>编号</th><th>来源</th><th>读取日期</th><th>证据强度</th><th>取得方式</th><th>读了什么</th></tr>"


def card_body(model: dict, reg: dict) -> str:
    """The card body (step 2) from handbook/cards/<REG>.toml; strengths kept apart, every line with its sources."""
    r = _r()
    e, repo = r.e, model["meta"]["repo"]
    card = reg["card"]
    if not card:
        why = model["handbook"]["no_body"].get(reg["id"])
        if why:
            return f'{anchor("body")}<h2>正文</h2><p class="note">本卡不写正文：{e(why)}</p>'
        return (f'{anchor("body")}<h2>正文</h2><p class="note">本卡正文还没有填，排在后续批次（101 第二步分批填卡）。'
                '现在只有上面的骨架数据：核心义务一句话、适用强度、监测状态。</p>')
    order = {k: i for i, k in enumerate(CELL_ORDER)}
    scope = sorted(card["scope"], key=lambda it: order[it["strength"]])
    scope_rows = "".join(
        f'<tr><td>{cell_badge({"strength": it["strength"], "markers": [], "note": ""}, with_note=False)} '
        f'{e(CELL_INFO[it["strength"]]["label"])}</td><td>{_sub_links(it["subcats"])}</td>'
        f'<td>{e(it["text"])} {_refs(it["sources"])}</td></tr>' for it in scope)
    obligations = "".join(f'<li>{e(it["text"])} {_refs(it["sources"])}</li>' for it in card["obligations"])
    if card.get("points"):
        points = "<ul>" + "".join(f'<li><b>{e(it["kind"])}</b>：{e(it["text"])} {_refs(it["sources"])}</li>'
                                  for it in card["points"]) + "</ul>"
    else:
        points = f'<p>{e(card.get("points_none", ""))}</p>'
    pending = "".join(f'<li><span class="fl fl-{e(it["stage"])}">{e(PENDING_STAGES[it["stage"]])}</span> '
                      f'{e(it["text"])} {_refs(it["sources"])}</li>' for it in card.get("pending", []))
    not_found = "".join(f'<li><b>查不到：</b>{e(it["what"])}<br><span class="muted">需要：{e(it["need"])}</span></li>'
                        for it in card.get("not_found", []))
    urls, links = set(), []
    for u in [reg["official_url"]] + reg["other_official_urls"] + [s["url"] for s in card["sources"]]:
        if u not in urls and "/api/" not in u:
            urls.add(u)
            links.append(r.link(u, u, repo) or e(u))
    src_rows = _source_rows(card["sources"], repo)
    return f"""<h2 id="body">正文</h2>
<p class="note">{e(card["batch"])}，{e(card["updated_on"])} 填。每句后面的［S1］指向本卡来源登记；只写 101 要点，不写测试方法细节，不抄标准原文；适用范围按强度分开写，和矩阵逐格一致。</p>
<h3>现行状态</h3>
<p>{e(card["status"]["text"])} {_refs(card["status"]["sources"])}</p>
{_flag_line(reg)}
{f'<h3>已发布未生效、拟议中的变化（不是现行要求）</h3><ul>{pending}</ul>' if pending else ""}
<h3>适用品类与边界条件</h3>
<div class="tw"><table><tr><th>强度</th><th>子品类</th><th>边界条件</th></tr>{scope_rows}</table></div>
<h3>核心义务</h3>
<ul>{obligations}</ul>
<h3>检测、认证、标签要点</h3>
{points}
{f'<h3>查不到、待核实</h3><ul>{not_found}</ul>' if not_found else ""}
<h3>官方链接</h3>
<ul>{"".join(f"<li>{x}</li>" for x in links)}</ul>
<details class="srcreg"><summary><h3 id="sources">来源登记（{len(card["sources"])} 条）</h3></summary>
<div class="tw"><table>{SOURCE_HEAD}{src_rows}</table></div></details>"""


def page_regs(model: dict) -> str:
    r, view = _r(), model["handbook"]
    e = r.e
    rows = []
    for reg in view["regs"]:
        a = r.attrs(kind="reg", layer=reg["layer"], status=reg["monitor_status"], level=reg["level"],
                    flag="1" if reg["flags"] else "0", cat=reg["category_tags"])
        rows.append(f'<tr{a}><td>{reg_link(reg, "../", name=False)}</td><td>{e(reg["name"])}</td><td>{"已填" if reg["card"] else "不写正文" if reg["id"] in view["no_body"] else "未填"}</td><td>{e(reg["citation"])}</td>'
                    f'<td>{e(reg["agency"])}</td><td>{e(reg["level"])}</td><td>{e(LAYERS[reg["layer"]])}</td>'
                    f'<td>{e(reg["core_obligation"])}</td><td>{e("、".join(reg["key_labels"]))}</td>'
                    f'<td>{status_badge(reg["monitor_status"])} {flag_badges(reg, "../")}</td>'
                    f'<td>{r.link(reg["official_url"], "原文", model["meta"]["repo"])}</td></tr>')
    def opts(key, items):
        return [{"value": k, "label": lab, "count": sum(1 for g in view["regs"] if (k in g[key] if isinstance(g[key], list) else g[key] == k))} for k, lab in items]
    bar = r.filter_bar("regs", [("layer", "层", opts("layer", LAYERS.items())),
                                ("status", "监测状态", opts("monitor_status", [(k, v["label"]) for k, v in MONITOR_STATUS.items()])),
                                ("level", "层级", opts("level", [(x, x) for x in sorted({g["level"] for g in view["regs"]})])),
                                ("cat", "品类标签", opts("category_tags", [(v, CATEGORY_LABEL[k]) for k, v in CATEGORIES.items()]))],
                       relevance=False, toggles=[("only-flag", "只看有监测标记的", False)])
    bar = bar.replace('<span class="count" data-count-for="regs"></span>',
                      f'<span class="count" data-count-for="regs">显示 {len(rows)} 条（共 {len(rows)} 条）</span>')
    body = f"""<p class="note">{e(model["handbook"]["meta"].get("state_layer_note", ""))}</p>
{bar}
<div class="tw"><table id="regs" data-filter-table><tr><th>ID</th><th>名称</th><th>正文</th><th>引用</th><th>机构</th><th>层级</th><th>层</th><th>核心义务（一句话）</th><th>监测编号</th><th>监测</th><th>官方</th></tr>{"".join(rows)}</table></div>"""
    return hb_frame(model, f"{HB}regs.html", "法规清单", body, depth=1)


def page_matrix(model: dict) -> str:
    r, view = _r(), model["handbook"]
    e = r.e
    subs = view["subcategories"]
    head = "".join(f'<th data-col="{e(s["category"])}"><a href="sub/{e(s["id"])}.html" title="{e(s["name"])}">{e(s["id"])}</a></th>' for s in subs)
    rows = []
    for reg in view["regs"]:
        a = r.attrs(kind="mx", layer=reg["layer"], status=reg["monitor_status"], applies=reg["applies_to"] or ["none"],
                    flag="1" if reg["flags"] else "0")
        rows.append(f'<tr{a}><th>{reg_link(reg, "../")}</th>' +
                    "".join(f'<td data-col="{e(s["category"])}">{cell_badge(reg["cells"][s["id"]])}</td>' for s in subs) + "</tr>")
    applies_opts = [{"value": s["id"], "label": f'{s["id"]} {s["name"]}', "count": sum(1 for g in view["regs"] if s["id"] in g["applies_to"])} for s in subs]
    bar = r.filter_bar("mx", [("applies", "选子品类看法规（明文、推定、兜底适用的）", applies_opts),
                              ("layer", "层", [{"value": k, "label": v, "count": view["counts"]["layer"].get(k, 0)} for k, v in LAYERS.items()]),
                              ("status", "监测状态", [{"value": k, "label": v["label"], "count": view["counts"]["status"].get(k, 0)} for k, v in MONITOR_STATUS.items()])],
                       relevance=False, toggles=[("only-flag", "只看有监测标记的", False)])
    bar = bar.replace('<span class="count" data-count-for="mx"></span>',
                      f'<span class="count" data-count-for="mx">显示 {len(rows)} 条（共 {len(rows)} 条）</span>')
    cols = "".join(f'<label><input type="checkbox" name="col" value="{e(c["code"])}" checked> {e(c["label"])}</label>' for c in view["categories"])
    # Presentation (2026-12-31 page upgrade): a band row naming each category over its columns, the header rows and the
    # first column stay in view while scrolling (.mxwrap), and a one-line key of the cell marks above the table.
    band = "".join(f'<th data-col="{e(c["code"])}" colspan="{sum(1 for s in subs if s["category"] == c["code"])}">'
                   f'{e(c["label"])} {e(c["code"])}</th>' for c in view["categories"])
    key = "".join(f'<span><span class="st st-{e(k)}">{e(CELL_INFO[k]["short"])}</span>{e(CELL_INFO[k]["label"])}</span>'
                  for k in CELL_ORDER)
    key += f'<span><span class="st st-explicit">明†</span>{e(MARKERS["boundary"]["label"])}</span>'
    body = f"""<p>{len(view["regs"])} 部法规 × {len(subs)} 个子品类 = {len(view["regs"]) * len(subs)} 格。选法规看品类：点法规名进法规卡；选品类看法规：点子品类编号进子品类页，或用下面的筛选。鼠标停在格子上看依据。</p>
{legend()}
{bar}
<form class="filters cols" data-cols-for="mx"><b>显示的类目列</b>{cols}</form>
<div class="mxkey">{key}</div>
<div class="tw mxwrap"><table id="mx" class="hbmx mx" data-filter-table><thead><tr class="band"><th></th>{band}</tr><tr><th>法规</th>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>"""
    return hb_frame(model, f"{HB}matrix.html", "适用矩阵", body, depth=1, wide=True)


def page_crosscut(model: dict) -> str:
    r, view = _r(), model["handbook"]
    e = r.e
    rows = []
    for reg in view["regs"]:
        if reg["layer"] != "crosscut":
            continue
        cells = []
        for cat in view["categories"]:
            cnt = Counter(reg["cells"][s["id"]]["strength"] for s in view["subcategories"] if s["category"] == cat["code"])
            cells.append("<td>" + " ".join(f'<span class="st st-{k}">{e(CELL_INFO[k]["short"])}</span>{cnt[k]}' for k in CELL_ORDER if cnt.get(k)) + "</td>")
        notes = sorted({c["note"] for c in reg["cells"].values() if c["note"]})
        body_cell = (f'<a href="../{e(reg["page"])}#body">已填</a>' if reg["card"]
                     else '<span class="muted">不写正文</span>' if reg["id"] in view["no_body"] else '<span class="muted">未填</span>')
        rows.append(f'<tr><td>{reg_link(reg, "../")}</td><td>{body_cell}</td>{"".join(cells)}<td>{e("；".join(notes))}</td><td>{status_badge(reg["monitor_status"])} {flag_badges(reg, "../")}</td></tr>')
    head = "".join(f'<th>{e(c["label"])} {e(c["code"])}</th>' for c in view["categories"])
    n_cross = sum(1 for g in view["regs"] if g["layer"] == "crosscut")
    n_cross_filled = sum(1 for g in view["regs"] if g["layer"] == "crosscut" and g["card"])
    body = f"""<p>横切层 {sum(1 for g in view["regs"] if g["layer"] == "crosscut")} 部：CPSIA 通用要求（儿童产品定义、第三方检测、证书、实验室）、报告与罚款、标签（纤维、护理、美国制造、环保声明、原产地标记）、进口（UFLPA、强迫劳动、纺织品原产地）、化学品（TSCA、PFAS 申报、65 号提案、州 PFAS、州儿童化学品、州包装重金属）。
跨品类，只在这里列一次，不在各品类下重复。格子里的数字是该类目子品类中各强度的个数，逐格见法规卡。</p>
<p class="note">正文已填 {n_cross_filled} / {n_cross} 部（适用品类与边界条件、核心义务、检测认证标签要点、现行状态、来源登记都在法规卡上）{"" if n_cross_filled == n_cross else "；未填的排在后续批次"}。</p>
{legend()}
<div class="tw"><table><tr><th>法规</th><th>正文</th>{head}<th>触发条件和依据</th><th>监测</th></tr>{"".join(rows)}</table></div>"""
    return hb_frame(model, f"{HB}crosscut.html", "横切层", body, depth=1)


def page_materials(model: dict) -> str:
    r, view = _r(), model["handbook"]
    e = r.e
    rows = []
    for m in view["materials"]:
        links = [x for x in view["material_links"] if x["material_id"] == m["id"]]
        items = "".join(f'<li>{reg_link(view["reg_by_id"][x["reg_id"]], "../") if x["reg_id"] in view["reg_by_id"] else e(x["reg_id"])} '
                        f'{cell_badge(x, with_note=False)} {e(x["note"])}</li>' for x in links)
        rows.append(f'<tr><td>{e(m["id"])}</td><td>{e(m["name"])}{"（可选）" if m["optional"] else ""}</td><td><ul>{items}</ul></td></tr>')
    trig = [g for g in view["regs"] if any(c["strength"] == MATERIAL_TRIGGER for c in g["cells"].values())]
    trig_html = "".join(f'<li>{reg_link(g, "../")}：{sum(1 for c in g["cells"].values() if c["strength"] == MATERIAL_TRIGGER)} 个子品类记「材」</li>' for g in trig)
    body = f"""<p>材料和构造单独成一条轴，不拆成子品类，避免同一件产品在品类树上出现多次。产品含下列材料或构造时，触发右边的法规。</p>
<div class="tw"><table><tr><th>编号</th><th>材料/构造</th><th>触发的法规（强度：依据）</th></tr>{"".join(rows)}</table></div>
<h2>矩阵里有「材」格的法规</h2>
<p class="note">「材」：条文没点名这个子品类，产品含某种材料、部件或化学物质时才适用（复核方 2026-12-25 指出原来记「—」会和不适用混淆；JAX 2026-12-25 把定义从材料扩到部件和化学物质）。</p>
<ul>{trig_html}</ul>"""
    return hb_frame(model, f"{HB}materials.html", "材料/构造触发", body, depth=1)


def page_california(model: dict) -> str:
    r, view = _r(), model["handbook"]
    e = r.e
    rows = "".join(f'<tr><td>{e(x["id"])}</td><td>{e(x["name"])}</td><td>{e(x["citation"])}</td><td>{e(x["subcategories_ref"])}</td>'
                   f'<td>{e(x["status_dates"])}</td><td>{e(x["verification"])}</td><td>{e(x["placement"])}</td></tr>' for x in view["california"])
    body = f"""<p>加州单州法规不进适用矩阵，在这里单列并写明状态（JAX 2026-12-25 定案；以后进不进矩阵再提案）。已经并入州层「群」的，「在骨架中的位置」一栏写了群编号。</p>
<p class="note">州层不完整。加州议会法典网站（leginfo）本批读不到，标「部分核实」的条目只从州议会分析和机构页面间接核实，原文待仓库主人下载核对。</p>
<div class="tw"><table><tr><th>编号</th><th>名称</th><th>引用</th><th>涉及子品类（参考）</th><th>状态与关键日期</th><th>核实</th><th>在骨架中的位置</th></tr>{rows}</table></div>"""
    return hb_frame(model, f"{HB}california.html", f"加州清单（{len(view['california'])} 条）", body, depth=1)


def page_gaps(model: dict) -> str:
    r, view = _r(), model["handbook"]
    e = r.e
    parts = []
    for status in ("config_only", "no_source"):
        regs = [g for g in view["regs"] if g["monitor_status"] == status]
        rows = "".join(f'<tr><td>{reg_link(g, "../")}</td><td>{e("、".join(g["key_labels"]))}</td><td>{e(LAYERS[g["layer"]])}</td>'
                       f'<td>{e(g["monitor_gap_need"])}</td></tr>' for g in regs)
        parts.append(f'<h2>{status_badge(status)}（{len(regs)} 部）</h2>'
                     f'<div class="tw"><table><tr><th>法规</th><th>监测编号</th><th>层</th><th>扩监测需要什么</th></tr>{rows}</table></div>')
    c = view["counts"]["status"]
    body = f"""<p>{len(view["regs"])} 部法规中：已在监测 {c.get("in_scope", 0)} 部，来源已接、只缺配置 {c.get("config_only", 0)} 部，没有来源 {c.get("no_source", 0)} 部。
这张表是以后扩监测范围的提案依据；扩不扩等批准，不自行加来源。「来源已接，只缺配置」只要改 scope/categories.toml，不用接新来源。</p>
<p class="note">校验保证：监测配置里的每个 CFR 部分都对应一部「已在监测」的法规；「已在监测」的法规至少有一个编号在监测配置里；另两档没有任何编号在监测配置里。</p>
{"".join(parts)}"""
    return hb_frame(model, f"{HB}gaps.html", "缺口表", body, depth=1)


def page_notfound(model: dict) -> str:
    """查不到清单 (closing batch, JAX 2026-12-30 10:18Z): every not_found item of every card in one place, grouped by layer
    (state groups, material layer, federal crosscut, federal specific) and counted by the why code its writer set; the
    待核实 cells one by one (current reason from matrix.csv, what it is stuck on and what it takes from unverified.toml);
    the cards that have no body and why. Everything is taken from handbook/, nothing typed here."""
    r, view = _r(), model["handbook"]
    e = r.e
    up = "../"
    items = view["not_found"]
    by_group = Counter(it["group"] for it in items)
    by_why = Counter(it["why"] for it in items)
    group_line = "、".join(f"{lab} {by_group.get(k, 0)}" for k, lab in NF_GROUPS)
    why_rows = "".join(f'<tr><td>{e(lab)}</td><td>{by_why.get(k, 0)}</td>'
                       + "".join(f'<td>{sum(1 for it in items if it["why"] == k and it["group"] == g)}</td>' for g, _ in NF_GROUPS)
                       + "</tr>" for k, lab in NOT_FOUND_WHY.items())
    why_head = "".join(f"<th>{e(lab)}</th>" for _, lab in NF_GROUPS)
    # 待核实 cells
    unv_rows = []
    for u in view["unverified"]:
        reg, sub = view["reg_by_id"][u["reg_id"]], next(s for s in view["subcategories"] if s["id"] == u["subcat_id"])
        unv_rows.append(f'<tr><td>{reg_link(reg, up)}</td><td><a href="sub/{e(sub["id"])}.html">{e(sub["id"])} {e(sub["name"])}</a></td>'
                        f'<td>{e(u["note"])}</td><td>{e(u["blocked_on"])}</td><td>{e(u["need"])} '
                        f'<span class="muted">（来源：本卡{"、".join(e(x) for x in u["sources"])}）</span></td></tr>')
    # not_found by group
    parts = []
    for g, lab in NF_GROUPS:
        rows = []
        for it in (x for x in items if x["group"] == g):
            reg = view["reg_by_id"][it["reg_id"]]
            cells = "、".join(it["cells"]) if it["cells"] else "没有点名具体格"
            rows.append(f'<tr><td>{reg_link(reg, up)}</td><td>{e(cells)}</td><td>{e(it["what"])}</td><td>{e(it["need"])}</td>'
                        f'<td>{e(NOT_FOUND_WHY[it["why"]])}</td></tr>')
        n_cards = len({x["reg_id"] for x in items if x["group"] == g})
        parts.append(f'<h3>{e(lab)}（{by_group.get(g, 0)} 处，{n_cards} 张卡）</h3>'
                     + (f'<div class="tw"><table><tr><th>法规卡</th><th>涉及的格</th><th>查不到什么</th><th>需要什么原文（为什么查不到）</th>'
                        f'<th>原因</th></tr>{"".join(rows)}</table></div>' if rows else '<p class="note">没有。</p>'))
    no_body = "".join(f'<li>{reg_link(view["reg_by_id"][rid], up)}：{e(why)}</li>' for rid, why in view["no_body"].items()
                      if rid in view["reg_by_id"])
    n_unv = view["counts"]["cells"].get(UNVERIFIED, 0)
    body = f"""<p>101 填卡已全部完成。这一页把各张法规卡上「查不到、待核实」的事项和矩阵里的待核实格汇在一处：哪张卡、哪一格、缺什么原文、为什么查不到。
「查不到」只说明本批没有读到决定性的官方原文或解释，不等于没有这项规定；「待核实」不等于不适用。逐条内容都取自法规卡和矩阵，这一页不另写事实。</p>
<p class="note">{e(view["meta"].get("state_layer_note", ""))}州网站本环境打不开，州层只用仓库主人下载的州原文；需要下载的网址写在每条的「需要什么」里。</p>
<h2 id="unverified">待核实格（{n_unv} 格）</h2>
<p class="note">强度还没定的格。定下来以后另开数据小批改矩阵；「现在的依据」取自适用矩阵，「卡在哪」「需要什么才能定」逐格写在 handbook/unverified.toml。</p>
<div class="tw"><table><tr><th>法规</th><th>子品类</th><th>现在的依据（矩阵）</th><th>卡在哪</th><th>需要什么才能定</th></tr>{"".join(unv_rows)}</table></div>
<h2 id="notfound">查不到（{len(items)} 处，{len({x["reg_id"] for x in items})} 张卡）</h2>
<p>按层分：{e(group_line)}。按原因分：</p>
<div class="tw"><table><tr><th>原因</th><th>合计</th>{why_head}</tr>{why_rows}</table></div>
<p class="note">原因由写卡的人逐条标注（handbook/cards 里每条查不到的 why），不是程序按文字推断的。「涉及的格」是条目文字里写到的子品类编号，没写的列「没有点名具体格」。</p>
{"".join(parts)}
<h2 id="nobody">不写正文的法规卡</h2>
<ul>{no_body or "<li>没有。</li>"}</ul>"""
    toc = [("unverified", "待核实格"), ("notfound", "查不到"), ("nobody", "不写正文的法规卡")]
    return hb_frame(model, f"{HB}notfound.html", "查不到清单", with_toc(body, toc), depth=1)


def build_pages(model: dict) -> dict[str, str]:
    """path -> html for every handbook page."""
    view = model["handbook"]
    pages = {f"{HB}index.html": page_index(model), f"{HB}regs.html": page_regs(model), f"{HB}matrix.html": page_matrix(model),
             f"{HB}crosscut.html": page_crosscut(model), f"{HB}materials.html": page_materials(model),
             f"{HB}california.html": page_california(model), f"{HB}gaps.html": page_gaps(model),
             f"{HB}notfound.html": page_notfound(model)}
    for cat in view["categories"]:
        pages[cat_page(cat["code"])] = page_category(model, cat)
    for s in view["subcategories"]:
        pages[sub_page(s["id"])] = page_subcategory(model, s)
    for reg in view["regs"]:
        pages[reg["page"]] = page_reg(model, reg)
    return pages


__all__ = ["build_pages", "handbook_view", "reg_page"]
