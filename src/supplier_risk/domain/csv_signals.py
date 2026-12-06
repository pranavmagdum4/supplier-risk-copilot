"""Schedule and alternate-supplier signals (S1, S2, S3, L3) from master data, plus the run's SupplierRef.

Pure: no file or clock access. The provenance string still names the CSV the master data comes from.
"""

from datetime import date, datetime

from supplier_risk.domain.master import SupplierOrder
from supplier_risk.domain.models import Evidence, SupplierRef
from supplier_risk.domain.signals import SignalId

CSV_SOURCE = "csv:data/suppliers.csv"


def to_ref(so: SupplierOrder) -> SupplierRef:
    s, po = so.supplier, so.order
    fields = {
        "supplier_id": s.supplier_id,
        "supplier_name": s.supplier_name,
        "item_category": s.item_category,
        "hs_code": s.hs_code,
        "origin_country": s.origin_country,
        "origin_port": s.origin_port,
        "destination_site": po.destination_site,
        "destination_country": po.destination_country,
    }
    return SupplierRef(**{k: v for k, v in fields.items() if v})


def _evidence(
    so: SupplierOrder,
    signal_id: SignalId,
    value: bool | float | None,
    quote: str,
    as_of: date,
    retrieved_at: datetime,
) -> Evidence:
    sid = so.supplier_id
    return Evidence(
        supplier_id=sid,
        signal_id=signal_id,
        value=value,
        quote=quote,
        source=f"{CSV_SOURCE}#{sid}",
        evidence_date=as_of,
        retrieved_at=retrieved_at,
    )


def _days_between(later: date | None, earlier: date | None) -> int | None:
    if later is None or earlier is None:
        return None
    return (later - earlier).days


def derive_csv_evidence(so: SupplierOrder, as_of: date, retrieved_at: datetime) -> list[Evidence]:
    """Return Evidence for S1, S2, S3, L3. A blank input yields value=None (missing)."""
    promised, eta, required = so.order.promised_date, so.order.current_eta, so.order.required_on_site
    otd, alt = so.supplier.otd_rate_12m, so.supplier.alternate_qualified

    slip = _days_between(eta, promised)
    float_days = _days_between(required, eta)

    s1_quote = (
        f"current_eta {eta} vs promised_date {promised}: slip {slip} days"
        if slip is not None
        else "current_eta or promised_date is blank"
    )
    s2_quote = (
        f"required_on_site {required} vs current_eta {eta}: float {float_days} days"
        if float_days is not None
        else "required_on_site or current_eta is blank"
    )
    s3_quote = f"otd_rate_12m {otd}%" if otd is not None else "otd_rate_12m is blank"
    l3_quote = (
        f"alternate_supplier_qualified = {'yes' if alt else 'no'}"
        if alt is not None
        else "alternate_supplier_qualified is blank"
    )

    return [
        _evidence(so, "S1", slip, s1_quote, as_of, retrieved_at),
        _evidence(so, "S2", float_days, s2_quote, as_of, retrieved_at),
        _evidence(so, "S3", otd, s3_quote, as_of, retrieved_at),
        _evidence(so, "L3", alt, l3_quote, as_of, retrieved_at),
    ]
