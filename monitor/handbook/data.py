"""Load the 101 handbook from handbook/ and parse monitor keys.

Files (all in handbook/, the only source for the handbook pages):
  taxonomy.toml     4 categories, their subcategories (split by applicability boundaries) and the material axis
  registry.json     one entry per regulation (name, citation, agency, level, layer, monitor keys and status, ...)
  matrix.csv        one row per regulation x subcategory: strength + markers + the reason
  materials.csv     material/construction triggers: material x regulation
  california.json   California single-state laws: listed with their status, not in the matrix (JAX 2026-12-25)
  flag-acks.json    monitor flags cleared by a reviewed rewrite batch (empty until step 2)
  sources.toml      provenance, official link hosts allowed on handbook pages, deep handbook links
  cards/<REG>.toml  card bodies (step 2), one file per regulation, filled batch by batch: applicability and boundary
                    conditions per strength (明 / 推 / 兜 / 材 / 待 kept apart, consistent with the matrix), core
                    obligations, testing / certification / labeling points, current status, pending changes (never
                    written as current law), what could not be found, and the source register
  unverified.toml   one entry per 待核实 cell of matrix.csv: what the cell is stuck on and what it takes to decide it
                    (closing batch 2026-12-30; the cell's current reason stays in matrix.csv, strengths are not written here)
  categories/<CAT>.toml  category page bodies (step 2), one file per category, filled batch by batch: quick-reference
                    points per subcategory (the regulations and strengths per subcategory come from the matrix, not
                    from this file), common misclassifications, and the source register

Facts in these files come from the skeleton research (official sources, evidence noted per entry). This module only
reads them; it never fills in or changes a fact.
"""
from __future__ import annotations

import csv
import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ..config import ROOT

HANDBOOK_DIR = ROOT / "handbook"

# The four applicability strengths (JAX 2026-12-25). 明文 and 推定 are kept apart, never merged.
STRENGTHS = {
    "explicit": {"label": "明文适用", "short": "明"},
    "presumed": {"label": "通用范围推定适用", "short": "推"},
    "catch_all": {"label": "兜底条款", "short": "兜"},
    "not_applicable": {"label": "不适用", "short": "—"},
}
# Two more cell values, neither of them a strength:
#  material_trigger 「材」: applies only when the product contains a certain material, component or chemical substance
#    (wool, fur, batteries, magnets, PFAS, flame retardants, listed chemicals ...) and no text names the subcategory.
#    Added by the reviewer's must-fix 2026-12-25 (「—」 there read as 不适用); JAX 2026-12-25 widened it from materials to
#    materials, components and chemical substances. 「推」 is kept for subcategories that fall in a general definition,
#    or where it applies only when a claim is made (JAX 2026-12-25 09:24Z).
#  unverified 「待」: the deciding official text was not read yet. Never shown or counted as 不适用.
MATERIAL_TRIGGER = "material_trigger"
UNVERIFIED = "unverified"
OTHER_VALUES = {
    MATERIAL_TRIGGER: {"label": "含特定材料、部件或化学物质时适用", "short": "材"},
    UNVERIFIED: {"label": "待核实（强度未定）", "short": "待"},
}
CELL_VALUES = tuple(STRENGTHS) + tuple(OTHER_VALUES)
CELL_INFO = STRENGTHS | OTHER_VALUES
APPLIES = ("explicit", "presumed", "catch_all")
SHORT_TO_CODE = {v["short"]: k for k, v in CELL_INFO.items()}

# Markers on a cell, after the strength symbol. Unknown markers stop the import (never guessed).
MARKERS = {"boundary": {"symbol": "†", "label": "边界：取决于产品定位或具体构造，条件写在依据里"}}
SYMBOL_TO_MARKER = {v["symbol"]: k for k, v in MARKERS.items()}
# In the research matrix the boundary condition sits in the cell's reason and starts with †: either at the very start, or
# right after the 「看成分：…；」 prefix the research puts in front of composition-triggered cells. A † anywhere else is
# not read: the import stops and the validator reports the cell (数据小批 5: 9 cells had lost their † marker this way).
BOUNDARY_IN_NOTE = re.compile(r"^(?:看成分：[^；†]*；)?†")


