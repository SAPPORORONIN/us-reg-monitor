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


# Every key the config may contain. An unknown key is an error: a misspelt "keyword" would otherwise silently drop a
# whole list of keywords.
CATEGORY_KEYS = {"label", "cfr", "keywords", "recall_product_types", "recall_type_tier", "strong_keywords", "fr_keywords",
                 "recall_title_keywords"}
COMMON_KEYS = {"label", "applies_to", "agencies", "cfr", "keywords", "fr_keywords", "recall_title_keywords"}
CFR_KEYS = {"title", "part", "match", "why"}
FR_LIST_KEYS = {"id", "label", "agency", "title_regex", "event_type", "severity", "categories"}
SOURCE_KEYS = {
    "": {"agencies", "federal_register", "ecfr", "cpsc_recall", "dashboard"},
    "dashboard": {"build_json_url", "max_lag_hours", "expect_live"},
    "federal_register": {"base_url", "backfill_days", "overlap_days", "per_page", "max_pages", "freshness_business_days",
                         "sanity_days", "watchdog_hours", "schedule_note", "queries", "canary", "horizon_conditions"},
    "federal_register.queries": {"id", "agencies", "term"},
    "federal_register.canary": {"document_number", "expect"},
    "federal_register.canary.expect": {"type", "action", "start_page", "end_page", "effective_on", "cfr_part",
                                       "comments_close_on", "docket_ids", "agency_slug"},
    "ecfr": {"base_url", "freshness_days", "watchdog_hours", "schedule_note", "canary"},
    "ecfr.canary": {"title", "part", "section", "expect_version_date"},
    "cpsc_recall": {"base_url", "backfill_days", "overlap_days", "sanity_days", "freshness_days", "watchdog_hours",
                    "schedule_note", "canary", "sanity_min_count", "retry_delays_seconds"},
    "cpsc_recall.canary": {"recall_number", "expect_title_contains"},
}
# FR API search conditions usable for the catch-up queries (verified 2026-12-25; comments_close_date returns 400)
HORIZON_CONDITIONS = {"effective_date", "comment_date"}
NON_NEGATIVE = {"backfill_days", "overlap_days", "freshness_business_days", "freshness_days", "sanity_days"}
POSITIVE = {"per_page", "max_pages", "watchdog_hours", "sanity_min_count"}
US_STATES = set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK "
                "OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC PR GU VI AS MP".split())
_SLUG = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


def _keys(where: str, obj, allowed: set[str]) -> None:
    if not isinstance(obj, dict):
        raise ConfigError(f"{where}: 应为表（table），实际是 {type(obj).__name__}")
    extra = sorted(set(obj) - allowed)
    if extra:
        raise ConfigError(f"{where}: 未知的键 {extra}（允许：{sorted(allowed)}）")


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
        _keys(f"{category}.cfr", item, CFR_KEYS)
        if "title" not in item or "part" not in item:
            raise ConfigError(f"{category}: cfr entry needs title and part: {item}")
        match = item.get("match", "strong")
        if match not in ("strong", "weak"):
            raise ConfigError(f"{category}: cfr match must be strong or weak: {item}")
        out.append(CfrEntry(int(item["title"]), str(item["part"]), match, item.get("why", ""), category))
    return out


def _check_sources(src: dict) -> None:
    _keys("sources.toml", src, SOURCE_KEYS[""])
    for code, slug in (src.get("agencies") or {}).items():
        if not (isinstance(slug, str) and _SLUG.fullmatch(slug)):
            raise ConfigError(f"[agencies] {code}: FR 机构 slug 格式不对：{slug!r}（应为小写和连字符，例如 federal-trade-commission）")
    for name in ("federal_register", "ecfr", "cpsc_recall"):
        sec = src.get(name)
        if sec is None:
            raise ConfigError(f"sources.toml: missing [{name}]")
        _keys(f"[{name}]", sec, SOURCE_KEYS[name])
        for k, v in sec.items():
            if k in NON_NEGATIVE | POSITIVE and not (isinstance(v, int) and not isinstance(v, bool)):
                raise ConfigError(f"[{name}] {k} 应为整数：{v!r}")
            if k in NON_NEGATIVE and v < 0:
                raise ConfigError(f"[{name}] {k} 不能为负数：{v}")
            if k in POSITIVE and v <= 0:
                raise ConfigError(f"[{name}] {k} 必须大于 0：{v}")
        if "canary" in sec:
            _keys(f"[{name}.canary]", sec["canary"], SOURCE_KEYS[f"{name}.canary"])
    _keys("[federal_register.canary.expect]", src["federal_register"].get("canary", {}).get("expect", {}),
          SOURCE_KEYS["federal_register.canary.expect"])
    dash = src.get("dashboard")
    if dash is not None:
        _keys("[dashboard]", dash, SOURCE_KEYS["dashboard"])
        u = dash.get("build_json_url")
        if not (isinstance(u, str) and u.startswith("https://") and u.endswith("/data/build.json")):
            raise ConfigError(f"[dashboard] build_json_url 应为 https 网址并以 /data/build.json 结尾：{u!r}")
        h = dash.get("max_lag_hours", 24)
        if not (isinstance(h, (int, float)) and not isinstance(h, bool) and h > 0):
            raise ConfigError(f"[dashboard] max_lag_hours 必须大于 0：{h!r}")
        if not isinstance(dash.get("expect_live", False), bool):
            raise ConfigError(f"[dashboard] expect_live 应为 true 或 false：{dash.get('expect_live')!r}")
    rd = src["cpsc_recall"].get("retry_delays_seconds", [2, 5, 10])
    if not (isinstance(rd, list) and all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 60 for x in rd)):
        raise ConfigError(f"[cpsc_recall] retry_delays_seconds 应为 0–60 的整数列表：{rd!r}")
    hc = src["federal_register"].get("horizon_conditions", [])
    if not isinstance(hc, list) or not set(hc) <= HORIZON_CONDITIONS:
        raise ConfigError(f"[federal_register] horizon_conditions 只能是 {sorted(HORIZON_CONDITIONS)} 中的值：{hc!r}"
                          "（comments_close_date 不是 FR API 的有效字段，会返回 400）")
    seen = set()
    for q in src["federal_register"].get("queries", []):
        _keys(f"[[federal_register.queries]] {q.get('id')}", q, SOURCE_KEYS["federal_register.queries"])
        if not q.get("id"):
            raise ConfigError("[[federal_register.queries]] 每条查询都要有 id")
        if q["id"] in seen:
            raise ConfigError(f"[[federal_register.queries]] id 重复：{q['id']}")
        seen.add(q["id"])


