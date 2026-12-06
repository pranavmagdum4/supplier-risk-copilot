"""Characterization tests: byte-for-byte snapshots of today's behavior on the frozen sample run.

They pin what the M0 refactor must not change: replay output, revalidation outcomes, every API
payload and the CLI's replay/revalidate output. No model calls. Since M1 the API and the CLI read
the sample from a database seeded with it (as `supplier-risk db seed` does), and the snapshots are
the same bytes.

To (re)write the fixtures on purpose: UPDATE_SNAPSHOTS=1 pytest tests/characterization
"""

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from supplier_risk import config
from supplier_risk.adapters.persistence.files.run_files import read_run
from supplier_risk.adapters.persistence.sql.engine import engine_for
from supplier_risk.adapters.persistence.sql.repository import SqlUnitOfWork
from supplier_risk.adapters.sources.csv.supplier_source import CsvSupplierSource
from supplier_risk.adapters.sources.reference_files import default_reference
from supplier_risk.application.master_data import import_orders
from supplier_risk.application.replay import replay_run
from supplier_risk.application.revalidate import revalidate
from supplier_risk.application.runs import import_run
from supplier_risk.domain.master import SupplierOrder
from supplier_risk.domain.models import Run
from supplier_risk.domain.policy.engine import rules_version
from supplier_risk.interfaces.cli.main import main as cli_main
from supplier_risk.interfaces.http.app import app

SAMPLE = "sample_2026-11-30"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / SAMPLE
SUPPLIERS = [f"SUP-00{i}" for i in range(1, 9)]


def dumps(obj: object) -> str:
    """Deterministic: key order as produced, 2-space indent, UTF-8 kept, trailing newline."""
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def assert_snapshot(name: str, text: str) -> None:
    path = FIXTURES / name
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    assert path.exists(), f"missing fixture {path}; run with UPDATE_SNAPSHOTS=1 to create it"
    assert text.encode("utf-8") == path.read_bytes(), f"{name} differs from its snapshot"


def sample_run() -> Run:
    return Run.model_validate_json(config.SAMPLE_RUN_PATH.read_text())


def load_orders() -> list[SupplierOrder]:
    return CsvSupplierSource(config.DATA_CSV).orders()


def uow() -> SqlUnitOfWork:
    return SqlUnitOfWork(config.DATABASE_URL)


# --- Replay ----------------------------------------------------------------------------------------


def test_replay_output_is_unchanged():
    result = replay_run(sample_run())
    run = result.run
    assert_snapshot(
        "replay.json",
        dumps(
            {
                "run_id": run.run_id,
                "as_of": run.as_of.isoformat(),
                "identical_to_saved": result.identical,
                "scores": [s.model_dump(mode="json") for s in run.scores],
                "warnings": run.warnings,
            }
        ),
    )
    assert_snapshot("replay_brief.md", run.brief_markdown)


# --- Revalidation -----------------------------------------------------------------------------------


def _record(e) -> dict:
    return {
        "record_id": e.record_id,
        "signal_id": e.signal_id,
        "scope": e.scope,
        "status": e.status,
        "rejection_reason": e.rejection_reason,
        "level_warning": e.level_warning,
        "source_tier": e.source_tier,
    }


def test_revalidation_result_is_unchanged():
    run, report = revalidate(sample_run(), load_orders(), default_reference())
    seen: dict[str, dict] = {}
    for e in run.evidence:
        if not e.source.startswith("csv:") and e.record_id not in seen:
            seen[e.record_id] = _record(e)
    assert_snapshot(
        "revalidate.json",
        dumps(
            {
                "report": {
                    "rejected": [
                        {"record_id": e.record_id, "signal_id": e.signal_id, "scope": e.scope, "reason": r}
                        for e, r in report.rejected
                    ],
                    "restored": [
                        {"record_id": e.record_id, "signal_id": e.signal_id, "scope": e.scope} for e in report.restored
                    ],
                    "new_warnings": [
                        {"record_id": e.record_id, "signal_id": e.signal_id, "scope": e.scope, "warning": w}
                        for e, w in report.new_warnings
                    ],
                },
                "records": list(seen.values()),
                "warnings": run.warnings,
                "scores": [s.model_dump(mode="json") for s in run.scores],
            }
        ),
    )


def _mutations(e) -> dict[str, dict]:
    """Edits that push a saved record through each validation branch."""
    later = e.retrieved_at.date().replace(year=2027).isoformat()
    other = {"G1": "G2", "G2": "G1", "T1": "T2", "T2": "T1", "G3": "L2", "L2": "G3", "L1": "L2"}[e.signal_id]
    return {
        "as_saved": {},
        "level_low": {"level": "low", "value": None, "value_basis": None},
        "level_medium": {"level": "medium", "value": None, "value_basis": None},
        "level_severe": {"level": "severe", "value": None, "value_basis": None},
        "t1_computed_value": {"signal_id": "T1", "level": None, "value": 43.96, "value_basis": "exact"},
        "event_basis": {"date_basis": "event"},
        "no_date": {"evidence_date": None},
        "future_date": {"evidence_date": later},
        "effective_date": {"effective_date": "2027-01-01"},
        "bad_effective_date": {"effective_date": "next year"},
        "quote_edited": {"quote": f"{e.quote} reportedly"},
        "quote_with_label": {"quote": f"[published 2026-11-20] {e.quote}"},
        "rationale_generic": {"rationale": "Background on global trade."},
        "typed_url": {"source": "https://example.org/typed-by-model"},
        "unknown_src_id": {"source": "src-000000"},
        "other_signal": {"signal_id": other},
        "csv_signal": {"signal_id": "S1"},
        "wrong_agent": {"agent": "logistics_agent" if e.signal_id in ("G1", "G2", "T1", "T2") else "geo_tariff_agent"},
    }


