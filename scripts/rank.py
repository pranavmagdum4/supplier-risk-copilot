"""Print a ranked supplier table from CSV signals only (search signals stay missing).

Usage: python scripts/rank.py [--as-of YYYY-MM-DD]
"""

import argparse
import csv
import sys
from datetime import date, datetime, time, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from supplier_risk.domain.csv_signals import derive_csv_evidence  # noqa: E402
from supplier_risk.domain.models import SupplierRef, SupplierScore  # noqa: E402
from supplier_risk.domain.scoring import rank_suppliers  # noqa: E402

DEFAULT_AS_OF = date(2026, 11, 29)  # the date the sample CSV is written against


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open() as f:
        return list(csv.DictReader(f))


def driver_cell(s: SupplierScore) -> str:
    if not s.drivers:
        return "—"
    d = s.drivers[0]
    label = "" if d.area_scored else " · area not scored yet"
    return f"{d.signal_id}={d.score} ({d.quote}){label}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--as-of", type=date.fromisoformat, default=DEFAULT_AS_OF)
    args = parser.parse_args()

    rows = load_rows(ROOT / "data" / "suppliers.csv")
    retrieved_at = datetime.combine(args.as_of, time(), tzinfo=timezone.utc)
    suppliers = [SupplierRef(supplier_id=r["supplier_id"], supplier_name=r["supplier_name"]) for r in rows]
    evidence = [e for r in rows for e in derive_csv_evidence(r, args.as_of, retrieved_at)]

    print("| # | Supplier | Overall | Band | Coverage | needs_review | Top driver |")
    print("|---|----------|--------:|------|---------:|:------------:|------------|")
    for i, s in enumerate(rank_suppliers(suppliers, evidence, args.as_of), 1):
        overall = f"{s.overall_score:.1f}" if s.overall_score is not None else "—"
        print(f"| {i} | {s.supplier_id} {s.supplier_name} | {overall} | {s.band or 'INSUFFICIENT_DATA'} | "
              f"{s.known_signals}/11 ({s.coverage:.0%}) | {'yes' if s.needs_review else 'no'} | "
              f"{driver_cell(s)} |")


if __name__ == "__main__":
    main()
