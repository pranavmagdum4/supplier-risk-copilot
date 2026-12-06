"""The engine wins over the reporting agent's prose (domain/brief.py)."""

from datetime import UTC, datetime

from supplier_risk.domain.brief import reconcile
from supplier_risk.domain.csv_signals import derive_csv_evidence, to_ref
from supplier_risk.domain.models import BriefDraft, RiskNarrative
from supplier_risk.domain.scoring import rank_suppliers
from tests.support.fakes import AS_OF, orders


def _scored(*ids):
    r = orders(*ids)
    ev = [e for x in r for e in derive_csv_evidence(x, AS_OF, datetime(2026, 11, 29, tzinfo=UTC))]
    return rank_suppliers([to_ref(x) for x in r], ev, AS_OF)


def test_reconcile_replaces_contradicting_narrative():
    scores = _scored("SUP-001", "SUP-005", "SUP-008")  # Critical, High, Medium
    draft = BriefDraft(
        headline="h",
        top_risks=[
            RiskNarrative(
                supplier_id="SUP-001",
                why_it_matters="It is rated low and has a score of 12.",
                mitigation="m",
                owner_role="o",
            ),
            RiskNarrative(
                supplier_id="SUP-005", why_it_matters="Float is only 8 days.", mitigation="m", owner_role="o"
            ),
            RiskNarrative(supplier_id="SUP-999", why_it_matters="x", mitigation="m", owner_role="o"),
        ],
    )
    narratives, warnings = reconcile(draft, scores)
    assert [n.supplier_id for n in narratives] == ["SUP-001", "SUP-005", "SUP-008"]
    assert narratives[0].why_it_matters.startswith("Engine drivers:")
    assert narratives[1].why_it_matters == "Float is only 8 days."
    assert any("SUP-001 narrative contradicted" in w for w in warnings)
    assert any("SUP-999" in w for w in warnings)
    assert any("no narrative for SUP-008" in w for w in warnings)
