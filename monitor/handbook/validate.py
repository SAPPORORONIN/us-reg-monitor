"""Validate handbook/ (run by `python -m monitor check-config` and by the tests, so CI checks it on every push).

Checks (each problem is one line, in Chinese, naming the file and the entry):
  1. schema/handbook.schema.json, entry by entry (small stdlib validator)
  2. ids unique (regulations, subcategories, materials, California list); subcategories sit under a known category
  3. matrix: every cell names an existing regulation and subcategory; values legal (four strengths, plus 材 and 待,
     which are not strengths); no duplicate cell; complete (regulations x subcategories, each row and column full)
  4. registry <-> matrix both ways: subcat_counts (明推兜 / 材 / 待核实) equal the matrix cells of each kind,
     category_tags equals the categories of the cells that are not 不适用
  5. a 待核实 cell, a boundary (†) cell, an applying cell and a 材 cell must say why (note); a material-layer regulation must be
     triggered by some material in materials.csv
  6. monitor keys: format per kind; stored keys equal the parse of the stored key text
  7. monitor status against scope/categories.toml: 已在监测 needs at least one key the monitor watches (CFR part,
     docket or FR list); the other two must have none; every CFR part the monitor watches belongs to an 已在监测
     regulation; a key marked （弱匹配） must be weak in the scope and the other way round; 只缺配置 / 没有来源 need
     the gap table's "what it takes"
  8. official links: https and a host in handbook/sources.toml official_hosts (only .gov hosts there)
  9. deep handbook references (registry and "→X手册" in cell reasons) name a handbook listed in sources.toml
 10. flag acks name an existing regulation, a legal stage and a batch
"""
from __future__ import annotations

import json
import re
import urllib.parse
from collections import Counter
from pathlib import Path

from ..config import ROOT, Scope, load_scope
from .data import (APPLIES, CATEGORIES, CELL_VALUES, KEY_PATTERNS, MATERIAL_TRIGGER, UNVERIFIED, Handbook,
                   load_handbook, parse_monitor_keys)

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
