"""The CLI: same flags as before, no Gemini for replay and revalidate, no overwriting saved runs."""

import re
import shutil

import pytest

from supplier_risk import config
from supplier_risk.adapters.agents.adk.collector import AdkAgents
from supplier_risk.adapters.persistence.files.run_repository import FileRunRepository
from supplier_risk.interfaces.cli import main as cli
from tests.application.test_resume import TAIWAN_G1, failing_geo
from tests.application.test_revalidate import _legacy, _sample_run
from tests.support.fakes import assess, factories, orders, shared_key_orders


def test_cli_replay_identical_without_gemini(runs_dir, capsys):
    FileRunRepository(runs_dir).save(assess(shared_key_orders(), "t6"))
    cli.main(["--replay", "t6"])  # the autouse fixture fails the test if Gemini is called
    captured = capsys.readouterr()
    assert "scores identical to the saved run" in captured.err
    assert "| 1 | SUP-" in captured.out and "# Executive brief" in captured.out


def _new_run(runs_dir, before: set[str], kind: str, source: str) -> str:
    """The one run file the command added; its id is <source>_<kind>_<UTC timestamp>."""
    (added,) = {p.stem for p in runs_dir.glob("*.json")} - before
    assert re.fullmatch(rf"{source}_{kind}_\d{{8}}T\d{{6}}Z", added), added
    return added


def _failed_run(repo: FileRunRepository, run_id: str):
    first = factories()
    first.geo_tariff = failing_geo(factories(), TAIWAN_G1)
    repo.save(assess(orders("SUP-002"), run_id, first))


def test_cli_resume_saves_a_new_run_and_leaves_the_source(runs_dir, monkeypatch, capsys):
    repo = FileRunRepository(runs_dir)
    _failed_run(repo, "cli")
    source = (runs_dir / "cli.json").read_bytes()
    monkeypatch.setattr(cli, "make_agents", lambda: AdkAgents(factories()))
    cli.main(["--resume", "cli"])
    new = _new_run(runs_dir, {"cli"}, "resume", "cli")
    assert repo.load(new).failed_scopes == [] and repo.load(new).run_id == new
    assert f"Run `{new}`" in repo.load(new).brief_markdown
    assert (runs_dir / "cli.json").read_bytes() == source
    assert "resume done: 1 recovered, 0 still failed" in capsys.readouterr().err


def test_cli_resume_in_place(runs_dir, monkeypatch):
    repo = FileRunRepository(runs_dir)
    _failed_run(repo, "cli")
    monkeypatch.setattr(cli, "make_agents", lambda: AdkAgents(factories()))
    cli.main(["--resume", "cli", "--in-place"])
    assert repo.load("cli").failed_scopes == [] and [p.stem for p in runs_dir.glob("*.json")] == ["cli"]


def test_cli_revalidate_saves_a_new_run_and_leaves_the_source(runs_dir, capsys):
    repo = FileRunRepository(runs_dir)
    repo.save(_legacy(_sample_run(run_id="clirv"), "T1", date_basis="event"))
    source = (runs_dir / "clirv.json").read_bytes()
    cli.main(["--revalidate", "clirv"])  # the autouse fixture fails the test if Gemini is called
    out = capsys.readouterr().out
    assert "1 newly rejected" in out and "| T1 | tariff|851762|Taiwan|India |" in out
    assert "Before:" in out and "After:" in out
    new = _new_run(runs_dir, {"clirv"}, "reval", "clirv")
    assert repo.load(new).warnings[0].startswith("rejected T1") and repo.load(new).run_id == new
    assert (runs_dir / "clirv.json").read_bytes() == source


def test_cli_revalidate_in_place(runs_dir):
    repo = FileRunRepository(runs_dir)
    repo.save(_legacy(_sample_run(run_id="clirv"), "T1", date_basis="event"))
    cli.main(["--revalidate", "clirv", "--in-place"])
    assert repo.load("clirv").warnings[0].startswith("rejected T1")
    assert [p.stem for p in runs_dir.glob("*.json")] == ["clirv"]


@pytest.mark.parametrize("mode", ["--revalidate", "--resume"])
def test_cli_in_place_never_overwrites_a_sample(runs_dir, monkeypatch, mode):
    shutil.copy(config.SAMPLE_RUN_PATH, runs_dir / f"{config.SAMPLE_RUN_ID}.json")
    before = (runs_dir / f"{config.SAMPLE_RUN_ID}.json").read_bytes()
    monkeypatch.setattr(cli, "make_agents", lambda: pytest.fail("refused only after starting work"))
    with pytest.raises(SystemExit, match="refusing to overwrite frozen run"):
        cli.main([mode, config.SAMPLE_RUN_ID, "--in-place"])
    assert (runs_dir / f"{config.SAMPLE_RUN_ID}.json").read_bytes() == before
    assert [p.name for p in runs_dir.iterdir()] == [f"{config.SAMPLE_RUN_ID}.json"]


def test_cli_in_place_works_on_a_run_derived_from_a_sample(runs_dir):
    """sample_2026-11-30_reval_<ts> is an ordinary run: --in-place may overwrite it."""
    shutil.copy(config.SAMPLE_RUN_PATH, runs_dir / "copy.json")
    cli.main(["--revalidate", "copy"])
    derived = _new_run(runs_dir, {"copy"}, "reval", "copy")
    renamed = f"sample_2026-11-30_reval_{derived.rsplit('_', 1)[1]}"
    repo = FileRunRepository(runs_dir)
    repo.save(repo.load(derived).model_copy(update={"run_id": renamed}))
    cli.main(["--revalidate", renamed, "--in-place"])
    assert repo.load(renamed).run_id == renamed


def test_cli_cannot_overwrite_the_committed_sample(monkeypatch):
    """Against the real runs/ directory and the real sample file."""
    monkeypatch.setattr(config, "RUNS_DIR", config.SAMPLE_RUN_PATH.parent)
    before = config.SAMPLE_RUN_PATH.read_bytes()
    with pytest.raises(SystemExit, match="refusing to overwrite frozen run"):
        cli.main(["--revalidate", config.SAMPLE_RUN_ID, "--in-place"])
    assert config.SAMPLE_RUN_PATH.read_bytes() == before


def test_cli_live_refuses_an_existing_run_id_before_any_work(runs_dir, monkeypatch):
    FileRunRepository(runs_dir).save(assess(orders("SUP-002"), "taken"))
    monkeypatch.setattr(cli, "make_agents", lambda: pytest.fail("refused only after starting work"))
    with pytest.raises(SystemExit, match="refusing to overwrite existing run"):
        cli.main(["--live", "--supplier", "SUP-002", "--run-id", "taken"])


def test_cli_in_place_only_with_resume_or_revalidate():
    for argv in (["--replay", "r", "--in-place"], ["--live", "--in-place"]):
        with pytest.raises(SystemExit):
            cli._parse(argv)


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
