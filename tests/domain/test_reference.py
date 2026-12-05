"""Reference data (reference/*.yaml): shape, validation, source tiers and reference_version."""

import shutil

import pytest
import yaml
from pydantic import ValidationError

from supplier_risk import config
from supplier_risk.adapters.sources.reference_files import load_reference
from supplier_risk.domain.sources import source_tier
from tests.support.fakes import REF


def test_source_tiers_from_reference():
    table = REF.tiers
    assert source_tier("customs.gov.my", table) == 1
    assert source_tier("www.cbp.gov", table) == 1
    assert source_tier("unctad.org", table) == 1 and source_tier("www.wto.org", table) == 1
    assert source_tier("un.org", table) == 1 and source_tier("news.un.org", table) == 1
    assert source_tier("twport.com.tw", table) == 1 and source_tier("kh.twport.com.tw", table) == 1
    assert source_tier("motie.go.kr", table) == 1
    assert source_tier("www.reuters.com", table) == 2 and source_tier("asia.nikkei.com", table) == 2
    assert source_tier("economictimes.indiatimes.com", table) == 2
    assert source_tier("indiatimes.com", table) == 3  # only the Economic Times subdomain is tier 2
    assert source_tier("mindcast-ai.com", table) == 3 and source_tier(None, table) == 3


def test_new_tier_2_domains():
    t = REF.tiers
    for d in (
        "asia.nikkei.com",
        "economictimes.indiatimes.com",
        "lloydslist.com",
        "www.joc.com",
        "splash247.com",
        "www.freightos.com",
        "xeneta.com",
        "www.drewry.co.uk",
        "theloadstar.com",
        "container-news.com",
    ):
        assert source_tier(d, t) == 2, d
    assert source_tier("kuehne-nagel.com", t) == 3


def test_segments_expand_in_place():
    route = REF.lanes.routes()[("Taiwan", "United States")]
    assert route[:5] == ["Kaohsiung", "Keelung", "Taiwan", "Bashi Channel", "Luzon Strait"]
    assert route[5:8] == ["Pacific", "transpacific", "trans-Pacific"] and route[-1] == "United States"


def test_short_aliases_survive_yaml():
    # YAML 1.1 would read some bare words as booleans; these must stay strings.
    assert "US" in REF.aliases.countries["United States"] and "ROC" in REF.aliases.countries["Taiwan"]
    assert all(isinstance(a, str) for names in REF.aliases.countries.values() for a in names)


@pytest.fixture
def ref_dir(tmp_path):
    for name in ("aliases.yaml", "lanes.yaml", "source_tiers.yaml"):
        shutil.copy(config.REFERENCE_DIR / name, tmp_path / name)
    return tmp_path


def _edit(path, change):
    data = yaml.safe_load(path.read_text())
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))


def test_version_ignores_formatting_but_not_data(ref_dir):
    original = load_reference(ref_dir).version
    _edit(ref_dir / "aliases.yaml", lambda d: None)  # re-dumped: comments and layout gone, data the same
    assert load_reference(ref_dir).version == original
    _edit(ref_dir / "aliases.yaml", lambda d: d["ports"]["Busan"].append("Busan New Port"))
    assert load_reference(ref_dir).version != original


@pytest.mark.parametrize(
    "name, change, message",
    [
        ("lanes.yaml", lambda d: d["lanes"][0]["route"].append({"segment": "atlantic"}), "unknown segment 'atlantic'"),
        ("lanes.yaml", lambda d: d["lanes"].append(d["lanes"][0]), "listed twice"),
        ("aliases.yaml", lambda d: d.update(cities={}), "Extra inputs are not permitted"),
        ("source_tiers.yaml", lambda d: d.pop("tier2"), "Field required"),
    ],
)
def test_bad_reference_data_fails_validation(ref_dir, name, change, message):
    _edit(ref_dir / name, change)
    with pytest.raises(ValidationError, match=message):
        load_reference(ref_dir)
