"""Typed inputs to the evidence rules. No framework state: adapters build these from whatever they hold.

- EvidenceArgs: the record as the agent submitted it (raw, unnormalized).
- PolicyContext: where it was recorded (agent, assessment date, key, grounding seen in the session).
- Candidate: both, plus values derived from them once (normalized quote, resolved source, the
  search line the quote was copied from, parsed dates, source tier). Rules read a Candidate.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from functools import cached_property
from typing import Any
from urllib.parse import urlparse

from supplier_risk.domain.models import GroundingSource
from supplier_risk.domain.policy.text import (
    SOURCE_ID,
    anchor_line,
    key_terms,
    normalize_quote,
    strip_src_markers,
)
from supplier_risk.domain.signals import SignalDef, signal_def
from supplier_risk.domain.sources import TierTable, source_tier


@dataclass(frozen=True)
class EvidenceArgs:
    """record_evidence arguments as the agent passed them."""

    signal_id: str | None
    source: str | None
    quote: str | None
    rationale: str | None
    evidence_date: str | None = None
    date_basis: str | None = None
    level: str | None = None
    value: float | None = None
    value_basis: str | None = None
    effective_date: str | None = None

    @classmethod
    def from_mapping(cls, args: Mapping[str, Any]) -> "EvidenceArgs":
        return cls(**{f: args.get(f) for f in cls.__dataclass_fields__})


@dataclass(frozen=True)
class PolicyContext:
    """Where a record was made. Empty fields mean "not restricted" (e.g. no run_signals = any signal)."""

    tiers: TierTable
    agent_name: str = ""
    as_of: date | None = None  # never defaults to today
    scope: str | None = None  # key the agent run covers, e.g. "country|Taiwan"
    run_signals: tuple[str, ...] = ()  # signals this agent run may record
    key_terms: tuple[str, ...] = ()  # names that count as naming the key (aliases, on-route places)
    grounding: Mapping[str, GroundingSource] = field(default_factory=dict)  # by source_id
    session_quotes: tuple[tuple[str, str], ...] = ()  # (signal_id, quote) already recorded in this session


@dataclass(frozen=True)
class SourceResolution:
    fields: dict[str, Any] | None  # source, source_title, source_domain, source_verified
    snippets: tuple[str, ...] = ()
    error: str | None = None


def _parse_iso(raw: str | None, name: str) -> tuple[date | None, str | None]:
    if raw is None or not str(raw).strip() or str(raw).strip().lower() in ("null", "none"):
        return None, None
    try:
        return date.fromisoformat(str(raw).strip()), None
    except ValueError:
        return None, f"{name} must be YYYY-MM-DD or null; got {raw!r}"


@dataclass(frozen=True)
class Candidate:
    """A record under evaluation. Derived values are computed on first use and cached."""

    args: EvidenceArgs
    ctx: PolicyContext

    @cached_property
    def signal_id(self) -> str:
        return (self.args.signal_id or "").strip().upper()

    @cached_property
    def signal(self) -> SignalDef | None:
        return signal_def(self.signal_id)

    @cached_property
    def level(self) -> str | None:
        return (self.args.level or "").strip().lower() or None

    @cached_property
    def value_basis(self) -> str | None:
        return (self.args.value_basis or "").strip().lower() or None

    @cached_property
    def quote(self) -> str:
        return strip_src_markers(self.args.quote or "")

    @cached_property
    def normalized_quote(self) -> str:
        return normalize_quote(self.quote)

    @cached_property
    def rationale(self) -> str:
        return " ".join((self.args.rationale or "").split())

    @cached_property
    def scope_terms(self) -> list[str]:
        return key_terms(self.ctx.scope)

    @cached_property
    def source(self) -> SourceResolution:
        """Grounding ids (src-xxxxxx) resolve to the grounding URI; a typed URL stays unverified."""
        source = (self.args.source or "").strip()
        if not source:
            return SourceResolution(None, error="source is required: cite a [src-xxxxxx] id from the search results")
        m = SOURCE_ID.match(source)
        hit: GroundingSource | None
        if m:
            hit = self.ctx.grounding.get(m.group(1))
            if hit is None:
                return SourceResolution(
                    None,
                    error=f"unknown source id {m.group(1)}: use an id that appears in this session's search results",
                )
        elif not source.startswith(("http://", "https://")):
            return SourceResolution(
                None, error="source must be a [src-xxxxxx] id from the search results (or a full URL)"
            )
        else:
            hit = next((s for s in self.ctx.grounding.values() if s.uri == source), None)
        if hit is None:
            fields = {
                "source": source,
                "source_title": None,
                "source_domain": urlparse(source).hostname,
                "source_verified": False,
            }
            return SourceResolution(fields)
        fields = {"source": hit.uri, "source_title": hit.title, "source_domain": hit.domain, "source_verified": True}
        return SourceResolution(fields, tuple(hit.snippets))

    @property
    def source_fields(self) -> dict[str, Any]:
        """Resolved source fields; only valid once SOURCE_RESOLVES has passed."""
        assert self.source.fields is not None
        return self.source.fields

    @cached_property
    def line(self) -> str | None:
        """The one grounded search line the quote was copied from."""
        return anchor_line(self.quote, list(self.source.snippets))

    @cached_property
    def tier(self) -> int:
        return source_tier(self.source_fields["source_domain"], self.ctx.tiers)

    @cached_property
    def evidence_date(self) -> tuple[date | None, str | None]:
        return _parse_iso(self.args.evidence_date, "evidence_date")

    @cached_property
    def date_basis(self) -> str | None:
        return (self.args.date_basis or "").strip().lower() or None

    @cached_property
    def effective_date(self) -> tuple[date | None, str | None]:
        return _parse_iso(self.args.effective_date, "effective_date")
