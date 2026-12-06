"""Supplier rows (suppliers.csv-shaped): SupplierRef and the S1, S2, S3, L3 Evidence. No file or clock access."""

from datetime import date, datetime

from supplier_risk.domain.models import Evidence, SupplierRef
from supplier_risk.domain.signals import SignalId

CSV_SOURCE = "csv:data/suppliers.csv"

Row = dict[str, str]


def to_ref(row: Row) -> SupplierRef:
    keys = SupplierRef.model_fields.keys()
    return SupplierRef(**{k: row[k] for k in keys if row.get(k)})


def _date(row: Row, col: str) -> date | None:
    raw = (row.get(col) or "").strip()
    return date.fromisoformat(raw) if raw else None


def _float(row: Row, col: str) -> float | None:
    raw = (row.get(col) or "").strip()
    return float(raw) if raw else None


def _bool(row: Row, col: str) -> bool | None:
    raw = (row.get(col) or "").strip().lower()
    if raw in ("yes", "true", "y", "1"):
        return True
    if raw in ("no", "false", "n", "0"):
        return False
    return None


def _evidence(
    row: Row,
    signal_id: SignalId,
    value: bool | float | None,
    quote: str,
    as_of: date,
    retrieved_at: datetime,
) -> Evidence:
    sid = row["supplier_id"]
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


def derive_csv_evidence(row: Row, as_of: date, retrieved_at: datetime) -> list[Evidence]:
    """Return Evidence for S1, S2, S3, L3. A blank input yields value=None (missing)."""
    promised = _date(row, "promised_date")
    eta = _date(row, "current_eta")
    required = _date(row, "required_on_site")
    otd = _float(row, "otd_rate_12m")
    alt = _bool(row, "alternate_supplier_qualified")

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
        _evidence(row, "S1", slip, s1_quote, as_of, retrieved_at),
        _evidence(row, "S2", float_days, s2_quote, as_of, retrieved_at),
        _evidence(row, "S3", otd, s3_quote, as_of, retrieved_at),
        _evidence(row, "L3", alt, l3_quote, as_of, retrieved_at),
    ]
