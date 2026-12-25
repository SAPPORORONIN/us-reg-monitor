"""Load and validate the scope and source configuration (TOML, stdlib tomllib)."""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATEGORY_IDS = ("apparel", "home_textiles", "accessories", "textile_toys")
SEVERITIES = ("P1", "P2", "P3")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class CfrEntry:
    title: int
    part: str
    match: str
    why: str
    category: str  # category id or "common"

    @property
    def key(self) -> tuple[int, str]:
        return (self.title, self.part)


@dataclass
class Category:
    id: str
    label: str
    cfr: list[CfrEntry]
    keywords: list[str]
    recall_product_types: list[str]
    recall_type_tier: str = "A"
    strong_keywords: list[str] = field(default_factory=list)
    fr_keywords: list[str] = field(default_factory=list)            # FR documents only, not recalls
    recall_title_keywords: list[str] = field(default_factory=list)  # recalls, title and product names only


@dataclass
class ListWatch:
    id: str
    label: str
    agency: str
    title_regex: re.Pattern
    event_type: str
    severity: str
    categories: list[str]


@dataclass
class Scope:
    categories: dict[str, Category]
    common: Category
    common_applies_to: list[str]
    common_agencies: list[str]
    exclusions: list[str]
    watch_dockets: list[str]
    watch_states: list[str]
    fr_lists: list[ListWatch]
    agencies: dict[str, str]  # code -> FR slug
    sources: dict

    # ---- derived helpers ----
    def cfr_index(self) -> dict[tuple[int, str], list[CfrEntry]]:
        idx: dict[tuple[int, str], list[CfrEntry]] = {}
        for entry in self.all_cfr():
            idx.setdefault(entry.key, []).append(entry)
        return idx

    def all_cfr(self) -> list[CfrEntry]:
        out = list(self.common.cfr)
        for cat in self.categories.values():
            out.extend(cat.cfr)
        return out

    def unique_cfr_parts(self) -> list[tuple[int, str]]:
        return sorted({e.key for e in self.all_cfr()}, key=lambda k: (k[0], int(re.sub(r"\D", "", k[1]) or 0), k[1]))

    def slug_to_code(self) -> dict[str, str]:
        return {slug: code for code, slug in self.agencies.items()}


def _cfr_list(raw: list, category: str) -> list[CfrEntry]:
    out = []
    for item in raw or []:
        if "title" not in item or "part" not in item:
            raise ConfigError(f"{category}: cfr entry needs title and part: {item}")
        match = item.get("match", "strong")
        if match not in ("strong", "weak"):
            raise ConfigError(f"{category}: cfr match must be strong or weak: {item}")
        out.append(CfrEntry(int(item["title"]), str(item["part"]), match, item.get("why", ""), category))
    return out


def load_scope(scope_dir: Path | None = None) -> Scope:
    scope_dir = scope_dir or ROOT / "scope"
    cats_raw = tomllib.loads((scope_dir / "categories.toml").read_text(encoding="utf-8"))
    src_raw = tomllib.loads((scope_dir / "sources.toml").read_text(encoding="utf-8"))
    agencies = dict(src_raw.get("agencies", {}))

    raw_cats = cats_raw.get("categories", {})
    if "common" not in raw_cats:
        raise ConfigError("categories.common is required")
    categories: dict[str, Category] = {}
    for cid, c in raw_cats.items():
        if cid == "common":
            continue
        if cid not in CATEGORY_IDS:
            raise ConfigError(f"unknown category id {cid!r}; allowed: {CATEGORY_IDS}")
        tier = c.get("recall_type_tier", "A")
        if tier not in ("A", "B"):
            raise ConfigError(f"{cid}: recall_type_tier must be A or B")
        categories[cid] = Category(cid, c.get("label", cid), _cfr_list(c.get("cfr"), cid), list(c.get("keywords", [])),
                                   list(c.get("recall_product_types", [])), tier, list(c.get("strong_keywords", [])),
                                   list(c.get("fr_keywords", [])), list(c.get("recall_title_keywords", [])))
    missing = set(CATEGORY_IDS) - set(categories)
    if missing:
        raise ConfigError(f"missing categories: {sorted(missing)}")
    cr = raw_cats["common"]
    common = Category("common", cr.get("label", "common"), _cfr_list(cr.get("cfr"), "common"), list(cr.get("keywords", [])), [],
                      fr_keywords=list(cr.get("fr_keywords", [])), recall_title_keywords=list(cr.get("recall_title_keywords", [])))
    applies = list(cr.get("applies_to", CATEGORY_IDS))
    common_agencies = list(cr.get("agencies", []))
    for code in common_agencies:
        if code not in agencies:
            raise ConfigError(f"agency {code} not in sources.toml [agencies]")

    watch = cats_raw.get("watch", {})
    dockets = list(watch.get("dockets", []))
    for d in dockets:
        if not re.fullmatch(r"[A-Z]{2,10}-\d{4}-\d{3,6}", d):
            raise ConfigError(f"watch docket {d!r} must look like CPSC-2023-0004")
    lists = []
    for lw in watch.get("fr_lists", []):
        if lw.get("severity") not in SEVERITIES:
            raise ConfigError(f"fr_lists {lw.get('id')}: bad severity")
        if lw.get("agency") not in agencies:
            raise ConfigError(f"fr_lists {lw.get('id')}: agency {lw.get('agency')} unknown")
        bad = set(lw.get("categories", [])) - set(CATEGORY_IDS)
        if bad:
            raise ConfigError(f"fr_lists {lw.get('id')}: unknown categories {bad}")
        lists.append(ListWatch(lw["id"], lw.get("label", lw["id"]), lw["agency"], re.compile(lw["title_regex"], re.I),
                               lw["event_type"], lw["severity"], list(lw.get("categories", []))))
    states = list(watch.get("states", []))
    for st in states:
        if not re.fullmatch(r"[A-Z]{2}", st):
            raise ConfigError(f"bad state code {st}")

    for q in src_raw.get("federal_register", {}).get("queries", []):
        for code in q.get("agencies", []):
            if code not in agencies:
                raise ConfigError(f"FR query {q.get('id')}: agency {code} unknown")

    return Scope(categories, common, applies, common_agencies, list(cats_raw.get("exclusions", {}).get("keywords", [])),
                 dockets, states, lists, agencies, src_raw)
