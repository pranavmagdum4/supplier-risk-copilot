"""Replay: re-score a saved run's evidence and re-render its brief. No model calls."""

from dataclasses import dataclass

from supplier_risk.application.briefing import rerender
from supplier_risk.domain.models import Run
from supplier_risk.domain.scoring import replay


@dataclass
class ReplayResult:
    run: Run  # the saved run with fresh engine scores and a re-rendered brief
    identical: bool  # True when the fresh scores equal the saved ones


def replay_run(saved: Run) -> ReplayResult:
    scores = replay(saved)
    identical = [s.model_dump() for s in scores] == [s.model_dump() for s in saved.scores]
    return ReplayResult(rerender(saved.model_copy(update={"scores": scores})), identical)
