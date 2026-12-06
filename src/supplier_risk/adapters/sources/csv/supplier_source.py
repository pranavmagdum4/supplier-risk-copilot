"""Suppliers from a CSV file (data/suppliers.csv): one row = one supplier and its open purchase order.

Parsing lives here, so the domain only sees typed master data. A blank cell is None.
"""

import csv
from datetime import date
from pathlib import Path

from supplier_risk.domain.master import PurchaseOrder, Supplier, SupplierOrder, po_id_for

Row = dict[str, str]


def _text(row: Row, col: str) -> str:
    return (row.get(col) or "").strip()


def _date(row: Row, col: str) -> date | None:
    raw = _text(row, col)
    return date.fromisoformat(raw) if raw else None


def _float(row: Row, col: str) -> float | None:
    raw = _text(row, col)
    return float(raw) if raw else None


def _bool(row: Row, col: str) -> bool | None:
    raw = _text(row, col).lower()
    if raw in ("yes", "true", "y", "1"):
        return True
    if raw in ("no", "false", "n", "0"):
        return False
    return None


def parse_row(row: Row) -> SupplierOrder:
    supplier_id = _text(row, "supplier_id")
    return SupplierOrder(
        supplier=Supplier(
            supplier_id=supplier_id,
            supplier_name=_text(row, "supplier_name"),
            item_category=_text(row, "item_category"),
            hs_code=_text(row, "hs_code"),
            origin_country=_text(row, "origin_country"),
            origin_port=_text(row, "origin_port"),
            otd_rate_12m=_float(row, "otd_rate_12m"),
            alternate_qualified=_bool(row, "alternate_supplier_qualified"),
        ),
        order=PurchaseOrder(
            po_id=po_id_for(supplier_id),
            supplier_id=supplier_id,
            destination_site=_text(row, "destination_site"),
            destination_country=_text(row, "destination_country"),
            value_usd=_float(row, "po_value_usd"),
            promised_date=_date(row, "promised_date"),
            current_eta=_date(row, "current_eta"),
            required_on_site=_date(row, "required_on_site"),
        ),
    )


class CsvSupplierSource:
    """The SupplierSource port over a CSV file."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def orders(self) -> list[SupplierOrder]:
        with self.path.open() as f:
            return [parse_row(row) for row in csv.DictReader(f)]
