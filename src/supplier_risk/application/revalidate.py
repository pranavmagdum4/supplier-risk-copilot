"""Revalidate: today's evidence policy over a saved run's evidence. No model calls.

Each key-level record is judged in the context its agent run had (assessment date, key, the run's
signals and key terms, its source's grounding lines), by the same pure policy engine that
record_evidence uses. Records that fail are marked status="rejected" (scored like missing);
warnings are attached; tiers are recomputed. A quote already used by an earlier valid record is
rejected (QUOTE_NOT_REUSED_IN_RUN). Scores are recomputed.
"""

from dataclasses import dataclass, field
from typing import Any

from supplier_risk.application.ports import UnitOfWork
from supplier_risk.domain.keys import AGENT_NAMES, build_jobs
from supplier_risk.domain.master import SupplierOrder
from supplier_risk.domain.models import Evidence, Run
from supplier_risk.domain.policy.context import EvidenceArgs, PolicyContext
from supplier_risk.domain.policy.engine import LEVEL_WARNING_RULE, evaluate, rules_version
from supplier_risk.domain.policy.rules import QUOTE_NOT_REUSED_IN_RUN, quote_not_reused_in_run
from supplier_risk.domain.policy.text import normalize_quote
from supplier_risk.domain.reference import ReferenceData
from supplier_risk.domain.scoring import rank_suppliers
from supplier_risk.domain.snapshot import Validation, evidence_id


@dataclass
class RevalidationReport:
    rejected: list[tuple[Evidence, str]] = field(default_factory=list)  # newly rejected, key level
    restored: list[Evidence] = field(default_factory=list)  # previously rejected, now valid
    new_warnings: list[tuple[Evidence, str]] = field(default_factory=list)
    rules_version: str = ""  # the rules the records were judged under
    validations: list[Validation] = field(default_factory=list)  # one per search record, under rules_version


def validation_args(e: Evidence, source: str) -> EvidenceArgs:
    """A saved record as record_evidence arguments, citing `source` (a grounding id when known)."""
    return EvidenceArgs(
        signal_id=e.signal_id,
        source=source,
        quote=e.quote,
        rationale=e.rationale,
        evidence_date=e.evidence_date.isoformat() if e.evidence_date else None,
        date_basis=e.date_basis,
        level=e.level,
        value=None if isinstance(e.value, bool) else e.value,
        value_basis=e.value_basis,
        effective_date=e.effective_date.isoformat() if e.effective_date else None,
    )


def _record_key(e: Evidence) -> str:
    return e.record_id or f"{e.scope}|{e.signal_id}|{e.quote}"


def revalidate(run: Run, orders: list[SupplierOrder], reference: ReferenceData) -> tuple[Run, RevalidationReport]:
    run = run.model_copy(deep=True)
    ids = {s.supplier_id for s in run.suppliers}
    jobs = {j.scope: j for j in build_jobs([so for so in orders if so.supplier_id in ids], run.as_of, reference)}
    by_uri = {g.uri: g for g in run.grounding_sources}
    tiers = reference.tiers
    report = RevalidationReport(rules_version=rules_version(reference))

    records: dict[str, Evidence] = {}
    for e in run.evidence:
        if not e.source.startswith("csv:"):
            records.setdefault(_record_key(e), e)
    outcome: dict[str, dict[str, Any]] = {}
    used_quotes: dict[str, str] = {}
    for key, e in sorted(records.items(), key=lambda kv: kv[1].retrieved_at):
        job = jobs.get(e.scope or "")
        g = by_uri.get(e.source)
        ctx = PolicyContext(
            tiers=tiers,
            agent_name=AGENT_NAMES.get(job.agent, "") if job else "",
            as_of=run.as_of,
            scope=e.scope,
            run_signals=tuple(job.signals) if job else (),
            key_terms=tuple(job.terms) if job else (),
            grounding={g.source_id: g} if g else {},
        )
        verdict = evaluate(validation_args(e, g.source_id if g else e.source), ctx)
        rec, err = verdict.record, verdict.reason
        if err is None:
            reuse = quote_not_reused_in_run(e.quote or "", used_quotes)
            if reuse.kind == "reject":
                err = reuse.reason
            else:
                used_quotes[normalize_quote(e.quote or "")] = f"{e.signal_id} for {e.scope}"
        new: dict[str, Any] = {
            "status": "rejected" if err else "ok",
            "rejection_reason": err,
            "level_warning": rec.get("level_warning") if rec else e.level_warning,
            "source_tier": rec["source_tier"] if rec else e.source_tier,
        }
        outcome[key] = new
        rule_ids = [verdict.rejection.rule_id] if verdict.rejection else [QUOTE_NOT_REUSED_IN_RUN] if err else []
        warning = new["level_warning"]
        report.validations.append(
            Validation(
                evidence_id=evidence_id(e),
                rules_version=report.rules_version,
                status="rejected" if err else "accepted",
                rule_ids=(*rule_ids, *([LEVEL_WARNING_RULE] if warning else [])),
                reasons=(err,) if err else (),
                warnings=(warning,) if warning else (),
                source_tier=new["source_tier"],
                level_warning=warning,
            )
        )
        if err and e.status != "rejected":
            report.rejected.append((e, err))
        elif not err and e.status == "rejected":
            report.restored.append(e)
        if new["level_warning"] and not e.level_warning:
            report.new_warnings.append((e, new["level_warning"]))

    run.evidence = [e.model_copy(update=outcome[k]) if (k := _record_key(e)) in outcome else e for e in run.evidence]
    run.warnings = [w for w in run.warnings if not w.startswith("rejected ")] + [
        f"rejected {e.signal_id} for {e.scope}: {o['rejection_reason']}"
        for key, o in outcome.items()
        if o["status"] == "rejected"
        for e in [records[key]]
    ]
    run.scores = rank_suppliers(run.suppliers, run.evidence, run.as_of)
    return run, report


@dataclass(frozen=True)
class StoredValidations:
    added: int  # new verdicts recorded
    kept: int  # already recorded, identical
    conflicts: list[Validation]  # already recorded under this rules_version with a different verdict (kept)


def store_validations(uow: UnitOfWork, report: RevalidationReport) -> StoredValidations:
    """Record the report's verdicts under its rules_version. Writes validations only: evidence and runs
    are untouched. A verdict already recorded under the same rules_version is kept; if it differs from
    today's evaluation, it is reported as a conflict (the rules should be deterministic)."""
    with uow:
        existing = {
            v.evidence_id: uow.repo.latest_validation(v.evidence_id, v.rules_version) for v in report.validations
        }
        conflicts = [v for v in report.validations if existing[v.evidence_id] not in (None, v)]
        added = uow.repo.add_validations(report.validations)
        uow.commit()
    return StoredValidations(added, len(report.validations) - added - len(conflicts), conflicts)


@dataclass(frozen=True)
class ScoreDelta:
    supplier_id: str
    supplier_name: str
    before: float | None
    after: float | None
    band_before: str | None
    band_after: str | None

    @property
    def change(self) -> float | None:
        return None if self.before is None or self.after is None else round(self.after - self.before, 1)


def score_deltas(before: Run, after: Run) -> list[ScoreDelta]:
    """Per supplier, in the new ranking order: overall score and band before and after revalidation."""
    old = {s.supplier_id: s for s in before.scores}
    return [
        ScoreDelta(
            s.supplier_id,
            s.supplier_name,
            old[s.supplier_id].overall_score if s.supplier_id in old else None,
            s.overall_score,
            old[s.supplier_id].band if s.supplier_id in old else None,
            s.band,
        )
        for s in after.scores
    ]