def note_marks_boundary(note: str) -> bool:
    """True when the reason carries a boundary condition (†) in one of the two places the research writes it."""
    return bool(BOUNDARY_IN_NOTE.match(note or ""))

MONITOR_STATUS = {
    "in_scope": {"label": "已在监测", "symbol": "✅"},
    "config_only": {"label": "来源已接，只缺配置", "symbol": "◐"},
    "no_source": {"label": "没有来源", "symbol": "✗"},
}
SYMBOL_TO_STATUS = {v["symbol"]: k for k, v in MONITOR_STATUS.items()}

# Card bodies (step 2). Evidence strength of a source follows from its kind (JAX 2026-12-25: official originals only;
# secondary summaries are leads, never a source on a card).
EVIDENCE = {
    "条文原文": "强：法律、法规条文（U.S. Code、eCFR、州法典或法案文本）",
    "FR 原文": "强：Federal Register 原文（规则正文、序言、通知）",
    "法院判决": "强：法院判决原文",
    "机构官网": "中：主管机构官网页面或指南（官方，但不是条文）",
}
CHANNELS = {"在线读取": "本批联网读取官方网站", "仓库主人下载件": "仓库主人从官方网站下载后交来（下载件不入库，只以链接引用）"}
POINT_KINDS = ("检测", "认证", "标签", "申报", "记录", "进口", "声明")
# Why something on a card could not be found (closing batch 2026-12-30). One code per not_found item, set by whoever
# writes the item after reading it; the 查不到清单 page groups and counts by it. Never inferred from the text.
NOT_FOUND_WHY = {
    "missing_text": "缺原文：本批没有读到原文或下载件",
    "needs_interpretation": "条文已读，没有界定：要主管机构的解释",
    "agency_status": "机构后续动向查不到（审查、提案、计划获批、实施规则）",
    "not_pursued": "仓库主人定案先不追查，如实记缺口",
}
PENDING_STAGES = {"proposed": "拟议中，未生效（不是现行要求）", "published": "已发布，尚未生效（不是现行要求）"}

LAYERS = {"crosscut": "横切", "specific": "专属", "material": "材料触发"}
LAYER_FROM_ZH = {"横切": "crosscut", "专属": "specific", "材料": "material"}
LEVELS = ("法律", "法规", "法规（兜底）", "法规（定义）", "法规（认定）", "强制标准引用", "指南", "州法律/规章（群）")

# Handbook category code <-> monitor scope category id (scope/categories.toml)
CATEGORIES = {"AP": "apparel", "HT": "home_textiles", "AC": "accessories", "TY": "textile_toys"}
CATEGORY_LABEL = {"AP": "服装", "HT": "家纺", "AC": "配饰", "TY": "纺织玩具"}
LABEL_TO_SCOPE = {CATEGORY_LABEL[k]: v for k, v in CATEGORIES.items()}

KEY_KINDS = ("usc", "cfr", "docket", "fr_doc", "fr_list", "public_law", "text")
# Formats of machine-readable monitor keys
KEY_PATTERNS = {
    "usc_title": r"\d{1,2}",
    "usc_section": r"\d+[a-z]{0,2}",
    "cfr_part": r"\d+[A-Z]?",
    "cfr_section": r"\d+[A-Z]?\.\d+[a-z]?",
    "docket": r"[A-Z]+-\d{4}-\d{4}",
    "fr_doc": r"\d{4}-\d{5}",
    "public_law": r"\d{2,3}-\d{1,3}",
    "fr_list": r"[a-z][a-z0-9_]*",
}


