"""CLI.

  python -m supplier_risk_copilot.run --live [--supplier SUP-002 ...] [--as-of YYYY-MM-DD] [--run-id ID]
  python -m supplier_risk_copilot.run --replay <run_id>
  python -m supplier_risk_copilot.run --resume <run_id>
  python -m supplier_risk_copilot.run --revalidate <run_id>
"""

import argparse
import asyncio
import sys
from datetime import date

from dotenv import load_dotenv

from engine.models import Run
from supplier_risk_copilot import config
from supplier_risk_copilot.brief import ranking_table
from supplier_risk_copilot.tools.evidence_store import load_run, run_path, save_run
from supplier_risk_copilot.tools.scoring_tool import rescore
from supplier_risk_copilot.tools.supplier_data import load_rows


def _parse(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m supplier_risk_copilot.run")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="collect evidence with Gemini, score, brief")
    mode.add_argument("--replay", metavar="RUN_ID", help="re-score a saved run without calling Gemini")
    mode.add_argument("--resume", metavar="RUN_ID",
                      help="retry only the failed key runs of a saved run, merge, re-score and re-brief")
    mode.add_argument("--revalidate", metavar="RUN_ID",
                      help="re-run today's validators over a saved run's evidence (no Gemini), re-score, re-render")
    p.add_argument("--supplier", action="append", metavar="SUP-ID", help="limit a live run (repeatable)")
    p.add_argument("--as-of", type=date.fromisoformat, default=None, help="assessment date (default: today)")
    p.add_argument("--run-id", help="name for the saved run (default: UTC timestamp)")
    return p.parse_args(argv)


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
    from supplier_risk_copilot.workflow import run_assessment

    load_dotenv(config.ENV_FILE)
    rows = load_rows()
    if args.supplier:
        rows = [r for r in rows if r["supplier_id"] in set(args.supplier)]
        unknown = set(args.supplier) - {r["supplier_id"] for r in rows}
        if unknown:
            sys.exit(f"unknown supplier id(s): {sorted(unknown)}")
    run = asyncio.run(run_assessment(rows, args.as_of or date.today(), run_id=args.run_id))
    print(f"saved {save_run(run)}", file=sys.stderr)
    return run


def replay_run(run_id: str) -> Run:
    from supplier_risk_copilot.workflow import rerender

    if not run_path(run_id).exists():
        sys.exit(f"no saved run {run_path(run_id)}")
    saved = load_run(run_id)
    scores = rescore(saved)
    same = [s.model_dump() for s in scores] == [s.model_dump() for s in saved.scores]
    print(f"replayed {run_id}: scores {'identical to' if same else 'DIFFER from'} the saved run",
          file=sys.stderr)
    return rerender(saved.model_copy(update={"scores": scores}))


def resume(run_id: str) -> Run:
    from supplier_risk_copilot.workflow import resume_assessment

    load_dotenv(config.ENV_FILE)
    if not run_path(run_id).exists():
        sys.exit(f"no saved run {run_path(run_id)}")
    run = asyncio.run(resume_assessment(load_run(run_id), load_rows()))
    print(f"saved {save_run(run)}", file=sys.stderr)
    return run


def revalidate_run(run_id: str) -> Run:
    from supplier_risk_copilot.workflow import rerender, revalidate

    if not run_path(run_id).exists():
        sys.exit(f"no saved run {run_path(run_id)}")
    before = load_run(run_id)
    run, report = revalidate(before, load_rows())
    run = rerender(run)
    print(f"revalidated {run_id}: {len(report.rejected)} newly rejected, {len(report.restored)} restored, "
          f"{len(report.new_warnings)} new warning(s)")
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
    print(f"saved {save_run(run)}", file=sys.stderr)
    return run


def main(argv: list[str] | None = None) -> None:
    args = _parse(argv)
    if args.live:
        run = live(args)
    elif args.resume:
        run = resume(args.resume)
    elif args.revalidate:
        revalidate_run(args.revalidate)
        return
    else:
        run = replay_run(args.replay)
    _print_run(run)


if __name__ == "__main__":
    main()
