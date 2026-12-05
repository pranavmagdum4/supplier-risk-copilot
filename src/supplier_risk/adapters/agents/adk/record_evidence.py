"""record_evidence (agent tool) plus saving and loading runs.

record_evidence returns {"status": "error", ...} instead of raising, so the agent
can read the problem and retry. Each record goes under its own state key so
parallel tool calls can't overwrite each other.
"""

import re
import uuid
from collections.abc import Mapping
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from google.adk.tools import ToolContext

from supplier_risk.domain.models import MAX_QUOTE_WORDS, Run
from supplier_risk.domain.signals import HIGH_SEVERITY_PHRASES, LEVEL_SCORES, SIGNALS
from supplier_risk import config
from supplier_risk.adapters.agents.adk.grounding import GROUNDING_PREFIX, sources_in_state
from supplier_risk.domain.sources import LOW_MAX_TIER, source_tier
from supplier_risk.domain.policy.text import (
    ANNOTATION,
    anchor_line,
    dates_in_text,
    duty_rates_in_text,
    mentions_any,
    normalize_quote,
    states_normal_conditions,
    strip_src_markers,
)

LANE_SIGNALS = {"G3", "L2"}
STANDING_RULE_SIGNALS = {"G2", "T1"}  # laws and tariff schedules: date them by publish/update date
STATE_SEARCH_CALLS = "search_calls"  # search_agent calls made in this evidence-agent run

EVIDENCE_PREFIX = "evidence:"
STATE_KEY_TERMS = "key_terms"  # set by the workflow: names that count as naming this key
MAX_RATIONALE_WORDS = 40
DATE_BASES = ("published", "event")
VALUE_BASES = ("exact", "range_max")
STATE_AS_OF = "as_of"
STATE_SCOPE = "scope"
STATE_SIGNALS = "signals"  # set by the workflow: the signals this run may record

SIGNALS_BY_AGENT: dict[str, set[str]] = {
    "geo_tariff_agent": {"G1", "G2", "T1", "T2"},
    "logistics_agent": {"G3", "L1", "L2"},  # G3 and L2 share the lane grain
}
SOURCE_ID = re.compile(r"^\[?(src-[0-9a-f]{6})\]?$")
# Quotes that describe the search outcome rather than the world.
NO_NEWS = re.compile(
    r"\b(no (relevant |recent |new )?(news|results?|information|articles?|reports?|coverage|data)"
    r"( (was|were))? (found|available|returned)|could ?n[o']t find|unable to find|did not find"
    r"|nothing (relevant )?(was )?found|no evidence (was )?found)\b",
    re.IGNORECASE,
)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
# A T2 quote that names when a change applies, e.g. "effective January 1, 2027" or "from 2027-01-01".
STATED_EFFECTIVE_DATE = re.compile(
    r"\b(?:effective|takes? effect|took effect|in effect|from|starting|beginning|as of|on)\b[^.;]{0,20}?"
    rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|\b{_MONTH}\b\.?\s+\d{{1,2}}|\b\d{{1,2}}\s+{_MONTH}\b)",
    re.IGNORECASE,
)


def _error(msg: str) -> dict:
    return {"status": "error", "error": msg, "hint": "Fix the problem and call record_evidence "
            "again, or leave the signal missing if no dated, key-specific source supports it."}


def _as_of(state: Mapping[str, Any]) -> date | None:
    """The run's assessment date, if the workflow set one. Never defaults to today."""
    raw = state.get(STATE_AS_OF)
    return date.fromisoformat(raw) if raw else None


def _resolve_source(source: str, state: Mapping[str, Any]) -> tuple[dict | None, list[str], str | None]:
    """Return (record fields, grounding snippets, error). Grounding ids resolve to the grounding URI."""
    source = (source or "").strip()
    if not source:
        return None, [], "source is required: cite a [src-xxxxxx] id from the search results"
    m = SOURCE_ID.match(source)
    hit = None
    if m:
        hit = state.get(GROUNDING_PREFIX + m.group(1))
        if hit is None:
            return None, [], (f"unknown source id {m.group(1)}: use an id that appears in this "
                              "session's search results")
    elif not source.startswith(("http://", "https://")):
        return None, [], "source must be a [src-xxxxxx] id from the search results (or a full URL)"
    else:
        hit = next((s.model_dump() for s in sources_in_state(state) if s.uri == source), None)
    if hit is None:
        return {"source": source, "source_title": None, "source_domain": urlparse(source).hostname,
                "source_verified": False}, [], None
    return ({"source": hit["uri"], "source_title": hit.get("title"),
             "source_domain": hit.get("domain"), "source_verified": True},
            hit.get("snippets", []), None)


