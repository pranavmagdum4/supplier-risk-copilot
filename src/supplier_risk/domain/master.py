"""Master data: suppliers and their purchase orders. Typed, immutable, no I/O.

Adapters (the CSV import, the database) build these; the domain never sees raw rows.
"""

from datetime import date

from pydantic import BaseModel, ConfigDict


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Supplier(_Frozen):
    supplier_id: str
    supplier_name: str
    item_category: str
    hs_code: str  # a string: leading zeros matter
    origin_country: str
    origin_port: str
    otd_rate_12m: float | None = None  # on-time delivery rate over the last 12 months, in %
    alternate_qualified: bool | None = None  # a qualified alternate supplier exists


class PurchaseOrder(_Frozen):
    po_id: str
    supplier_id: str
    destination_site: str
    destination_country: str
    value_usd: float | None = None
    promised_date: date | None = None
    current_eta: date | None = None
    required_on_site: date | None = None


class SupplierOrder(_Frozen):
    """What an assessment scores: one supplier and its open purchase order."""

    supplier: Supplier
    order: PurchaseOrder

    @property
    def supplier_id(self) -> str:
        return self.supplier.supplier_id


def po_id_for(supplier_id: str) -> str:
    """The id given to a supplier's open PO when the source has no PO ids (suppliers.csv)."""
    return f"{supplier_id}-PO"
