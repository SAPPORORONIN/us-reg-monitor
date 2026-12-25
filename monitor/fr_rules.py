"""Federal Register specific rules: event type from type+action, DFR deadline parsing, docket normalisation."""
from __future__ import annotations

import datetime as dt
import re

RULE_TYPES = {
    "fr.proposed_rule", "fr.anprm", "fr.comment_period_change", "fr.final_rule", "fr.interim_final_rule",
    "fr.direct_final_rule", "fr.dfr_withdrawal", "fr.dfr_confirmation", "fr.effective_date_delay",
    "fr.proposed_rule_withdrawal", "fr.notice_of_availability", "fr.rule_other", "fr.rule_withdrawal",
}
# Documents that withdraw a rule; linked to a DFR with the same docket number they mark it withdrawn.
WITHDRAWAL_TYPES = {"fr.dfr_withdrawal", "fr.rule_withdrawal"}
EVENT_LABEL_ZH = {
    "fr.proposed_rule": "拟议规则",
    "fr.anprm": "预先拟议规则通知",
    "fr.rfi": "信息征询",
    "fr.comment_period_change": "意见期延长或重开",
    "fr.final_rule": "终版规则",
    "fr.interim_final_rule": "临时终版规则",
    "fr.direct_final_rule": "直接终版规则（DFR）",
    "fr.dfr_withdrawal": "DFR 撤回通知",
    "fr.dfr_confirmation": "DFR 确认生效通知",
    "fr.effective_date_delay": "生效日推迟",
    "fr.rule_withdrawal": "规则撤回",
    "fr.correction": "更正",
    "fr.proposed_rule_withdrawal": "撤回拟议规则",
    "fr.notice_of_availability": "标准修订可用性通知（征求意见）",
    "fr.rule_other": "其他规则类文件",
    "fr.list_update": "清单更新",
    "fr.meeting": "会议通知",
    "fr.notice": "通知",
    "fr.presidential": "总统文件",
    "fr.unknown": "未知类型",
}
SHORT_TAG = {
    "fr.direct_final_rule": "DFR", "fr.dfr_withdrawal": "DFR撤回", "fr.dfr_confirmation": "DFR确认",
    "fr.final_rule": "终版", "fr.interim_final_rule": "临时终版", "fr.proposed_rule": "拟议", "fr.anprm": "ANPRM",
    "fr.comment_period_change": "意见期", "fr.effective_date_delay": "推迟生效", "fr.rule_withdrawal": "撤回", "fr.correction": "更正",
    "fr.proposed_rule_withdrawal": "撤回拟议", "fr.notice_of_availability": "标准修订", "fr.list_update": "清单",
    "fr.meeting": "会议", "fr.notice": "通知", "fr.rfi": "RFI", "fr.rule_other": "规则", "fr.presidential": "总统",
    "fr.unknown": "未知",
}


def classify(doc_type: str | None, action: str | None, title: str | None = "") -> str:
    """Map FR `type` + `action` to an event type. Order matters: the most specific phrase wins."""
    t = (doc_type or "").strip().lower()
    a = re.sub(r"\s+", " ", (action or "").strip().lower())
    ti = (title or "").lower()
    if t == "rule":
        if "direct final" in a or "(dfr)" in a:
            if "confirmation" in a:
                return "fr.dfr_confirmation"  # may also say "partial withdrawal"; flagged in notes
            if "withdraw" in a:
                return "fr.dfr_withdrawal"
            if "correction" in a:
                return "fr.correction"
            return "fr.direct_final_rule"
        if "correction" in a or "correcting amendment" in a:
            return "fr.correction"
        # "Final rule; confirmation of effective date." is used for direct final rules whose action omits the words
        if "confirmation of effective date" in a:
            return "fr.dfr_confirmation"
        if "withdraw" in a:  # "Final rule; withdrawal.", "Interim final rule; withdrawal.", "Withdrawal of interim final rule."
            return "fr.rule_withdrawal"
        if ("delay" in a or "postpone" in a) and "effective" in a:
            return "fr.effective_date_delay"
        if "interim final" in a or "interim rule" in a:
            return "fr.interim_final_rule"
        if "final rule" in a or a in ("final action.", "rule.", "final regulation."):
            return "fr.final_rule"
        return "fr.rule_other"
    if t == "proposed rule":
        if "withdraw" in a:
            return "fr.proposed_rule_withdrawal"
        if "advance notice" in a or "anprm" in a:
            return "fr.anprm"
        if ("extension" in a or "reopen" in a) and "comment" in a:
            return "fr.comment_period_change"
        if "availability" in a:
            return "fr.notice_of_availability"
        if "request for information" in a:
            return "fr.rfi"
        if "correction" in a:
            return "fr.correction"
        return "fr.proposed_rule"
    if t == "notice":
        if "sunshine act" in ti or "meeting" in a:
            return "fr.meeting"
        if "request for information" in a:
            return "fr.rfi"
        if "correction" in a:
            return "fr.correction"
        return "fr.notice"
    if t == "presidential document":
        return "fr.presidential"
    return "fr.unknown"