def _parse_iso(raw: str | None, name: str) -> tuple[date | None, str | None]:
    if raw is None or not str(raw).strip() or str(raw).strip().lower() in ("null", "none"):
        return None, None
    try:
        return date.fromisoformat(str(raw).strip()), None
    except ValueError:
        return None, f"{name} must be YYYY-MM-DD or null; got {raw!r}"


def key_terms(scope: str | None) -> list[str]:
    """Names in a scope such as 'lane|Taiwan → India' that a rationale must mention."""
    if not scope:
        return []
    parts = scope.split("|")[1:]
    return [t.strip() for p in parts for t in p.split("→") if t.strip()]


def _mentions_key(rationale: str, terms: list[str]) -> bool:
    text = rationale.lower()
    digits = re.sub(r"[.\s]", "", text)
    return any(t.lower() in text or (t.isdigit() and t in digits) for t in terms)


def _check_t1_value(value: float, basis: str | None, quote: str) -> str | None:
    if basis not in VALUE_BASES:
        return f"T1 needs value_basis in {list(VALUE_BASES)}: exact for one stated rate, range_max for the highest of a range"
    duty, tax = duty_rates_in_text(quote)
    v = round(float(value), 4)
    if v in {round(t, 4) for t in tax} and v not in {round(d, 4) for d in duty}:
        return (f"{value}% is a VAT/GST/IGST rate. T1 is the customs duty only; quote the duty rate "
                "and leave VAT, GST and IGST out")
    if v not in {round(d, 4) for d in duty}:
        written = sorted(duty) or "none"
        return (f"T1 value {value}% does not appear in the quote (duty rates written there: {written}). "
                "Quote the source text that states the rate; never calculate it, and don't add duties together")
    if basis == "range_max" and (len(duty) < 2 or v != round(max(duty), 4)):
        return (f"value_basis range_max needs the quote to show a range and the value to be its highest "
                f"duty rate ({max(duty)}%)")
    return None


