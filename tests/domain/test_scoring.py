from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from supplier_risk.adapters.sources.csv.supplier_source import CsvSupplierSource
from supplier_risk.domain.csv_signals import derive_csv_evidence
from supplier_risk.domain.models import Evidence, Run, SupplierRef
from supplier_risk.domain.scoring import (
    is_stale,
    overall_score,
    rank_suppliers,
    replay,
    score_area,
    score_signal,
    score_supplier,
)
from supplier_risk.domain.signals import (
    SIGNALS,
    band_for,
    score_l3,
    score_s1,
    score_s2,
    score_s3,
    score_t1,
    signals_in,
)

AS_OF = date(2026, 11, 29)
RETRIEVED = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
CSV_PATH = Path(__file__).resolve().parents[2] / "data" / "suppliers.csv"
SUP = SupplierRef(supplier_id="SUP-X", supplier_name="Test Supplier")


def ev(signal_id, *, value=None, level=None, evidence_date=AS_OF, supplier_id="SUP-X"):
    return Evidence(
        supplier_id=supplier_id,
        signal_id=signal_id,
        value=value,
        level=level,
        quote="test quote",
        source="https://example.com/x",
        source_tier=1,
        evidence_date=evidence_date,
        retrieved_at=RETRIEVED,
    )


def area(score, name):
    return next(a for a in score.areas if a.area == name)


# --- Threshold boundaries ------------------------------------------------------


@pytest.mark.parametrize(
    "days, expected",
    [
        (-5, 0),
        (0, 0),
        (1, 30),
        (7, 30),
        (8, 60),
        (21, 60),
        (22, 90),
        (60, 90),
    ],
)
def test_s1_boundaries(days, expected):
    assert score_s1(days) == expected


@pytest.mark.parametrize(
    "days, expected",
    [
        (45, 0),
        (30, 0),
        (29, 25),
        (14, 25),
        (13, 60),
        (0, 60),
        (-1, 95),
        (-30, 95),
    ],
)
def test_s2_boundaries(days, expected):
    assert score_s2(days) == expected


@pytest.mark.parametrize(
    "pct, expected",
    [
        (100, 0),
        (95, 0),
        (94.9, 35),
        (85, 35),
        (84.9, 65),
        (70, 65),
        (69.9, 90),
        (0, 90),
    ],
)
def test_s3_boundaries(pct, expected):
    assert score_s3(pct) == expected


@pytest.mark.parametrize(
    "pct, expected",
    [
        (0, 0),
        (0.1, 20),
        (5, 20),
        (5.1, 50),
        (15, 50),
        (15.1, 75),
        (25, 75),
        (25.1, 95),
        (100, 95),
    ],
)
def test_t1_boundaries(pct, expected):
    assert score_t1(pct) == expected


def test_t1_rejects_negative():
    with pytest.raises(ValueError):
        score_t1(-1)


def test_l3_and_levels():
    assert score_l3(True) == 0
    assert score_l3(False) == 80
    for level, expected in [("low", 10), ("medium", 40), ("high", 70), ("severe", 90)]:
        assert score_signal(SIGNALS["G1"], ev("G1", level=level), AS_OF).score == expected


@pytest.mark.parametrize(
    "score, band",
    [
        (0, "Low"),
        (29.9, "Low"),
        (30, "Medium"),
        (59.9, "Medium"),
        (60, "High"),
        (79.9, "High"),
        (80, "Critical"),
        (100, "Critical"),
    ],
)
def test_band_boundaries(score, band):
    assert band_for(score) == band


# --- Missing data never lowers risk -------------------------------------------


def test_missing_signal_never_lowers_area_score():
    # If the missing S3 were treated as 0 risk, the area would read 61.7; it must read 92.5.
    full = [ev("S1", value=30), ev("S2", value=-5), ev("S3", value=99)]  # 90, 95, 0
    partial = [ev("S1", value=30), ev("S2", value=-5)]  # S3 missing
    full_area = area(score_supplier(SUP, full, AS_OF), "Schedule")
    partial_area = area(score_supplier(SUP, partial, AS_OF), "Schedule")
    assert full_area.score == pytest.approx((90 + 95 + 0) / 3, abs=0.1)
    assert partial_area.status == "OK"
    assert partial_area.score == pytest.approx((90 + 95) / 2)  # not (90+95+0)/3
    assert partial_area.score >= full_area.score


def test_missing_signal_is_excluded_not_zero():
    # One high signal known, other missing: average must be the known signal, not halved.
    sig = [score_signal(SIGNALS["T1"], ev("T1", value=30), AS_OF), score_signal(SIGNALS["T2"], None, AS_OF)]
    a = score_area("Tariff", sig)
    assert sig[1].status == "missing" and sig[1].score is None
    # Tariff has 2 signals; 1 known is under 2/3 so the area is insufficient, not scored 47.5.
    assert a.status == "INSUFFICIENT_DATA" and a.score is None


