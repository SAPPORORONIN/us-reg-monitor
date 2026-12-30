"""Convert the 101 skeleton research files into handbook/ (structure only, no fact is changed).

Usage:  python -I tools/import_handbook.py <skeleton dir> [--out handbook]

<skeleton dir> holds the research output: skeleton.md, registry.csv, matrix.csv, material-matrix.csv (and, when the
research has written it, california-list.csv). What this does:
  - category tree and material axis: read from skeleton.md section 1.1 / 1.2 (one line per item)
  - registry: one entry per row of registry.csv; the monitor-key text is kept word for word and also parsed into
    structured keys (monitor.handbook.data.parse_monitor_keys); "扩监测需要什么" is read from section 7 (gap table)
  - matrix / materials: the strength symbol is split into a strength code and markers (明 → explicit, † → boundary).
    A symbol it does not know stops the import: it is reported, never guessed. A † in the reason marks the cell as a
    boundary cell when it opens the reason or follows the 「看成分：…；」 prefix; a † anywhere else stops the import.
  - california-list.csv (if present): one entry per row, columns copied as they are (column names to English keys)
Writes taxonomy.toml, registry.json, matrix.csv, materials.csv, california.json; never touches sources.toml or
flag-acks.json. Re-running on the same input gives the same bytes.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from monitor.handbook.data import (LABEL_TO_SCOPE, LAYER_FROM_ZH, SHORT_TO_CODE, SYMBOL_TO_MARKER,  # noqa: E402
                                   SYMBOL_TO_STATUS, note_marks_boundary, parse_monitor_keys)


class ImportError_(Exception):
    pass


def read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return [{k.strip(): (v or "").strip() for k, v in row.items()} for row in csv.DictReader(fh)]


def section(md: str, heading: str) -> str:
    """Text under a markdown heading that starts with `heading`, up to the next heading of the same or higher level."""
    lines = md.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"(#+)\s+(.*)", line)
        if m and m.group(2).startswith(heading):
            level = len(m.group(1))
            out = []
            for nxt in lines[i + 1:]:
                n = re.match(r"(#+)\s", nxt)
                if n and len(n.group(1)) <= level:
                    break
                out.append(nxt)
            return "\n".join(out)
    raise ImportError_(f"skeleton.md 里找不到标题「{heading}」")


def parse_tree(md: str) -> tuple[list[dict], list[dict]]:
    cats, subs = [], []
    text = section(md, "1.1")
    for line in text.splitlines():
        if m := re.match(r"- \*\*(.+?)（([A-Z]{2})）\*\*", line):
            label, code = m.group(1), m.group(2)
            if LABEL_TO_SCOPE.get(label) is None:
                raise ImportError_(f"类目「{label}」对不上监测范围的品类")
            cats.append({"code": code, "label": label, "scope_id": LABEL_TO_SCOPE[label]})
        elif m := re.match(r"\s+- ([A-Z]{2}-\d{2}) (.+?)：(.*)", line):
            sid, name, desc = m.groups()
            if not cats or not sid.startswith(cats[-1]["code"] + "-"):
                raise ImportError_(f"子品类 {sid} 不在它的类目下")
            subs.append({"id": sid, "category": cats[-1]["code"], "name": name.strip(), "boundary": desc.strip()})
        elif line.strip().startswith("- ") and re.search(r"[A-Z]{2}-\d{2}", line):
            raise ImportError_(f"品类树里有一行读不懂：{line!r}")
    mats = []
    for line in section(md, "1.2").splitlines():
        if m := re.match(r"- (M-\d{2}) (.+)", line):
            name = m.group(2).strip()
            optional = name.endswith("（可选）")
            mats.append({"id": m.group(1), "name": name.removesuffix("（可选）").strip(), "optional": optional})
    return cats, subs, mats


def parse_gap_needs(md: str) -> dict[str, str]:
    needs = {}
    for line in section(md, "7.").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 5 and re.fullmatch(r"[A-Z]+-[A-Za-z0-9-]+", cells[0]):
            needs[cells[0]] = cells[4]
    return needs


def parse_strength(value: str, where: str) -> tuple[str, list[str]]:
    value = (value or "").strip()
    if not value or value[0] not in SHORT_TO_CODE:
        raise ImportError_(f"{where}：强度「{value}」不认识（只认 明/推/兜/材/—/待 开头）")
    markers = []
    for ch in value[1:]:
        if ch.isspace():
            continue
        if ch not in SYMBOL_TO_MARKER:
            raise ImportError_(f"{where}：强度「{value}」里的记号「{ch}」不认识，先在 monitor/handbook/data.py 的 MARKERS 里登记它的含义")
        markers.append(SYMBOL_TO_MARKER[ch])
    return SHORT_TO_CODE[value[0]], markers


def cell_row(row: dict, a: str, b: str, where: str) -> dict:
    strength, markers = parse_strength(row["strength"], where)
    note = row.get("note", "")
    # the research marks a boundary cell with † in the reason: at the start, or right after the 「看成分：…；」 prefix of a
    # composition-triggered cell. Keep the reason as written, mark the cell. A † anywhere else stops the import.
    if "†" in note and not note_marks_boundary(note):
        raise ImportError_(f"{where}：依据里的 † 不在开头，也不紧跟「看成分：…；」，导入工具认不出边界条件；"
                           "先改依据，或在 monitor/handbook/data.py 的 BOUNDARY_IN_NOTE 登记新写法。"
                           "若是正文提到 † 记号，请改写措辞")
    if note_marks_boundary(note) and "boundary" not in markers:
        markers.append("boundary")
    return {a: row[a], b: row[b], "strength": strength, "markers": " ".join(sorted(set(markers))), "note": note}


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: r[k] for k in fields})
    path.write_text(buf.getvalue(), encoding="utf-8", newline="")


def toml_str(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "handbook"))
    args = ap.parse_args(argv)
    src, out = Path(args.src), Path(args.out)
    md = (src / "skeleton.md").read_text(encoding="utf-8")
    cats, subs, mats = parse_tree(md)
    needs = parse_gap_needs(md)

    reg_cols = ["id", "名称", "引用", "机构", "层级", "层", "监测编号", "监测状态", "核心义务", "官方链接", "其他官方链接", "证据",
                "深度手册", "州成员", "明推兜子品类数", "材子品类数", "待核实子品类数", "品类标签"]
    regs = []
    for row in read_csv(src / "registry.csv"):
        rid = row["id"]
        if sorted(row) != sorted(reg_cols):
            raise ImportError_(f"registry.csv 的列和预期不同：多了 {sorted(set(row) - set(reg_cols))}，少了 {sorted(set(reg_cols) - set(row))}")
        status = SYMBOL_TO_STATUS.get(row["监测状态"])
        layer = LAYER_FROM_ZH.get(row["层"])
        if status is None or layer is None:
            raise ImportError_(f"{rid}：监测状态「{row['监测状态']}」或层「{row['层']}」不认识")
        # 「无现行适用」：法规现在不适用任何子品类（例如已被撤销的规则），品类标签为空
        tags = [] if row["品类标签"] == "无现行适用" else [t for t in re.split(r"[/、]", row["品类标签"]) if t]
        if any(t not in LABEL_TO_SCOPE for t in tags):
            raise ImportError_(f"{rid}：品类标签「{row['品类标签']}」对不上四个类目")
        regs.append({
            "id": rid, "name": row["名称"], "citation": row["引用"], "agency": row["机构"], "level": row["层级"],
            "layer": layer, "monitor_key_text": row["监测编号"], "monitor_keys": parse_monitor_keys(row["监测编号"]),
            "monitor_status": status, "monitor_gap_need": needs.get(rid, "") if status != "in_scope" else "",
            "core_obligation": row["核心义务"], "official_url": row["官方链接"],
            "other_official_urls": row["其他官方链接"].split(), "evidence": row["证据"],
            "deep_handbook": row["深度手册"], "state_members": row["州成员"],
            "subcat_counts": {"applies": int(row["明推兜子品类数"]), "material_trigger": int(row["材子品类数"]),
                              "unverified": int(row["待核实子品类数"])},
            "category_tags": sorted({LABEL_TO_SCOPE[t] for t in tags}, key=list(LABEL_TO_SCOPE.values()).index),
        })
    missing_need = [r["id"] for r in regs if r["monitor_status"] != "in_scope" and not r["monitor_gap_need"]]
    if missing_need:
        raise ImportError_(f"缺口表（第 7 节）里没有这些法规的「扩监测需要什么」：{missing_need}")

    matrix = [cell_row(r, "reg_id", "subcat_id", f"matrix {r['reg_id']} × {r['subcat_id']}") for r in read_csv(src / "matrix.csv")]
    mlinks = [cell_row(r, "material_id", "reg_id", f"material {r['material_id']} × {r['reg_id']}")
              for r in read_csv(src / "material-matrix.csv")]
    california = None
    if (src / "california-list.csv").exists():
        cols = {"id": "id", "名称": "name", "引用": "citation", "涉及子品类（参考）": "subcategories_ref",
                "状态与关键日期": "status_dates", "核实": "verification", "在骨架中的位置": "placement"}
        laws = []
        for row in read_csv(src / "california-list.csv"):
            unknown = set(row) - set(cols)
            if unknown:
                raise ImportError_(f"california-list.csv 有不认识的列：{sorted(unknown)}")
            laws.append({cols[k]: v for k, v in row.items()})
        california = {"laws": laws}

    out.mkdir(parents=True, exist_ok=True)
    lines = ["# 101 手册品类树：由 tools/import_handbook.py 从骨架 skeleton.md 第 1.1、1.2 节转换，不手改事实。",
             "# 子品类按法规适用边界（年龄、用途、材料）划分，不按零售货架划分。", ""]
    for c in cats:
        lines += ["[[categories]]", f"code = {toml_str(c['code'])}", f"label = {toml_str(c['label'])}",
                  f"scope_id = {toml_str(c['scope_id'])}", ""]
    for s in subs:
        lines += ["[[subcategories]]", f"id = {toml_str(s['id'])}", f"category = {toml_str(s['category'])}",
                  f"name = {toml_str(s['name'])}", f"boundary = {toml_str(s['boundary'])}", ""]
    for m in mats:
        lines += ["[[materials]]", f"id = {toml_str(m['id'])}", f"name = {toml_str(m['name'])}",
                  f"optional = {'true' if m['optional'] else 'false'}", ""]
    (out / "taxonomy.toml").write_text("\n".join(lines), encoding="utf-8")
    (out / "registry.json").write_text(json.dumps(regs, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    write_csv(out / "matrix.csv", ["reg_id", "subcat_id", "strength", "markers", "note"], matrix)
    write_csv(out / "materials.csv", ["material_id", "reg_id", "strength", "markers", "note"], mlinks)
    if california is not None:
        (out / "california.json").write_text(json.dumps(california, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    import hashlib
    for name in ("skeleton.md", "registry.csv", "matrix.csv", "material-matrix.csv", "california-list.csv"):
        if (src / name).exists():
            print(f"输入 {name} sha256 {hashlib.sha256((src / name).read_bytes()).hexdigest()}（写进 handbook/sources.toml 的 source_files）")
    print(f"类目 {len(cats)}、子品类 {len(subs)}、材料 {len(mats)}、法规 {len(regs)}、矩阵 {len(matrix)} 格、"
          f"材料关联 {len(mlinks)}、加州清单 {len(california['laws']) if california else '（无 california.csv，未写）'}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ImportError_ as exc:
        print(f"导入停止：{exc}", file=sys.stderr)
        sys.exit(1)
