"""Deterministic relevance rules. Every hit records rule, field, value and config reference."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .config import CATEGORY_IDS, Scope

TIER_ORDER = {"A": 0, "B": 1, "C": 2, None: 3}
RULE_TEXT = {
    "R0_watch_docket": "案卷号在重点案卷清单里",
    "R1_cfr_part": "引用了范围内的 CFR 部分",
    "R1w_cfr_part_weak": "引用了范围内的 CFR 部分（宽口径部分，只算 B 级）",
    "R2_agency_keyword": "机构在范围内，且标题或摘要命中关键词",
    "R3_cpsc_rule_unmatched": "CPSC 规则类文件，没有命中范围，进「未归类」",
    "R4_keyword_only": "只命中关键词，机构不在范围内",
    "R5_recall_type": "召回产品类型命中",
    "R5_recall_keyword": "召回标题或产品名命中关键词",
    "R5_recall_description": "只在召回描述（Description）里命中关键词，最多 B 级",
    "R6_watch_list": "清单类通知（按机构和标题识别）",
    "X1_exclusion": "命中排除词，关键词类命中降一级（案卷、强 CFR、清单、召回产品类型不降）",
}
# Hits that rest on text matching can be wrong in context, so an exclusion word downgrades them. Hits on structured
# fields (watched docket, strong CFR part, watch list, the recall's own product type) are kept as they are.
DOWNGRADABLE = {"R1w_cfr_part_weak", "R2_agency_keyword", "R4_keyword_only", "R5_recall_keyword", "R5_recall_description"}


@dataclass
class Hit:
    rule: str
    field: str
    matched: str
    config_ref: str
    categories: list[str]
    tier: str


@dataclass
class Relevance:
    tier: str | None = None
    categories: list[str] = field(default_factory=list)
    hits: list[Hit] = field(default_factory=list)
    excluded_by: str | None = None

    def add(self, hit: Hit) -> None:
        self.hits.append(hit)
        if TIER_ORDER[hit.tier] < TIER_ORDER[self.tier]:
            self.tier = hit.tier
        for c in hit.categories:
            if c not in self.categories:
                self.categories.append(c)
        self.categories.sort(key=CATEGORY_IDS.index)

    def to_dict(self, scope: Scope) -> dict:
        return {
            "tier": self.tier,
            "rules_fired": [h.__dict__ for h in self.hits],
            "excluded_by": self.excluded_by,
            "explanation": explain(self, scope),
        }


def _kw_pattern(word: str) -> re.Pattern:
    # words of a phrase may be separated by spaces or hyphens: "button cell" also matches "button-cell"
    escaped = r"[\s\-]+".join(re.escape(w) for w in re.split(r"[\s\-]+", word.strip()))
    return re.compile(r"(?<![A-Za-z0-9])" + escaped + r"(?![A-Za-z0-9])", re.I)


_cache: dict[str, re.Pattern] = {}


def find_keyword(words: list[str], text: str) -> str | None:
    if not text:
        return None
    # Normalise curly apostrophes so "children’s" matches "children's".
    text = text.replace("\u2019", "'")
    for w in words:
        pat = _cache.get(w) or _cache.setdefault(w, _kw_pattern(w))
        if pat.search(text):
            return w
    return None


def _downgrade(tier: str | None) -> str | None:
    return {"A": "B", "B": "C", "C": "C"}.get(tier, tier)


def _cats_for(scope: Scope, category: str) -> list[str]:
    return list(scope.common_applies_to) if category == "common" else [category]


def score_fr(scope: Scope, *, agency_codes: list[str], cfr_refs: list[tuple[int, str]], dockets: list[str],
             title: str, abstract: str, is_rule_type: bool) -> Relevance:
    rel = Relevance()
    text = f"{title}\n{abstract or ''}"
    for d in dockets:
        if d in scope.watch_dockets:
            # Which categories? The ones whose CFR parts the document cites, otherwise all.
            cats = sorted({c for ref in cfr_refs for e in scope.cfr_index().get(ref, []) for c in _cats_for(scope, e.category)},
                          key=CATEGORY_IDS.index) or list(CATEGORY_IDS)
            rel.add(Hit("R0_watch_docket", "docket_ids", d, "scope/categories.toml#watch.dockets", cats, "A"))
    idx = scope.cfr_index()
    for ref in cfr_refs:
        for entry in idx.get(ref, []):
            weak = entry.match == "weak"
            rel.add(Hit("R1w_cfr_part_weak" if weak else "R1_cfr_part", "cfr_references", f"{ref[0]} CFR {ref[1]}",
                        f"scope/categories.toml#categories.{entry.category}.cfr", _cats_for(scope, entry.category),
                        "B" if weak else "A"))
    in_scope_agency = any(a in scope.common_agencies for a in agency_codes)
    for cid, cat in [("common", scope.common), *scope.categories.items()]:
        kw = find_keyword(cat.keywords + cat.fr_keywords, text)
        if not kw:
            continue
        if in_scope_agency:
            rel.add(Hit("R2_agency_keyword", "title/abstract", kw, f"scope/categories.toml#categories.{cid}.keywords",
                        _cats_for(scope, cid), "B"))
        else:
            rel.add(Hit("R4_keyword_only", "title/abstract", kw, f"scope/categories.toml#categories.{cid}.keywords",
                        _cats_for(scope, cid), "C"))
    if not rel.hits and is_rule_type and "CPSC" in agency_codes:
        rel.add(Hit("R3_cpsc_rule_unmatched", "agencies", "CPSC", "monitor/relevance.py#R3", [], "C"))
    _apply_exclusions(scope, rel, text)
    return rel


def score_recall(scope: Scope, *, product_types: list[str], text: str, description: str = "") -> Relevance:
    """text = title + product names; description = Description fields. A keyword found only in the description is
    weaker evidence (a fabric cover on a bouncer, a bag of laundry pods, "Santa Hats" as a print name), so the
    description is read only when the title, product names and product types matched nothing; it then reaches tier B
    at most. `recall_title_keywords` (e.g. bag) are only looked for in the title and names."""
    rel = Relevance()
    groups = [("common", scope.common), *scope.categories.items()]
    for cid, cat in groups:
        cats = _cats_for(scope, cid)
        for t in product_types:
            if t and t in cat.recall_product_types:
                strong = find_keyword(cat.strong_keywords, text) if cat.recall_type_tier == "B" else None
                tier = "A" if (cat.recall_type_tier == "A" or strong) else "B"
                rel.add(Hit("R5_recall_type", "Products.Type", t + (f" + {strong}" if strong else ""),
                            f"scope/categories.toml#categories.{cid}.recall_product_types", cats, tier))
        kw = find_keyword(cat.keywords + cat.recall_title_keywords, text)
        if kw:
            strong = find_keyword(cat.strong_keywords, text)
            rel.add(Hit("R5_recall_keyword", "Title/Products.Name", kw + (f" + {strong}" if strong else ""),
                        f"scope/categories.toml#categories.{cid}.keywords", cats, "A" if strong else "B"))
    if not rel.hits:
        for cid, cat in groups:
            kw_d = find_keyword(cat.keywords, description)
            if kw_d:
                rel.add(Hit("R5_recall_description", "Description", kw_d, f"scope/categories.toml#categories.{cid}.keywords",
                            _cats_for(scope, cid), "B"))
    _apply_exclusions(scope, rel, f"{text}\n{description}")
    return rel


def _apply_exclusions(scope: Scope, rel: Relevance, text: str) -> None:
    ex = find_keyword(scope.exclusions, text)
    if not ex or not rel.tier:
        return
    best = None
    for h in rel.hits:
        t = _downgrade(h.tier) if h.rule in DOWNGRADABLE else h.tier
        if TIER_ORDER[t] < TIER_ORDER[best]:
            best = t
    rel.excluded_by = ex
    rel.tier = best
    rel.hits.append(Hit("X1_exclusion", "title/abstract", ex, "scope/categories.toml#exclusions", [], rel.tier))


def explain(rel: Relevance, scope: Scope) -> str:
    if not rel.hits:
        return "没有命中任何相关度规则，只入库。"
    labels = {cid: c.label for cid, c in scope.categories.items()}
    grouped: dict[tuple[str, str, str], list[str]] = {}
    for h in rel.hits:  # the same CFR part listed under two categories reads as one reason
        cats = grouped.setdefault((h.rule, h.field, h.matched), [])
        cats += [c for c in h.categories if c not in cats]
    parts = []
    for (rule, fld, matched), cats in grouped.items():
        names = "、".join(labels.get(c, c) for c in sorted(cats, key=lambda c: CATEGORY_IDS.index(c) if c in CATEGORY_IDS else 99))
        suffix = f"，对应品类：{names}" if names else ""
        parts.append(f"{RULE_TEXT.get(rule, rule)}（{fld} = {matched}{suffix}）")
    return f"相关度 {rel.tier} 级：" + "；".join(parts) + "。"
