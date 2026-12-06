"""Runs as JSON files (<runs_dir>/<run_id>.json): today's storage behind the Repository port."""

from pathlib import Path

from pydantic import ValidationError

from supplier_risk.application.ports import FrozenRunError, RunExistsError, is_frozen
from supplier_risk.domain.models import Run


class FileRunRepository:
    """One JSON file per run. With a sample, the frozen sample run is always listed, even when
    runs_dir is empty or missing (the dashboard's fallback).

    Writes never replace an existing file unless overwrite=True, and never replace a frozen
    sample_<YYYY-MM-DD> run at all."""

    def __init__(self, runs_dir: Path, sample_id: str | None = None, sample_path: Path | None = None) -> None:
        self.runs_dir = Path(runs_dir)
        self.sample_id = sample_id
        self.sample_path = Path(sample_path) if sample_path else None

    # --- Write side (CLI, agents) ---------------------------------------------------------------

    def path(self, run_id: str) -> Path:
        return self.runs_dir / f"{run_id}.json"

    def location(self, run_id: str) -> str:
        return str(self.path(run_id))

    def exists(self, run_id: str) -> bool:
        return self.path(run_id).exists()

    def save(self, run: Run, *, overwrite: bool = False) -> str:
        path = self.path(run.run_id)
        if path.exists() and is_frozen(run.run_id):
            raise FrozenRunError(f"refusing to overwrite frozen run {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        text = run.model_dump_json(indent=2)
        if overwrite and not is_frozen(run.run_id):
            path.write_text(text)
            return str(path)
        try:
            with path.open("x") as f:  # exclusive create: fails if the file appeared meanwhile
                f.write(text)
        except FileExistsError:
            error = FrozenRunError if is_frozen(run.run_id) else RunExistsError
            raise error(f"refusing to overwrite existing run {path}") from None
        return str(path)

    def load(self, run_id: str) -> Run:
        return Run.model_validate_json(self.path(run_id).read_text())

    def ids_newest_first(self) -> list[str]:
        """Run ids in runs_dir, newest file first (no sample fallback)."""
        files = sorted(self.runs_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        return [p.stem for p in files]

    def latest(self) -> Run | None:
        ids = self.ids_newest_first()
        return self.load(ids[0]) if ids else None

    # --- Read side (API): never raises on a bad file ---------------------------------------------

    def files(self) -> dict[str, Path]:
        """run_id -> file. The sample is always included (fallback when runs_dir lacks it)."""
        files = {p.stem: p for p in self.runs_dir.glob("*.json")} if self.runs_dir.is_dir() else {}
        if self.sample_id and self.sample_id not in files and self.sample_path and self.sample_path.exists():
            files[self.sample_id] = self.sample_path
        return files

    @staticmethod
    def read(path: Path) -> Run | None:
        try:
            return Run.model_validate_json(path.read_text())
        except (OSError, ValidationError, ValueError):
            return None  # skip unreadable or out-of-date files rather than fail the whole list

    def get(self, run_id: str) -> Run | None:
        path = self.files().get(run_id)
        return self.read(path) if path else None

    def readable(self) -> list[tuple[str, Run]]:
        return [(rid, r) for rid, p in self.files().items() if (r := self.read(p)) is not None]
