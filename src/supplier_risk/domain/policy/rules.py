"""Evidence rules. One rule = one pure function with a stable id and a version.

A rule reads a Candidate (the record plus its typed context) and returns PASS, reject(reason) or
warn(reason). Bump a rule's version whenever its behavior changes; that changes rules_version.

RECORD_RULES runs in order and stops at the first rejection, so the agent gets one actionable
error at a time. A rule may rely on every earlier rule having passed (e.g. the date rules read the
search line that QUOTE_ANCHORED_TO_LINE found). Order is behavior: keep it stable.

RUN_RULES judge a record against the rest of the run (they need more than one record).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal

from supplier_risk.domain.models import MAX_QUOTE_WORDS
from supplier_risk.domain.policy.context import Candidate
from supplier_risk.domain.policy.text import (
    ANNOTATION,
    NO_NEWS,
    STATED_EFFECTIVE_DATE,
    dates_in_text,
    duty_rates_in_text,
    mentions_any,
    mentions_key,
    normalize_quote,
    states_normal_conditions,
)
from supplier_risk.domain.signals import HIGH_SEVERITY_PHRASES, LEVEL_SCORES
from supplier_risk.domain.sources import LOW_MAX_TIER

# Version of the policy code the rules share: domain/policy/text.py, context.py, engine.py and the
# non-rule code in this module (constants, helpers, Outcome/Rule). Bump it whenever any of that
# changes behavior; the rules lockfile (rules.lock.json) fails CI if you don't. Part of rules_version.
SHARED_VERSION = 1

MAX_RATIONALE_WORDS = 40
DATE_BASES = ("published", "event")
VALUE_BASES = ("exact", "range_max")
LANE_SIGNALS = {"G3", "L2"}
STANDING_RULE_SIGNALS = {"G2", "T1"}  # laws and tariff schedules: date them by publish/update date
SIGNALS_BY_AGENT: dict[str, set[str]] = {
    "geo_tariff_agent": {"G1", "G2", "T1", "T2"},
    "logistics_agent": {"G3", "L1", "L2"},  # G3 and L2 share the lane grain
}


# --- Outcomes and the rule type -------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    kind: Literal["pass", "reject", "warn"]
    reason: str | None = None


PASS = Outcome("pass")


def reject(reason: str) -> Outcome:
    return Outcome("reject", reason)


def warn(reason: str) -> Outcome:
    return Outcome("warn", reason)


@dataclass(frozen=True)
class Rule:
    id: str
    version: int
    check: Callable[[Candidate], Outcome]

    def __call__(self, c: Candidate) -> Outcome:
        return self.check(c)


def rule(rule_id: str, version: int = 1) -> Callable[[Callable[[Candidate], Outcome]], Rule]:
    def wrap(fn: Callable[[Candidate], Outcome]) -> Rule:
        return Rule(rule_id, version, fn)

    return wrap


# --- Which signal may be recorded -------------------------------------------------------------------


@rule("SIGNAL_KNOWN")
def signal_known(c: Candidate) -> Outcome:
    return PASS if c.signal is not None else reject(f"unknown signal_id {c.args.signal_id!r}")


@rule("SIGNAL_FROM_SEARCH")
def signal_from_search(c: Candidate) -> Outcome:
    assert c.signal is not None
    return PASS if c.signal.origin == "search" else reject(f"{c.signal_id} comes from the CSV; don't record it")


@rule("SIGNAL_ALLOWED_FOR_AGENT")
def signal_allowed_for_agent(c: Candidate) -> Outcome:
    allowed = SIGNALS_BY_AGENT.get(c.ctx.agent_name)
    if allowed is not None and c.signal_id not in allowed:
        return reject(f"{c.ctx.agent_name} may only record {sorted(allowed)}")
    return PASS


@rule("SIGNAL_IN_RUN")
def signal_in_run(c: Candidate) -> Outcome:
    run_signals = c.ctx.run_signals
    if run_signals and c.signal_id not in run_signals:
        return reject(f"this run covers only {sorted(run_signals)}; don't record {c.signal_id} here")
    return PASS


# --- Level or value -----------------------------------------------------------------------------------


@rule("CATEGORICAL_NEEDS_LEVEL")
def categorical_needs_level(c: Candidate) -> Outcome:
    assert c.signal is not None
    if c.signal.kind != "categorical":
        return PASS
    if c.level not in LEVEL_SCORES:
        return reject(f"{c.signal_id} needs level in {list(LEVEL_SCORES)}; got {c.args.level!r}")
    if c.args.value is not None or c.value_basis is not None:
        return reject(f"{c.signal_id} is categorical: pass level, not value or value_basis")
    return PASS


@rule("NUMERIC_NEEDS_VALUE")
def numeric_needs_value(c: Candidate) -> Outcome:
    assert c.signal is not None
    if c.signal.kind == "categorical":
        return PASS
    if c.level is not None:
        return reject(f"{c.signal_id} is numeric: pass value (customs duty rate in %), not level")
    if c.args.value is None or c.args.value < 0:
        return reject(f"{c.signal_id} needs value = the customs duty rate in percent (>= 0), as written in the quote")
    return PASS


# --- The quote ----------------------------------------------------------------------------------------------


@rule("QUOTE_REQUIRED")
def quote_required(c: Candidate) -> Outcome:
    return PASS if c.quote else reject("quote is required: words from the source that justify the level or value")


@rule("QUOTE_MAX_WORDS")
def quote_max_words(c: Candidate) -> Outcome:
    words = len(c.quote.split())
    return PASS if words <= MAX_QUOTE_WORDS else reject(f"quote has {words} words; max is {MAX_QUOTE_WORDS}")


@rule("QUOTE_NOT_NO_NEWS")
def quote_not_no_news(c: Candidate) -> Outcome:
    if NO_NEWS.search(c.quote):
        return reject(
            "'no news found' is not evidence. Record low only with a dated source "
            "that describes the current state; otherwise leave the signal missing"
        )
    return PASS


@rule("QUOTE_NO_DATE_LABELS")
def quote_no_date_labels(c: Candidate) -> Outcome:
    if ANNOTATION.search(c.quote):
        return reject(
            "the quote must contain only source text: drop the [published …]/[event …] "
            "date label and any '(event date)' notes"
        )
    return PASS


@rule("QUOTE_NOT_REUSED_IN_SESSION")
def quote_not_reused_in_session(c: Candidate) -> Outcome:
    for signal_id, quote in c.ctx.session_quotes:
        if normalize_quote(quote) == c.normalized_quote:
            return reject(
                f"this quote is already recorded for {signal_id}; each quote may support "
                f"only one signal. Find a source specific to {c.signal_id} or leave it missing"
            )
    return PASS


# --- T1: the value is quoted, never calculated -----------------------------------------------------------


def _is_numeric(c: Candidate) -> bool:
    return c.signal is not None and c.signal.kind == "numeric"


def _t1_value(c: Candidate) -> float:
    assert c.args.value is not None
    return round(float(c.args.value), 4)


@rule("T1_VALUE_BASIS_SET")
def t1_value_basis_set(c: Candidate) -> Outcome:
    if _is_numeric(c) and c.value_basis not in VALUE_BASES:
        return reject(
            f"T1 needs value_basis in {list(VALUE_BASES)}: exact for one stated rate, "
            "range_max for the highest of a range"
        )
    return PASS


@rule("T1_NOT_A_TAX_RATE")
def t1_not_a_tax_rate(c: Candidate) -> Outcome:
    if not _is_numeric(c):
        return PASS
    duty, tax = duty_rates_in_text(c.quote)
    v = _t1_value(c)
    if v in {round(t, 4) for t in tax} and v not in {round(d, 4) for d in duty}:
        return reject(
            f"{c.args.value}% is a VAT/GST/IGST rate. T1 is the customs duty only; quote the duty rate "
            "and leave VAT, GST and IGST out"
        )
    return PASS


@rule("T1_VALUE_IN_QUOTE")
def t1_value_in_quote(c: Candidate) -> Outcome:
    if not _is_numeric(c):
        return PASS
    duty, _ = duty_rates_in_text(c.quote)
    if _t1_value(c) not in {round(d, 4) for d in duty}:
        written = sorted(duty) or "none"
        return reject(
            f"T1 value {c.args.value}% does not appear in the quote (duty rates written there: {written}). "
            "Quote the source text that states the rate; never calculate it, and don't add duties together"
        )
    return PASS


@rule("T1_RANGE_MAX_IS_HIGHEST")
def t1_range_max_is_highest(c: Candidate) -> Outcome:
    if not _is_numeric(c) or c.value_basis != "range_max":
        return PASS
    duty, _ = duty_rates_in_text(c.quote)
    if len(duty) < 2 or _t1_value(c) != round(max(duty), 4):
        return reject(
            f"value_basis range_max needs the quote to show a range and the value to be its highest "
            f"duty rate ({max(duty)}%)"
        )
    return PASS


# --- The rationale ------------------------------------------------------------------------------------------


@rule("RATIONALE_REQUIRED")
def rationale_required(c: Candidate) -> Outcome:
    if not c.rationale:
        return reject("rationale is required: one sentence linking the quote to this specific key")
    return PASS


@rule("RATIONALE_MAX_WORDS")
def rationale_max_words(c: Candidate) -> Outcome:
    if len(c.rationale.split()) > MAX_RATIONALE_WORDS:
        return reject(f"rationale must be one sentence of at most {MAX_RATIONALE_WORDS} words")
    return PASS


@rule("RATIONALE_NAMES_KEY")
def rationale_names_key(c: Candidate) -> Outcome:
    terms = c.scope_terms
    if terms and not mentions_key(c.rationale, list(c.ctx.key_terms) or terms):
        return reject(
            f"rationale must tie the quote to this key; name it ({', '.join(terms)}). "
            "If the quote is general background, don't record the signal"
        )
    return PASS


# --- The source and the line the quote came from ------------------------------------------------------


@rule("SOURCE_RESOLVES")
def source_resolves(c: Candidate) -> Outcome:
    return reject(c.source.error) if c.source.error else PASS


@rule("QUOTE_ANCHORED_TO_LINE")
def quote_anchored_to_line(c: Candidate) -> Outcome:
    if c.line is None:
        return reject(
            "the quote must be copied from one search result line attributed to this source "
            "(the line tagged with its [src-…] id). Copy the words exactly; use '...' only to "
            "skip words within that line"
        )
    return PASS


@rule("KEY_NAMED_IN_LINE")
def key_named_in_line(c: Candidate) -> Outcome:
    names = list(c.ctx.key_terms)
    if names and not mentions_any(f"{c.quote} {c.line}", names):
        where = "a place on this lane's route" if c.signal_id in LANE_SIGNALS else "the key"
        return reject(
            f"the quote's own search line doesn't name {where} (expected one of: "
            f"{', '.join(names[:12])}). Places off the route and general background don't "
            "count; leave the signal missing"
        )
    return PASS


# --- Dates ----------------------------------------------------------------------------------------------------


@rule("EVIDENCE_DATE_FORMAT")
def evidence_date_format(c: Candidate) -> Outcome:
    _, err = c.evidence_date
    return reject(err) if err else PASS


@rule("LOW_NEEDS_DATE")
def low_needs_date(c: Candidate) -> Outcome:
    published, _ = c.evidence_date
    if published is None and c.level == "low":
        return reject("level 'low' needs a dated source showing normal conditions; no date was given")
    return PASS


@rule("DATE_BASIS_VALID")
def date_basis_valid(c: Candidate) -> Outcome:
    published, _ = c.evidence_date
    if published is not None and c.date_basis not in DATE_BASES:
        return reject(
            f"date_basis must be one of {list(DATE_BASES)}: published if the text gives the "
            "article's publish date, event if it gives the date of the event"
        )
    return PASS


@rule("STANDING_RULE_PUBLISH_DATE")
def standing_rule_publish_date(c: Candidate) -> Outcome:
    published, _ = c.evidence_date
    if published is not None and c.signal_id in STANDING_RULE_SIGNALS and c.date_basis != "published":
        return reject(
            f"{c.signal_id} describes a standing rule, so evidence_date must be the source's publish or "
            "update date (date_basis=published). Put a law's enactment or effective date in "
            "effective_date; if the source states no publish date, pass evidence_date=null"
        )
    return PASS


@rule("DATE_IN_SOURCE_TEXT")
def date_in_source_text(c: Candidate) -> Outcome:
    published, _ = c.evidence_date
    if published is None:
        return PASS
    written = dates_in_text(f"{c.quote} {c.line}")
    if published not in written:
        shown = ", ".join(str(d) for d in sorted(written)) or "none"
        return reject(
            f"evidence_date {published} is not written in the quote or its search line "
            f"(dates found there: {shown}). Use a date from the text, or evidence_date=null "
            "if the text gives none"
        )
    return PASS


@rule("DATE_NOT_AFTER_AS_OF")
def date_not_after_as_of(c: Candidate) -> Outcome:
    published, _ = c.evidence_date
    as_of = c.ctx.as_of
    if published is not None and as_of and published > as_of:
        return reject(f"evidence_date {published} is after the assessment date {as_of}")
    return PASS


@rule("EFFECTIVE_DATE_FORMAT")
def effective_date_format(c: Candidate) -> Outcome:
    _, err = c.effective_date
    return reject(err) if err else PASS


@rule("T2_EFFECTIVE_DATE_STATED")
def t2_effective_date_stated(c: Candidate) -> Outcome:
    effective, _ = c.effective_date
    if c.signal_id == "T2" and effective is None and STATED_EFFECTIVE_DATE.search(c.quote):
        return reject(
            "the quote states when the change takes effect: pass it as effective_date "
            "(YYYY-MM-DD). evidence_date stays the publish or event date"
        )
    return PASS


# --- "low" must be earned: grounded, tier 1-2, normal-conditions wording ---------------------------------------


@rule("LOW_NEEDS_GROUNDED_SOURCE")
def low_needs_grounded_source(c: Candidate) -> Outcome:
    if c.level == "low" and not c.source_fields["source_verified"]:
        return reject("level 'low' needs a source from this session's search results ([src-xxxxxx])")
    return PASS


@rule("LOW_NEEDS_TIER_1_2")
def low_needs_tier_1_2(c: Candidate) -> Outcome:
    if c.level == "low" and c.tier > LOW_MAX_TIER:
        domain = c.source_fields["source_domain"] or "this source"
        return reject(
            f"level 'low' needs a tier 1 (official) or tier 2 (established press) source; "
            f"{domain} is tier {c.tier}. A tier 3 source may support medium, high or severe only"
        )
    return PASS


@rule("LOW_NEEDS_NORMAL_WORDING")
def low_needs_normal_wording(c: Candidate) -> Outcome:
    if c.level == "low" and not states_normal_conditions(c.signal_id, c.quote):
        need = (
            "wording such as 'no change', 'unchanged', 'maintained' or 'no plans'"
            if c.signal_id == "T2"
            else "a statement that conditions are normal (e.g. 'operating normally', 'no delays', 'stable')"
        )
        return reject(
            f"level 'low' needs {need} in the quote, not just a list of current facts. "
            "Otherwise leave the signal missing"
        )
    return PASS


# --- Warnings (never reject) --------------------------------------------------------------------------------------


@rule("LEVEL_SEVERITY_PHRASE")
def level_severity_phrase(c: Candidate) -> Outcome:
    """A quote with high-severity wording but a low or medium level: flag it for review."""
    if c.level in ("low", "medium"):
        hit = mentions_any(c.quote, list(HIGH_SEVERITY_PHRASES))
        if hit:
            return warn(
                f"quote says '{hit}', which usually means high or severe, but the level is {c.level}. "
                "Check the rubric; re-record if the level is wrong"
            )
    return PASS


RECORD_RULES: tuple[Rule, ...] = (
    signal_known,
    signal_from_search,
    signal_allowed_for_agent,
    signal_in_run,
    categorical_needs_level,
    numeric_needs_value,
    quote_required,
    quote_max_words,
    quote_not_no_news,
    quote_no_date_labels,
    quote_not_reused_in_session,
    t1_value_basis_set,
    t1_not_a_tax_rate,
    t1_value_in_quote,
    t1_range_max_is_highest,
    rationale_required,
    rationale_max_words,
    rationale_names_key,
    source_resolves,
    quote_anchored_to_line,
    key_named_in_line,
    evidence_date_format,
    low_needs_date,
    date_basis_valid,
    standing_rule_publish_date,
    date_in_source_text,
    date_not_after_as_of,
    effective_date_format,
    t2_effective_date_stated,
    low_needs_grounded_source,
    low_needs_tier_1_2,
    low_needs_normal_wording,
    level_severity_phrase,
)


# --- Run-level rules ------------------------------------------------------------------------------------------------

QUOTE_NOT_REUSED_IN_RUN = "QUOTE_NOT_REUSED_IN_RUN"
QUOTE_NOT_REUSED_IN_RUN_VERSION = 1


def quote_not_reused_in_run(quote: str, used: Mapping[str, str]) -> Outcome:
    """Each quote may support one record per run. `used` maps normalized quotes to who used them
    first (e.g. "G1 for country|Taiwan")."""
    first = used.get(normalize_quote(quote))
    return reject(f"quote already used by {first}") if first is not None else PASS


RUN_RULES: tuple[tuple[str, int], ...] = ((QUOTE_NOT_REUSED_IN_RUN, QUOTE_NOT_REUSED_IN_RUN_VERSION),)
