"""Find dates and duty rates written in source text. Pure functions, no I/O."""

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
