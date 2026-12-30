"""Validate handbook/ (run by `python -m monitor check-config` and by the tests, so CI checks it on every push).

Checks (each problem is one line, in Chinese, naming the file and the entry):
  1. schema/handbook.schema.json, entry by entry (small stdlib validator)
  2. ids unique (regulations, subcategories, materials, California list); subcategories sit under a known category
  3. matrix: every cell names an existing regulation and subcategory; values legal (four strengths, plus 材 and 待,
     which are not strengths); no duplicate cell; complete (regulations x subcategories, each row and column full)
  4. registry <-> matrix both ways: subcat_counts (明推兜 / 材 / 待核实) equal the matrix cells of each kind,
     category_tags equals the categories of the cells that are not 不适用
  5. a 待核实 cell, a boundary (†) cell, an applying cell and a 材 cell must say why (note); a reason that carries a boundary
     condition (†) must have the boundary marker, and a † must sit where the import tool reads it (start of the reason or
     right after 「看成分：…；」), in matrix.csv and materials.csv alike; a material-layer regulation must be triggered by some
     material in materials.csv
  6. monitor keys: format per kind; stored keys equal the parse of the stored key text
  7. monitor status against scope/categories.toml: 已在监测 needs at least one key the monitor watches (CFR part,
     docket or FR list); the other two must have none; every CFR part the monitor watches belongs to an 已在监测
     regulation; a key marked （弱匹配） must be weak in the scope and the other way round; 只缺配置 / 没有来源 need
     the gap table's "what it takes"
  8. official links: https and a host in handbook/sources.toml official_hosts (only .gov hosts there)
  9. deep handbook references (registry and "→X手册" in cell reasons) name a handbook listed in sources.toml
 10. flag acks name an existing regulation, a legal stage and a batch
 11. card bodies (handbook/cards/<REG>.toml, step 2): one file per regulation, named after it; every scope, obligation,
     point, status and pending item cites sources that exist in the card's source register, and every registered source
     is cited; source links https on a host in official_hosts; applicability kept apart by strength and consistent with
     the matrix (each listed subcategory has exactly that strength in matrix.csv, no subcategory twice, every 明 / 推 /
     兜 / 材 / 待 cell of the regulation covered); 「不存在」 never written (what was not found says 「查不到」 and what is
     needed); 「拟议」 only under pending / not_found (a proposal is never written as a current requirement); points or
     points_none (why there is nothing to test, certify or label)
 12. category page bodies (handbook/categories/<CAT>.toml, step 2): one file per category, named after it; one quick-
     reference item for every subcategory of that category and none for another category's; every item cites sources
     in the page's register and every registered source is cited; links https on a host in official_hosts;
     misclassification items name existing subcategories and regulations; the same wording rules as cards (no
     「不存在」, no 「拟议」: the page describes current law). Strengths are not written here: the page takes them
     from the matrix
 13. closing batch (2026-12-30): handbook/unverified.toml has exactly one entry for every 待核实 cell of matrix.csv and
     none for any other cell, each citing sources registered on that regulation's card; every regulation either has a
     card body or is listed in sources.toml [[no_body]] with the reason (and a listed one has no card); every not_found
     item on a card carries why (schema enum), so the 查不到清单 page can group them
"""
from __future__ import annotations

import json
import re
import urllib.parse
from collections import Counter
from pathlib import Path

from ..config import ROOT, Scope, load_scope
from .data import (APPLIES, CATEGORIES, CELL_VALUES, KEY_PATTERNS, MATERIAL_TRIGGER, UNVERIFIED, Handbook,
                   load_handbook, note_marks_boundary, parse_monitor_keys)

SCHEMA_PATH = ROOT / "schema" / "handbook.schema.json"
TYPES = {"string": str, "array": list, "object": dict, "boolean": bool, "integer": int, "null": type(None)}
DEEP_REF = re.compile(r"→\s*([^：；，。、\s（）()]+手册)")