def test_all_missing_area_is_insufficient_and_needs_review():
    evidence = [ev("S1", value=0), ev("S2", value=40), ev("S3", value=99)]
    s = score_supplier(SUP, evidence, AS_OF)
    geo = area(s, "Geopolitical")
    assert geo.status == "INSUFFICIENT_DATA"
    assert geo.known_signals == 0 and geo.score is None
    assert s.needs_review is True


def test_two_thirds_rule():
    sched = signals_in("Schedule")
    two_known = [
        score_signal(sched[0], ev("S1", value=0), AS_OF),
        score_signal(sched[1], ev("S2", value=40), AS_OF),
        score_signal(sched[2], None, AS_OF),
    ]
    one_known = two_known[:1] + [score_signal(sched[1], None, AS_OF)] + two_known[2:]
    assert score_area("Schedule", two_known).status == "OK"
    assert score_area("Schedule", one_known).status == "INSUFFICIENT_DATA"


def test_no_scorable_area_gives_no_overall():
    s = score_supplier(SUP, [], AS_OF)
    assert s.overall_score is None and s.band is None
    assert s.coverage == 0 and s.needs_review is True
    assert s.drivers == []


def test_fully_covered_supplier_does_not_need_review():
    evidence = [
        ev("S1", value=0),
        ev("S2", value=40),
        ev("S3", value=99),
        ev("G1", level="low"),
        ev("G2", level="low"),
        ev("G3", level="low"),
        ev("T1", value=0),
        ev("T2", level="low"),
        ev("L1", level="low"),
        ev("L2", level="low"),
        ev("L3", value=True),
    ]
    s = score_supplier(SUP, evidence, AS_OF)
    assert s.coverage == 1.0 and s.needs_review is False
    assert s.overall_score == pytest.approx(0.25 * 10 + 0.15 * 5 + 0.25 * 6.7, abs=0.1)


# --- Staleness -------------------------------------------------------------------


def test_null_evidence_date_is_stale():
    s = score_signal(SIGNALS["G1"], ev("G1", level="severe", evidence_date=None), AS_OF)
    assert s.status == "stale" and s.score is None
    assert s.reason == "no publish date"


@pytest.mark.parametrize(
    "signal_id, limit",
    [
        ("G1", 30),
        ("G2", 90),
        ("G3", 30),
        ("T2", 30),
        ("L1", 14),
        ("L2", 14),
    ],
)
def test_stale_window_edges(signal_id, limit):
    d = SIGNALS[signal_id]
    on_edge = ev(signal_id, level="high", evidence_date=AS_OF - timedelta(days=limit))
    past_edge = ev(signal_id, level="high", evidence_date=AS_OF - timedelta(days=limit + 1))
    assert not is_stale(d, on_edge, AS_OF)
    assert is_stale(d, past_edge, AS_OF)
    assert score_signal(d, past_edge, AS_OF).status == "stale"


def test_t1_stale_after_90_days():
    old = ev("T1", value=30, evidence_date=AS_OF - timedelta(days=91))
    assert score_signal(SIGNALS["T1"], old, AS_OF).status == "stale"


def test_stale_evidence_excluded_from_area_and_flagged():
    evidence = [
        ev("L1", level="severe", evidence_date=AS_OF - timedelta(days=60)),  # stale
        ev("L2", level="low"),
        ev("L3", value=True),
    ]
    logi = area(score_supplier(SUP, evidence, AS_OF), "Logistics")
    statuses = {s.signal_id: s.status for s in logi.signals}
    assert statuses == {"L1": "stale", "L2": "known", "L3": "known"}
    assert logi.score == pytest.approx((10 + 0) / 2)


def test_csv_signals_never_stale_even_without_date():
    old = ev("S1", value=30, evidence_date=None)
    assert score_signal(SIGNALS["S1"], old, AS_OF).status == "known"


