# Supplier Risk Copilot

Ranks data-center hardware suppliers by delivery risk, explains each ranking, and drafts an executive brief. LLM agents collect evidence; a deterministic engine (`engine/`) computes every score.

## Status

- **P1 Engine: done.** Typed models, an 11-signal catalog with explicit thresholds, CSV-derived signals (S1, S2, S3, L3), and pure scoring with missing/stale handling, 2/3 coverage rule, weight renormalization and replay. 8 fictional suppliers in `data/suppliers.csv`. Drivers include known risks in areas that aren't scored yet, labeled `area_scored=false`. Run the tests with `.venv/bin/python -m pytest`; print the CSV-only ranking with `.venv/bin/python scripts/rank.py`.
- **P2 Agents: done.** Sample run `runs/sample_2026-11-30.json` (replay with `--replay sample_2026-11-30`). `--resume <run_id>` retries only the key runs that failed and merges their evidence into the same run. ADK coordinator plus schedule, geo/tariff, logistics, search and reporting agents. `run_full_assessment` is a deterministic Python workflow (group by each signal's natural grain → one agent run per key, one at a time, at most 2 searches per signal, 429 backoff 5–60 s → engine → brief). The 8 sample suppliers need 39 agent runs covering 55 (signal, key) scopes. Sources come from Google Search grounding metadata (`source_verified`). CLI: `python -m supplier_risk_copilot.run --live [--supplier SUP-002]` and `--replay <run_id>`. Mocked workflow tests need no Gemini.
- P3 API + Angular dashboard: not started.
- P4 Cloud Run: not started.

## Known limitations

- **T1 is the quoted customs duty rate, not a landed cost.** It must appear verbatim in the source quote, and VAT, GST and IGST are excluded. Duties calculated on other duties (for example India's Social Welfare Surcharge, levied on the basic customs duty) are not modelled, so T1 can understate the total duty. When a source gives a range across sub-codes, T1 records the highest rate (`value_basis="range_max"`).
- **Quotes come from the grounded search summary, not the page text.** Google Search grounding returns a URL, title and domain for each source, but no page text or publish date. Quotes, and the snippets used to check dates and key names, are the search model's summary lines that Google marks as supported by that source. They are close to the source but not guaranteed verbatim, and a date can still be misattributed. With no date in the text, `evidence_date` is null and the engine treats the evidence as stale.
- **The source tier list is hand-curated.** `source_tier` comes from a domain table in `supplier_risk_copilot/config.py`. Tier 1 is official sources, tier 2 a short list of established news and trade press, and tier 3 everything else. A good source missing from the table is tier 3, so it can't support a `low` level.
- **Relevance checks are lexical.** A quote must be copied from one search line attributed to its source, and that line must name the key: country aliases, port, HS code or item, or for G3 and L2, a place on the lane's route from the hand-curated `LANE_ROUTES` table in config. Each quote supports one signal. Naming the key doesn't prove the evidence is current or material; that still rests on the agent and the rubric in `engine/signals.py`.
- **Source URLs are Vertex redirect links.** The real publisher is shown by `source_title` and `source_domain`; the redirect links may expire.