def validate_evidence(agent_name: str, state: Mapping[str, Any], args: Mapping[str, Any]) -> tuple[dict | None, str | None]:
    """Pure validation of record_evidence arguments. Returns (record, None) or (None, error)."""
    sid = (args.get("signal_id") or "").strip().upper()
    defn = SIGNALS.get(sid)
    if defn is None:
        return None, f"unknown signal_id {args.get('signal_id')!r}"
    if defn.origin != "search":
        return None, f"{sid} comes from the CSV; don't record it"
    allowed = SIGNALS_BY_AGENT.get(agent_name)
    if allowed is not None and sid not in allowed:
        return None, f"{agent_name} may only record {sorted(allowed)}"
    run_signals = state.get(STATE_SIGNALS)
    if run_signals and sid not in run_signals:
        return None, f"this run covers only {sorted(run_signals)}; don't record {sid} here"

    level, value, basis = args.get("level"), args.get("value"), args.get("value_basis")
    lvl = (level or "").strip().lower() or None
    basis = (basis or "").strip().lower() or None
    if defn.kind == "categorical":
        if lvl not in LEVEL_SCORES:
            return None, f"{sid} needs level in {list(LEVEL_SCORES)}; got {level!r}"
        if value is not None or basis is not None:
            return None, f"{sid} is categorical: pass level, not value or value_basis"
    else:  # T1
        if lvl is not None:
            return None, f"{sid} is numeric: pass value (customs duty rate in %), not level"
        if value is None or value < 0:
            return None, f"{sid} needs value = the customs duty rate in percent (>= 0), as written in the quote"

    q = strip_src_markers(args.get("quote") or "")
    if not q:
        return None, "quote is required: words from the source that justify the level or value"
    if len(q.split()) > MAX_QUOTE_WORDS:
        return None, f"quote has {len(q.split())} words; max is {MAX_QUOTE_WORDS}"
    if NO_NEWS.search(q):
        return None, ("'no news found' is not evidence. Record low only with a dated source "
                      "that describes the current state; otherwise leave the signal missing")
    if ANNOTATION.search(q):
        return None, ("the quote must contain only source text: drop the [published …]/[event …] "
                      "date label and any '(event date)' notes")
    nq = normalize_quote(q)
    for prior in evidence_in_state(state):
        if normalize_quote(prior.get("quote", "")) == nq:
            return None, (f"this quote is already recorded for {prior['signal_id']}; each quote may support "
                          f"only one signal. Find a source specific to {sid} or leave it missing")
    if defn.kind == "numeric":
        err = _check_t1_value(value, basis, q)
        if err:
            return None, err

    rationale = " ".join((args.get("rationale") or "").split())
    if not rationale:
        return None, "rationale is required: one sentence linking the quote to this specific key"
    if len(rationale.split()) > MAX_RATIONALE_WORDS:
        return None, f"rationale must be one sentence of at most {MAX_RATIONALE_WORDS} words"
    scope_terms = key_terms(state.get(STATE_SCOPE))
    if scope_terms and not _mentions_key(rationale, state.get(STATE_KEY_TERMS) or scope_terms):
        return None, (f"rationale must tie the quote to this key; name it ({', '.join(scope_terms)}). "
                      "If the quote is general background, don't record the signal")

    src, snippets, err = _resolve_source(args.get("source"), state)
    if err:
        return None, err
    line = anchor_line(q, snippets)
    if line is None:
        return None, ("the quote must be copied from one search result line attributed to this source "
                      "(the line tagged with its [src-…] id). Copy the words exactly; use '...' only to "
                      "skip words within that line")
    key_names = state.get(STATE_KEY_TERMS)
    if key_names and not mentions_any(f"{q} {line}", key_names):
        where = "a place on this lane's route" if sid in LANE_SIGNALS else "the key"
        return None, (f"the quote's own search line doesn't name {where} (expected one of: "
                      f"{', '.join(key_names[:12])}). Places off the route and general background don't "
                      "count; leave the signal missing")
    tier = source_tier(src["source_domain"], config.tier_table())

    pub, err = _parse_iso(args.get("evidence_date"), "evidence_date")
    if err:
        return None, err
    date_basis = (args.get("date_basis") or "").strip().lower() or None
    if pub is None:
        date_basis = None
        if lvl == "low":
            return None, "level 'low' needs a dated source showing normal conditions; no date was given"
    else:
        if date_basis not in DATE_BASES:
            return None, (f"date_basis must be one of {list(DATE_BASES)}: published if the text gives the "
                          "article's publish date, event if it gives the date of the event")
        if sid in STANDING_RULE_SIGNALS and date_basis != "published":
            return None, (f"{sid} describes a standing rule, so evidence_date must be the source's publish or "
                          "update date (date_basis=published). Put a law's enactment or effective date in "
                          "effective_date; if the source states no publish date, pass evidence_date=null")
        written = dates_in_text(f"{q} {line}")
        if pub not in written:
            shown = ", ".join(str(d) for d in sorted(written)) or "none"
            return None, (f"evidence_date {pub} is not written in the quote or its search line "
                          f"(dates found there: {shown}). Use a date from the text, or evidence_date=null "
                          "if the text gives none")
        as_of = _as_of(state)
        if as_of and pub > as_of:
            return None, f"evidence_date {pub} is after the assessment date {as_of}"

    effective, err = _parse_iso(args.get("effective_date"), "effective_date")
    if err:
        return None, err
    if sid == "T2" and effective is None and STATED_EFFECTIVE_DATE.search(q):
        return None, ("the quote states when the change takes effect: pass it as effective_date "
                      "(YYYY-MM-DD). evidence_date stays the publish or event date")
    if lvl == "low":
        if not src["source_verified"]:
            return None, "level 'low' needs a source from this session's search results ([src-xxxxxx])"
        if tier > LOW_MAX_TIER:
            return None, (f"level 'low' needs a tier 1 (official) or tier 2 (established press) source; "
                          f"{src['source_domain'] or 'this source'} is tier {tier}. A tier 3 source may "
                          "support medium, high or severe only")
        if not states_normal_conditions(sid, q):
            need = ("wording such as 'no change', 'unchanged', 'maintained' or 'no plans'" if sid == "T2"
                    else "a statement that conditions are normal (e.g. 'operating normally', 'no delays', 'stable')")
            return None, (f"level 'low' needs {need} in the quote, not just a list of current facts. "
                          "Otherwise leave the signal missing")

    level_warning = None
    if lvl in ("low", "medium"):
        hit = mentions_any(q, list(HIGH_SEVERITY_PHRASES))
        if hit:
            level_warning = (f"quote says '{hit}', which usually means high or severe, but the level is {lvl}. "
                             "Check the rubric; re-record if the level is wrong")

    return {
        "signal_id": sid, "level": lvl, "value": value, "value_basis": basis, "quote": q,
        "level_warning": level_warning,
        "rationale": rationale, "evidence_date": pub.isoformat() if pub else None,
        "date_basis": date_basis, "effective_date": effective.isoformat() if effective else None,
        **src, "source_tier": tier, "scope": state.get(STATE_SCOPE),
    }, None


