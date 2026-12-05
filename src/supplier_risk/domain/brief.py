"""Deterministic rendering of the ranking table and executive brief.

The reporting agent supplies prose only (BriefDraft). Every score, band, driver,
coverage figure and data gap printed here comes from the engine. Prose that
names the wrong supplier or states a score or band the engine disagrees with is
replaced, and a warning is recorded: the engine wins.
"""

import json
import re
from typing import Any
from urllib.parse import urlparse

from supplier_risk.domain.models import BriefDraft, Driver, Evidence, RiskNarrative, Run, SupplierScore
from supplier_risk.domain.signals import SIGNALS

TOP_N = 3
BANDS = ("low", "medium", "high", "critical")
BAND_CLAIM = re.compile(
    r"\b(?:rated|banded)\s+(?:as\s+)?(?:an?\s+)?(low|medium|high|critical)\b"
    r"|\b(low|medium|high|critical)[- ](?:risk\s+)?band\b",
    re.IGNORECASE,
)
SCORE_CLAIM = re.compile(r"\bscor(?:e|ed|es|ing)\s*(?:of|is|at|=|:)?\s*(\d{1,3}(?:\.\d+)?)", re.IGNORECASE)


def top_risks(scores: list[SupplierScore], n: int = TOP_N) -> list[SupplierScore]:
    """Highest overall scores. Unscored suppliers are data gaps, not ranked risks."""
    return [s for s in scores if s.overall_score is not None][:n]


def _source_label(d: Driver | dict[str, Any]) -> str:
    """A short source name for tables: CSV, the publisher's domain, or a host. Never a redirect URL."""
    fields = d if isinstance(d, dict) else d.model_dump()
    src: str = fields.get("source") or ""
    if src.startswith("csv:"):
        return "CSV"
    if fields.get("source_domain"):
        return str(fields["source_domain"])
    host = urlparse(src).hostname or ""
    return host if host and "vertexaisearch" not in host else "web source"


def _driver_line(d: Driver, run: Run) -> str:
    ev = _evidence_for(run, d)
    domain = ev.source_domain if ev and ev.source_domain else _source_label(d)
    verified = (
        ""
        if (d.source or "").startswith("csv:")
        else (
            (" ✓ grounded" if ev and ev.source_verified else " ⚠ unverified")
            + (f", tier {d.source_tier}" if d.source_tier else "")
        )
    )
    link = f"[{domain}]({d.source})" if d.source and not d.source.startswith("csv:") else domain
    note = "" if d.area_scored else " _(area not scored yet)_"
    effective = f", effective {d.effective_date}" if d.effective_date else ""
    dated = {"published": "published", "event": "event date"}.get(d.date_basis or "", "as of")
    when = f"{dated} {d.evidence_date}" if d.evidence_date else "no date"
    basis = " (highest rate in a range)" if d.value_basis == "range_max" else ""
    why = f"\n  _{d.rationale}_" if d.rationale else ""
    return (
        f"- **{d.signal_id}** {SIGNALS[d.signal_id].name}: **{d.score}**{basis}{note} — "
        f"“{d.quote}” — {link}{verified}, {when}{effective}{why}"
    )


def _evidence_for(run: Run, d: Driver) -> Evidence | None:
    for ev in run.evidence:
        if ev.signal_id == d.signal_id and ev.source == d.source and ev.quote == d.quote:
            return ev
    return None


def summary_for_reporting(run: Run) -> dict[str, Any]:
    """Compact, engine-only view of the run for the reporting agent."""
    refs = {s.supplier_id: s for s in run.suppliers}
    suppliers = []
    for s in run.scores:
        ref = refs.get(s.supplier_id)
        suppliers.append(
            {
                "supplier_id": s.supplier_id,
                "supplier_name": s.supplier_name,
                "item_category": ref.item_category if ref else None,
                "origin": ref.origin_country if ref else None,
                "destination_site": ref.destination_site if ref else None,
                "overall_score": s.overall_score,
                "band": s.band,
                "coverage": f"{s.known_signals}/11",
                "needs_review": s.needs_review,
                "insufficient_areas": [a.area for a in s.areas if a.status == "INSUFFICIENT_DATA"],
                "drivers": [
                    {
                        "signal": d.signal_id,
                        "name": SIGNALS[d.signal_id].name,
                        "score": d.score,
                        "area_scored": d.area_scored,
                        "quote": d.quote,
                        "source": _source_label(d),
                        "source_tier": d.source_tier,
                        "published": str(d.evidence_date),
                        "effective": str(d.effective_date) if d.effective_date else None,
                    }
                    for d in s.drivers
                ],
            }
        )
    return {
        "as_of": str(run.as_of),
        "top_risk_ids": [s.supplier_id for s in top_risks(run.scores)],
        "suppliers": suppliers,
    }


def summary_json(run: Run) -> str:
    return json.dumps(summary_for_reporting(run), ensure_ascii=False)


# --- Engine-wins checks ----------------------------------------------------------------


def contradictions(n: RiskNarrative, s: SupplierScore) -> list[str]:
    text = " ".join([n.why_it_matters, n.mitigation, n.owner_role])
    problems = []
    for m in BAND_CLAIM.finditer(text):
        band = (m.group(1) or m.group(2)).lower()
        if s.band and band != s.band.lower():
            problems.append(f"says '{m.group(0)}' but engine band is {s.band}")
    allowed = {s.overall_score} | {float(d.score) for d in s.drivers}
    for m in SCORE_CLAIM.finditer(text):
        if float(m.group(1)) not in allowed:
            problems.append(f"says '{m.group(0)}' but engine has overall {s.overall_score}")
    return problems


