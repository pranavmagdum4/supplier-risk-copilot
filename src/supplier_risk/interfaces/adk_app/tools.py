"""Thin wrappers over the engine, plus read-only tools for the coordinator."""

from collections.abc import Iterable
from datetime import date

from supplier_risk.domain.models import Evidence, Run, SupplierRef, SupplierScore
from supplier_risk.domain.scoring import rank_suppliers, replay
from supplier_risk.domain.brief import ranking_table
from supplier_risk.adapters.agents.adk.record_evidence import latest_run


def score(suppliers: Iterable[SupplierRef], evidence: Iterable[Evidence], as_of: date) -> list[SupplierScore]:
    return rank_suppliers(suppliers, evidence, as_of)


def rescore(run: Run) -> list[SupplierScore]:
    return replay(run)


def get_ranking() -> dict:
    """Return the ranked supplier table from the most recent saved run (engine scores)."""
    run = latest_run()
    if run is None:
        return {"error": "no saved runs yet; run a full assessment first"}
    return {"run_id": run.run_id, "as_of": str(run.as_of), "table": ranking_table(run.scores)}


def get_supplier_breakdown(supplier_id: str) -> dict:
    """Return one supplier's engine scores, area statuses, signals and drivers from the latest run."""
    run = latest_run()
    if run is None:
        return {"error": "no saved runs yet; run a full assessment first"}
    for s in run.scores:
        if s.supplier_id == supplier_id:
            return {"run_id": run.run_id, **s.model_dump(mode="json")}
    return {"error": f"{supplier_id} not in run {run.run_id}"}
