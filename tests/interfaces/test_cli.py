"""The CLI over the database: same flags (plus --shadow), no Gemini for replay and revalidate, runs never
overwritten unless asked, and --revalidate writes validations only."""

import re

import pytest
import sqlalchemy as sa

from supplier_risk import config
from supplier_risk.adapters.agents.adk.collector import AdkAgents
from supplier_risk.adapters.persistence.files.run_files import read_run
from supplier_risk.adapters.persistence.sql.engine import engine_for
from supplier_risk.adapters.persistence.sql.repository import SqlUnitOfWork
from supplier_risk.application.master_data import import_orders
from supplier_risk.application.runs import import_run, record_run
from supplier_risk.domain.policy.engine import rules_version
from supplier_risk.domain.snapshot import evidence_id, is_search
from supplier_risk.interfaces.cli import main as cli
from tests.application.test_resume import TAIWAN_G1, failing_geo
from tests.application.test_revalidate import _legacy, _sample_run
from tests.support.fakes import REF, assess, factories, load_orders, orders, shared_key_orders

SAMPLE = config.SAMPLE_RUN_ID


def uow():
    return SqlUnitOfWork(config.DATABASE_URL)


def get(run_id, rules_version_=None):
    with uow() as u:
        return u.repo.get_run(run_id, rules_version=rules_version_)


def run_ids() -> list[str]:
    with uow() as u:
        return sorted(m.run_id for m in u.repo.list_runs())


def validations_count() -> int:
    with engine_for(config.DATABASE_URL).connect() as c:
        return c.execute(sa.text("SELECT count(*) FROM evidence_validation")).scalar()


def evidence_table() -> list:
    with engine_for(config.DATABASE_URL).connect() as c:
        return c.execute(sa.text("SELECT * FROM evidence ORDER BY id")).all()


@pytest.fixture
def master_data(db_url):
    import_orders(uow(), load_orders())
    return db_url


def test_cli_replay_identical_without_gemini(master_data, capsys):
    record_run(uow(), assess(shared_key_orders(), "t6"), trigger="cli", reference=REF)
    cli.main(["--replay", "t6"])  # the autouse fixture fails the test if Gemini is called
    captured = capsys.readouterr()
    assert "scores identical to the saved run" in captured.err
    assert "| 1 | SUP-" in captured.out and "# Executive brief" in captured.out


# --- Resume -----------------------------------------------------------------------------------------


def _failed_run(run_id: str) -> None:
    first = factories()
    first.geo_tariff = failing_geo(factories(), TAIWAN_G1)
    record_run(uow(), assess(orders("SUP-002"), run_id, first), trigger="cli", reference=REF)


def test_cli_resume_saves_a_new_run_and_leaves_the_source(master_data, monkeypatch, capsys):
    _failed_run("cli")
    source = get("cli").model_dump_json()
    monkeypatch.setattr(cli, "make_agents", lambda: AdkAgents(factories()))
    cli.main(["--resume", "cli"])
    (new,) = set(run_ids()) - {"cli"}
    assert re.fullmatch(r"cli_resume_\d{8}T\d{6}Z", new)
    assert get(new).failed_scopes == [] and f"Run `{new}`" in get(new).brief_markdown
    with uow() as u:
        meta = u.repo.get_meta(new)
    assert meta.derived_from == "cli" and meta.trigger == "resume" and meta.rules_version == rules_version(REF)
    assert get("cli").model_dump_json() == source
    assert "resume done: 1 recovered, 0 still failed" in capsys.readouterr().err


def test_cli_resume_in_place(master_data, monkeypatch):
    _failed_run("cli")
    monkeypatch.setattr(cli, "make_agents", lambda: AdkAgents(factories()))
    cli.main(["--resume", "cli", "--in-place"])
    assert get("cli").failed_scopes == [] and run_ids() == ["cli"]


def test_cli_resume_in_place_never_overwrites_a_sample(seeded_db, monkeypatch):
    before = get(SAMPLE).model_dump_json()
    monkeypatch.setattr(cli, "make_agents", lambda: pytest.fail("refused only after starting work"))
    with pytest.raises(SystemExit, match="refusing to overwrite frozen run"):
        cli.main(["--resume", SAMPLE, "--in-place"])
    assert get(SAMPLE).model_dump_json() == before and run_ids() == [SAMPLE]


def test_cli_resume_in_place_works_on_a_run_derived_from_a_sample(seeded_db, monkeypatch):
    derived = f"{SAMPLE}_resume_20261205T195656Z"  # not sample_<date> exactly: an ordinary run
    import_run(uow(), read_run(config.SAMPLE_RUN_PATH).model_copy(update={"run_id": derived}))
    monkeypatch.setattr(cli, "make_agents", lambda: AdkAgents(factories()))
    cli.main(["--resume", derived, "--in-place"])
    assert set(run_ids()) == {SAMPLE, derived}
    with uow() as u:
        assert u.repo.get_meta(derived).trigger == "resume"


# --- Revalidate: validations only ---------------------------------------------------------------------


def _legacy_run(run_id: str) -> None:
    """A run whose T1 record was accepted by older rules (imported, so its verdicts are its own)."""
    import_run(uow(), _legacy(_sample_run(run_id=run_id), "T1", date_basis="event"))


