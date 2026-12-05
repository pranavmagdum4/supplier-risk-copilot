"""Signal catalog and thresholds. Pure data and pure functions; no I/O.

Every number here comes from CLAUDE.md "Signal catalog". Scores run 0-100,
higher is riskier.
"""

from dataclasses import dataclass
from typing import Literal

Area = Literal["Schedule", "Geopolitical", "Tariff", "Logistics"]
SignalId = Literal["S1", "S2", "S3", "G1", "G2", "G3", "T1", "T2", "L1", "L2", "L3"]
SignalKind = Literal["numeric", "boolean", "categorical"]
Level = Literal["low", "medium", "high", "severe"]
Band = Literal["Low", "Medium", "High", "Critical"]

AREAS: tuple[Area, ...] = ("Schedule", "Geopolitical", "Tariff", "Logistics")

AREA_WEIGHTS: dict[Area, float] = {
    "Schedule": 0.35,
    "Geopolitical": 0.25,
    "Tariff": 0.15,
    "Logistics": 0.25,
}

LEVEL_SCORES: dict[Level, int] = {"low": 10, "medium": 40, "high": 70, "severe": 90}


@dataclass(frozen=True)
class SignalDef:
    id: SignalId
    area: Area
    name: str
    kind: SignalKind
    origin: Literal["csv", "search"]
    stale_after_days: int | None  # None = never goes stale


CATALOG: tuple[SignalDef, ...] = (
    SignalDef("S1", "Schedule", "Slip days (current_eta - promised_date)", "numeric", "csv", None),
    SignalDef("S2", "Schedule", "Float days (required_on_site - current_eta)", "numeric", "csv", None),
    SignalDef("S3", "Schedule", "On-time delivery rate, last 12 months (%)", "numeric", "csv", None),
    SignalDef("G1", "Geopolitical", "Origin-country political stability / unrest", "categorical", "search", 30),
    SignalDef("G2", "Geopolitical", "Export-control or sanctions exposure", "categorical", "search", 90),
    SignalDef("G3", "Geopolitical", "Conflict or chokepoint exposure on route", "categorical", "search", 30),
    SignalDef("T1", "Tariff", "Current tariff rate for HS code (%)", "numeric", "search", 90),
    SignalDef("T2", "Tariff", "Announced or pending tariff change", "categorical", "search", 30),
    SignalDef("L1", "Logistics", "Origin-port congestion or disruption", "categorical", "search", 14),
    SignalDef("L2", "Logistics", "Shipping-lane disruption", "categorical", "search", 14),
    SignalDef("L3", "Logistics", "Qualified alternate supplier exists", "boolean", "csv", None),
)

SIGNALS: dict[SignalId, SignalDef] = {s.id: s for s in CATALOG}
TOTAL_SIGNALS = len(CATALOG)


def signal_def(signal_id: str) -> SignalDef | None:
    """Look up a signal by an untyped id (e.g. one an agent passed); None if unknown."""
    return next((s for s in CATALOG if s.id == signal_id), None)


# Example wording that anchors each level (all categorical signals). "high" covers high or severe.
LEVEL_ANCHORS: dict[str, tuple[str, ...]] = {
    "high": ("severely congested", "suspended", "closed", "halted", "shut down", "blockade", "ban"),
    "medium": ("moderate", "rising", "elevated", "under review", "proposed"),
    "low": ("normal", "no delays", "unchanged", "stable", "no change"),
}
# A quote with one of these phrases but a level below high gets a validator warning (not a rejection).
HIGH_SEVERITY_PHRASES = LEVEL_ANCHORS["high"]