# ---------------------------------------------------------------- monitor keys
def parse_monitor_keys(text: str) -> list[dict]:
    """'15 U.S.C. 1191；16 CFR 1602/1605' -> [{kind: usc, title: 15, section: '1191'}, {kind: cfr, ...}, ...].

    Deterministic. A bare number continues the previous U.S.C. title or CFR title ("16 CFR 1218；1221").
    A trailing （…） becomes a note; （弱匹配） becomes weak=true. Anything without a machine format is kept as
    {kind: text} with the original words (state laws, OEHHA lists, ...)."""
    keys: list[dict] = []
    ctx: tuple[str, int] | None = None
    for raw in re.split(r"[；;]", text or ""):
        piece = raw.strip()
        if not piece:
            continue
        note = None
        m = re.fullmatch(r"(.*?)（(.*)）", piece)
        if m:
            piece, note = m.group(1).strip(), m.group(2).strip()
        extra: dict = {}
        if note == "弱匹配":
            extra["weak"] = True
        elif note and re.fullmatch(r"fr_lists: ([a-z][a-z0-9_]*)", note):
            keys.append({"kind": "fr_list", "id": note.split(": ", 1)[1], "label": piece})
            ctx = None
            continue
        elif note:
            extra["note"] = note
        if m := re.fullmatch(r"(\d+) U\.S\.C\. (\S+)", piece):
            ctx = ("usc", int(m.group(1)))
            keys += [{"kind": "usc", "title": ctx[1], "section": s, **extra} for s in m.group(2).split("/")]
        elif m := re.fullmatch(r"(\d+) CFR (\S+)", piece):
            ctx = ("cfr", int(m.group(1)))
            keys += [_cfr(ctx[1], s, extra) for s in m.group(2).split("/")]
        elif ctx and re.fullmatch(r"[\dA-Za-z.]+(/[\dA-Za-z.]+)*", piece) and piece[0].isdigit():
            if ctx[0] == "usc":
                keys += [{"kind": "usc", "title": ctx[1], "section": s, **extra} for s in piece.split("/")]
            else:
                keys += [_cfr(ctx[1], s, extra) for s in piece.split("/")]
        elif m := re.fullmatch(r"案卷 (\S+)", piece):
            keys.append({"kind": "docket", "id": m.group(1), **extra})
            ctx = None
        elif m := re.fullmatch(r"FR (\d{4}-\d{5})", piece):
            keys.append({"kind": "fr_doc", "id": m.group(1), **extra})
            ctx = None
        elif m := re.fullmatch(r"Pub\. L\. (\d+-\d+)(?: §(\S+))?", piece):
            keys.append({"kind": "public_law", "id": m.group(1), **({"section": m.group(2)} if m.group(2) else {}), **extra})
            ctx = None
        else:
            keys.append({"kind": "text", "text": raw.strip()})
            ctx = None
    return keys


def _cfr(title: int, s: str, extra: dict) -> dict:
    if "." in s:
        return {"kind": "cfr", "title": title, "part": s.split(".", 1)[0], "section": s, **extra}
    return {"kind": "cfr", "title": title, "part": s, **extra}


def key_label(k: dict) -> str:
    kind = k.get("kind")
    if kind == "usc":
        s = f"{k['title']} U.S.C. {k['section']}"
    elif kind == "cfr":
        s = f"{k['title']} CFR {k.get('section') or k['part']}"
    elif kind == "docket":
        s = f"案卷 {k['id']}"
    elif kind == "fr_doc":
        s = f"FR {k['id']}"
    elif kind == "fr_list":
        s = f"{k.get('label') or 'FR 清单'}（{k['id']}）"
    elif kind == "public_law":
        s = f"Pub. L. {k['id']}" + (f" §{k['section']}" if k.get("section") else "")
    else:
        return str(k.get("text") or "")
    if k.get("weak"):
        s += "（弱匹配）"
    if k.get("note"):
        s += f"（{k['note']}）"
    return s


def cfr_link_keys(keys: list[dict]) -> list[str]:
    """CFR numbers used as the cpsc-cases link key, e.g. ['16 CFR 1263']. Parts only, sorted, unique."""
    parts = {(k["title"], k["part"]) for k in keys if k.get("kind") == "cfr"}
    return [f"{t} CFR {p}" for t, p in sorted(parts, key=lambda x: (x[0], int(re.sub(r"\D", "", x[1]) or 0), x[1]))]


