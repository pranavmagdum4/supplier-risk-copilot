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
- Copy the quote word for word from ONE search result line tagged with that source's [src-…] id.
  Use "..." only to skip words within that line; never join text from two lines.
- That line must name the key: the country, port, HS code or item, or for G3 and L2, a place on
  this lane's route (origin port, the straits and seas it crosses, transshipment hubs, destination
  ports). A line about somewhere else (for example the Red Sea, Suez or Hormuz for a Taiwan →
  India lane) doesn't count, even if another line mentions the lane.
- Each quote supports one signal only. Never reuse a quote for a second signal.
- Generic background means don't record the signal: global trade volumes, why a chokepoint
  matters, industry-wide trends, or anything not about this key now. Leave it missing.
- "No news found" is never low. Record low only when the quote says conditions are normal (for
  T2: "no change", "unchanged", "maintained" or "no plans"), not just a list of current facts,
  and the source is official (tier 1) or established news or trade press (tier 2). Other sources
  may support medium, high or severe only.

Dates:
- Search lines start with a label such as [published 2026-11-20] or [event 2026-11-25]. Use that
  date as evidence_date and its label as date_basis. Copy only the source text after the label
  into quote; never put the label or a date note in the quote.
- Otherwise evidence_date must be a date written in the quote, e.g. "November 28, 2026",
  "28 Nov 2026" or "2026-11-28", converted to YYYY-MM-DD.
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
