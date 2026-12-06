"""Turn Evidence into scores. Pure functions: no I/O, no LLM, no clock reads."""

from collections.abc import Iterable
from datetime import date

from supplier_risk.domain.models import (
    AreaScore,
    Driver,
    Evidence,
    Run,
    SignalScore,
    SupplierRef,
    SupplierScore,
)
from supplier_risk.domain.signals import (
    AREA_WEIGHTS,
    AREAS,
    LEVEL_SCORES,
    NUMERIC_SCORERS,
    TOTAL_SIGNALS,
    Area,
    SignalDef,
    SignalId,
    band_for,
    score_l3,
    signals_in,
)
from supplier_risk.domain.sources import LOW_MAX_TIER

TOP_DRIVERS = 3


def is_stale(defn: SignalDef, ev: Evidence, as_of: date) -> bool:
    """CSV signals never go stale. Otherwise a null evidence_date (publish date), or one older
    than stale_after_days before as_of, is stale. effective_date plays no part."""
    if defn.stale_after_days is None:
        return False
    if ev.evidence_date is None:
        return True
    return (as_of - ev.evidence_date).days > defn.stale_after_days


def _raw_score(defn: SignalDef, ev: Evidence) -> int | None:
    """Score from the evidence payload, or None if the payload doesn't fit the signal."""
    if defn.kind == "categorical":
        return LEVEL_SCORES[ev.level] if ev.level is not None else None
    if defn.kind == "boolean":
        return score_l3(ev.value) if isinstance(ev.value, bool) else None
    if ev.value is None or isinstance(ev.value, bool):
        return None
    return NUMERIC_SCORERS[defn.id](ev.value)


def score_signal(defn: SignalDef, ev: Evidence | None, as_of: date) -> SignalScore:
    base = {"signal_id": defn.id, "area": defn.area}
    if ev is None:
        return SignalScore(**base, status="missing", reason="no evidence recorded")
    cited = {
        "value": ev.value,
        "level": ev.level,
        "quote": ev.quote,
        "source": ev.source,
        "evidence_date": ev.evidence_date,
        "effective_date": ev.effective_date,
        "date_basis": ev.date_basis,
        "value_basis": ev.value_basis,
        "rationale": ev.rationale,
        "source_tier": ev.source_tier,
        "source_domain": ev.source_domain,
    }
    if ev.status == "rejected":
        return SignalScore(**base, **cited, status="missing", reason=f"rejected: {ev.rejection_reason}")
    raw = _raw_score(defn, ev)
    if raw is None:
        return SignalScore(**base, **cited, status="missing", reason="evidence has no usable value")
    if defn.origin == "search" and ev.level == "low" and (ev.source_tier or 3) > LOW_MAX_TIER:
        return SignalScore(
            **base,
            **cited,
            status="missing",
            reason=f"low needs a tier 1 or 2 source; this one is tier {ev.source_tier or 3}",
        )
    if is_stale(defn, ev, as_of):
        reason = (
            "no publish date"
            if ev.evidence_date is None
            else f"older than {defn.stale_after_days} days at as_of {as_of}"
        )
        return SignalScore(**base, **cited, status="stale", reason=reason)
    return SignalScore(**base, **cited, status="known", score=raw)


def score_area(area: Area, signal_scores: list[SignalScore]) -> AreaScore:
    """Mean of known signals. Under 2/3 known => INSUFFICIENT_DATA."""
    known = [s.score for s in signal_scores if s.status == "known" and s.score is not None]
    total = len(signal_scores)
    insufficient = len(known) * 3 < total * 2
    return AreaScore(
        area=area,
        status="INSUFFICIENT_DATA" if insufficient else "OK",
        score=None if insufficient else round(sum(known) / len(known), 1),
        known_signals=len(known),
        total_signals=total,
        signals=signal_scores,
    )


def overall_score(areas: list[AreaScore]) -> float | None:
    """Weighted mean over OK areas, weights renormalized. None if no area is OK."""
    scored = [(AREA_WEIGHTS[a.area], a.score) for a in areas if a.status == "OK" and a.score is not None]
    weight_sum = sum(w for w, _ in scored)
    if weight_sum == 0:
        return None
    total = sum(w * score for w, score in scored)
    return round(total / weight_sum, 1)


def top_drivers(areas: list[AreaScore], n: int = TOP_DRIVERS) -> list[Driver]:
    """Highest-scoring known signals in any area; ties keep catalog order.
    A known risk in an INSUFFICIENT_DATA area is still shown, with area_scored=False."""
    candidates = [
        (s, s.score, a.status == "OK") for a in areas for s in a.signals if s.status == "known" and s.score is not None
    ]
    candidates.sort(key=lambda c: -c[1])  # stable sort keeps catalog order on ties
    return [
        Driver(
            signal_id=s.signal_id,
            score=score,
            area_scored=scored,
            quote=s.quote,
            source=s.source,
            evidence_date=s.evidence_date,
            effective_date=s.effective_date,
            date_basis=s.date_basis,
            value_basis=s.value_basis,
            rationale=s.rationale,
            source_tier=s.source_tier,
            source_domain=s.source_domain,
        )
        for s, score, scored in candidates[:n]
    ]


def _pick_evidence(evs: list[Evidence]) -> Evidence | None:
    """Freshest evidence_date wins (null counts as oldest); ties go to the later record.
    Rejected records are used only when nothing else exists, so their reason is reported."""
    usable = [ev for ev in evs if ev.status != "rejected"] or evs
    best: Evidence | None = None
    for ev in usable:
        if best is None or (ev.evidence_date or date.min) >= (best.evidence_date or date.min):
            best = ev
    return best


def score_supplier(supplier: SupplierRef, evidence: Iterable[Evidence], as_of: date) -> SupplierScore:
    by_signal: dict[SignalId, list[Evidence]] = {}
    for ev in evidence:
        if ev.supplier_id == supplier.supplier_id:
            by_signal.setdefault(ev.signal_id, []).append(ev)

    areas = [
        score_area(area, [score_signal(d, _pick_evidence(by_signal.get(d.id, [])), as_of) for d in signals_in(area)])
        for area in AREAS
    ]
    overall = overall_score(areas)
    known = sum(a.known_signals for a in areas)
    return SupplierScore(
        supplier_id=supplier.supplier_id,
        supplier_name=supplier.supplier_name,
        overall_score=overall,
        band=band_for(overall) if overall is not None else None,
        coverage=known / TOTAL_SIGNALS,
        known_signals=known,
        needs_review=any(a.status == "INSUFFICIENT_DATA" for a in areas),
        areas=areas,
        drivers=top_drivers(areas),
    )


def rank_suppliers(suppliers: Iterable[SupplierRef], evidence: Iterable[Evidence], as_of: date) -> list[SupplierScore]:
    """Score and rank, riskiest first. Unscorable suppliers go to the top: missing is not low risk."""
    evidence = list(evidence)
    scores = [score_supplier(s, evidence, as_of) for s in suppliers]
    return sorted(
        scores,
        key=lambda s: (s.overall_score is not None, -(s.overall_score or 0.0), s.supplier_id),
    )


def replay(run: Run) -> list[SupplierScore]:
    """Re-score a saved run's evidence. No model calls."""
    return rank_suppliers(run.suppliers, run.evidence, run.as_of)
