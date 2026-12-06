"""Source tiers. Pure: the tier table is passed in (it comes from reference/source_tiers.yaml)."""

from pydantic import BaseModel, ConfigDict


class TierTable(BaseModel):
    """Hand-curated domain lists. A domain matches an entry or any subdomain of it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tier1_suffixes: tuple[str, ...]
    tier1_infixes: tuple[str, ...]
    tier1_domains: tuple[str, ...]
    tier2_domains: tuple[str, ...]


def _matches(domain: str, entry: str) -> bool:
    return domain == entry or domain.endswith("." + entry)


def source_tier(domain: str | None, table: TierTable) -> int:
    """1 = official, 2 = established news and trade press, 3 = everything else (including unknown)."""
    if not domain:
        return 3
    d = domain.strip().lower().removeprefix("www.")
    if (
        any(d.endswith(s) for s in table.tier1_suffixes)
        or any(i in d for i in table.tier1_infixes)
        or any(_matches(d, e) for e in table.tier1_domains)
    ):
        return 1
    if any(_matches(d, e) for e in table.tier2_domains):
        return 2
    return 3


LOW_MAX_TIER = 2  # a "low" level needs a tier 1 or 2 source
