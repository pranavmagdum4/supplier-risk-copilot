"""Text checks used by the evidence rules: dates, duty rates, quote anchoring, key names. Pure, no I/O."""

import re
from datetime import date

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?" \
         r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_ORD = r"(?:st|nd|rd|th)?"

ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
MONTH_DAY_YEAR = re.compile(rf"\b{_MONTH}\.?\s+(\d{{1,2}}){_ORD},?\s+(\d{{4}})\b", re.IGNORECASE)
DAY_MONTH_YEAR = re.compile(rf"\b(\d{{1,2}}){_ORD}\s+{_MONTH}\.?,?\s+(\d{{4}})\b", re.IGNORECASE)


def _safe(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def dates_in_text(text: str) -> set[date]:
    """Dates written as 2026-11-28, November 28, 2026, Nov. 28 2026, 28 Nov 2026 or 28th November, 2026."""
    found: set[date | None] = set()
    for y, m, d in ISO.findall(text):
        found.add(_safe(int(y), int(m), int(d)))
    for mon, d, y in MONTH_DAY_YEAR.findall(text):
        found.add(_safe(int(y), _MONTHS[mon[:3].lower()], int(d)))
    for d, mon, y in DAY_MONTH_YEAR.findall(text):
        found.add(_safe(int(y), _MONTHS[mon[:3].lower()], int(d)))
    return {x for x in found if x is not None}


_PCT = r"(\d+(?:\.\d+)?)\s*(?:%|per\s?cent\b)"
_TAX = r"(?:IGST|CGST|SGST|GST|VAT|value[- ]added tax|sales tax|consumption tax)"
PERCENT = re.compile(_PCT, re.IGNORECASE)
TAX_BEFORE = re.compile(rf"{_TAX}\s*(?:rate\s*)?(?:of|at|is|=|:)?\s*{_PCT}", re.IGNORECASE)
TAX_AFTER = re.compile(rf"{_PCT}\s*{_TAX}", re.IGNORECASE)
DUTY_FREE = re.compile(r"\b(duty[- ]free|free of (?:customs )?duty|zero (?:customs )?duty|exempt from (?:customs )?duty)\b",
                       re.IGNORECASE)


def normalize_quote(q: str) -> str:
    """Comparison form: lower case, letters and digits only, single spaces."""
    return " ".join(re.sub(r"[^a-z0-9%]+", " ", q.lower()).split())


SRC_MARKER = re.compile(r"\s*\[(?:src-[0-9a-f]{6}(?:,\s*)?)+\]")  # citation ids we add to search text
ELLIPSIS = re.compile(r"\s*(?:\.\.\.|…)\s*")


def strip_src_markers(text: str) -> str:
    return SRC_MARKER.sub("", text).strip()


def anchor_line(quote: str, lines: list[str]) -> str | None:
    """The single search line the quote was copied from, or None.

    Every fragment of the quote (split on '...' or '…') must appear, in order, in the same line,
    compared case- and punctuation-insensitively.
    """
    fragments = [normalize_quote(f) for f in ELLIPSIS.split(strip_src_markers(quote))]
    fragments = [f for f in fragments if f]
    if not fragments:
        return None
    for line in lines:
        norm, pos = normalize_quote(line), 0
        for f in fragments:
            pos = norm.find(f, pos)
            if pos < 0:
                break
            pos += len(f)
        else:
            return line
    return None


def _term_pattern(term: str) -> re.Pattern:
    acronym = term.isupper() and len(term.replace(".", "")) <= 5
    plural = "" if term[-1:].isdigit() else ("s?" if acronym else "(?:e?s)?")  # GPUs, servers, switches
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}{plural}(?![A-Za-z])",
                      0 if acronym else re.IGNORECASE)


def mentions_any(text: str, terms: list[str]) -> str | None:
    """Return the first term named in the text, or None. Short all-caps aliases are case-sensitive."""
    for t in terms:
        if _term_pattern(t).search(text):
            return t
    return None