def test_staleness_uses_evidence_date_not_effective_date():
    old_article_future_change = Evidence(
        supplier_id="SUP-X",
        signal_id="T2",
        level="high",
        quote="Duty rises in January",
        source="https://example.com/t2",
        evidence_date=AS_OF - timedelta(days=31),
        effective_date=AS_OF + timedelta(days=33),
        retrieved_at=RETRIEVED,
    )
    fresh_article_past_change = old_article_future_change.model_copy(
        update={"evidence_date": AS_OF - timedelta(days=2), "effective_date": date(2025, 4, 5)}
    )
    no_publish_date = old_article_future_change.model_copy(update={"evidence_date": None, "effective_date": AS_OF})

    s_old = score_signal(SIGNALS["T2"], old_article_future_change, AS_OF)
    s_fresh = score_signal(SIGNALS["T2"], fresh_article_past_change, AS_OF)
    s_none = score_signal(SIGNALS["T2"], no_publish_date, AS_OF)
    assert s_old.status == "stale"  # a future effective date doesn't make an old article fresh
    assert s_fresh.status == "known" and s_fresh.score == 70  # an old effective date doesn't make it stale
    assert s_none.status == "stale" and s_none.reason == "no publish date"
    assert s_fresh.effective_date == date(2025, 4, 5)


def test_effective_date_flows_to_drivers():
    e = ev("T2", level="severe")
    e = e.model_copy(update={"effective_date": date(2027, 1, 1)})
    s = score_supplier(SUP, [e, ev("T1", value=30)], AS_OF)
    t2 = next(d for d in s.drivers if d.signal_id == "T2")
    assert t2.effective_date == date(2027, 1, 1) and t2.evidence_date == AS_OF


def test_staleness_uses_as_of_not_clock():
    e = ev("L1", level="high", evidence_date=date(2026, 11, 20))
    assert score_signal(SIGNALS["L1"], e, date(2026, 11, 29)).status == "known"
    assert score_signal(SIGNALS["L1"], e, date(2027, 6, 1)).status == "stale"


# --- Weight renormalization -------------------------------------------------------


def test_overall_renormalizes_when_area_missing():
    evidence = [
        ev("S1", value=30),
        ev("S2", value=-1),
        ev("S3", value=60),  # 90,95,90 -> 91.7
        ev("L1", level="medium"),
        ev("L2", level="medium"),
        ev("L3", value=False),  # 40,40,80 -> 53.3
    ]
    s = score_supplier(SUP, evidence, AS_OF)
    sched, logi = area(s, "Schedule").score, area(s, "Logistics").score
    expected = (0.35 * sched + 0.25 * logi) / (0.35 + 0.25)
    assert s.overall_score == pytest.approx(expected, abs=0.05)
    assert s.coverage == pytest.approx(6 / 11)
    assert s.needs_review is True


def test_single_area_overall_equals_area_score():
    areas = [
        score_area(
            "Schedule",
            [
                score_signal(d, ev(d.id, value=v), AS_OF)
                for d, v in zip(signals_in("Schedule"), [10, 20, 90], strict=True)
            ],
        )
    ]
    assert overall_score(areas) == areas[0].score


# --- Drivers -----------------------------------------------------------------------


def test_drivers_are_top_three_known_signals_with_provenance():
    evidence = [
        ev("S1", value=30),
        ev("S2", value=20),
        ev("S3", value=99),  # 90, 25, 0
        ev("G1", level="high"),
        ev("G2", level="severe"),
        ev("G3", level="low"),
    ]
    s = score_supplier(SUP, evidence, AS_OF)
    assert [(d.signal_id, d.score) for d in s.drivers] == [("S1", 90), ("G2", 90), ("G1", 70)]
    assert all(d.source and d.evidence_date for d in s.drivers)
    assert all(d.area_scored for d in s.drivers)


def test_drivers_include_known_signals_in_unscored_areas():
    # L1 known but Logistics has only 1/3 known => INSUFFICIENT_DATA; L1 still surfaces.
    evidence = [ev("S1", value=0), ev("S2", value=40), ev("S3", value=99), ev("L1", level="severe")]
    s = score_supplier(SUP, evidence, AS_OF)
    assert area(s, "Logistics").status == "INSUFFICIENT_DATA"
    top = s.drivers[0]
    assert (top.signal_id, top.score, top.area_scored) == ("L1", 90, False)
    assert s.overall_score == 0.0  # the unscored area still doesn't move the overall


# --- CSV derivation ------------------------------------------------------------------


def load_rows():
    return CsvSupplierSource(CSV_PATH).orders()


def test_csv_has_eight_suppliers():
    rows = load_rows()
    assert len(rows) == 8
    assert {r.order.destination_site for r in rows} == {"DC-IA-01", "DC-HYD-01"}


def test_csv_derivation_and_blank_fields():
    rows = {r.supplier_id: r for r in load_rows()}
    s1 = {e.signal_id: e for e in derive_csv_evidence(rows["SUP-001"], AS_OF, RETRIEVED)}
    assert s1["S1"].value == 35 and s1["S2"].value == -5 and s1["S3"].value == 76.0
    assert s1["L3"].value is False
    assert s1["S1"].source == "csv:data/suppliers.csv#SUP-001"

    blank = derive_csv_evidence(rows["SUP-003"], AS_OF, RETRIEVED)
    score = score_supplier(SupplierRef(supplier_id="SUP-003", supplier_name="x"), blank, AS_OF)
    sched = area(score, "Schedule")
    assert sched.status == "INSUFFICIENT_DATA" and score.needs_review
    assert score.overall_score is None