def check_schema(obj, spec: dict, defs: dict, where: str) -> list[str]:
    if "$ref" in spec:
        spec = defs[spec["$ref"].rsplit("/", 1)[1]]
    errs = []
    t = spec.get("type")
    if t:
        ok = isinstance(obj, TYPES[t]) and not (t in ("integer",) and isinstance(obj, bool))
        if not ok:
            return [f"{where}：应为 {t}，实为 {type(obj).__name__}"]
    if "enum" in spec and obj not in spec["enum"]:
        errs.append(f"{where}：{obj!r} 不在允许值 {spec['enum']} 里")
    if isinstance(obj, str):
        if "pattern" in spec and not re.search(spec["pattern"], obj):
            errs.append(f"{where}：{obj!r} 格式不对（应匹配 {spec['pattern']}）")
        if len(obj) < spec.get("minLength", 0):
            errs.append(f"{where}：不能为空")
        if "maxLength" in spec and len(obj) > spec["maxLength"]:
            errs.append(f"{where}：超过 {spec['maxLength']} 字（101 只写要点，不抄原文）")
    if isinstance(obj, list):
        if len(obj) < spec.get("minItems", 0):
            errs.append(f"{where}：至少要 {spec['minItems']} 项")
        if "items" in spec:
            for i, item in enumerate(obj):
                errs += check_schema(item, spec["items"], defs, f"{where}[{i}]")
    if isinstance(obj, dict):
        errs += [f"{where}：缺字段 {k}" for k in spec.get("required", []) if k not in obj]
        props = spec.get("properties", {})
        if spec.get("additionalProperties") is False:
            errs += [f"{where}：多了未定义的字段 {k}" for k in obj if k not in props]
        for k, sub in props.items():
            if k in obj:
                errs += check_schema(obj[k], sub, defs, f"{where}.{k}")
    return errs


def _key_format(k: dict) -> str | None:
    kind, P = k.get("kind"), KEY_PATTERNS
    full = lambda pat, v: isinstance(v, str) and re.fullmatch(pat, v)
    if kind == "usc":
        ok = full(P["usc_title"], str(k.get("title"))) and full(P["usc_section"], k.get("section"))
    elif kind == "cfr":
        ok = isinstance(k.get("title"), int) and full(P["cfr_part"], k.get("part"))
        if ok and k.get("section"):
            ok = full(P["cfr_section"], k["section"]) and k["section"].split(".", 1)[0] == k["part"]
    elif kind == "docket":
        ok = full(P["docket"], k.get("id"))
    elif kind == "fr_doc":
        ok = full(P["fr_doc"], k.get("id"))
    elif kind == "fr_list":
        ok = full(P["fr_list"], k.get("id"))
    elif kind == "public_law":
        ok = full(P["public_law"], k.get("id"))
    elif kind == "text":
        ok = bool(k.get("text"))
    else:
        ok = False
    return None if ok else f"监测编号格式不对：{json.dumps(k, ensure_ascii=False)}"


def host_allowed(url: str, hosts: list[str]) -> bool:
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    host = (p.hostname or "").lower()
    if p.scheme != "https" or p.username or p.password or p.port:
        return False
    return any(host == h or host.endswith("." + h) for h in hosts)


