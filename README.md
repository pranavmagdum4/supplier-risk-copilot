# Supplier Risk Copilot

Ranks data-center hardware suppliers by delivery risk, explains each ranking, and drafts an executive brief. LLM agents collect evidence; a deterministic engine (`engine/`) computes every score.

## Status

- **P1 Engine: done.** Typed models, an 11-signal catalog with explicit thresholds, CSV-derived signals (S1, S2, S3, L3), and pure scoring with missing/stale handling, 2/3 coverage rule, weight renormalization and replay. 8 fictional suppliers in `data/suppliers.csv`. Drivers include known risks in areas that aren't scored yet, labeled `area_scored=false`. Run the tests with `.venv/bin/python -m pytest`; print the CSV-only ranking with `.venv/bin/python scripts/rank.py`.
- **P2 Agents: built, live run pending.** ADK coordinator plus schedule, geo/tariff, logistics, search and reporting agents. `run_full_assessment` is a deterministic Python workflow (group by each signal's natural grain → one agent run per key, 2 at a time → engine → brief). The 8 sample suppliers need 39 agent runs covering 55 (signal, key) scopes. Sources come from Google Search grounding metadata (`source_verified`). CLI: `python -m supplier_risk_copilot.run --live [--supplier SUP-002]` and `--replay <run_id>`. Mocked workflow tests need no Gemini.
- P3 API + Angular dashboard: not started.
- P4 Cloud Run: not started.

## Known limitations

- **T1 is the quoted customs duty rate, not a landed cost.** It must appear verbatim in the source quote, and VAT, GST and IGST are excluded. Duties calculated on other duties (for example India's Social Welfare Surcharge, levied on the basic customs duty) are not modelled, so T1 can understate the total duty. When a source gives a range across sub-codes, T1 records the highest rate (`value_basis="range_max"`).
- **Dates come from text, not page metadata.** Google Search grounding returns a URL, title and domain for each source but no page text or publish date. `evidence_date` must be a date written in the quote or in the response segment Google marks as supported by that source. That segment is the search model's grounded summary, not the page itself, so a date can still be misattributed. With no date in the text, `evidence_date` is null and the engine treats the evidence as stale.
- **Source URLs are Vertex redirect links.** The real publisher is shown by `source_title` and `source_domain`; the redirect links may expire.
- **Relevance is checked loosely.** Each categorical level must follow the rubric in `engine/signals.py`, and the rationale must name the key, but whether a quote is truly current and specific to the key still rests on the agent's judgement.