_MONTH = r"(January|February|March|April|May|June|July|August|September|October|November|December|Jan\.|Feb\.|Mar\.|Apr\.|Aug\.|Sept?\.|Oct\.|Nov\.|Dec\.)"
_DATE = _MONTH + r"\s+(\d{1,2}),\s+(\d{4})"
_ADVERSE = re.compile(
    r"(significant\s+adverse\s+comments?|adverse\s+comments?)[^.]{0,80}?\b(?:by|on\s+or\s+before|before|no\s+later\s+than|until)\s+"
    + _DATE, re.I)
_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"], 1)}


def _to_date(month: str, day: str, year: str) -> dt.date:
    m = month.lower().rstrip(".")
    num = next(v for k, v in _MONTHS.items() if k.startswith(m[:3]))
    return dt.date(int(year), num, int(day))


def parse_dfr_deadline(dates_text: str | None) -> tuple[dt.date, str] | None:
    """Return (deadline, excerpt) from the FR `dates` text, e.g.
    '... unless CPSC receives a significant adverse comment by December 18, 2026.'"""
    if not dates_text:
        return None
    m = _ADVERSE.search(dates_text)
    if not m:
        return None
    start = dates_text.rfind(".", 0, m.start()) + 1
    end = dates_text.find(".", m.end())
    excerpt = dates_text[start:end + 1 if end != -1 else len(dates_text)].strip()
    return _to_date(m.group(2), m.group(3), m.group(4)), excerpt


_IBR = re.compile(r"incorporation by reference[^.]{0,200}?approved[^.]{0,120}?(?:as of|on)\s+" + _DATE, re.I)


def parse_ibr_date(dates_text: str | None) -> dt.date | None:
    if not dates_text:
        return None
    m = _IBR.search(dates_text)
    return _to_date(m.group(1), m.group(2), m.group(3)) if m else None


_ANY_DATE = re.compile(_DATE, re.I)
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_NUM_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_MONTH_WORD = re.compile(r"\b(January|February|March|April|May|June|July|August|September|October|November|December|"
                         r"Jan\.|Feb\.|Mar\.|Apr\.|Aug\.|Sept?\.|Oct\.|Nov\.|Dec\.)")  # case-sensitive: "may" is a verb
_YEAR = re.compile(r"\b(19|20)\d{2}\b")
_RELATIVE = re.compile(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|eighteen|twenty[- ]four|"
                       r"thirty|sixty|ninety)\s+(calendar\s+|business\s+)?(day|days|week|weeks|month|months|year|years)\s+"
                       r"(after|from|following|of)\b", re.I)


def dates_in_text(text: str | None) -> tuple[list[dt.date], list[str]]:
    """Every full date written in an FR `dates` text, plus the reasons the text could not be read with certainty:
    a relative date ("18 months after ..."), or a month name or year that is not part of a full date."""
    if not text:
        return [], []
    found, uncertain, used = [], [], []
    for rx, conv in ((_ANY_DATE, lambda m: _to_date(m.group(1), m.group(2), m.group(3))),
                     (_ISO_DATE, lambda m: dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))),
                     (_NUM_DATE, lambda m: dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2))))):
        for m in rx.finditer(text):
            try:
                found.append(conv(m))
                used.append((m.start(), m.end()))
            except (ValueError, StopIteration):
                uncertain.append(f"日期写法无法解析：{m.group(0)}")
    inside = lambda m: any(a <= m.start() and m.end() <= b for a, b in used)
    for m in _RELATIVE.finditer(text):
        uncertain.append(f"相对日期：{m.group(0)}")
    for rx, what in ((_MONTH_WORD, "月份"), (_YEAR, "年份")):
        for m in rx.finditer(text):
            if not inside(m):
                uncertain.append(f"没有构成完整日期的{what}：{m.group(0)}")
    return found, uncertain


_DOCKET_FULL = re.compile(r"\b([A-Z]{2,10})[-–](\d{4})[-–](\d{3,6})\b")
_DOCKET_AGENCY_NO = re.compile(r"\b([A-Z]{2,10})\s+Docket\s+No\.?\s*(\d{4})[-–](\d{3,6})\b", re.I)


def normalize_docket(raw: str) -> str:
    """'Docket No. CPSC-2023-0004' / 'CPSC Docket No. 2023-0004' -> 'CPSC-2023-0004'. Unknown shapes are kept as-is."""
    s = (raw or "").strip()
    m = _DOCKET_FULL.search(s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = _DOCKET_AGENCY_NO.search(s)
    if m:
        return f"{m.group(1).upper()}-{m.group(2)}-{m.group(3)}"
    return re.sub(r"^(docket\s+no\.?\s*)", "", s, flags=re.I).strip()


_CIT = re.compile(r"(\d+)\s+FR\s+(\d+)")


def parse_fr_citation(text: str) -> tuple[int, int] | None:
    m = _CIT.search(text or "")
    return (int(m.group(1)), int(m.group(2))) if m else None
