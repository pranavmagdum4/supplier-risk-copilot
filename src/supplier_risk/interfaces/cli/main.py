"""CLI.

  supplier-risk --live [--supplier SUP-002 ...] [--as-of YYYY-MM-DD] [--run-id ID]
  supplier-risk --replay <run_id>
  supplier-risk --resume <run_id> [--in-place]
  supplier-risk --revalidate <run_id> [--in-place]
  supplier-risk rules lock

--resume and --revalidate save to a new run (<run_id>_resume_<UTC timestamp> and
<run_id>_reval_<UTC timestamp>) unless --in-place is given. Existing runs are never overwritten
otherwise, and frozen sample_<YYYY-MM-DD> runs never at all.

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
from supplier_risk.application.ports import RunExistsError, is_frozen
from supplier_risk.application.replay import replay_run
from supplier_risk.application.resume import resume_assessment
from supplier_risk.application.revalidate import revalidate
from supplier_risk.domain.brief import ranking_table
from supplier_risk.domain.models import Run
from supplier_risk.interfaces.cli import rules_lock


def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="supplier-risk", epilog="Also: supplier-risk rules lock (regenerate the rules lockfile)."
    )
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
    p.add_argument("--run-id", help="name for the saved run (default: UTC timestamp); must not exist yet")
    p.add_argument(
        "--in-place",
        action="store_true",
        help="--resume/--revalidate: overwrite the source run instead of saving a new one (never a sample_<date> run)",
    )
    args = p.parse_args(argv)
    if args.in_place and not (args.resume or args.revalidate):
        p.error("--in-place only applies to --resume and --revalidate")
    return args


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


def _target(repo: FileRunRepository, source: str, kind: str, in_place: bool) -> str:
    """Where a --resume/--revalidate result goes. Checked before any work is done."""
    if in_place:
        if is_frozen(source):
            sys.exit(f"refusing to overwrite frozen run {repo.location(source)}; drop --in-place to save a new run")
        return source
    target = f"{source}_{kind}_{SystemClock().now().strftime('%Y%m%dT%H%M%SZ')}"
    if repo.exists(target):
        sys.exit(f"refusing to overwrite existing run {repo.location(target)}")
    return target


def _save(repo: FileRunRepository, run: Run, overwrite: bool = False) -> None:
    try:
        print(f"saved {repo.save(run, overwrite=overwrite)}", file=sys.stderr)
    except RunExistsError as exc:
        sys.exit(str(exc))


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
    orders = _suppliers().orders()
    if args.supplier:
        orders = [so for so in orders if so.supplier_id in set(args.supplier)]
        unknown = set(args.supplier) - {so.supplier_id for so in orders}
        if unknown:
            sys.exit(f"unknown supplier id(s): {sorted(unknown)}")
    if args.run_id and _repo().exists(args.run_id):
        sys.exit(f"refusing to overwrite existing run {_repo().location(args.run_id)}; pick another --run-id")
    clock, agents = SystemClock(), make_agents()
    run = asyncio.run(
        run_assessment(
            orders,
            args.as_of or clock.today(),
            collector=agents,
            brief_writer=agents,
            reference=default_reference(),
            clock=clock,
            run_id=args.run_id,
            progress=_stderr,
        )
    )
    _save(_repo(), run)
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


def resume(run_id: str, in_place: bool = False) -> Run:
    load_dotenv(config.ENV_FILE)
    repo = _repo()
    _require(repo, run_id)
    target = _target(repo, run_id, "resume", in_place)
    agents = make_agents()
    run = asyncio.run(
        resume_assessment(
            repo.load(run_id).model_copy(update={"run_id": target}),
            _suppliers().orders(),
            collector=agents,
            brief_writer=agents,
            reference=default_reference(),
            clock=SystemClock(),
            progress=_stderr,
        )
    )
    _save(repo, run, overwrite=in_place)
    return run


def revalidate_run(run_id: str, in_place: bool = False) -> Run:
    repo = _repo()
    _require(repo, run_id)
    target = _target(repo, run_id, "reval", in_place)
    before = repo.load(run_id)
    run, report = revalidate(before, _suppliers().orders(), default_reference())
    run = rerender(run.model_copy(update={"run_id": target}))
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
    _save(repo, run, overwrite=in_place)
    return run


def rules_command(argv: list[str]) -> None:
    p = argparse.ArgumentParser(prog="supplier-risk rules")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("lock", help="regenerate domain/policy/rules.lock.json from the rules")
    p.parse_args(argv)
    try:
        changes = rules_lock.lock()
    except rules_lock.LockRefused as exc:
        sys.exit(f"refusing to update the rules lockfile:\n{exc}")
    print("\n".join(changes) if changes else "rules lockfile already current")
    print(f"wrote {rules_lock.LOCK_PATH}")


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["rules"]:
        rules_command(argv[1:])
        return
    args = _parse(argv)
    default_reference()  # load and validate reference data up front: a bad YAML file fails here
    if args.live:
        run = live(args)
    elif args.resume:
        run = resume(args.resume, args.in_place)
    elif args.revalidate:
        revalidate_run(args.revalidate, args.in_place)
        return
    else:
        run = replay(args.replay)
    _print_run(run)


if __name__ == "__main__":
    main()
