"""Read suppliers.csv. These functions double as agent tools (CSV only, no search)."""

import csv
from datetime import date, datetime, timezone
from pathlib import Path

from supplier_risk.domain.csv_signals import derive_csv_evidence
from supplier_risk.domain.models import SupplierRef
from supplier_risk.domain.scoring import score_signal
from supplier_risk.domain.signals import SIGNALS
from supplier_risk import config

Row = dict[str, str]


def load_rows(path: Path = config.DATA_CSV) -> list[Row]:
    with path.open() as f:
        return list(csv.DictReader(f))


def to_ref(row: Row) -> SupplierRef:
    keys = SupplierRef.model_fields.keys()
    return SupplierRef(**{k: row[k] for k in keys if row.get(k)})


def lane_for(row: Row) -> str:
    return f"{row['origin_country']} → {row['destination_country']}"


def list_suppliers() -> list[dict]:
    """List every supplier with item, origin, destination and PO value."""
    cols = ("supplier_id", "supplier_name", "item_category", "origin_country",
            "origin_port", "destination_site", "po_value_usd")
    return [{c: r[c] for c in cols} for r in load_rows()]


def get_supplier(supplier_id: str) -> dict:
    """Return the full CSV row for one supplier, or an error if the id is unknown."""
    for r in load_rows():
        if r["supplier_id"] == supplier_id:
            return r
    return {"error": f"unknown supplier_id {supplier_id!r}"}


def get_schedule_signals(supplier_id: str) -> dict:
    """Return S1-S3 and L3 as derived and scored by the engine for one supplier.

    The numbers come from domain/csv_signals.py and domain/scoring.py; explain them, don't change them.
    """
    row = get_supplier(supplier_id)
    if "error" in row:
        return row
    today = date.today()
    evidence = derive_csv_evidence(row, today, datetime.now(timezone.utc))
    out = {}
    for ev in evidence:
        s = score_signal(SIGNALS[ev.signal_id], ev, today)
        out[ev.signal_id] = {"name": SIGNALS[ev.signal_id].name, "status": s.status,
                             "score": s.score, "detail": ev.quote}
    return {"supplier_id": supplier_id, "signals": out}
