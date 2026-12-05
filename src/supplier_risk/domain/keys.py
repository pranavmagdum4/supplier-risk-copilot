"""Natural-grain key planning: which evidence keys a set of suppliers needs. Pure.

Each search signal is gathered once per key at its natural grain, then shared by every supplier
with that key: G1 by origin country, G2 by (country, item category), T1+T2 by (HS code, origin,
destination), G3+L2 by lane, L1 by origin port. One KeyJob = one evidence-agent run.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from supplier_risk.domain.csv_signals import Row
from supplier_risk.domain.reference import ReferenceData

Key = tuple[str, ...]

# Grain agent kind -> the agent name the evidence policy knows (domain/policy SIGNALS_BY_AGENT).
AGENT_NAMES = {"geo": "geo_tariff_agent", "logistics": "logistics_agent"}


@dataclass
class KeyJob:
    agent: str  # "geo" or "logistics"
    scope: str  # e.g. "country|Taiwan"
    signals: tuple[str, ...]  # what this run may record
    prompt: str
    rows: list[Row]
    terms: list[str] = field(default_factory=list)  # names that count as naming this key


@dataclass(frozen=True)
class Grain:
    """Each signal is gathered once per key at its natural grain, then shared by every supplier with that key."""

    name: str
    agent: str
    signals: tuple[str, ...]
    key: Callable[[Row], Key]
    describe: Callable[[Key, list[Row]], str]
    terms: Callable[[Key, list[Row], ReferenceData], list[str]]


def lane_for(row: Row) -> str:
    return f"{row['origin_country']} → {row['destination_country']}"


def _ports(members: list[Row]) -> str:
    return ", ".join(sorted({m["origin_port"] for m in members}))


def _country(name: str, ref: ReferenceData) -> list[str]:
    return list(ref.aliases.countries.get(name, (name,)))


def _items(members: list[Row], ref: ReferenceData) -> list[str]:
    return [a for item in sorted({m["item_category"] for m in members}) for a in ref.aliases.items.get(item, (item,))]


def _hs(code: str) -> list[str]:
    return [code, f"{code[:4]}.{code[4:]}", f"{code[:4]} {code[4:]}"] if len(code) == 6 else [code]


def _port(name: str, ref: ReferenceData) -> list[str]:
    return list(ref.aliases.ports.get(name, (name,)))


def _unique(terms: list[str]) -> list[str]:
    return list(dict.fromkeys(terms))


def _lane_terms(key: Key, members: list[Row], ref: ReferenceData) -> list[str]:
    """Places on the lane's route (reference/lanes.yaml); countries and ports expand to their aliases."""
    origin, dest = members[0]["origin_country"], members[0]["destination_country"]
    route = ref.lanes.routes().get((origin, dest))
    if route is None:  # unknown lane: fall back to its endpoints and origin ports
        route = [origin, *sorted({m["origin_port"] for m in members}), dest]
    countries, ports = ref.aliases.countries, ref.aliases.ports
    expanded = [a for place in route for a in (countries.get(place) or ports.get(place) or (place,))]
    return _unique(expanded)


GRAINS: tuple[Grain, ...] = (
    Grain(
        "country",
        "geo",
        ("G1",),
        lambda r: (r["origin_country"],),
        lambda k, m: f"Origin country: {k[0]}.",
        lambda k, m, ref: _country(k[0], ref),
    ),
    Grain(
        "country_item",
        "geo",
        ("G2",),
        lambda r: (r["origin_country"], r["item_category"]),
        lambda k, m: (
            f"Origin country: {k[0]}. Item category: {k[1]} (HS {', '.join(sorted({x['hs_code'] for x in m}))})."
        ),
        lambda k, m, ref: _unique([*_country(k[0], ref), *_items(m, ref)]),
    ),
    Grain(
        "tariff",
        "geo",
        ("T1", "T2"),
        lambda r: (r["hs_code"], r["origin_country"], r["destination_country"]),
        lambda k, m: (
            f"HS code: {k[0]} ({', '.join(sorted({x['item_category'] for x in m}))}). "
            f"Origin country: {k[1]}. Destination country: {k[2]}."
        ),
        lambda k, m, ref: _unique([*_hs(k[0]), *_items(m, ref), *_country(k[1], ref), *_country(k[2], ref)]),
    ),
    Grain(
        "lane",
        "logistics",
        ("G3", "L2"),
        lambda r: (lane_for(r),),
        lambda k, m: f"Shipping lane: {k[0]} (origin ports: {_ports(m)}).",
        _lane_terms,
    ),
    Grain(
        "port",
        "logistics",
        ("L1",),
        lambda r: (r["origin_port"],),
        lambda k, m: f"Origin port: {k[0]} ({', '.join(sorted({x['origin_country'] for x in m}))}).",
        lambda k, m, ref: _port(k[0], ref),
    ),
)


def build_jobs(
    rows: list[Row], as_of: date, reference: ReferenceData, grains: tuple[Grain, ...] = GRAINS
) -> list[KeyJob]:
    """One job per distinct key, grain by grain; rows that share a key share the job."""
    jobs = []
    for g in grains:
        groups: dict[Key, list[Row]] = {}
        for r in rows:
            groups.setdefault(g.key(r), []).append(r)
        for key, members in groups.items():
            prompt = (
                f"Assessment date: {as_of}. {g.describe(key, members)} "
                f"Signals for this run: {', '.join(g.signals)}. Record only these."
            )
            jobs.append(
                KeyJob(g.agent, "|".join((g.name, *key)), g.signals, prompt, members, g.terms(key, members, reference))
            )
    return jobs
