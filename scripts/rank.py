"""Print a ranked supplier table from CSV signals only (search signals stay missing).

Usage: python scripts/rank.py [--as-of YYYY-MM-DD]
"""

import argparse
from datetime import UTC, date, datetime, time

from supplier_risk import config
from supplier_risk.adapters.sources.csv.supplier_source import CsvSupplierSource
from supplier_risk.domain.csv_signals import derive_csv_evidence
from supplier_risk.domain.models import SupplierRef, SupplierScore
from supplier_risk.domain.scoring import rank_suppliers

DEFAULT_AS_OF = date(2026, 11, 29)  # the date the sample CSV is written against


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

    orders = CsvSupplierSource(config.DATA_CSV).orders()
    retrieved_at = datetime.combine(args.as_of, time(), tzinfo=UTC)
    suppliers = [SupplierRef(supplier_id=so.supplier_id, supplier_name=so.supplier.supplier_name) for so in orders]
    evidence = [e for so in orders for e in derive_csv_evidence(so, args.as_of, retrieved_at)]

    print("| # | Supplier | Overall | Band | Coverage | needs_review | Top driver |")
    print("|---|----------|--------:|------|---------:|:------------:|------------|")
    for i, s in enumerate(rank_suppliers(suppliers, evidence, args.as_of), 1):
        overall = f"{s.overall_score:.1f}" if s.overall_score is not None else "—"
        print(
            f"| {i} | {s.supplier_id} {s.supplier_name} | {overall} | {s.band or 'INSUFFICIENT_DATA'} | "
            f"{s.known_signals}/11 ({s.coverage:.0%}) | {'yes' if s.needs_review else 'no'} | "
            f"{driver_cell(s)} |"
        )


if __name__ == "__main__":
    main()