def record_evidence(
    signal_id: str,
    source: str,
    quote: str,
    rationale: str,
    tool_context: ToolContext,
    evidence_date: str | None = None,
    date_basis: str | None = None,
    level: str | None = None,
    value: float | None = None,
    value_basis: str | None = None,
    effective_date: str | None = None,
) -> dict:
    """Record one piece of evidence for a search signal. The engine scores it later.

    Args:
      signal_id: One of the signals this run covers (named in the user message):
        G1, G2, T1, T2 (geo/tariff agent) or G3, L1, L2 (logistics agent).
      source: The [src-xxxxxx] id shown next to the fact in the search results.
      quote: Words from the source (25 words or fewer) that justify the level or value.
      rationale: One sentence linking the quote to this specific key (name the country, item,
        HS code, lane or port). Required.
      evidence_date: A date written in the quote or in that source's search snippet, as
        YYYY-MM-DD. Use null if the text gives no date (the engine then treats it as stale).
        Never use today's date unless the text says it.
      date_basis: "published" if evidence_date is the source's publish date, "event" if it is the
        date of the event described. Required when evidence_date is set.
      level: For categorical signals (all except T1): one of low, medium, high, severe.
      value: For T1 only: the customs duty rate in percent exactly as written in the quote
        (e.g. 20 for "20% BCD"). Exclude VAT, GST and IGST. Never calculate or add rates.
      value_basis: For T1 only: "exact" for one stated rate, "range_max" for the highest rate of
        a range across sub-codes.
      effective_date: When the change takes or took effect, YYYY-MM-DD, if the source states it.
        Required for T2 when the source gives one. May be in the future.
    """
    state = tool_context.state.to_dict()
    record, err = validate_evidence(tool_context.agent_name, state, {
        "signal_id": signal_id, "source": source, "quote": quote, "rationale": rationale,
        "evidence_date": evidence_date, "date_basis": date_basis, "level": level, "value": value,
        "value_basis": value_basis, "effective_date": effective_date,
    })
    if err:
        return _error(err)
    record["retrieved_at"] = datetime.now(timezone.utc).isoformat()
    record["record_id"] = uuid.uuid4().hex[:12]
    tool_context.state[EVIDENCE_PREFIX + record["record_id"]] = record

    result = {"status": "recorded", "signal_id": record["signal_id"],
              "source_verified": record["source_verified"]}
    if record.get("level_warning"):
        result["warning"] = record["level_warning"]
    defn, as_of = SIGNALS[record["signal_id"]], _as_of(state)
    if record["evidence_date"] is None:
        result["note"] = "no date in the text, so the engine treats this as stale and ignores it"
    elif as_of and defn.stale_after_days is not None:
        age = (as_of - date.fromisoformat(record["evidence_date"])).days
        if age > defn.stale_after_days:
            result["note"] = (f"source is {age} days old; {defn.id} goes stale after "
                              f"{defn.stale_after_days} days, so the engine will ignore it. "
                              "Record a newer source if one exists.")
    return result


def evidence_in_state(state: Mapping[str, Any]) -> list[dict]:
    return [v for k, v in state.items() if k.startswith(EVIDENCE_PREFIX)]


# --- Runs on disk ------------------------------------------------------------------


def run_path(run_id: str, runs_dir: Path | None = None) -> Path:
    return (runs_dir or config.RUNS_DIR) / f"{run_id}.json"


def save_run(run: Run, runs_dir: Path | None = None) -> Path:
    path = run_path(run.run_id, runs_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(run.model_dump_json(indent=2))
    return path


def load_run(run_id: str, runs_dir: Path | None = None) -> Run:
    return Run.model_validate_json(run_path(run_id, runs_dir).read_text())


def list_runs(runs_dir: Path | None = None) -> list[str]:
    """Run ids, newest file first."""
    files = sorted((runs_dir or config.RUNS_DIR).glob("*.json"),
                   key=lambda p: p.stat().st_mtime, reverse=True)
    return [p.stem for p in files]


def latest_run(runs_dir: Path | None = None) -> Run | None:
    ids = list_runs(runs_dir)
    return load_run(ids[0], runs_dir) if ids else None
