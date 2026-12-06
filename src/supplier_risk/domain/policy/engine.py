"""The evidence policy engine: evaluate a record against the rules, build the accepted record.

    verdict = evaluate(EvidenceArgs(...), PolicyContext(...))
    verdict.record   # the normalized record, or None if a rule rejected it
    verdict.reason   # the first rejection's reason, or None

rules_version(reference) identifies the rule set: a hash of every rule id and version, in
evaluation order, the shared policy code version (SHARED_VERSION) and the reference data version.
Any rule, shared code or reference change changes it; rules.lock.json makes sure versions get bumped.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from supplier_risk.domain.policy.context import Candidate, EvidenceArgs, PolicyContext
from supplier_risk.domain.policy.rules import RECORD_RULES, RUN_RULES, SHARED_VERSION, Outcome, Rule
from supplier_risk.domain.reference import ReferenceData

LEVEL_WARNING_RULE = "LEVEL_SEVERITY_PHRASE"


@dataclass(frozen=True)
class RuleResult:
    rule_id: str
    outcome: Outcome


@dataclass(frozen=True)
class Verdict:
    results: tuple[RuleResult, ...]  # every rule evaluated, in order (evaluation stops at a rejection)
    record: dict[str, Any] | None  # the normalized record when no rule rejected it

    @property
    def rejection(self) -> RuleResult | None:
        return next((r for r in self.results if r.outcome.kind == "reject"), None)

    @property
    def reason(self) -> str | None:
        rejection = self.rejection
        return rejection.outcome.reason if rejection else None

    @property
    def warnings(self) -> list[RuleResult]:
        return [r for r in self.results if r.outcome.kind == "warn"]


def _warning(results: list[RuleResult], rule_id: str) -> str | None:
    return next((r.outcome.reason for r in results if r.rule_id == rule_id and r.outcome.kind == "warn"), None)


def _record(c: Candidate, results: list[RuleResult]) -> dict[str, Any]:
    published, _ = c.evidence_date
    effective, _ = c.effective_date
    return {
        "signal_id": c.signal_id,
        "level": c.level,
        "value": c.args.value,
        "value_basis": c.value_basis,
        "quote": c.quote,
        "level_warning": _warning(results, LEVEL_WARNING_RULE),
        "rationale": c.rationale,
        "evidence_date": published.isoformat() if published else None,
        "date_basis": c.date_basis if published else None,
        "effective_date": effective.isoformat() if effective else None,
        **c.source_fields,
        "source_tier": c.tier,
        "scope": c.ctx.scope,
    }


def evaluate(args: EvidenceArgs, ctx: PolicyContext, rules: tuple[Rule, ...] = RECORD_RULES) -> Verdict:
    """Run the rules in order; stop at the first rejection."""
    c = Candidate(args, ctx)
    results: list[RuleResult] = []
    for r in rules:
        outcome = r(c)
        results.append(RuleResult(r.id, outcome))
        if outcome.kind == "reject":
            return Verdict(tuple(results), None)
    return Verdict(tuple(results), _record(c, results))


def rule_ids() -> list[str]:
    return [r.id for r in RECORD_RULES] + [rule_id for rule_id, _ in RUN_RULES]


def rules_version(reference: ReferenceData) -> str:
    """A stable hash (12 hex characters) of the rule ids and versions in order, the shared policy code
    version (SHARED_VERSION) and the reference data version."""
    payload = {
        "record_rules": [[r.id, r.version] for r in RECORD_RULES],
        "run_rules": [list(r) for r in RUN_RULES],
        "shared_version": SHARED_VERSION,
        "reference_version": reference.version,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