# Date labels the search agent adds; they must never end up inside a quote.
ANNOTATION = re.compile(r"\[(?:published|event|undated)\b|\((?:date of the event|event date|publish(?:ed)? date)\)",
                        re.IGNORECASE)

# "low" needs words saying conditions are normal, not just a list of current facts.
T2_NO_CHANGE = re.compile(
    r"\b(no change|unchanged|maintain(?:s|ed|ing)?|no plans?|not (?:be )?changed|will not (?:change|raise|increase)"
    r"|remain(?:s|ed)? (?:at|the same|unchanged)|no (?:new|additional|further) (?:tariffs?|dut(?:y|ies)|levies))\b",
    re.IGNORECASE)
NORMAL_CONDITIONS = re.compile(
    r"\b(normal(?:ly)?|stable|stability|smooth(?:ly)?|uncongested|low congestion|business as usual|calm"
    r"|peaceful|orderly|on schedule|unaffected|resumed|uninterrupted|not subject to"
    r"|no\s+(?:\w+\s+){0,3}(?:disruptions?|delays?|congestion|restrictions?|controls?|sanctions?|unrest|backlogs?))\b",
    re.IGNORECASE)


def states_normal_conditions(signal_id: str, quote: str) -> bool:
    return bool((T2_NO_CHANGE if signal_id == "T2" else NORMAL_CONDITIONS).search(quote))


def duty_rates_in_text(text: str) -> tuple[set[float], set[float]]:
    """Return (duty-like percentages, VAT/GST/IGST percentages) written in the text.

    A percentage directly attached to a VAT/GST/IGST label counts as tax, not duty.
    "Duty-free" style phrases count as a written 0% duty.
    """
    tax_spans = {m.span(1) for p in (TAX_BEFORE, TAX_AFTER) for m in p.finditer(text)}
    duty, tax = set(), set()
    for m in PERCENT.finditer(text):
        (tax if m.span(1) in tax_spans else duty).add(float(m.group(1)))
    if DUTY_FREE.search(text):
        duty.add(0.0)
    return duty, tax


# --- Moved from the record_evidence tool (adapters/agents/adk/record_evidence.py) -----------------

SOURCE_ID = re.compile(r"^\[?(src-[0-9a-f]{6})\]?$")  # how agents cite a grounding chunk
# Quotes that describe the search outcome rather than the world.
NO_NEWS = re.compile(
    r"\b(no (relevant |recent |new )?(news|results?|information|articles?|reports?|coverage|data)"
    r"( (was|were))? (found|available|returned)|could ?n[o']t find|unable to find|did not find"
    r"|nothing (relevant )?(was )?found|no evidence (was )?found)\b",
    re.IGNORECASE,
)
_MONTH_WORD = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
# A T2 quote that names when a change applies, e.g. "effective January 1, 2027" or "from 2027-01-01".
STATED_EFFECTIVE_DATE = re.compile(
    r"\b(?:effective|takes? effect|took effect|in effect|from|starting|beginning|as of|on)\b[^.;]{0,20}?"
    rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|\b{_MONTH_WORD}\b\.?\s+\d{{1,2}}|\b\d{{1,2}}\s+{_MONTH_WORD}\b)",
    re.IGNORECASE,
)


def key_terms(scope: str | None) -> list[str]:
    """Names in a scope such as 'lane|Taiwan → India' that a rationale must mention."""
    if not scope:
        return []
    parts = scope.split("|")[1:]
    return [t.strip() for p in parts for t in p.split("→") if t.strip()]


def mentions_key(rationale: str, terms: list[str]) -> bool:
    """Loose match for rationales: substring, case-insensitive; HS codes also match with dots or spaces."""
    text = rationale.lower()
    digits = re.sub(r"[.\s]", "", text)
    return any(t.lower() in text or (t.isdigit() and t in digits) for t in terms)