def test_validation_matrix_is_unchanged():
    """Every sample search record under each mutation: the exact record or rejection message."""
    from dataclasses import asdict

    from supplier_risk.adapters.agents.adk.grounding import GROUNDING_PREFIX
    from supplier_risk.adapters.agents.adk.record_evidence import (
        STATE_AS_OF,
        STATE_KEY_TERMS,
        STATE_SCOPE,
        STATE_SIGNALS,
        validate_evidence,
    )
    from supplier_risk.application.revalidate import validation_args
    from supplier_risk.domain.keys import AGENT_NAMES, build_jobs

    run = sample_run()
    jobs = {j.scope: j for j in build_jobs(load_orders(), run.as_of, default_reference())}
    by_uri = {g.uri: g for g in run.grounding_sources}
    out = []
    seen: set[str] = set()
    for e in run.evidence:
        if e.source.startswith("csv:") or e.record_id in seen:
            continue
        seen.add(e.record_id)
        job, g = jobs[e.scope], by_uri.get(e.source)
        state = {
            STATE_AS_OF: run.as_of.isoformat(),
            STATE_SCOPE: e.scope,
            STATE_SIGNALS: list(job.signals),
            STATE_KEY_TERMS: job.terms,
        }
        if g:
            state[GROUNDING_PREFIX + g.source_id] = g.model_dump()
        base = asdict(validation_args(e, g.source_id if g else e.source))
        for name, change in _mutations(e).items():
            change = dict(change)
            agent = change.pop("agent", AGENT_NAMES[job.agent])
            rec, err = validate_evidence(agent, state, {**base, **change})
            out.append({"record_id": e.record_id, "mutation": name, "error": err, "record": rec})
    assert len(out) == 28 * 18
    assert_snapshot("validation_matrix.json", dumps(out))


# --- API ------------------------------------------------------------------------------------------------


def _api(client: TestClient, url: str) -> str:
    r = client.get(url)
    return dumps({"status": r.status_code, "body": r.json()})


def test_api_run_list_is_unchanged(seeded_db):
    assert_snapshot("api_runs.json", _api(TestClient(app), "/api/runs"))


def test_api_run_is_unchanged(seeded_db):
    assert_snapshot("api_run.json", _api(TestClient(app), f"/api/runs/{SAMPLE}"))


@pytest.mark.parametrize("supplier_id", SUPPLIERS)
def test_api_supplier_is_unchanged(seeded_db, supplier_id):
    assert_snapshot(
        f"api_supplier_{supplier_id}.json", _api(TestClient(app), f"/api/runs/{SAMPLE}/suppliers/{supplier_id}")
    )


def test_api_not_found_is_unchanged(seeded_db):
    client = TestClient(app)
    assert_snapshot(
        "api_not_found.json",
        dumps(
            {
                url: json.loads(_api(client, url))
                for url in (
                    "/api/runs/nope",
                    f"/api/runs/{SAMPLE}/suppliers/SUP-999",
                    "/api/runs/..%2F..%2Fetc%2Fpasswd",
                )
            }
        ),
    )


# --- CLI ------------------------------------------------------------------------------------------------


def test_cli_replay_output_is_unchanged(seeded_db, capsys):
    cli_main(["--replay", SAMPLE])
    out = capsys.readouterr()
    assert_snapshot("cli_replay.txt", f"--- stdout\n{out.out}--- stderr\n{out.err}")


def test_cli_revalidate_output_is_unchanged(db_url, capsys):
    # The sample, stored under run id "copy" (the output names the run), with the supplier master data.
    import_orders(uow(), load_orders())
    import_run(uow(), sample_run().model_copy(update={"run_id": "copy"}))
    with engine_for(db_url).connect() as c:
        evidence_before = c.exec_driver_sql("SELECT * FROM evidence ORDER BY id").all()
    cli_main(["--revalidate", "copy"])
    out = capsys.readouterr().out
    assert_snapshot("cli_revalidate.txt", out)
    # Since M1, revalidation records validations only: no run is written and evidence is untouched.
    with engine_for(db_url).connect() as c:
        assert c.exec_driver_sql("SELECT * FROM evidence ORDER BY id").all() == evidence_before
        assert c.exec_driver_sql("SELECT count(*) FROM assessment_run").scalar() == 1
    with uow() as u:
        assert (
            u.repo.get_run("copy").model_dump_json()
            == sample_run().model_copy(update={"run_id": "copy"}).model_dump_json()
        )
        today = u.repo.get_run("copy", rules_version=rules_version(default_reference()))
    # Read under today's rules, the run is byte for byte what pre-M0 code wrote after revalidating it.
    assert_snapshot("cli_revalidate_saved.json", today.model_copy(update={"run_id": SAMPLE}).model_dump_json(indent=2))


# --- The database ------------------------------------------------------------------------------------


def test_replay_from_the_database_equals_replay_from_the_json(seeded_db):
    with uow() as u:
        from_db = u.repo.get_run(SAMPLE)
    from_json = read_run(config.SAMPLE_RUN_PATH)
    assert from_db.model_dump_json(indent=2) == config.SAMPLE_RUN_PATH.read_text()
    db_replay, json_replay = replay_run(from_db), replay_run(from_json)
    assert db_replay.identical and json_replay.identical
    assert db_replay.run.model_dump_json(indent=2) == json_replay.run.model_dump_json(indent=2)
