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

from engine.models import MAX_QUOTE_WORDS, Run
from engine.signals import LEVEL_SCORES, SIGNALS
from supplier_risk_copilot import config
from supplier_risk_copilot.tools.grounding import GROUNDING_PREFIX, sources_in_state

EVIDENCE_PREFIX = "evidence:"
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
            "again, or leave the signal missing if no dated source supports it."}


def _as_of(state: Mapping[str, Any]) -> date:
    raw = state.get(STATE_AS_OF)
    return date.fromisoformat(raw) if raw else date.today()


def _resolve_source(source: str, state: Mapping[str, Any]) -> tuple[dict | None, str | None]:
    """Return (record fields, error). Grounding ids resolve to the grounding URI."""
    source = (source or "").strip()
    if not source:
        return None, "source is required: cite a [src-xxxxxx] id from the search results"
    m = SOURCE_ID.match(source)
    if m:
        hit = state.get(GROUNDING_PREFIX + m.group(1))
        if hit is None:
            return None, (f"unknown source id {m.group(1)}: use an id that appears in this "
                          "session's search results")
        return {"source": hit["uri"], "source_title": hit.get("title"),
                "source_domain": hit.get("domain"), "source_verified": True}, None
    if not source.startswith(("http://", "https://")):
        return None, "source must be a [src-xxxxxx] id from the search results (or a full URL)"
    for s in sources_in_state(state):
        if s.uri == source:
            return {"source": s.uri, "source_title": s.title, "source_domain": s.domain,
                    "source_verified": True}, None
    return {"source": source, "source_title": None,
            "source_domain": urlparse(source).hostname, "source_verified": False}, None


def _parse_effective(raw: str | None) -> tuple[date | None, str | None]:
    if raw is None or not raw.strip():
        return None, None
    try:
        return date.fromisoformat(raw.strip()), None
    except ValueError:
        return None, f"effective_date must be YYYY-MM-DD; got {raw!r}"


def validate_evidence(
    agent_name: str, state: Mapping[str, Any], signal_id: str, source: str,
    evidence_date: str, quote: str, level: str | None, value: float | None,
    effective_date: str | None = None,
) -> tuple[dict | None, str | None]:
    """Pure validation. Returns (record, None) or (None, error message)."""
    sid = (signal_id or "").strip().upper()
    defn = SIGNALS.get(sid)
    if defn is None:
        return None, f"unknown signal_id {signal_id!r}"
    if defn.origin != "search":
        return None, f"{sid} comes from the CSV; don't record it"
    allowed = SIGNALS_BY_AGENT.get(agent_name)
    if allowed is not None and sid not in allowed:
        return None, f"{agent_name} may only record {sorted(allowed)}"
    run_signals = state.get(STATE_SIGNALS)
    if run_signals and sid not in run_signals:
        return None, f"this run covers only {sorted(run_signals)}; don't record {sid} here"

    lvl = (level or "").strip().lower() or None
    if defn.kind == "categorical":
        if lvl not in LEVEL_SCORES:
            return None, f"{sid} needs level in {list(LEVEL_SCORES)}; got {level!r}"
        if value is not None:
            return None, f"{sid} is categorical: pass level, not value"
    else:  # T1
        if lvl is not None:
            return None, f"{sid} is numeric: pass value (tariff rate in %), not level"
        if value is None or value < 0:
            return None, f"{sid} needs value = current tariff rate in percent (>= 0)"

    q = (quote or "").strip()
    if not q:
        return None, "quote is required: a phrase from the source that justifies the level"
    if len(q.split()) > MAX_QUOTE_WORDS:
        return None, f"quote has {len(q.split())} words; max is {MAX_QUOTE_WORDS}"
    if NO_NEWS.search(q):
        return None, ("'no news found' is not evidence. Record low only with a dated source "
                      "that describes the current state; otherwise leave the signal missing")

    if not (evidence_date or "").strip():
        return None, "evidence_date (the source's publish date, YYYY-MM-DD) is required"
    try:
        pub = date.fromisoformat(evidence_date.strip())
    except ValueError:
        return None, f"evidence_date must be YYYY-MM-DD; got {evidence_date!r}"
    as_of = _as_of(state)
    if pub > as_of:
        return None, f"evidence_date {pub} is after the assessment date {as_of}"
    effective, err = _parse_effective(effective_date)
    if err:
        return None, err
    if sid == "T2" and effective is None and STATED_EFFECTIVE_DATE.search(q):
        return None, ("the quote states when the change takes effect: pass it as effective_date "
                      "(YYYY-MM-DD). evidence_date stays the publish date")

    src, err = _resolve_source(source, state)
    if err:
        return None, err
    if lvl == "low" and not src["source_verified"]:
        return None, "level 'low' needs a source from this session's search results ([src-xxxxxx])"

    record = {
        "signal_id": sid, "level": lvl, "value": value, "quote": q,
        "evidence_date": pub.isoformat(),
        "effective_date": effective.isoformat() if effective else None, **src,
        "scope": state.get(STATE_SCOPE),
    }
    return record, None


def record_evidence(
    signal_id: str,
    source: str,
    evidence_date: str,
    quote: str,
    tool_context: ToolContext,
    level: str | None = None,
    value: float | None = None,
    effective_date: str | None = None,
) -> dict:
    """Record one piece of evidence for a search signal. The engine scores it later.

    Args:
      signal_id: One of the signals this run covers (named in the user message):
        G1, G2, T1, T2 (geo/tariff agent) or G3, L1, L2 (logistics agent).
      source: The [src-xxxxxx] id shown next to the fact in the search results.
      evidence_date: Publish date of that source article, YYYY-MM-DD. Required. This is when the
        source was published, not when a change takes effect; it decides whether evidence is stale.
      quote: Words from the source (25 words or fewer) that justify the level or value.
      level: For categorical signals (all except T1): one of low, medium, high, severe.
      value: For T1 only: current tariff rate in percent, e.g. 25 for 25%.
      effective_date: When the change takes or took effect, YYYY-MM-DD, if the source states it.
        Required for T2 when the source gives one. May be in the future.
    """
    state = tool_context.state.to_dict()
    record, err = validate_evidence(tool_context.agent_name, state, signal_id,
                                    source, evidence_date, quote, level, value, effective_date)
    if err:
        return _error(err)
    record["retrieved_at"] = datetime.now(timezone.utc).isoformat()
    record["record_id"] = uuid.uuid4().hex[:12]
    tool_context.state[EVIDENCE_PREFIX + record["record_id"]] = record

    defn = SIGNALS[record["signal_id"]]
    age = (_as_of(state) - date.fromisoformat(record["evidence_date"])).days
    result = {"status": "recorded", "signal_id": record["signal_id"],
              "source_verified": record["source_verified"]}
    if defn.stale_after_days is not None and age > defn.stale_after_days:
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
