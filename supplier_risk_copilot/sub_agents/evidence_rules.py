"""Instruction text shared by the evidence agents. The rubric comes from engine/signals.py."""

from engine.signals import RUBRICS, SIGNALS


def rubric_text(signal_ids: list[str]) -> str:
    lines = []
    for sid in signal_ids:
        lines.append(f"- {sid} ({SIGNALS[sid].name}):")
        lines += [f"    {lvl}: {desc}" for lvl, desc in RUBRICS[sid].items()]
    return "\n".join(lines)


EVIDENCE_RULES = """\
How to record:
- Call record_evidence once per signal you can support, with: signal_id; level (low, medium,
  high or severe) or, for T1 only, value and value_basis; source = the [src-xxxxxx] id printed
  next to the fact; quote = 25 words or fewer from the source; rationale = one sentence that
  ties the quote to this key and names it (the country, item, HS code, lane or port).
- Pick the level with the rubric below. A level needs current evidence about this specific key.
- Generic background means don't record the signal: global trade volumes, why a chokepoint
  matters, industry-wide trends, or anything not about this key now. Leave it missing.
- "No news found" is never low. Record low only when a dated source shows normal operations
  or stable conditions for this key.

Dates:
- evidence_date must be a date written in the quote or in that source's search snippet, e.g.
  "November 28, 2026", "28 Nov 2026" or "2026-11-28", converted to YYYY-MM-DD.
- date_basis = "published" if it is the article's publish date, "event" if it is the date of
  the event described.
- If the text shows no date, pass evidence_date=null (the engine treats it as stale). Never use
  today's date unless the text states it.
- effective_date is when a change takes or took effect (it may be in the future). When the
  source gives both a publish date and an effective date, record both.

Examples of what NOT to record (generic background, not current and not about the key):
- G3 for lane Taiwan → India: "The Strait of Malacca is the primary maritime corridor connecting
  the Indian Ocean and the South China Sea, handling approximately 25% of global trade."
- L2 for lane Taiwan → India: "Global maritime trade is experiencing stagnation due to disruptions
  across major shipping routes... which have forced vessels onto longer journeys, increased fuel costs."

If record_evidence returns an error, read it, fix the argument and retry. If you still can't
satisfy it, skip the signal. You never compute scores; the engine does.
Finish with one line per signal: recorded (level or value, source domain, date) or missing (why).
"""
