"""Run files (runs/<run_id>.json): the format runs were stored in before M1, now an import source."""

from pathlib import Path

from supplier_risk.domain.models import Run


def read_run(path: Path) -> Run:
    return Run.model_validate_json(Path(path).read_text())
