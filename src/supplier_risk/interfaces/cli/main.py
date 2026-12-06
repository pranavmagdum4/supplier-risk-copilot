"""CLI.

  supplier-risk --live [--supplier SUP-002 ...] [--as-of YYYY-MM-DD] [--run-id ID]
  supplier-risk --replay <run_id>
  supplier-risk --resume <run_id>
  supplier-risk --revalidate <run_id>

(also: python -m supplier_risk.interfaces.cli ...)
"""

import argparse
import asyncio
import sys
from datetime import date

from dotenv import load_dotenv

from supplier_risk import config
from supplier_risk.adapters.agents.adk.collector import AdkAgents
from supplier_risk.adapters.clock import SystemClock
from supplier_risk.adapters.persistence.files.run_repository import FileRunRepository
from supplier_risk.adapters.sources.csv.supplier_source import CsvSupplierSource
from supplier_risk.adapters.sources.reference_files import default_reference
from supplier_risk.application.assessments import run_assessment
from supplier_risk.application.briefing import rerender
from supplier_risk.application.replay import replay_run
from supplier_risk.application.resume import resume_assessment
from supplier_risk.application.revalidate import revalidate
from supplier_risk.domain.brief import ranking_table
from supplier_risk.domain.models import Run


def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="supplier-risk")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="collect evidence with Gemini, score, brief")
    mode.add_argument("--replay", metavar="RUN_ID", help="re-score a saved run without calling Gemini")
    mode.add_argument(
        "--resume", metavar="RUN_ID", help="retry only the failed key runs of a saved run, merge, re-score and re-brief"
    )
    mode.add_argument(
        "--revalidate",
        metavar="RUN_ID",
        help="re-run today's validators over a saved run's evidence (no Gemini), re-score, re-render",
    )
    p.add_argument("--supplier", action="append", metavar="SUP-ID", help="limit a live run (repeatable)")
    p.add_argument("--as-of", type=date.fromisoformat, default=None, help="assessment date (default: today)")
    p.add_argument("--run-id", help="name for the saved run (default: UTC timestamp)")
    return p.parse_args(argv)


# Composition. Built per call so tests can point config at temporary directories.


def _repo() -> FileRunRepository:
    return FileRunRepository(config.RUNS_DIR)


def _suppliers() -> CsvSupplierSource:
    return CsvSupplierSource(config.DATA_CSV)


def make_agents() -> AdkAgents:
    """A fresh collector (and its model-call budget) for one run."""
    return AdkAgents()


def _stderr(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _require(repo: FileRunRepository, run_id: str) -> None:
    if not repo.exists(run_id):
        sys.exit(f"no saved run {repo.location(run_id)}")


def _print_run(run: Run) -> None:
    print(f"\nRun {run.run_id} (as of {run.as_of})")
    if run.stats:
        print("stats: " + ", ".join(f"{k}={v}" for k, v in run.stats.items()))
    print()
    print(ranking_table(run.scores))
    if run.errors:
        print("\nErrors:\n" + "\n".join(f"- {e}" for e in run.errors))
    if run.warnings:
        print("\nWarnings:\n" + "\n".join(f"- {w}" for w in run.warnings))
    if run.brief_markdown:
        print("\n" + run.brief_markdown)


def live(args: argparse.Namespace) -> Run:
    load_dotenv(config.ENV_FILE)
    rows = _suppliers().rows()
    if args.supplier:
        rows = [r for r in rows if r["supplier_id"] in set(args.supplier)]
        unknown = set(args.supplier) - {r["supplier_id"] for r in rows}
        if unknown:
            sys.exit(f"unknown supplier id(s): {sorted(unknown)}")
    clock, agents = SystemClock(), make_agents()
    run = asyncio.run(
        run_assessment(
            rows,
            args.as_of or clock.today(),
            collector=agents,
            brief_writer=agents,
            reference=default_reference(),
            clock=clock,
            run_id=args.run_id,
            progress=_stderr,
        )
    )
    print(f"saved {_repo().save(run)}", file=sys.stderr)
    return run


def replay(run_id: str) -> Run:
    repo = _repo()
    _require(repo, run_id)
    result = replay_run(repo.load(run_id))
    print(
        f"replayed {run_id}: scores {'identical to' if result.identical else 'DIFFER from'} the saved run",
        file=sys.stderr,
    )
    return result.run


def resume(run_id: str) -> Run:
    load_dotenv(config.ENV_FILE)
    repo = _repo()
    _require(repo, run_id)
    agents = make_agents()
    run = asyncio.run(
        resume_assessment(
            repo.load(run_id),
            _suppliers().rows(),
            collector=agents,
            brief_writer=agents,
            reference=default_reference(),
            clock=SystemClock(),
            progress=_stderr,
        )
    )
    print(f"saved {repo.save(run)}", file=sys.stderr)
    return run


def revalidate_run(run_id: str) -> Run:
    repo = _repo()
    _require(repo, run_id)
    before = repo.load(run_id)
    run, report = revalidate(before, _suppliers().rows(), default_reference())
    run = rerender(run)
    print(
        f"revalidated {run_id}: {len(report.rejected)} newly rejected, {len(report.restored)} restored, "
        f"{len(report.new_warnings)} new warning(s)"
    )
    if report.rejected:
        print("\nRejected records:")
        print("| Signal | Key | Level / value | Reason |\n|---|---|---|---|")
        for e, reason in report.rejected:
            print(f"| {e.signal_id} | {e.scope} | {e.level or e.value} | {reason} |")
    if report.new_warnings:
        print("\nNew warnings:")
        for e, w in report.new_warnings:
            print(f"- {e.signal_id} {e.scope} ({e.level}): {w}")
    print("\nBefore:\n" + ranking_table(before.scores))
    print("\nAfter:\n" + ranking_table(run.scores))
    print(f"saved {repo.save(run)}", file=sys.stderr)
    return run


def main(argv: list[str] | None = None) -> None:
    args = _parse(argv)
    default_reference()  # load and validate reference data up front: a bad YAML file fails here
    if args.live:
        run = live(args)
    elif args.resume:
        run = resume(args.resume)
    elif args.revalidate:
        revalidate_run(args.revalidate)
        return
    else:
        run = replay(args.replay)
    _print_run(run)


if __name__ == "__main__":
    main()