def validate(hb: Handbook | None = None, scope: Scope | None = None) -> list[str]:
    hb = hb or load_handbook()
    scope = scope or load_scope()
    defs = json.loads(Path(SCHEMA_PATH).read_text(encoding="utf-8"))["$defs"]
    P: list[str] = []

    # 1. schema
    for i, c in enumerate(hb.categories):
        P += check_schema(c, defs["category"], defs, f"taxonomy.toml categories[{i}]")
    for s in hb.subcategories:
        P += check_schema(s, defs["subcategory"], defs, f"taxonomy.toml {s.get('id')}")
    for m in hb.materials:
        P += check_schema(m, defs["material"], defs, f"taxonomy.toml {m.get('id')}")
    for r in hb.regs:
        P += check_schema(r, defs["regulation"], defs, f"registry.json {r.get('id')}")
    for c in hb.matrix:
        P += check_schema(c, defs["matrix_cell"], defs, f"matrix.csv {c.get('reg_id')} × {c.get('subcat_id')}")
    for c in hb.material_links:
        P += check_schema(c, defs["material_link"], defs, f"materials.csv {c.get('material_id')} × {c.get('reg_id')}")
    for law in hb.california.get("laws", []):
        P += check_schema(law, defs["california_law"], defs, f"california.json {law.get('id')}")
    if not isinstance(hb.acks, list):
        P.append("flag-acks.json：应为数组")
    else:
        for i, a in enumerate(hb.acks):
            P += check_schema(a, defs["flag_ack"], defs, f"flag-acks.json[{i}]")
    for key, card in hb.cards.items():
        P += check_schema(card, defs["card"], defs, f"cards/{hb.card_files.get(key, key)}")
    for key, page in hb.category_pages.items():
        P += check_schema(page, defs["category_page"], defs, f"categories/{hb.category_page_files.get(key, key)}")
    for i, u in enumerate(hb.unverified):
        P += check_schema(u, defs["unverified_cell"], defs, f"unverified.toml cells[{i}]")
    for i, nb in enumerate(hb.sources.get("no_body", [])):
        P += check_schema(nb, defs["no_body"], defs, f"sources.toml no_body[{i}]")
    if P:
        return P  # the rest assumes well-formed entries

    # 2. ids
    for name, items, key in (("法规", hb.regs, "id"), ("子品类", hb.subcategories, "id"), ("材料", hb.materials, "id"),
                             ("加州清单", hb.california.get("laws", []), "id"), ("类目", hb.categories, "code")):
        for v, n in Counter(x[key] for x in items).items():
            if n > 1:
                P.append(f"{name} id 重复：{v}（{n} 次）")
    codes = {c["code"] for c in hb.categories}
    if codes != set(CATEGORIES):
        P.append(f"taxonomy.toml 类目应为 {sorted(CATEGORIES)}，实为 {sorted(codes)}")
    for c in hb.categories:
        if CATEGORIES.get(c["code"]) != c["scope_id"]:
            P.append(f"taxonomy.toml 类目 {c['code']} 的 scope_id 应为 {CATEGORIES.get(c['code'])}")
    for s in hb.subcategories:
        if not s["id"].startswith(s["category"] + "-"):
            P.append(f"子品类 {s['id']} 不在它的类目 {s['category']} 下")
    for code in codes:
        if not any(s["category"] == code for s in hb.subcategories):
            P.append(f"类目 {code} 下没有子品类")

    regs, subs = hb.reg_by_id, hb.sub_by_id
    # 3. matrix
    seen = Counter((c["reg_id"], c["subcat_id"]) for c in hb.matrix)
    P += [f"matrix.csv 重复格：{r} × {s}（{n} 次）" for (r, s), n in seen.items() if n > 1]
    P += sorted({f"matrix.csv 引用了不存在的法规 {c['reg_id']}" for c in hb.matrix if c["reg_id"] not in regs})
    P += sorted({f"matrix.csv 引用了不存在的子品类 {c['subcat_id']}" for c in hb.matrix if c["subcat_id"] not in subs})
    expected = len(regs) * len(subs)
    if len(hb.matrix) != expected:
        P.append(f"matrix.csv 应有 {len(regs)} × {len(subs)} = {expected} 格，实有 {len(hb.matrix)} 格")
    per_reg, per_sub = Counter(c["reg_id"] for c in hb.matrix), Counter(c["subcat_id"] for c in hb.matrix)
    P += [f"法规 {r} 在矩阵里有 {per_reg.get(r, 0)} 格，应为 {len(subs)}" for r in regs if per_reg.get(r, 0) != len(subs)]
    P += [f"子品类 {s} 在矩阵里有 {per_sub.get(s, 0)} 格，应为 {len(regs)}" for s in subs if per_sub.get(s, 0) != len(regs)]
    assert set(CELL_VALUES) >= {c["strength"] for c in hb.matrix}  # schema enum already enforced

    # 4. registry <-> matrix
    cat_of = {s["id"]: CATEGORIES[s["category"]] for s in hb.subcategories}
    order = list(CATEGORIES.values())
    for rid, reg in regs.items():
        cells = [c for c in hb.matrix if c["reg_id"] == rid and c["subcat_id"] in subs]
        got = {"applies": sum(1 for c in cells if c["strength"] in APPLIES),
               "material_trigger": sum(1 for c in cells if c["strength"] == MATERIAL_TRIGGER),
               "unverified": sum(1 for c in cells if c["strength"] == UNVERIFIED)}
        for key, label in (("applies", "明推兜"), ("material_trigger", "材"), ("unverified", "待核实")):
            if reg["subcat_counts"][key] != got[key]:
                P.append(f"{rid}：registry 写{label}子品类 {reg['subcat_counts'][key]} 个，矩阵实为 {got[key]} 个")
        not_na = [c for c in cells if c["strength"] != "not_applicable"]
        tags = sorted({cat_of[c["subcat_id"]] for c in not_na}, key=order.index)
        if reg["category_tags"] != tags:
            P.append(f"{rid}：registry 品类标签 {reg['category_tags']} 与矩阵（不是「不适用」的格）{tags} 不一致")

    # 5. reasons, material triggers
    linked_regs = {m["reg_id"] for m in hb.material_links}
    for c in hb.matrix:
        where = f"matrix.csv {c['reg_id']} × {c['subcat_id']}"
        if c["strength"] == UNVERIFIED and not c["note"].strip():
            P.append(f"{where}：待核实的格必须写缺什么原文")
        if "boundary" in c["markers"] and not c["note"].strip():
            P.append(f"{where}：边界格（†）必须写条件")
        if c["strength"] in APPLIES + (MATERIAL_TRIGGER,) and not c["note"].strip():
            P.append(f"{where}：适用的格和「材」格必须写依据")
    for c, where in ([(c, f"matrix.csv {c['reg_id']} × {c['subcat_id']}") for c in hb.matrix]
                     + [(m, f"materials.csv {m['material_id']} × {m['reg_id']}") for m in hb.material_links]):
        if "†" in c["note"] and not note_marks_boundary(c["note"]):
            P.append(f"{where}：依据里的 † 不在开头，也不紧跟「看成分：…；」，导入工具认不出边界条件")
        elif note_marks_boundary(c["note"]) and "boundary" not in c["markers"]:
            P.append(f"{where}：依据写了边界条件（†），但格子没有边界记号（导入时漏标）")
    for r in hb.regs:
        if r["layer"] == "material" and r["id"] not in linked_regs:
            P.append(f"{r['id']}：材料层法规，但 materials.csv 没有任何材料触发它")
    mats = {m["id"] for m in hb.materials}
    P += sorted({f"materials.csv 引用了不存在的材料 {m['material_id']}" for m in hb.material_links if m["material_id"] not in mats})
    P += sorted({f"materials.csv 引用了不存在的法规 {m['reg_id']}" for m in hb.material_links if m["reg_id"] not in regs})
    P += [f"materials.csv 重复：{a} × {b}" for (a, b), n in Counter((m["material_id"], m["reg_id"]) for m in hb.material_links).items() if n > 1]

    # 6. monitor keys
    for r in hb.regs:
        for k in r["monitor_keys"]:
            err = _key_format(k)
            if err:
                P.append(f"{r['id']}：{err}")
        if parse_monitor_keys(r["monitor_key_text"]) != r["monitor_keys"]:
            P.append(f"{r['id']}：monitor_keys 与 monitor_key_text 的解析结果不一致（改了一处没改另一处）")

    # 7. monitor status vs scope
    watched = {key: entries for key, entries in scope.cfr_index().items()}
    weak_parts = {key for key, entries in watched.items() if all(e.match == "weak" for e in entries)}
    dockets = set(scope.watch_dockets)
    lists = {w.id for w in scope.fr_lists}
    covered: set[tuple[int, str]] = set()
    for r in hb.regs:
        in_scope_keys = []
        for k in r["monitor_keys"]:
            if k["kind"] == "cfr":
                part = (k["title"], str(k["part"]))
                if part in watched:
                    in_scope_keys.append(k)
                    if bool(k.get("weak")) != (part in weak_parts):
                        P.append(f"{r['id']}：{k['title']} CFR {k['part']} 在监测配置里是"
                                 f"{'宽口径（weak）' if part in weak_parts else '强口径'}，监测编号"
                                 f"{'没' if part in weak_parts else '却'}标「（弱匹配）」")
            elif (k["kind"] == "docket" and k["id"] in dockets) or (k["kind"] == "fr_list" and k["id"] in lists):
                in_scope_keys.append(k)
            elif k["kind"] == "fr_list":
                P.append(f"{r['id']}：FR 清单 {k['id']} 不在 scope/categories.toml 的 watch.fr_lists 里")
        if r["monitor_status"] == "in_scope":
            if not in_scope_keys:
                P.append(f"{r['id']}：监测状态写「已在监测」，但没有一个监测编号在 scope/categories.toml 里")
            covered |= {(k["title"], str(k["part"])) for k in in_scope_keys if k["kind"] == "cfr"}
        elif in_scope_keys:
            P.append(f"{r['id']}：监测状态写「{'来源已接，只缺配置' if r['monitor_status'] == 'config_only' else '没有来源'}」，"
                     f"但监测配置已经在看 {', '.join(_label(k) for k in in_scope_keys)}")
        if r["monitor_status"] != "in_scope" and not r["monitor_gap_need"].strip():
            P.append(f"{r['id']}：不在监测范围，缺「扩监测需要什么」（缺口表）")
        if r["monitor_status"] == "in_scope" and r["monitor_gap_need"].strip():
            P.append(f"{r['id']}：已在监测，不应有「扩监测需要什么」")
    for t, p in sorted(set(watched) - covered):
        P.append(f"监测配置里的 {t} CFR {p} 没有对应的「已在监测」法规（101 漏了它，或监测状态写错）")

    # 8. official links
    hosts = hb.official_hosts()
    for h in hosts:
        if not (h.endswith(".gov") or h == "gov"):
            P.append(f"sources.toml official_hosts 只收 .gov 政府网站：{h}")
    for r in hb.regs:
        for url in [r["official_url"]] + r["other_official_urls"]:
            if not host_allowed(url, hosts):
                P.append(f"{r['id']}：官方链接 {url} 不是 https 或主机不在 sources.toml 的 official_hosts 里")

    # 9. deep handbooks
    deep = hb.deep_handbooks()
    for d in deep.values():
        if not re.fullmatch(r"https://github\.com/SAPPORORONIN/[A-Za-z0-9._-]+", d.get("url", "")):
            P.append(f"sources.toml 深度手册 {d.get('id')} 的网址只允许本人的 GitHub 仓库：{d.get('url')}")
    for r in hb.regs:
        if r["deep_handbook"] and r["deep_handbook"] not in deep:
            P.append(f"{r['id']}：深度手册「{r['deep_handbook']}」不在 sources.toml 的 deep_handbooks 里")
    for c in hb.matrix:
        for ref in DEEP_REF.findall(c["note"]):
            if ref not in deep:
                P.append(f"matrix.csv {c['reg_id']} × {c['subcat_id']}：引用的「{ref}」不在 sources.toml 的 deep_handbooks 里")

    # 10. acks
    for i, a in enumerate(hb.acks):
        if a["reg_id"] not in regs:
            P.append(f"flag-acks.json[{i}]：法规 {a['reg_id']} 不存在")

    # 11. card bodies
    P += check_cards(hb, hosts)
    # 12. category page bodies
    P += check_category_pages(hb, hosts)
    # 13. closing batch: 待核实 cells explained one by one, every regulation filled or listed as no-body
    P += check_closing(hb)
    return P