def load_scope(scope_dir: Path | None = None) -> Scope:
    scope_dir = scope_dir or ROOT / "scope"
    cats_raw = tomllib.loads((scope_dir / "categories.toml").read_text(encoding="utf-8"))
    src_raw = tomllib.loads((scope_dir / "sources.toml").read_text(encoding="utf-8"))
    _keys("categories.toml", cats_raw, {"meta", "categories", "exclusions", "watch"})
    _keys("categories.toml [meta]", cats_raw.get("meta", {}), {"version", "reviewed_on"})
    _keys("categories.toml [exclusions]", cats_raw.get("exclusions", {}), {"keywords"})
    _keys("categories.toml [watch]", cats_raw.get("watch", {}), {"dockets", "states", "fr_lists"})
    _check_sources(src_raw)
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
        _keys(f"categories.{cid}", c, CATEGORY_KEYS)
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
    _keys("categories.common", cr, COMMON_KEYS)
    common = Category("common", cr.get("label", "common"), _cfr_list(cr.get("cfr"), "common"), list(cr.get("keywords", [])), [],
                      fr_keywords=list(cr.get("fr_keywords", [])), recall_title_keywords=list(cr.get("recall_title_keywords", [])))
    applies = list(cr.get("applies_to", CATEGORY_IDS))
    bad_applies = set(applies) - set(CATEGORY_IDS)
    if bad_applies:
        raise ConfigError(f"categories.common.applies_to: unknown categories {sorted(bad_applies)}")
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
    from .fr_rules import EVENT_LABEL_ZH
    for lw in watch.get("fr_lists", []):
        _keys(f"watch.fr_lists.{lw.get('id')}", lw, FR_LIST_KEYS)
        missing = sorted(FR_LIST_KEYS - {"label", "categories"} - set(lw))
        if missing:
            raise ConfigError(f"fr_lists {lw.get('id')}: missing {missing}")
        if lw["event_type"] not in EVENT_LABEL_ZH:
            raise ConfigError(f"fr_lists {lw['id']}: unknown event_type {lw['event_type']!r}")
        try:
            title_re = re.compile(lw["title_regex"], re.I)
        except re.error as exc:
            raise ConfigError(f"fr_lists {lw['id']}: bad title_regex: {exc}") from exc
        if lw.get("severity") not in SEVERITIES:
            raise ConfigError(f"fr_lists {lw.get('id')}: bad severity")
        if lw.get("agency") not in agencies:
            raise ConfigError(f"fr_lists {lw.get('id')}: agency {lw.get('agency')} unknown")
        bad = set(lw.get("categories", [])) - set(CATEGORY_IDS)
        if bad:
            raise ConfigError(f"fr_lists {lw.get('id')}: unknown categories {bad}")
        lists.append(ListWatch(lw["id"], lw.get("label", lw["id"]), lw["agency"], title_re,
                               lw["event_type"], lw["severity"], list(lw.get("categories", []))))
    states = list(watch.get("states", []))
    for st in states:
        if st not in US_STATES:
            raise ConfigError(f"bad state code {st}")

    for q in src_raw.get("federal_register", {}).get("queries", []):
        for code in q.get("agencies", []):
            if code not in agencies:
                raise ConfigError(f"FR query {q.get('id')}: agency {code} unknown")

    return Scope(categories, common, applies, common_agencies, list(cats_raw.get("exclusions", {}).get("keywords", [])),
                 dockets, states, lists, agencies, src_raw)