# --- Replay ----------------------------------------------------------------------------


def test_replay_gives_identical_scores():
    rows = load_rows()
    suppliers = [SupplierRef(supplier_id=r.supplier_id, supplier_name=r.supplier.supplier_name) for r in rows]
    evidence = [e for r in rows for e in derive_csv_evidence(r, AS_OF, RETRIEVED)]
    evidence += [
        ev("G1", level="high", supplier_id="SUP-001"),
        ev("L1", level="severe", supplier_id="SUP-001", evidence_date=None),
        ev("T1", value=7.5, supplier_id="SUP-006"),
    ]
    scores = rank_suppliers(suppliers, evidence, AS_OF)
    run = Run(run_id="test", as_of=AS_OF, suppliers=suppliers, evidence=evidence, scores=scores)

    restored = Run.model_validate_json(run.model_dump_json())
    assert replay(restored) == restored.scores
    assert [s.model_dump() for s in replay(restored)] == [s.model_dump() for s in scores]


def test_sup001_lists_l3_no_alternate_as_driver():
    rows = {r.supplier_id: r for r in load_rows()}
    sup = SupplierRef(supplier_id="SUP-001", supplier_name=rows["SUP-001"].supplier.supplier_name)
    s = score_supplier(sup, derive_csv_evidence(rows["SUP-001"], AS_OF, RETRIEVED), AS_OF)
    l3 = [d for d in s.drivers if d.signal_id == "L3"]
    assert len(l3) == 1
    assert l3[0].score == 80 and l3[0].area_scored is False


def test_unscored_supplier_ranks_first():
    rows = load_rows()
    suppliers = [SupplierRef(supplier_id=r.supplier_id, supplier_name=r.supplier.supplier_name) for r in rows]
    evidence = [e for r in rows for e in derive_csv_evidence(r, AS_OF, RETRIEVED)]
    ranked = rank_suppliers(suppliers, evidence, AS_OF)
    assert ranked[0].supplier_id == "SUP-003" and ranked[0].overall_score is None
    scored = [s.overall_score for s in ranked[1:]]
    assert scored == sorted(scored, reverse=True)


def test_quote_limit_enforced():
    with pytest.raises(ValueError):
        Evidence(
            supplier_id="x",
            signal_id="G1",
            level="low",
            quote=" ".join(["w"] * 26),
            source="https://example.com",
            retrieved_at=RETRIEVED,
        )


def test_engine_ignores_low_from_tier_3():
    base = dict(
        supplier_id="SUP-002",
        signal_id="L1",
        level="low",
        quote="Keelung operating normally",
        source="https://x.example",
        evidence_date=AS_OF,
        retrieved_at="2026-11-29T00:00:00Z",
    )
    s3 = score_signal(SIGNALS["L1"], Evidence(**base, source_tier=3), AS_OF)
    s2 = score_signal(SIGNALS["L1"], Evidence(**base, source_tier=2), AS_OF)
    s3_high = score_signal(SIGNALS["L1"], Evidence(**{**base, "level": "high"}, source_tier=3), AS_OF)
    assert s3.status == "missing" and "tier 1 or 2" in s3.reason
    assert s2.status == "known" and s2.score == 10
    assert s3_high.status == "known" and s3_high.score == 70


def test_pick_prefers_valid_over_rejected_evidence():
    base = dict(
        supplier_id="SUP-X",
        signal_id="G1",
        quote="q",
        source="https://x.example",
        source_tier=2,
        retrieved_at="2026-11-29T00:00:00Z",
    )
    old_ok = Evidence(**base, level="high", evidence_date=date(2026, 11, 20))
    new_bad = Evidence(**base, level="low", evidence_date=date(2026, 11, 28), status="rejected", rejection_reason="x")
    s = score_supplier(SupplierRef(supplier_id="SUP-X", supplier_name="x"), [old_ok, new_bad], AS_OF)
    g1 = next(x for a in s.areas for x in a.signals if x.signal_id == "G1")
    assert g1.status == "known" and g1.score == 70
    s2 = score_supplier(SupplierRef(supplier_id="SUP-X", supplier_name="x"), [new_bad], AS_OF)
    g1 = next(x for a in s2.areas for x in a.signals if x.signal_id == "G1")
    assert g1.status == "missing" and g1.reason == "rejected: x"
