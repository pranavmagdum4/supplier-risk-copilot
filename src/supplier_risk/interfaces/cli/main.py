"""CLI. Every command reads and writes the database at DATABASE_URL (default: var/supplier_risk.db).

  supplier-risk --live [--supplier SUP-002 ...] [--as-of YYYY-MM-DD] [--run-id ID]
  supplier-risk --replay <run_id>
  supplier-risk --resume <run_id> [--in-place]
  supplier-risk --revalidate <run_id> [--shadow]
  supplier-risk db init | import-run <file.json> | import-suppliers [file.csv] | seed
  supplier-risk rules lock

--resume saves a new run (<run_id>_resume_<UTC timestamp>) unless --in-place is given; frozen
sample_<YYYY-MM-DD> runs are never overwritten. --revalidate judges a run's evidence under today's
rules and records only validations (evidence and runs stay as they are); --shadow records nothing
and reports what would change.

(also: python -m supplier_risk.interfaces.cli ...)
"""

import argparse
import asyncio
import sys
from collections.abc import Callable
from datetime import date

from dotenv import load_dotenv

from supplier_risk import config
from supplier_risk.adapters.agents.adk.collector import AdkAgents
from supplier_risk.adapters.clock import SystemClock
from supplier_risk.adapters.persistence.sql.repository import SqlUnitOfWork
from supplier_risk.adapters.sources.reference_files import default_reference
from supplier_risk.application.assessments import run_assessment
from supplier_risk.application.ports import RunExistsError, RunIntegrityError, UnitOfWork, is_frozen
from supplier_risk.application.replay import replay_run
from supplier_risk.application.resume import resume_assessment
from supplier_risk.application.revalidate import RevalidationReport, revalidate, score_deltas, store_validations
from supplier_risk.application.runs import record_run
from supplier_risk.domain.brief import ranking_table
from supplier_risk.domain.master import SupplierOrder
from supplier_risk.domain.models import Run
from supplier_risk.interfaces.cli import db, rules_lock


def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="supplier-risk",
        epilog="Also: supplier-risk db {init,import-run,import-suppliers,seed} and supplier-risk rules lock.",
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
        help="judge a saved run's evidence under today's rules (no Gemini) and record the validations",
    )
    p.add_argument("--supplier", action="append", metavar="SUP-ID", help="limit a live run (repeatable)")
    p.add_argument("--as-of", type=date.fromisoformat, default=None, help="assessment date (default: today)")
    p.add_argument("--run-id", help="name for the saved run (default: UTC timestamp); must not exist yet")
    p.add_argument(
        "--in-place",
        action="store_true",
        help="--resume: replace the source run instead of saving a new one (never a sample_<date> run)",
    )
    p.add_argument("--shadow", action="store_true", help="--revalidate: report what would change, record nothing")
    args = p.parse_args(argv)
    if args.in_place and not args.resume:
        p.error("--in-place only applies to --resume (--revalidate records validations and never changes a run)")
    if args.shadow and not args.revalidate:
        p.error("--shadow only applies to --revalidate")
    return args


# Composition. Built per call so tests can point config at temporary databases.


def make_uow() -> UnitOfWork:
    return SqlUnitOfWork(config.DATABASE_URL)


def make_agents() -> AdkAgents:
    """A fresh collector (and its model-call budget) for one run."""
    return AdkAgents()


