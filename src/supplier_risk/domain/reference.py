"""Reference data: aliases, lane routes and source tiers, validated by pydantic.

The data lives in reference/*.yaml (loaded by an adapter). This module only defines its shape and
its version. `ReferenceData.version` is a hash of the validated content, so editing a comment or
reformatting a file doesn't change it, while any change to the data does.
"""

import hashlib
import json
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator

from supplier_risk.domain.sources import TierTable

Names = tuple[str, ...]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Aliases(_Frozen):
    """Names that count as naming a key. The first alias is the canonical name."""

    countries: dict[str, Names]
    items: dict[str, Names]
    ports: dict[str, Names]


class SegmentRef(_Frozen):
    segment: str


class Lane(_Frozen):
    origin: str
    destination: str
    route: tuple[str | SegmentRef, ...]


class LaneTable(_Frozen):
    segments: dict[str, Names]
    lanes: tuple[Lane, ...]

    @model_validator(mode="after")
    def _check(self) -> Self:
        seen: set[tuple[str, str]] = set()
        for lane in self.lanes:
            key = (lane.origin, lane.destination)
            if key in seen:
                raise ValueError(f"lane {lane.origin} -> {lane.destination} is listed twice")
            seen.add(key)
            for place in lane.route:
                if isinstance(place, SegmentRef) and place.segment not in self.segments:
                    raise ValueError(f"lane {lane.origin} -> {lane.destination}: unknown segment {place.segment!r}")
        return self

    def routes(self) -> dict[tuple[str, str], list[str]]:
        """(origin, destination) -> on-route places, segments expanded in place."""
        return {
            (lane.origin, lane.destination): [
                name
                for place in lane.route
                for name in (self.segments[place.segment] if isinstance(place, SegmentRef) else (place,))
            ]
            for lane in self.lanes
        }


class _TierGroup(_Frozen):
    suffixes: Names = ()
    infixes: Names = ()
    domains: Names = ()


class SourceTiers(_Frozen):
    tier1: _TierGroup
    tier2: _TierGroup

    def table(self) -> TierTable:
        return TierTable(
            tier1_suffixes=self.tier1.suffixes,
            tier1_infixes=self.tier1.infixes,
            tier1_domains=self.tier1.domains,
            tier2_domains=self.tier2.domains,
        )


class ReferenceData(_Frozen):
    aliases: Aliases
    lanes: LaneTable
    source_tiers: SourceTiers

    @property
    def tiers(self) -> TierTable:
        return self.source_tiers.table()

    @property
    def version(self) -> str:
        """reference_version: a stable hash of the validated content (12 hex characters)."""
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