def _fallback_narrative(s: SupplierScore) -> RiskNarrative:
    drivers = "; ".join(f"{SIGNALS[d.signal_id].name.lower()} ({d.quote})" for d in s.drivers)
    return RiskNarrative(
        supplier_id=s.supplier_id,
        why_it_matters=f"Engine drivers: {drivers}.",
        mitigation="Review the drivers with the supplier and agree a recovery plan.",
        owner_role="Data-center program manager",
    )


def reconcile(draft: BriefDraft | None, scores: list[SupplierScore]) -> tuple[list[RiskNarrative], list[str]]:
    """Pair engine top risks with narratives; replace any narrative that contradicts the engine."""
    warnings: list[str] = []
    top = top_risks(scores)
    by_id = {n.supplier_id: n for n in (draft.top_risks if draft else [])}
    extra = set(by_id) - {s.supplier_id for s in top}
    if extra:
        warnings.append(f"reporting agent wrote about {sorted(extra)}, not in engine top {TOP_N}; ignored")
    out = []
    for s in top:
        n = by_id.get(s.supplier_id)
        if n is None:
            if draft is not None:
                warnings.append(f"no narrative for {s.supplier_id}; used engine drivers")
            out.append(_fallback_narrative(s))
            continue
        problems = contradictions(n, s)
        if problems:
            warnings.append(f"{s.supplier_id} narrative contradicted the engine ({'; '.join(problems)}); replaced")
            out.append(_fallback_narrative(s))
        else:
            out.append(n)
    return out, warnings


# --- Rendering ------------------------------------------------------------------------------


def ranking_table(scores: list[SupplierScore]) -> str:
    lines = [
        "| # | Supplier | Overall | Band | Coverage | needs_review | Top driver |",
        "|---|----------|--------:|------|---------:|:------------:|------------|",
    ]
    for i, s in enumerate(scores, 1):
        overall = f"{s.overall_score:.1f}" if s.overall_score is not None else "—"
        d = s.drivers[0] if s.drivers else None
        driver = (
            "—"
            if d is None
            else (f"{d.signal_id}={d.score} ({_source_label(d)})" + ("" if d.area_scored else " · area not scored yet"))
        )
        lines.append(
            f"| {i} | {s.supplier_id} {s.supplier_name} | {overall} | "
            f"{s.band or 'INSUFFICIENT_DATA'} | {s.known_signals}/11 ({s.coverage:.0%}) | "
            f"{'yes' if s.needs_review else 'no'} | {driver} |"
        )
    return "\n".join(lines)


def data_gaps(scores: list[SupplierScore]) -> list[str]:
    gaps = []
    for s in scores:
        if s.overall_score is None:
            gaps.append(
                f"**{s.supplier_id} {s.supplier_name}**: no area has enough data to score; "
                "treat as unknown risk, not low risk."
            )
    by_area: dict[str, list[str]] = {}
    for s in scores:
        for a in s.areas:
            if a.status != "INSUFFICIENT_DATA":
                continue
            missing = [
                f"{x.signal_id} {'rejected' if (x.reason or '').startswith('rejected') else x.status}"
                for x in a.signals
                if x.status != "known"
            ]
            by_area.setdefault(a.area, []).append(f"{s.supplier_id} ({', '.join(missing)})")
    for area, items in by_area.items():
        gaps.append(f"**{area}** not scored for {len(items)} supplier(s): {'; '.join(items)}")
    return gaps


def render_brief(run: Run, draft: BriefDraft | None, narratives: list[RiskNarrative]) -> str:
    by_id = {s.supplier_id: s for s in run.scores}
    refs = {r.supplier_id: r for r in run.suppliers}
    if draft is None:
        author = "the reporting agent failed, so narratives below list engine drivers only"
    else:
        author = f"narrative drafted by `{run.models.get('report_used') or run.models.get('report', 'n/a')}`"
    out = [
        f"# Executive brief: data-center hardware delivery risk (as of {run.as_of})",
        "",
        f"_Run `{run.run_id}`. Scores, bands, drivers and data gaps come from the deterministic engine; {author}._",
        "",
    ]
    if draft and draft.headline:
        out += [draft.headline, ""]
    out += ["## Top 3 risks", ""]
    for i, n in enumerate(narratives, 1):
        s = by_id[n.supplier_id]
        ref = refs.get(s.supplier_id)
        where = f"{ref.item_category} · {ref.origin_country} → {ref.destination_site}" if ref else ""
        review = ", needs review" if s.needs_review else ""
        out += [
            f"### {i}. {s.supplier_id} {s.supplier_name}: {s.overall_score:.1f} {s.band} "
            f"(coverage {s.known_signals}/11{review})",
            where,
            "",
            "**Drivers**",
        ]
        out += [_driver_line(d, run) for d in s.drivers]
        out += [
            "",
            f"**Why it matters:** {n.why_it_matters}",
            "",
            f"**Mitigation:** {n.mitigation} **Owner:** {n.owner_role}",
            "",
        ]
    out += ["## Ranking", "", ranking_table(run.scores), "", "## Data gaps", ""]
    out += [f"- {g}" for g in data_gaps(run.scores)] or ["- None."]
    unverified = sum(1 for e in run.evidence if not e.source.startswith("csv:") and not e.source_verified)
    if unverified:
        out += [f"- {unverified} search evidence record(s) cite a URL not found in this run's grounding chunks."]
    return "\n".join(out) + "\n"