def _stderr(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _read[T](fn: Callable[[UnitOfWork], T]) -> T:
    with make_uow() as uow:
        return fn(uow)


def _load(run_id: str) -> Run:
    run = _read(lambda uow: uow.repo.get_run(run_id))
    if run is None:
        sys.exit(f"no run {run_id!r} in {db.describe(config.DATABASE_URL)}")
    return run


def _orders() -> list[SupplierOrder]:
    orders = _read(lambda uow: uow.repo.orders())
    if not orders:
        sys.exit(f"no suppliers in {db.describe(config.DATABASE_URL)}; run `supplier-risk db seed` first")
    return orders


def _target(source: str, in_place: bool) -> str:
    """Where a --resume result goes. Checked before any work is done."""
    if in_place:
        if is_frozen(source):
            sys.exit(f"refusing to overwrite frozen run {source}; drop --in-place to save a new run")
        return source
    target = f"{source}_resume_{SystemClock().now().strftime('%Y%m%dT%H%M%SZ')}"
    if _read(lambda uow: uow.repo.run_exists(target)):
        sys.exit(f"refusing to overwrite existing run {target}")
    return target


def _save(run: Run, *, trigger: str, derived_from: str | None = None, overwrite: bool = False) -> None:
    try:
        record_run(
            make_uow(),
            run,
            trigger=trigger,
            reference=default_reference(),
            derived_from=derived_from,
            overwrite=overwrite,
        )
    except (RunExistsError, RunIntegrityError) as exc:
        sys.exit(str(exc))
    print(f"saved run {run.run_id} to {db.describe(config.DATABASE_URL)}", file=sys.stderr)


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
    orders = _orders()
    if args.supplier:
        orders = [so for so in orders if so.supplier_id in set(args.supplier)]
        unknown = set(args.supplier) - {so.supplier_id for so in orders}
        if unknown:
            sys.exit(f"unknown supplier id(s): {sorted(unknown)}")
    if args.run_id and _read(lambda uow: uow.repo.run_exists(args.run_id)):
        sys.exit(f"refusing to overwrite existing run {args.run_id}; pick another --run-id")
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
    _save(run, trigger="cli")
    return run


def replay(run_id: str) -> Run:
    result = replay_run(_load(run_id))
    print(
        f"replayed {run_id}: scores {'identical to' if result.identical else 'DIFFER from'} the saved run",
        file=sys.stderr,
    )
    return result.run


def resume(run_id: str, in_place: bool = False) -> Run:
    load_dotenv(config.ENV_FILE)
    source = _load(run_id)
    target = _target(run_id, in_place)
    agents = make_agents()
    run = asyncio.run(
        resume_assessment(
            source.model_copy(update={"run_id": target}),
            _orders(),
            collector=agents,
            brief_writer=agents,
            reference=default_reference(),
            clock=SystemClock(),
            progress=_stderr,
        )
    )
    _save(run, trigger="resume", derived_from=run_id, overwrite=in_place)
    return run


def _print_revalidation(run_id: str, before: Run, after: Run, report: RevalidationReport) -> None:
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
    print("\nAfter:\n" + ranking_table(after.scores))


def _print_shadow(run_id: str, before: Run, after: Run, report: RevalidationReport) -> None:
    print(f"Shadow revalidation of {run_id} under rules_version {report.rules_version}: nothing was recorded.")
    print(
        f"{len(report.rejected)} newly rejected, {len(report.restored)} newly accepted, "
        f"{len(report.new_warnings)} new warning(s)"
    )
    changes = [("rejected", e, reason) for e, reason in report.rejected] + [
        ("accepted", e, "passes today's rules") for e in report.restored
    ]
    if changes:
        print("\n| Change | Signal | Key | Level / value | Reason |\n|---|---|---|---|---|")
        for change, e, reason in changes:
            print(f"| {change} | {e.signal_id} | {e.scope} | {e.level or e.value} | {reason} |")
    deltas = [d for d in score_deltas(before, after) if (d.before, d.band_before) != (d.after, d.band_after)]
    if not deltas:
        print("\nNo score changes.")
        return
    print("\n| Supplier | Before | After | Change | Band |\n|---|---:|---:|---:|---|")
    for d in deltas:
        before_s = "—" if d.before is None else f"{d.before:.1f}"
        after_s = "—" if d.after is None else f"{d.after:.1f}"
        change = "—" if d.change is None else f"{d.change:+.1f}"
        band = f"{d.band_before or 'INSUFFICIENT_DATA'} → {d.band_after or 'INSUFFICIENT_DATA'}"
        print(f"| {d.supplier_id} {d.supplier_name} | {before_s} | {after_s} | {change} | {band} |")


def revalidate_run(run_id: str, shadow: bool = False) -> RevalidationReport:
    before = _load(run_id)
    orders = _read(lambda uow: uow.repo.orders())
    missing = sorted({s.supplier_id for s in before.suppliers} - {so.supplier_id for so in orders})
    if missing:
        _stderr(f"warning: no master data for {missing}; their keys are checked without key terms")
    after, report = revalidate(before, orders, default_reference())
    if shadow:
        _print_shadow(run_id, before, after, report)
        return report
    _print_revalidation(run_id, before, after, report)
    stored = store_validations(make_uow(), report)
    _stderr(
        f"recorded {stored.added} new validation(s) under rules_version {report.rules_version} "
        f"({stored.kept} already recorded); evidence and runs unchanged"
    )
    for v in stored.conflicts:
        _stderr(
            f"warning: evidence {v.evidence_id[:12]} already has a different verdict under this rules_version; kept"
        )
    return report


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
    if argv[:1] == ["db"]:
        db.main(argv[1:])
        return
    args = _parse(argv)
    default_reference()  # load and validate reference data up front: a bad YAML file fails here
    if args.live:
        run = live(args)
    elif args.resume:
        run = resume(args.resume, args.in_place)
    elif args.revalidate:
        revalidate_run(args.revalidate, args.shadow)
        return
    else:
        run = replay(args.replay)
    _print_run(run)


if __name__ == "__main__":
    main()
