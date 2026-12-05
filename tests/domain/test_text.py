"""Text checks the rules rely on (domain/policy/text.py)."""

from datetime import date

import pytest

from supplier_risk.domain.policy.text import dates_in_text, duty_rates_in_text, key_terms, mentions_any

INDIA_QUOTE = (
    "some specific items may attract a 0% BCD, other general apparatus under 8517.62.90 "
    "may attract a 20% BCD, with IGST at 18%"
)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Taiwan held elections on November 28, 2026.", date(2026, 11, 28)),
        ("Published 28 Nov 2026 by the ministry", date(2026, 11, 28)),
        ("Updated 2026-11-28", date(2026, 11, 28)),
        ("Nov. 28 2026: talks stalled", date(2026, 11, 28)),
        ("on the 28th November, 2026", date(2026, 11, 28)),
        ("Sept 3, 2026", date(2026, 9, 3)),
    ],
)
def test_common_date_formats_are_found(text, expected):
    assert dates_in_text(text) == {expected}


def test_no_date_in_text():
    assert dates_in_text("Last week, ports reopened; February was quiet.") == set()


def test_duty_rates_in_text_separates_tax():
    duty, tax = duty_rates_in_text(INDIA_QUOTE)
    assert duty == {0.0, 20.0} and tax == {18.0}
    assert duty_rates_in_text("duty of 10% plus 18% GST and VAT at 5 percent") == ({10.0}, {18.0, 5.0})


def test_aliases_and_case_rules():
    assert mentions_any("ROK exporters expect delays", ["South Korea", "Korea", "ROK"]) == "ROK"
    assert mentions_any("rok music festival", ["ROK"]) is None  # short acronyms are case-sensitive
    assert mentions_any("GPUs ship late", ["GPU"]) == "GPU"
    assert mentions_any("new switches arrive", ["switch"]) == "switch"
    assert mentions_any("tariff on 8517.62.90 goods", ["851762", "8517.62"]) == "8517.62"
    assert mentions_any("the US Treasury said", ["US"]) == "US"
    assert mentions_any("let us know", ["US"]) is None


def test_key_terms_from_scope():
    assert key_terms("lane|Taiwan → India") == ["Taiwan", "India"]
    assert key_terms("tariff|851762|Taiwan|India") == ["851762", "Taiwan", "India"]
    assert key_terms(None) == []
