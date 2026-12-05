"""FileRunRepository: today's JSON run files behind the Repository port."""

import json
import os

from supplier_risk import config
from supplier_risk.adapters.persistence.files.run_repository import FileRunRepository
from supplier_risk.application.ports import Repository
from supplier_risk.domain.models import Run


def _sample() -> Run:
    return Run.model_validate_json(config.SAMPLE_RUN_PATH.read_text())


def test_round_trip_and_location(tmp_path):
    repo: Repository = FileRunRepository(tmp_path)
    run = _sample().model_copy(update={"run_id": "r1"})
    assert not repo.exists("r1")
    assert repo.save(run) == str(tmp_path / "r1.json") == repo.location("r1")
    assert repo.exists("r1") and repo.load("r1") == run


def test_latest_is_the_newest_file(tmp_path):
    repo = FileRunRepository(tmp_path)
    for i, rid in enumerate(("old", "new")):
        repo.save(_sample().model_copy(update={"run_id": rid}))
        os.utime(tmp_path / f"{rid}.json", (1_000_000 + i, 1_000_000 + i))
    assert repo.latest().run_id == "new" and FileRunRepository(tmp_path / "none").latest() is None


def test_read_side_skips_bad_files_and_falls_back_to_the_sample(tmp_path):
    (tmp_path / "broken.json").write_text("{not json")
    (tmp_path / "other.json").write_text(json.dumps({"run_id": "other"}))  # out of date: fails validation
    repo = FileRunRepository(tmp_path, config.SAMPLE_RUN_ID, config.SAMPLE_RUN_PATH)
    assert [rid for rid, _ in repo.readable()] == [config.SAMPLE_RUN_ID]
    assert repo.get("broken") is None and repo.get(config.SAMPLE_RUN_ID).run_id == config.SAMPLE_RUN_ID
    assert FileRunRepository(tmp_path).get(config.SAMPLE_RUN_ID) is None  # no sample configured
