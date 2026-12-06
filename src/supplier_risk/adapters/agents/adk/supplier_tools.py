"""CSV tools for the schedule agent and the coordinator (no search). Built per agent, over a source and a clock."""

from collections.abc import Callable
from typing import Any

from supplier_risk.application.ports import Clock, SupplierSource
from supplier_risk.domain.csv_signals import derive_csv_evidence
from supplier_risk.domain.master import SupplierOrder
from supplier_risk.domain.scoring import score_signal
from supplier_risk.domain.signals import SIGNALS


def supplier_record(so: SupplierOrder) -> dict[str, Any]:
    """A supplier and its PO as one flat, JSON-ready record with the suppliers.csv column names."""
    s, po = so.supplier, so.order
    alt = None if s.alternate_qualified is None else ("yes" if s.alternate_qualified else "no")
    return {
        "supplier_id": s.supplier_id,
        "supplier_name": s.supplier_name,
        "item_category": s.item_category,
        "hs_code": s.hs_code,
        "origin_country": s.origin_country,
        "origin_port": s.origin_port,
        "destination_site": po.destination_site,
        "destination_country": po.destination_country,
        "po_value_usd": po.value_usd,
        "promised_date": po.promised_date.isoformat() if po.promised_date else None,
        "current_eta": po.current_eta.isoformat() if po.current_eta else None,
        "required_on_site": po.required_on_site.isoformat() if po.required_on_site else None,
        "otd_rate_12m": s.otd_rate_12m,
        "alternate_supplier_qualified": alt,
    }


def supplier_tools(source: SupplierSource, clock: Clock) -> list[Callable[..., Any]]:
    """[list_suppliers, get_supplier, get_schedule_signals] as ADK function tools."""

    def list_suppliers() -> list[dict[str, Any]]:
        """List every supplier with item, origin, destination and PO value."""
        cols = (
            "supplier_id",
            "supplier_name",
            "item_category",
            "origin_country",
            "origin_port",
            "destination_site",
            "po_value_usd",
        )
        return [{c: r[c] for c in cols} for r in map(supplier_record, source.orders())]

    def get_supplier(supplier_id: str) -> dict[str, Any]:
        """Return the full CSV row for one supplier, or an error if the id is unknown."""
        for so in source.orders():
            if so.supplier_id == supplier_id:
                return supplier_record(so)
        return {"error": f"unknown supplier_id {supplier_id!r}"}

    # Docstrings here are the tool descriptions the model sees: kept verbatim from v1 (old paths included),
    # since changing them changes agent behavior. Code: domain/csv_signals.py and domain/scoring.py.
    def get_schedule_signals(supplier_id: str) -> dict[str, Any]:
        """Return S1-S3 and L3 as derived and scored by the engine for one supplier.

        The numbers come from engine/csv_signals.py and engine/scoring.py; explain them, don't change them.
        """
        so = next((x for x in source.orders() if x.supplier_id == supplier_id), None)
        if so is None:
            return {"error": f"unknown supplier_id {supplier_id!r}"}
        today = clock.today()
        evidence = derive_csv_evidence(so, today, clock.now())
        out = {}
        for ev in evidence:
            s = score_signal(SIGNALS[ev.signal_id], ev, today)
            out[ev.signal_id] = {
                "name": SIGNALS[ev.signal_id].name,
                "status": s.status,
                "score": s.score,
                "detail": ev.quote,
            }
        return {"supplier_id": supplier_id, "signals": out}

    return [list_suppliers, get_supplier, get_schedule_signals]
