"""The CLI: same flags as before, no Gemini for replay and revalidate."""

import pytest

from supplier_risk.adapters.agents.adk.collector import AdkAgents
from supplier_risk.adapters.persistence.files.run_repository import FileRunRepository
from supplier_risk.interfaces.cli import main as cli
from tests.application.test_resume import TAIWAN_G1, failing_geo
from tests.application.test_revalidate import _legacy, _sample_run
from tests.support.fakes import assess, factories, rows, shared_key_rows


def test_cli_replay_identical_without_gemini(runs_dir, capsys):
    FileRunRepository(runs_dir).save(assess(shared_key_rows(), "t6"))
    cli.main(["--replay", "t6"])  # the autouse fixture fails the test if Gemini is called
    captured = capsys.readouterr()
    assert "scores identical to the saved run" in captured.err
    assert "| 1 | SUP-" in captured.out and "# Executive brief" in captured.out


def test_cli_resume(runs_dir, monkeypatch, capsys):
    first = factories()
    first.geo_tariff = failing_geo(factories(), TAIWAN_G1)
    repo = FileRunRepository(runs_dir)
    repo.save(assess(rows("SUP-002"), "cli", first))
    monkeypatch.setattr(cli, "make_agents", lambda: AdkAgents(factories()))
    cli.main(["--resume", "cli"])
    assert repo.load("cli").failed_scopes == []
    assert "resume done: 1 recovered, 0 still failed" in capsys.readouterr().err


def test_cli_revalidate(runs_dir, capsys):
    repo = FileRunRepository(runs_dir)
    repo.save(_legacy(_sample_run(run_id="clirv"), "T1", date_basis="event"))
    cli.main(["--revalidate", "clirv"])  # the autouse fixture fails the test if Gemini is called
    out = capsys.readouterr().out
    assert "1 newly rejected" in out and "| T1 | tariff|851762|Taiwan|India |" in out
    assert "Before:" in out and "After:" in out
    assert repo.load("clirv").warnings[0].startswith("rejected T1")


def test_cli_missing_run_exits_with_its_location(runs_dir):
    with pytest.raises(SystemExit, match=r"no saved run .*nope\.json"):
        cli.main(["--replay", "nope"])


def test_cli_flags_are_unchanged():
    p = cli._parse(
        ["--live", "--supplier", "SUP-001", "--supplier", "SUP-002", "--as-of", "2026-11-29", "--run-id", "x"]
    )
    assert p.live and p.supplier == ["SUP-001", "SUP-002"] and str(p.as_of) == "2026-11-29" and p.run_id == "x"
    for flag in ("--replay", "--resume", "--revalidate"):
        assert getattr(cli._parse([flag, "r"]), flag[2:]) == "r"
    with pytest.raises(SystemExit):
        cli._parse(["--replay", "a", "--resume", "b"])  # modes are mutually exclusive
