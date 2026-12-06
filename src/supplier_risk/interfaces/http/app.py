"""Read-only API over saved runs for the dashboard. Never calls Gemini; every number comes from the engine.

  GET /api/runs                                   run list
  GET /api/runs/{run_id}                          ranking, scores, evidence, brief
  GET /api/runs/{run_id}/suppliers/{supplier_id}  one supplier, every signal and evidence record

Runs are read from the database at DATABASE_URL through the Repository port, one unit of work per
request (`supplier-risk db seed` loads the frozen sample run, which is the default selection).

Run: uvicorn supplier_risk.interfaces.http.app:app --port 8000
"""

import re
from collections.abc import Iterator
from statistics import mean
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from supplier_risk import config
from supplier_risk.adapters.persistence.sql.repository import SqlUnitOfWork
from supplier_risk.application.ports import Repository, UnitOfWork
from supplier_risk.domain.brief import data_gaps, reconcile, top_risks
from supplier_risk.domain.models import Evidence, Run, SignalScore, SupplierScore
from supplier_risk.domain.signals import AREAS, SIGNALS

app = FastAPI(title="Supplier Risk Copilot API", version="1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:4200", "http://127.0.0.1:4200"],
    allow_methods=["GET"],
    allow_headers=["*"],
)

RUN_ID = re.compile(r"^[A-Za-z0-9_.-]+$")


# --- Loading -------------------------------------------------------------------------------------


def make_uow() -> UnitOfWork:
    """Read per request, so tests and tools can repoint config.DATABASE_URL."""
    return SqlUnitOfWork(config.DATABASE_URL)


def get_repository() -> Iterator[Repository]:
    with make_uow() as uow:
        yield uow.repo


Repo = Annotated[Repository, Depends(get_repository)]


def _get_run(repo: Repository, run_id: str) -> Run:
    run = repo.get_run(run_id) if RUN_ID.match(run_id) else None
    if run is None:
        raise HTTPException(status_code=404, detail=f"run {run_id!r} not found")
    return run


# --- Views ---------------------------------------------------------------------------------------


def _coverage_state(known: int, status: str) -> str:
    """scored = the area counts; insufficient = some signals known but under 2/3; empty = none known."""
    if status == "OK":
        return "scored"
    return "insufficient" if known else "empty"


def _signal_state(s: SignalScore) -> str:
    """known | stale | missing | rejected (the engine scores rejected records as missing)."""
    if s.status == "missing" and (s.reason or "").startswith("rejected"):
        return "rejected"
    return s.status


def _evidence_index(run: Run) -> dict[tuple, Evidence]:
    return {(e.supplier_id, e.signal_id, e.source, e.quote): e for e in run.evidence}


def _driver_view(d: Any, supplier_id: str, index: dict[tuple, Evidence]) -> dict:
    e = index.get((supplier_id, d.signal_id, d.source, d.quote))
    csv = (d.source or "").startswith("csv:")
    return {
        **d.model_dump(mode="json"),
        "signal_name": SIGNALS[d.signal_id].name,
        "area": SIGNALS[d.signal_id].area,
        "source_kind": "csv" if csv else "web",
        "source_label": "CSV" if csv else (d.source_domain or "web source"),
        "source_url": None if csv else d.source,
        "source_title": e.source_title if e else None,
        "source_verified": bool(e and e.source_verified),
        "level_warning": e.level_warning if e else None,
    }


def _area_views(score: SupplierScore) -> list[dict]:
    return [
        {
            "area": a.area,
            "status": a.status,
            "score": a.score,
            "known_signals": a.known_signals,
            "total_signals": a.total_signals,
            "coverage_state": _coverage_state(a.known_signals, a.status),
            "signals": [
                {
                    "signal_id": s.signal_id,
                    "name": SIGNALS[s.signal_id].name,
                    "state": _signal_state(s),
                    "score": s.score,
                    "reason": s.reason,
                }
                for s in a.signals
            ],
        }
        for a in score.areas
    ]


def _row(rank: int, score: SupplierScore, ref: Any, index: dict[tuple, Evidence]) -> dict:
    return {
        "rank": rank,
        "supplier_id": score.supplier_id,
        "supplier_name": score.supplier_name,
        "item_category": ref.item_category if ref else None,
        "origin_country": ref.origin_country if ref else None,
        "origin_port": ref.origin_port if ref else None,
        "destination_site": ref.destination_site if ref else None,
        "destination_country": ref.destination_country if ref else None,
        "overall_score": score.overall_score,
        "band": score.band,
        "coverage": score.coverage,
        "known_signals": score.known_signals,
        "needs_review": score.needs_review,
        "unscored": score.overall_score is None,
        "areas": _area_views(score),
        "top_driver": _driver_view(score.drivers[0], score.supplier_id, index) if score.drivers else None,
    }