def check_closing(hb: Handbook) -> list[str]:
    P: list[str] = []
    unv_cells = {(c["reg_id"], c["subcat_id"]) for c in hb.matrix if c["strength"] == UNVERIFIED}
    seen: Counter = Counter()
    for i, u in enumerate(hb.unverified):
        where = f"unverified.toml cells[{i}] {u['reg_id']} × {u['subcat_id']}"
        key = (u["reg_id"], u["subcat_id"])
        seen[key] += 1
        if key not in unv_cells:
            P.append(f"{where}：矩阵里这一格不是「待核实」（定下来以后要删掉这一条）")
        card = hb.cards.get(u["reg_id"])
        ids = {s["id"] for s in card["sources"]} if card else set()
        for sid in u["sources"]:
            if sid not in ids:
                P.append(f"{where}：引用的来源 {sid} 不在 cards/{u['reg_id']}.toml 的来源登记里")
        for w in ("blocked_on", "need"):
            for word, why in FORBIDDEN_WORDS:
                if word in u[w]:
                    P.append(f"{where} {w}：出现「{word}」：{why}")
    P += [f"unverified.toml：{r} × {s} 写了 {n} 条，只应一条" for (r, s), n in seen.items() if n > 1]
    P += [f"unverified.toml：矩阵里 {r} × {s} 是「待核实」，没有写卡在哪、需要什么才能定" for r, s in sorted(unv_cells - set(seen))]
    listed = {}
    for nb in hb.sources.get("no_body", []):
        if nb["id"] in listed:
            P.append(f"sources.toml no_body：{nb['id']} 重复")
        listed[nb["id"]] = nb
        if nb["id"] not in hb.reg_by_id:
            P.append(f"sources.toml no_body：法规 {nb['id']} 不在 registry.json 里")
        elif nb["id"] in hb.cards:
            P.append(f"sources.toml no_body：{nb['id']} 已有卡片正文，不应再列为不写正文")
        for word, why in FORBIDDEN_WORDS:
            if word in nb["why"]:
                P.append(f"sources.toml no_body {nb['id']}：出现「{word}」：{why}")
    for r in hb.regs:
        if r["id"] not in hb.cards and r["id"] not in listed:
            P.append(f"{r['id']}：没有卡片正文，也没有列进 sources.toml 的 no_body（填卡已全部完成，没有正文的卡要写明为什么）")
    return P


