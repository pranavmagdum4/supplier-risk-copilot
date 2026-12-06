"""The Repository and UnitOfWork ports over SQLAlchemy (SQLite or PostgreSQL).

Evidence rows are only ever inserted; this module has no statement that updates or deletes them (and
the database rejects one with a trigger). Replacing a run (overwrite) deletes the run's own rows:
its links, scores and brief, by cascade.
"""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Self

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from supplier_risk.adapters.persistence.sql.engine import sessions_for
from supplier_risk.adapters.persistence.sql.orm import (
    AssessmentRunRow,
    BriefRow,
    EvidenceKeyRow,
    EvidenceRow,
    EvidenceValidationRow,
    PurchaseOrderRow,
    RunEvidenceRow,
    SupplierRow,
    SupplierScoreRow,
)
from supplier_risk.application.ports import (
    FrozenRunError,
    Repository,
    RunExistsError,
    RunIntegrityError,
    RunMeta,
    SnapshotItem,
    StoredEvidence,
    UnitOfWork,
    is_frozen,
)
from supplier_risk.domain.master import PurchaseOrder, Supplier, SupplierOrder
from supplier_risk.domain.models import BriefDraft, Evidence, GroundingSource, Run, SupplierRef, SupplierScore
from supplier_risk.domain.snapshot import (
    Validation,
    apply_validation,
    evidence_id,
    evidence_key,
    key_hash,
    key_scope,
    stored_form,
    verdict_problem,
)


def _now() -> datetime:
    return datetime.now(UTC)


# --- Row <-> domain -----------------------------------------------------------------------------------


def _evidence_row(e: Evidence, eid: str, key_id: int) -> EvidenceRow:
    is_bool = isinstance(e.value, bool)
    return EvidenceRow(
        content_hash=eid,
        key_id=key_id,
        signal_id=e.signal_id,
        record_id=e.record_id,
        value_num=None if is_bool or e.value is None else float(e.value),
        value_bool=e.value if isinstance(e.value, bool) else None,
        level=e.level,
        quote=e.quote,
        source=e.source,
        source_title=e.source_title,
        source_domain=e.source_domain,
        source_verified=e.source_verified,
        evidence_date=e.evidence_date,
        date_basis=e.date_basis,
        effective_date=e.effective_date,
        value_basis=e.value_basis,
        rationale=e.rationale,
        scope=e.scope,
        retrieved_at=e.retrieved_at,
        created_at=_now(),
    )


def _evidence(row: EvidenceRow, supplier_id: str) -> Evidence:
    value: bool | float | None = row.value_bool if row.value_bool is not None else row.value_num
    return Evidence.model_validate(
        {
            "supplier_id": supplier_id,
            "signal_id": row.signal_id,
            "value": value,
            "level": row.level,
            "quote": row.quote,
            "source": row.source,
            "evidence_date": row.evidence_date,
            "effective_date": row.effective_date,
            "retrieved_at": row.retrieved_at,
            "source_title": row.source_title,
            "source_domain": row.source_domain,
            "source_verified": row.source_verified,
            "date_basis": row.date_basis,
            "value_basis": row.value_basis,
            "rationale": row.rationale,
            "scope": row.scope,
            "record_id": row.record_id,
        }
    )


def _validation(row: EvidenceValidationRow, eid: str) -> Validation:
    return Validation(
        evidence_id=eid,
        rules_version=row.rules_version,
        status="rejected" if row.status == "rejected" else "accepted",
        rule_ids=tuple(row.rule_ids),
        reasons=tuple(row.reasons),
        warnings=tuple(row.warnings),
        source_tier=row.source_tier,
        level_warning=row.level_warning,
    )


def _meta(row: AssessmentRunRow) -> RunMeta:
    return RunMeta(
        run_id=row.id,
        status=row.status,
        trigger=row.trigger,
        as_of=row.as_of,
        rules_version=row.rules_version,
        reference_version=row.reference_version,
        scope=tuple(row.scope),
        created_at=row.created_at,
        derived_from=row.derived_from,
    )


def _order(s: SupplierRow, po: PurchaseOrderRow) -> SupplierOrder:
    return SupplierOrder(
        supplier=Supplier(
            supplier_id=s.id,
            supplier_name=s.name,
            item_category=s.item_category,
            hs_code=s.hs_code,
            origin_country=s.origin_country,
            origin_port=s.origin_port,
            otd_rate_12m=s.otd_rate_12m,
            alternate_qualified=s.alternate_qualified,
        ),
        order=PurchaseOrder(
            po_id=po.id,
            supplier_id=po.supplier_id,
            destination_site=po.destination_site,
            destination_country=po.destination_country,
            value_usd=po.value_usd,
            promised_date=po.promised_date,
            current_eta=po.current_eta,
            required_on_site=po.required_on_site,
        ),
    )


class SqlRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # --- Master data ---------------------------------------------------------------------------

    def upsert_orders(self, orders: Sequence[SupplierOrder]) -> int:
        """Write suppliers and POs that are new or changed; unchanged ones are left alone (so their
        updated_at stays put and re-importing the same CSV changes nothing)."""
        current = {so.supplier_id: so for so in self._all_orders()}
        now, written = _now(), 0
        for so in orders:
            if current.get(so.supplier_id) == so:
                continue
            s, po = so.supplier, so.order
            self.session.merge(
                SupplierRow(
                    id=s.supplier_id,
                    name=s.supplier_name,
                    item_category=s.item_category,
                    hs_code=s.hs_code,
                    origin_country=s.origin_country,
                    origin_port=s.origin_port,
                    otd_rate_12m=s.otd_rate_12m,
                    alternate_qualified=s.alternate_qualified,
                    updated_at=now,
                )
            )
            self.session.flush()
            self.session.merge(
                PurchaseOrderRow(
                    id=po.po_id,
                    supplier_id=po.supplier_id,
                    destination_site=po.destination_site,
                    destination_country=po.destination_country,
                    value_usd=po.value_usd,
                    promised_date=po.promised_date,
                    current_eta=po.current_eta,
                    required_on_site=po.required_on_site,
                    updated_at=now,
                )
            )
            written += 1
        self.session.flush()
        return written

    def _all_orders(self) -> list[SupplierOrder]:
        rows = self.session.execute(
            select(SupplierRow, PurchaseOrderRow)
            .join(PurchaseOrderRow, PurchaseOrderRow.supplier_id == SupplierRow.id)
            .order_by(SupplierRow.id, PurchaseOrderRow.id)
        ).all()
        return [_order(s, po) for s, po in rows]

    def orders(self) -> list[SupplierOrder]:
        out: dict[str, SupplierOrder] = {}
        for so in self._all_orders():
            if so.supplier_id in out:
                raise ValueError(f"supplier {so.supplier_id} has more than one open purchase order; M1 scores one")
            out[so.supplier_id] = so
        return list(out.values())

    # --- Evidence ---------------------------------------------------------------------------------

    def _key_id(self, e: Evidence) -> int:
        grain, parts = evidence_key(e)
        digest = key_hash(parts)
        found = self.session.scalar(
            select(EvidenceKeyRow.id).where(EvidenceKeyRow.grain == grain, EvidenceKeyRow.key_hash == digest)
        )
        if found is not None:
            return found
        row = EvidenceKeyRow(
            grain=grain,
            key_json=json.dumps(list(parts), ensure_ascii=False),
            key_hash=digest,
            scope=key_scope(grain, parts),
            created_at=_now(),
        )
        self.session.add(row)
        self.session.flush()
        return row.id

    def _ids(self, eids: Sequence[str]) -> dict[str, int]:
        if not eids:
            return {}
        rows = self.session.execute(
            select(EvidenceRow.content_hash, EvidenceRow.id).where(EvidenceRow.content_hash.in_(set(eids)))
        ).all()
        return {h: i for h, i in rows}

    def add_evidence(self, records: Sequence[Evidence]) -> list[str]:
        eids = [evidence_id(e) for e in records]
        stored = self._ids(eids)
        for e, eid in zip(records, eids, strict=True):
            if eid not in stored:
                row = _evidence_row(stored_form(e), eid, self._key_id(e))
                self.session.add(row)
                self.session.flush()
                stored[eid] = row.id
        return eids

    def _validation_rows(self, ids: Sequence[int], rules_version: str) -> dict[int, EvidenceValidationRow]:
        if not ids:
            return {}
        rows = self.session.scalars(
            select(EvidenceValidationRow).where(
                EvidenceValidationRow.evidence_id.in_(set(ids)), EvidenceValidationRow.rules_version == rules_version
            )
        ).all()
        return {r.evidence_id: r for r in rows}

    def add_validations(self, validations: Sequence[Validation]) -> int:
        ids = self._ids([v.evidence_id for v in validations])
        added = 0
        for v in validations:
            if v.evidence_id not in ids:
                raise RunIntegrityError(f"validation for unknown evidence {v.evidence_id}")
            pk = ids[v.evidence_id]
            if pk in self._validation_rows([pk], v.rules_version):
                continue
            self.session.add(
                EvidenceValidationRow(
                    evidence_id=pk,
                    rules_version=v.rules_version,
                    status=v.status,
                    rule_ids=list(v.rule_ids),
                    reasons=list(v.reasons),
                    warnings=list(v.warnings),
                    source_tier=v.source_tier,
                    level_warning=v.level_warning,
                    created_at=_now(),
                )
            )
            self.session.flush()
            added += 1
        return added

    def latest_validation(self, evidence_id: str, rules_version: str | None = None) -> Validation | None:
        query = (
            select(EvidenceValidationRow)
            .join(EvidenceRow, EvidenceRow.id == EvidenceValidationRow.evidence_id)
            .where(EvidenceRow.content_hash == evidence_id)
        )
        if rules_version is not None:
            query = query.where(EvidenceValidationRow.rules_version == rules_version)
        row = self.session.scalars(
            query.order_by(EvidenceValidationRow.created_at.desc(), EvidenceValidationRow.id.desc()).limit(1)
        ).first()
        return _validation(row, evidence_id) if row else None

    def evidence_history(self, scope: str) -> list[StoredEvidence]:
        grain, *parts = scope.split("|")
        rows = self.session.scalars(
            select(EvidenceRow)
            .join(EvidenceKeyRow, EvidenceKeyRow.id == EvidenceRow.key_id)
            .where(EvidenceKeyRow.grain == grain, EvidenceKeyRow.key_hash == key_hash(tuple(parts)))
            .order_by(EvidenceRow.retrieved_at, EvidenceRow.id)
        ).all()
        out = []
        for row in rows:
            supplier = parts[0] if grain == "supplier" else ""
            out.append(
                StoredEvidence(row.content_hash, _evidence(row, supplier), self.latest_validation(row.content_hash))
            )
        return out

    # --- Runs ----------------------------------------------------------------------------------------

    def run_exists(self, run_id: str) -> bool:
        return self.session.get(AssessmentRunRow, run_id) is not None

    def add_run(self, run: Run, meta: RunMeta, *, overwrite: bool = False) -> None:
        if self.session.get(AssessmentRunRow, run.run_id) is not None:
            if is_frozen(run.run_id):
                raise FrozenRunError(f"refusing to overwrite frozen run {run.run_id}")
            if not overwrite:
                raise RunExistsError(f"refusing to overwrite existing run {run.run_id}")
            self.session.execute(delete(AssessmentRunRow).where(AssessmentRunRow.id == run.run_id))
            self.session.expunge_all()
        eids = [evidence_id(e) for e in run.evidence]
        ids = self._ids(eids)
        verdicts = self._validation_rows(list(ids.values()), meta.rules_version)
        for e, eid in zip(run.evidence, eids, strict=True):
            if eid not in ids:
                raise RunIntegrityError(f"{e.signal_id} for {e.scope or e.supplier_id}: evidence not stored")
            row = verdicts.get(ids[eid])
            problem = verdict_problem(e, _validation(row, eid) if row else None)
            if problem:
                raise RunIntegrityError(problem)
        self.session.add(
            AssessmentRunRow(
                id=run.run_id,
                status=meta.status,
                trigger=meta.trigger,
                as_of=meta.as_of,
                rules_version=meta.rules_version,
                reference_version=meta.reference_version,
                scope=list(meta.scope),
                derived_from=meta.derived_from,
                created_at=run.created_at,
                recorded_at=_now(),
                suppliers=[s.model_dump(mode="json") for s in run.suppliers],
                models=dict(run.models),
                stats=dict(run.stats),
                errors=list(run.errors),
                warnings=list(run.warnings),
                failed_scopes=list(run.failed_scopes),
                call_log=list(run.call_log),
                grounding_sources=[g.model_dump(mode="json") for g in run.grounding_sources],
            )
        )
        self.session.flush()
        self.session.add_all(
            RunEvidenceRow(run_id=run.run_id, position=i, evidence_id=ids[eid], supplier_id=e.supplier_id)
            for i, (e, eid) in enumerate(zip(run.evidence, eids, strict=True))
        )
        self.session.add_all(
            SupplierScoreRow(
                run_id=run.run_id,
                supplier_id=s.supplier_id,
                rank=rank,
                overall_score=s.overall_score,
                band=s.band,
                coverage=s.coverage,
                known_signals=s.known_signals,
                needs_review=s.needs_review,
                detail=s.model_dump(mode="json"),
            )
            for rank, s in enumerate(run.scores, 1)
        )
        if run.brief_draft is not None or run.brief_markdown is not None:
            self.session.add(
                BriefRow(
                    run_id=run.run_id,
                    model=run.models.get("report_used"),
                    draft=run.brief_draft.model_dump(mode="json") if run.brief_draft else None,
                    markdown=run.brief_markdown,
                )
            )
        self.session.flush()

    def _links(self, run_id: str) -> list[tuple[RunEvidenceRow, EvidenceRow]]:
        rows = self.session.execute(
            select(RunEvidenceRow, EvidenceRow)
            .join(EvidenceRow, EvidenceRow.id == RunEvidenceRow.evidence_id)
            .where(RunEvidenceRow.run_id == run_id)
            .order_by(RunEvidenceRow.position)
        ).all()
        return [(link, ev) for link, ev in rows]

    def get_run(self, run_id: str, rules_version: str | None = None) -> Run | None:
        row = self.session.get(AssessmentRunRow, run_id)
        if row is None:
            return None
        links = self._links(run_id)
        verdicts = self._validation_rows([ev.id for _, ev in links], rules_version or row.rules_version)
        evidence = [
            apply_validation(
                _evidence(ev, link.supplier_id),
                _validation(verdicts[ev.id], ev.content_hash) if ev.id in verdicts else None,
            )
            for link, ev in links
        ]
        scores = self.session.scalars(
            select(SupplierScoreRow).where(SupplierScoreRow.run_id == run_id).order_by(SupplierScoreRow.rank)
        ).all()
        brief = self.session.get(BriefRow, run_id)
        fields: dict[str, Any] = {
            "run_id": row.id,
            "as_of": row.as_of,
            "suppliers": [SupplierRef.model_validate(s) for s in row.suppliers],
            "evidence": evidence,
            "scores": [SupplierScore.model_validate(s.detail) for s in scores],
            "created_at": row.created_at,
            "models": row.models,
            "grounding_sources": [GroundingSource.model_validate(g) for g in row.grounding_sources],
            "brief_draft": BriefDraft.model_validate(brief.draft) if brief and brief.draft else None,
            "brief_markdown": brief.markdown if brief else None,
            "errors": row.errors,
            "warnings": row.warnings,
            "stats": row.stats,
            "failed_scopes": row.failed_scopes,
            "call_log": row.call_log,
        }
        return Run.model_validate(fields)

    def get_meta(self, run_id: str) -> RunMeta | None:
        row = self.session.get(AssessmentRunRow, run_id)
        return _meta(row) if row else None

    def list_runs(self) -> list[RunMeta]:
        rows = self.session.scalars(select(AssessmentRunRow)).all()
        metas = [_meta(r) for r in rows]
        return sorted(metas, key=lambda m: (m.created_at.isoformat() if m.created_at else "", m.run_id), reverse=True)

    def latest_run(self) -> Run | None:
        metas = self.list_runs()
        return self.get_run(metas[0].run_id) if metas else None

    def snapshot(self, run_id: str) -> list[SnapshotItem]:
        row = self.session.get(AssessmentRunRow, run_id)
        if row is None:
            return []
        links = self._links(run_id)
        verdicts = self._validation_rows([ev.id for _, ev in links], row.rules_version)
        return [
            SnapshotItem(
                link.position,
                ev.content_hash,
                link.supplier_id,
                _validation(verdicts[ev.id], ev.content_hash) if ev.id in verdicts else None,
            )
            for link, ev in links
        ]


class SqlUnitOfWork:
    """One session and transaction per `with` block; commit() makes the work durable."""

    def __init__(self, url: str) -> None:
        self._sessions = sessions_for(url)

    def __enter__(self) -> Self:
        self.session = self._sessions()
        self.repo = SqlRepository(self.session)
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: Any) -> None:
        self.session.rollback()
        self.session.close()

    def commit(self) -> None:
        self.session.commit()

    def rollback(self) -> None:
        self.session.rollback()


def _conforms(repo: SqlRepository, uow: SqlUnitOfWork) -> tuple[Repository, UnitOfWork]:
    """Never called: mypy checks here that the classes satisfy the ports."""
    return repo, uow