def _brief(run: Run, index: dict[tuple, Evidence]) -> dict:
    narratives, _ = reconcile(run.brief_draft, run.scores)  # engine wins over the narrative
    by_id = {s.supplier_id: s for s in run.scores}
    refs = {r.supplier_id: r for r in run.suppliers}
    risks = []
    for i, n in enumerate(narratives, 1):
        s, ref = by_id[n.supplier_id], refs.get(n.supplier_id)
        risks.append(
            {
                "rank": i,
                "supplier_id": s.supplier_id,
                "supplier_name": s.supplier_name,
                "item_category": ref.item_category if ref else None,
                "origin_country": ref.origin_country if ref else None,
                "destination_site": ref.destination_site if ref else None,
                "overall_score": s.overall_score,
                "band": s.band,
                "known_signals": s.known_signals,
                "needs_review": s.needs_review,
                "why_it_matters": n.why_it_matters,
                "mitigation": n.mitigation,
                "owner_role": n.owner_role,
                "drivers": [_driver_view(d, s.supplier_id, index) for d in s.drivers],
            }
        )
    return {
        "headline": run.brief_draft.headline if run.brief_draft else None,
        "narrative_model": run.models.get("report_used") if run.brief_draft else None,
        "top_risks": risks,
        "data_gaps": [g.replace("**", "") for g in data_gaps(run.scores)],
        "markdown": run.brief_markdown,
    }


def _summary(run_id: str, run: Run) -> dict:
    return {
        "run_id": run_id,
        "as_of": run.as_of.isoformat(),
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "supplier_count": len(run.suppliers),
        "average_coverage": round(mean(s.coverage for s in run.scores), 3) if run.scores else 0.0,
        "is_sample": run_id == config.SAMPLE_RUN_ID,
        "failed_scopes": len(run.failed_scopes),
        "rejected_records": len({e.record_id for e in run.evidence if e.status == "rejected"}),
    }


# --- Routes --------------------------------------------------------------------------------------


@app.get("/api/runs")
def list_runs(repo: Repo) -> list[dict]:
    """Every readable run, newest first; the sample is marked is_default (falls back to the newest)."""
    runs = [(m.run_id, r) for m in repo.list_runs() if (r := repo.get_run(m.run_id)) is not None]
    runs.sort(key=lambda x: (x[1].created_at.isoformat() if x[1].created_at else "", x[0]), reverse=True)
    out = [_summary(rid, r) for rid, r in runs]
    default = config.SAMPLE_RUN_ID if any(o["is_sample"] for o in out) else (out[0]["run_id"] if out else None)
    for o in out:
        o["is_default"] = o["run_id"] == default
    return out


@app.get("/api/runs/{run_id}")
def get_run(run_id: str, repo: Repo) -> dict:
    run = _get_run(repo, run_id)
    index = _evidence_index(run)
    refs = {r.supplier_id: r for r in run.suppliers}
    return {
        **_summary(run_id, run),
        "models": run.models,
        "stats": run.stats,
        "errors": run.errors,
        "warnings": run.warnings,
        "areas": list(AREAS),
        "suppliers": [r.model_dump(mode="json") for r in run.suppliers],
        "ranking": [_row(i, s, refs.get(s.supplier_id), index) for i, s in enumerate(run.scores, 1)],
        "scores": [s.model_dump(mode="json") for s in run.scores],
        "evidence": [e.model_dump(mode="json") for e in run.evidence],
        "brief": _brief(run, index),
    }


@app.get("/api/runs/{run_id}/suppliers/{supplier_id}")
def get_supplier(run_id: str, supplier_id: str, repo: Repo) -> dict:
    run = _get_run(repo, run_id)
    score = next((s for s in run.scores if s.supplier_id == supplier_id), None)
    if score is None:
        raise HTTPException(status_code=404, detail=f"supplier {supplier_id!r} not in run {run_id!r}")
    index = _evidence_index(run)
    ref = next((r for r in run.suppliers if r.supplier_id == supplier_id), None)
    evidence = [e for e in run.evidence if e.supplier_id == supplier_id]
    rank = [s.supplier_id for s in run.scores].index(supplier_id) + 1

    signals = []
    for a in score.areas:
        for s in a.signals:
            records = [e.model_dump(mode="json") for e in evidence if e.signal_id == s.signal_id]
            signals.append(
                {
                    "signal_id": s.signal_id,
                    "name": SIGNALS[s.signal_id].name,
                    "area": a.area,
                    "area_scored": a.status == "OK",
                    "state": _signal_state(s),
                    "score": s.score,
                    "reason": s.reason,
                    "stale_after_days": SIGNALS[s.signal_id].stale_after_days,
                    "records": records,
                }
            )
    return {
        "run_id": run_id,
        "as_of": run.as_of.isoformat(),
        "supplier": ref.model_dump(mode="json") if ref else {"supplier_id": supplier_id},
        "row": _row(rank, score, ref, index),
        "drivers": [_driver_view(d, supplier_id, index) for d in score.drivers],
        "signals": signals,
        "issues": [s for s in signals if s["state"] != "known"],
        "evidence": [e.model_dump(mode="json") for e in evidence],
        "in_top_risks": supplier_id in {s.supplier_id for s in top_risks(run.scores)},
    }
