"""Load reference/*.yaml into ReferenceData, validated by pydantic. Fails loudly on a bad file."""

from functools import cache
from pathlib import Path

import yaml

from supplier_risk import config
from supplier_risk.domain.reference import ReferenceData

FILES = {"aliases": "aliases.yaml", "lanes": "lanes.yaml", "source_tiers": "source_tiers.yaml"}


def load_reference(directory: Path) -> ReferenceData:
    raw = {}
    for field, name in FILES.items():
        path = directory / name
        with path.open(encoding="utf-8") as f:
            raw[field] = yaml.safe_load(f)
    return ReferenceData.model_validate(raw)


@cache
def default_reference() -> ReferenceData:
    """The repo's reference data, loaded once per process (it is immutable)."""
    return load_reference(config.REFERENCE_DIR)