# ---------------------------------------------------------------- loading
@dataclass
class Handbook:
    meta: dict
    categories: list[dict]
    subcategories: list[dict]
    materials: list[dict]
    regs: list[dict]
    matrix: list[dict]
    material_links: list[dict]
    california: dict
    acks: list[dict]
    sources: dict
    cards: dict = field(default_factory=dict)       # reg_id -> card body (handbook/cards/<reg_id>.toml)
    card_files: dict = field(default_factory=dict)  # reg_id -> file name, for messages
    category_pages: dict = field(default_factory=dict)  # category code -> page body (handbook/categories/<code>.toml)
    category_page_files: dict = field(default_factory=dict)  # category code -> file name, for messages
    unverified: list = field(default_factory=list)  # handbook/unverified.toml cells: where each 待核实 cell is stuck
    reg_by_id: dict = field(default_factory=dict)
    sub_by_id: dict = field(default_factory=dict)

    def __post_init__(self):
        self.reg_by_id = {r["id"]: r for r in self.regs}
        self.sub_by_id = {s["id"]: s for s in self.subcategories}

    def cell(self, reg_id: str, sub_id: str) -> dict | None:
        if not hasattr(self, "_cells"):
            self._cells = {(c["reg_id"], c["subcat_id"]): c for c in self.matrix}
        return self._cells.get((reg_id, sub_id))

    def official_hosts(self) -> list[str]:
        return [h["host"] for h in self.sources.get("official_hosts", [])]

    def deep_handbooks(self) -> dict[str, dict]:
        return {d["id"]: d for d in self.sources.get("deep_handbooks", [])}


def read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return [dict(row) for row in csv.DictReader(fh)]


def split_markers(value: str) -> list[str]:
    return [m for m in (value or "").split() if m]


def load_handbook(hb_dir: Path | None = None) -> Handbook:
    d = Path(hb_dir or HANDBOOK_DIR)
    tax = tomllib.loads((d / "taxonomy.toml").read_text(encoding="utf-8"))
    sources = tomllib.loads((d / "sources.toml").read_text(encoding="utf-8"))
    regs = json.loads((d / "registry.json").read_text(encoding="utf-8"))
    matrix = [dict(r, markers=split_markers(r.get("markers", ""))) for r in read_csv(d / "matrix.csv")]
    mats = [dict(r, markers=split_markers(r.get("markers", ""))) for r in read_csv(d / "materials.csv")]
    cal_path = d / "california.json"
    california = json.loads(cal_path.read_text(encoding="utf-8")) if cal_path.exists() else {"laws": []}
    acks = json.loads((d / "flag-acks.json").read_text(encoding="utf-8"))
    cards, card_files = {}, {}
    for path in sorted((d / "cards").glob("*.toml")) if (d / "cards").is_dir() else []:
        body = tomllib.loads(path.read_text(encoding="utf-8"))
        key = str(body.get("reg_id") or path.stem)
        if key in cards:  # the validator reports duplicates by file name
            key = f"{key}#{path.name}"
        cards[key], card_files[key] = body, path.name
    pages, page_files = {}, {}
    for path in sorted((d / "categories").glob("*.toml")) if (d / "categories").is_dir() else []:
        body = tomllib.loads(path.read_text(encoding="utf-8"))
        key = str(body.get("category") or path.stem)
        if key in pages:  # the validator reports duplicates by file name
            key = f"{key}#{path.name}"
        pages[key], page_files[key] = body, path.name
    unv_path = d / "unverified.toml"
    unverified = tomllib.loads(unv_path.read_text(encoding="utf-8")).get("cells", []) if unv_path.exists() else []
    return Handbook(meta=tax.get("meta", {}), categories=tax.get("categories", []),
                    subcategories=tax.get("subcategories", []), materials=tax.get("materials", []), regs=regs,
                    matrix=matrix, material_links=mats, california=california, acks=acks, sources=sources, cards=cards,
                    card_files=card_files, category_pages=pages, category_page_files=page_files,
                    unverified=unverified)