def test_cli_revalidate_records_validations_only(master_data, capsys):
    _legacy_run("clirv")
    run_before, evidence_before, n_before = get("clirv").model_dump_json(), evidence_table(), validations_count()
    cli.main(["--revalidate", "clirv"])  # the autouse fixture fails the test if Gemini is called
    out = capsys.readouterr()
    assert "1 newly rejected" in out.out and "| T1 | tariff|851762|Taiwan|India |" in out.out
    assert "Before:" in out.out and "After:" in out.out and "evidence and runs unchanged" in out.err
    assert evidence_table() == evidence_before and get("clirv").model_dump_json() == run_before
    assert run_ids() == ["clirv"] and validations_count() > n_before
    t1 = [e for e in get("clirv", rules_version(REF)).evidence if e.signal_id == "T1"]
    assert t1 and all(e.status == "rejected" and "standing rule" in e.rejection_reason for e in t1)
    n_after = validations_count()
    cli.main(["--revalidate", "clirv"])
    assert validations_count() == n_after  # idempotent
    assert "recorded 0 new validation(s)" in capsys.readouterr().err


def test_cli_revalidate_shadow_reports_the_diff_and_records_nothing(master_data, capsys):
    # L1 cites a URL the model typed (not grounded): today's rules reject it. With L1 gone, SUP-002's
    # Logistics area drops below 2/3 coverage, so its overall score moves.
    import_run(uow(), _legacy(_sample_run(run_id="clirv"), "L1", source="https://example.org/typed-by-model"))
    n_before, evidence_before = validations_count(), evidence_table()
    cli.main(["--revalidate", "clirv", "--shadow"])
    out = capsys.readouterr().out
    assert f"under rules_version {rules_version(REF)}: nothing was recorded" in out
    assert "1 newly rejected, 0 newly accepted" in out and "| rejected | L1 | port|Keelung |" in out
    row = re.search(r"\| SUP-002 Keelung Brightwave Photonics \| ([\d.]+) \| ([\d.—]+) \| ([+\-\d.—]+) \| (.+) \|", out)
    assert row and row.group(1) != row.group(2)
    assert validations_count() == n_before and evidence_table() == evidence_before


def test_cli_revalidate_shadow_without_changes(seeded_db, capsys):
    cli.main(["--revalidate", SAMPLE, "--shadow"])
    out = capsys.readouterr().out
    assert "0 newly rejected, 0 newly accepted, 0 new warning(s)" in out and "No score changes." in out


def test_cli_revalidate_warns_about_missing_master_data(db_url, capsys):
    import_run(uow(), read_run(config.SAMPLE_RUN_PATH))
    cli.main(["--revalidate", SAMPLE, "--shadow"])
    assert "no master data for" in capsys.readouterr().err


def test_the_committed_sample_file_is_never_written(seeded_db, monkeypatch):
    before = config.SAMPLE_RUN_PATH.read_bytes()
    cli.main(["db", "seed"])
    cli.main(["--revalidate", SAMPLE])
    cli.main(["--replay", SAMPLE])
    monkeypatch.setattr(cli, "make_agents", lambda: pytest.fail("refused only after starting work"))
    with pytest.raises(SystemExit):
        cli.main(["--resume", SAMPLE, "--in-place"])
    assert config.SAMPLE_RUN_PATH.read_bytes() == before


# --- Live and arguments ----------------------------------------------------------------------------------


def test_cli_live_refuses_an_existing_run_id_before_any_work(master_data, monkeypatch):
    record_run(uow(), assess(orders("SUP-002"), "taken"), trigger="cli", reference=REF)
    monkeypatch.setattr(cli, "make_agents", lambda: pytest.fail("refused only after starting work"))
    with pytest.raises(SystemExit, match="refusing to overwrite existing run"):
        cli.main(["--live", "--supplier", "SUP-002", "--run-id", "taken"])


def test_cli_live_needs_master_data(db_url, monkeypatch):
    monkeypatch.setattr(cli, "make_agents", lambda: pytest.fail("refused only after starting work"))
    with pytest.raises(SystemExit, match="no suppliers in .*supplier-risk db seed"):
        cli.main(["--live"])


def test_cli_live_records_the_run(master_data, monkeypatch):
    monkeypatch.setattr(cli, "make_agents", lambda: AdkAgents(factories()))
    cli.main(["--live", "--supplier", "SUP-002", "--run-id", "live1", "--as-of", "2026-11-29"])
    run = get("live1")
    assert run.suppliers[0].supplier_id == "SUP-002" and run.brief_markdown
    searched = {evidence_id(e) for e in run.evidence if is_search(e)}
    with uow() as u:
        assert searched and all(u.repo.latest_validation(eid, rules_version(REF)) for eid in searched)


def test_cli_missing_run_exits_with_its_location(db_url):
    with pytest.raises(SystemExit, match=r"no run 'nope' in sqlite:///.*test\.db"):
        cli.main(["--replay", "nope"])


def test_cli_flags():
    p = cli._parse(
        ["--live", "--supplier", "SUP-001", "--supplier", "SUP-002", "--as-of", "2026-11-29", "--run-id", "x"]
    )
    assert p.live and p.supplier == ["SUP-001", "SUP-002"] and str(p.as_of) == "2026-11-29" and p.run_id == "x"
    for flag in ("--replay", "--resume", "--revalidate"):
        assert getattr(cli._parse([flag, "r"]), flag[2:]) == "r"
    assert cli._parse(["--revalidate", "r", "--shadow"]).shadow
    assert cli._parse(["--resume", "r", "--in-place"]).in_place
    for argv in (
        ["--replay", "a", "--resume", "b"],  # modes are mutually exclusive
        ["--revalidate", "r", "--in-place"],  # revalidation never changes a run
        ["--replay", "r", "--in-place"],
        ["--resume", "r", "--shadow"],
    ):
        with pytest.raises(SystemExit):
            cli._parse(argv)