FORBIDDEN_WORDS = (("不存在", "查不到的写「查不到」或「待核实」，不写「不存在」"),)
PROPOSAL_WORDS = ("拟议", "提议中")


def card_texts(card: dict):
    """(where, text) for every text a card shows."""
    yield "status", card["status"]["text"]
    for sec in ("scope", "obligations", "points", "pending"):
        for i, item in enumerate(card.get(sec, [])):
            yield f"{sec}[{i}]", item["text"]
    if card.get("points_none"):
        yield "points_none", card["points_none"]
    for i, nf in enumerate(card.get("not_found", [])):
        yield f"not_found[{i}].what", nf["what"]
        yield f"not_found[{i}].need", nf["need"]
    for src in card["sources"]:
        yield f"sources {src['id']}", src["title"] + " " + src.get("note", "")


def check_cards(hb: Handbook, hosts: list[str]) -> list[str]:
    P: list[str] = []
    cells = {(c["reg_id"], c["subcat_id"]): c["strength"] for c in hb.matrix}
    for key, card in hb.cards.items():
        fname = hb.card_files.get(key, key)
        where = f"cards/{fname}"
        rid = card["reg_id"]
        if "#" in key:
            P.append(f"{where}：法规 {rid} 已有另一个卡片文件")
            continue
        if rid not in hb.reg_by_id:
            P.append(f"{where}：法规 {rid} 不在 registry.json 里")
            continue
        if fname != f"{rid}.toml":
            P.append(f"{where}：文件名应为 {rid}.toml")
        # sources: ids unique, links on the whitelist, each one cited
        ids = [s["id"] for s in card["sources"]]
        for v, n in Counter(ids).items():
            if n > 1:
                P.append(f"{where}：来源编号 {v} 重复")
        for src in card["sources"]:
            if not host_allowed(src["url"], hosts):
                P.append(f"{where} 来源 {src['id']}：链接 {src['url']} 不是 https 或主机不在 sources.toml 的 official_hosts 里")
        cited: set[str] = set()
        items = [("status", card["status"])] + [(f"{sec}[{i}]", it) for sec in ("scope", "obligations", "points", "pending")
                                                 for i, it in enumerate(card.get(sec, []))]
        for w, it in items:
            for sid in it["sources"]:
                cited.add(sid)
                if sid not in ids:
                    P.append(f"{where} {w}：引用的来源 {sid} 不在本卡来源登记里")
        for sid in ids:
            if sid not in cited:
                P.append(f"{where}：来源 {sid} 登记了但没有被任何一条引用")
        # applicability: one strength per item, consistent with the matrix, complete
        seen: dict[str, int] = {}
        for i, it in enumerate(card["scope"]):
            for sid in it["subcats"]:
                if sid not in hb.sub_by_id:
                    P.append(f"{where} scope[{i}]：子品类 {sid} 不存在")
                    continue
                if sid in seen:
                    P.append(f"{where} scope[{i}]：子品类 {sid} 已在 scope[{seen[sid]}] 里（一个子品类只归一档）")
                seen[sid] = i
                m = cells.get((rid, sid))
                if m != it["strength"]:
                    P.append(f"{where} scope[{i}]：{sid} 写成 {it['strength']}，矩阵里是 {m}（卡片不改矩阵强度，"
                             "明文、推定、兜底、材、待分开写）")
        for (r, sid), m in cells.items():
            if r == rid and m != "not_applicable" and sid not in seen:
                P.append(f"{where}：{sid} 在矩阵里是 {m}，卡片的适用范围没有写到")
        if not card.get("points") and not card.get("points_none"):
            P.append(f"{where}：没有检测、认证、标签要点，也没有写 points_none 说明为什么没有")
        # wording
        for w, text in card_texts(card):
            for word, why in FORBIDDEN_WORDS:
                if word in text:
                    P.append(f"{where} {w}：出现「{word}」：{why}")
            if w.split("[")[0] not in ("pending", "not_found") and not w.startswith("sources"):
                for word in PROPOSAL_WORDS:
                    if word in text:
                        P.append(f"{where} {w}：出现「{word}」：拟议内容只写在 pending（拟议中、待生效）或 not_found 里，"
                                 "不写进正文当现行要求")
    return P