# What each level means for each categorical signal. Agents must match the quote to one of
# these for the specific key; the engine only maps the chosen level to a number.
RUBRICS: dict[SignalId, dict[Level, str]] = {
    "G1": {
        "low": "a dated source says the origin country is politically stable now (e.g. orderly elections, no unrest)",
        "medium": (
            "political tension, protests or outside pressure on the country that could disrupt business, "
            "with no disruption reported yet"
        ),
        "high": "unrest, strikes, blockades or military pressure in the country disrupting business or logistics now",
        "severe": "conflict, coup, martial law or a blockade that halts exports from the country",
    },
    "G2": {
        "low": (
            "a dated source says this item category from this origin is not under current export controls or sanctions"
        ),
        "medium": (
            "new controls under consideration, or added compliance requirements, for this item category "
            "from this origin; shipments continue"
        ),
        "high": (
            "licensing requirements or restrictions in force for this item category from this origin that "
            "delay or limit shipments"
        ),
        "severe": "a ban, embargo or sanctions blocking shipments of this item category from this origin",
    },
    "G3": {
        "low": "a dated source says the chokepoints on this lane are operating normally",
        "medium": "elevated tension or incidents near a chokepoint on this lane, with traffic not yet disrupted",
        "high": "incidents, restrictions or military activity on this lane causing reroutes or delays now",
        "severe": "active conflict at, or closure of, a chokepoint on this lane",
    },
    "T2": {
        "low": "a dated source says no duty change is planned for this HS code, origin and destination",
        "medium": "a duty change for this HS code, origin and destination is proposed or under review but not adopted",
        "high": "an adopted duty increase for this HS code, origin and destination with a stated effective date",
        "severe": "an adopted increase or ban for this HS code, origin and destination taking effect within 30 days",
    },
    "L1": {
        "low": "a dated source shows normal operations or low congestion at this port",
        "medium": "waiting times or congestion above normal at this port",
        "high": "significant congestion, strikes or closures at this port delaying vessels by days",
        "severe": "this port is closed or operations are halted",
    },
    "L2": {
        "low": "a dated source says sailings on this lane run normally",
        "medium": "reduced capacity, blank sailings or minor reroutes affecting this lane",
        "high": "major reroutes, strikes or canal or strait restrictions affecting this lane now",
        "severe": "services on this lane are suspended",
    },
}


def signals_in(area: Area) -> list[SignalDef]:
    return [s for s in CATALOG if s.area == area]


# --- Numeric thresholds -------------------------------------------------------


def score_s1(slip_days: float) -> int:
    """<=0 -> 0 · 1-7 -> 30 · 8-21 -> 60 · >21 -> 90"""
    if slip_days <= 0:
        return 0
    if slip_days <= 7:
        return 30
    if slip_days <= 21:
        return 60
    return 90


def score_s2(float_days: float) -> int:
    """>=30 -> 0 · 14-29 -> 25 · 0-13 -> 60 · <0 -> 95"""
    if float_days >= 30:
        return 0
    if float_days >= 14:
        return 25
    if float_days >= 0:
        return 60
    return 95


def score_s3(otd_pct: float) -> int:
    """>=95% -> 0 · 85-94.9% -> 35 · 70-84.9% -> 65 · <70% -> 90"""
    if otd_pct >= 95:
        return 0
    if otd_pct >= 85:
        return 35
    if otd_pct >= 70:
        return 65
    return 90


def score_t1(rate_pct: float) -> int:
    """0% -> 0 · >0-5% -> 20 · >5-15% -> 50 · >15-25% -> 75 · >25% -> 95"""
    if rate_pct < 0:
        raise ValueError(f"tariff rate cannot be negative: {rate_pct}")
    if rate_pct == 0:
        return 0
    if rate_pct <= 5:
        return 20
    if rate_pct <= 15:
        return 50
    if rate_pct <= 25:
        return 75
    return 95


def score_l3(alternate_qualified: bool) -> int:
    """yes -> 0 · no -> 80"""
    return 0 if alternate_qualified else 80


NUMERIC_SCORERS = {"S1": score_s1, "S2": score_s2, "S3": score_s3, "T1": score_t1}


def band_for(score: float) -> Band:
    """<30 Low · 30-59 Medium · 60-79 High · >=80 Critical"""
    if score >= 80:
        return "Critical"
    if score >= 60:
        return "High"
    if score >= 30:
        return "Medium"
    return "Low"