def _check_sources(where: str, sources: list[dict], items: list[tuple[str, dict]], hosts: list[str]) -> list[str]:
    """Source ids unique, links on the whitelist, every item cites registered sources, every source cited."""
    P: list[str] = []
    ids = [s["id"] for s in sources]
    for v, n in Counter(ids).items():
        if n > 1:
            P.append(f"{where}：来源编号 {v} 重复")
    for src in sources:
        if not host_allowed(src["url"], hosts):
            P.append(f"{where} 来源 {src['id']}：链接 {src['url']} 不是 https 或主机不在 sources.toml 的 official_hosts 里")
    cited: set[str] = set()
    for w, it in items:
        for sid in it["sources"]:
            cited.add(sid)
            if sid not in ids:
                P.append(f"{where} {w}：引用的来源 {sid} 不在本页来源登记里")
    for sid in ids:
        if sid not in cited:
            P.append(f"{where}：来源 {sid} 登记了但没有被任何一条引用")
    return P


def check_category_pages(hb: Handbook, hosts: list[str]) -> list[str]:
    P: list[str] = []
    codes = {c["code"] for c in hb.categories}
    for key, page in hb.category_pages.items():
        fname = hb.category_page_files.get(key, key)
        where = f"categories/{fname}"
        code = page["category"]
        if "#" in key:
            P.append(f"{where}：类目 {code} 已有另一个类目页文件")
            continue
        if code not in codes:
            P.append(f"{where}：类目 {code} 不在 taxonomy.toml 里")
            continue
        if fname != f"{code}.toml":
            P.append(f"{where}：文件名应为 {code}.toml")
        items = ([(f"quickref[{i}]", it) for i, it in enumerate(page["quickref"])]
                 + [(f"misclass[{i}]", it) for i, it in enumerate(page["misclass"])])
        P += _check_sources(where, page["sources"], items, hosts)
        # quick reference: exactly one item per subcategory of this category
        own = [s["id"] for s in hb.subcategories if s["category"] == code]
        seen: dict[str, int] = {}
        for i, it in enumerate(page["quickref"]):
            sid = it["subcat"]
            if sid not in hb.sub_by_id:
                P.append(f"{where} quickref[{i}]：子品类 {sid} 不存在")
            elif hb.sub_by_id[sid]["category"] != code:
                P.append(f"{where} quickref[{i}]：子品类 {sid} 不属于类目 {code}")
            elif sid in seen:
                P.append(f"{where} quickref[{i}]：子品类 {sid} 已在 quickref[{seen[sid]}] 里（每个子品类一条速查）")
            seen[sid] = i
        for sid in own:
            if sid not in seen:
                P.append(f"{where}：子品类 {sid} 没有速查要点")
        for i, it in enumerate(page["misclass"]):
            for sid in it["subcats"]:
                if sid not in hb.sub_by_id:
                    P.append(f"{where} misclass[{i}]：子品类 {sid} 不存在")
            for rid in it["regs"]:
                if rid not in hb.reg_by_id:
                    P.append(f"{where} misclass[{i}]：法规 {rid} 不在 registry.json 里")
        # wording
        texts = ([(w, it["text"]) for w, it in items] + [(f"misclass[{i}].title", it["title"])
                                                         for i, it in enumerate(page["misclass"])]
                 + [(f"sources {s['id']}", s["title"] + " " + s.get("note", "")) for s in page["sources"]])
        for w, text in texts:
            for word, why in FORBIDDEN_WORDS:
                if word in text:
                    P.append(f"{where} {w}：出现「{word}」：{why}")
            if not w.startswith("sources"):
                for word in PROPOSAL_WORDS:
                    if word in text:
                        P.append(f"{where} {w}：出现「{word}」：类目页只写现行要求，拟议中的变化写在对应法规卡的 pending 里")
    return P


def _label(k: dict) -> str:
    from .data import key_label
    return key_label(k)


def stats(hb: Handbook) -> dict:
    """Counts shown on the pages and in the decisions log."""
    return {
        "regulations": len(hb.regs), "subcategories": len(hb.subcategories), "materials": len(hb.materials),
        "cells": len(hb.matrix), "cell_values": dict(sorted(Counter(c["strength"] for c in hb.matrix).items())),
        "boundary_cells": sum(1 for c in hb.matrix if "boundary" in c["markers"]),
        "monitor_status": dict(sorted(Counter(r["monitor_status"] for r in hb.regs).items())),
        "layers": dict(sorted(Counter(r["layer"] for r in hb.regs).items())),
        "material_links": len(hb.material_links), "california": len(hb.california.get("laws", [])),
    }
