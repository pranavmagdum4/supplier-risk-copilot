# Supplier Risk Copilot

Ranks data-center hardware suppliers by delivery risk, explains each ranking, and drafts an executive brief. LLM agents collect evidence; a deterministic engine (`engine/`) computes every score.

## Status

- **P1 Engine: done.** Typed models, an 11-signal catalog with explicit thresholds, CSV-derived signals (S1, S2, S3, L3), and pure scoring with missing/stale handling, 2/3 coverage rule, weight renormalization and replay. 8 fictional suppliers in `data/suppliers.csv`. Drivers include known risks in areas that aren't scored yet, labeled `area_scored=false`. Run the tests with `.venv/bin/python -m pytest`; print the CSV-only ranking with `.venv/bin/python scripts/rank.py`.
- **P2 Agents: done; sample frozen.** Sample run `runs/sample_2026-11-30.json`: all 39 key runs succeeded, 28 key-level records, 4 rejected on revalidation. Replay with `--replay sample_2026-11-30`. `--resume <run_id>` retries only the key runs that failed, re-validates the saved records and merges new evidence into the same run. `--revalidate <run_id>` re-runs today's validators over saved evidence without calling Gemini. ADK coordinator plus schedule, geo/tariff, logistics, search and reporting agents. `run_full_assessment` is a deterministic Python workflow (group by each signal's natural grain → one agent run per key, one at a time, at most 2 searches per signal, 429 backoff 5–60 s → engine → brief). The 8 sample suppliers need 39 agent runs covering 55 (signal, key) scopes. Sources come from Google Search grounding metadata (`source_verified`). CLI: `python -m supplier_risk_copilot.run --live [--supplier SUP-002]` and `--replay <run_id>`. Mocked workflow tests need no Gemini.
- **P3 API + Angular dashboard: done.** A read-only FastAPI app (`api/main.py`) serves saved runs and always falls back to the frozen sample. The Angular 22 dashboard (`dashboard/`; standalone components, signals, Angular Material) shows a sortable ranking with unscored suppliers pinned on top, a supplier detail panel with drivers, sources, tiers, dates and rejected/stale/missing signals, the executive brief, and run history. Neither calls Gemini.
- P4 Cloud Run: not started.

## Run locally

Prerequisites: the Python venv in `.venv` (Python 3.14) and Node.js with npm. The first `scripts/dev.sh` run installs the dashboard's npm packages.

```bash
# Python dependencies (once)
.venv/bin/pip install -r requirements.txt

# API and dashboard together: API on http://localhost:8000, dashboard on http://localhost:4200
scripts/dev.sh

# ...or separately, in two terminals
.venv/bin/uvicorn api.main:app --port 8000 --reload      # API
cd dashboard && npm install && npm start                 # dashboard; proxies /api to :8000

# ADK dev UI for the agents (port 8080, since 8000 is the API). Calls Gemini via .env.
.venv/bin/adk web --port 8080

# Replay the frozen sample run without calling Gemini
.venv/bin/python -m supplier_risk_copilot.run --replay sample_2026-11-30

# Tests
.venv/bin/python -m pytest                      # engine, workflow (mocked) and API
cd dashboard && npx ng test --watch=false       # dashboard unit tests
cd dashboard && npx ng build                    # production build into dashboard/dist/
```

API endpoints: `GET /api/runs`, `GET /api/runs/{run_id}`, `GET /api/runs/{run_id}/suppliers/{supplier_id}`.

```bash
# Screenshots of the running dashboard (needs scripts/dev.sh running; Playwright is a dashboard dev dependency)
cd dashboard && npx playwright install chromium && cd ..
node scripts/screenshot.mjs        # writes docs/screenshots/*.png
```

## Screenshots

Main page at 1440×900: KPIs, top 3 risks, and the full ranking above the fold.

![Main page at 1440x900](docs/screenshots/main-1440x900.png)

Supplier detail for SUP-001: area scores, drivers with sources, and rejected, stale and missing signals.

![SUP-001 detail drawer](docs/screenshots/drawer-sup-001.png)

Full page, including data gaps and run history: [docs/screenshots/main-full.png](docs/screenshots/main-full.png).

## Known limitations

- **Search rarely surfaces tier 1 or 2 sources, so `low` is effectively unreachable from search.** In the sample run, 27 of 28 records came from tier-3 sites, even though the search agent is told to prefer official sources. A `low` level needs a tier 1 or 2 source, so none was recorded. Search signals can raise risk but in practice never lower it.
- **Legal and tariff pages often state no publish date.** G2 and T1 must be dated by the source's publish or update date. Most export-control and tariff-schedule pages show none, so those records are null-dated and stale, and the Tariff area is rarely scored.
- **T1 is the quoted customs duty rate, not a landed cost.** It must appear verbatim in the source quote, and VAT, GST and IGST are excluded. Duties calculated on other duties (for example India's Social Welfare Surcharge, levied on the basic customs duty) are not modelled, so T1 can understate the total duty. When a source gives a range across sub-codes, T1 records the highest rate (`value_basis="range_max"`).
- **Quotes come from the grounded search summary, not the page text.** Google Search grounding returns a URL, title and domain for each source, but no page text or publish date. Quotes, and the snippets used to check dates and key names, are the search model's summary lines that Google marks as supported by that source. They are close to the source but not guaranteed verbatim, and a date can still be misattributed. With no date in the text, `evidence_date` is null and the engine treats the evidence as stale.
- **The source tier list is hand-curated.** `source_tier` comes from a domain table in `supplier_risk_copilot/config.py`. Tier 1 is official sources, tier 2 a short list of established news and trade press, and tier 3 everything else. A good source missing from the table is tier 3, so it can't support a `low` level.
- **Relevance checks are lexical.** A quote must be copied from one search line attributed to its source, and that line must name the key: country aliases, port, HS code or item, or for G3 and L2, a place on the lane's route from the hand-curated `LANE_ROUTES` table in config. Each quote supports one signal. Naming the key doesn't prove the evidence is current or material; that still rests on the agent and the rubric in `engine/signals.py`.
- **Source URLs are Vertex redirect links.** The real publisher is shown by `source_title` and `source_domain`; the redirect links may expire.

## Borderline evidence in the sample run

These records pass the validators but are open to judgement. Statuses are as of revalidation on 2026-11-30.

1. **T1 Taiwan → US, 25%:** a Section 232 duty on "qualifying logic integrated circuits", which may not apply to whole servers. Event-dated, so now **rejected**.
2. **L1 Busan, medium:** the quote says "severely congested", which the rubric reads as high. Now carries a **warning**.
3. **G2 Malaysia (2011-01-01), Taiwan optical (2025-06-10), Thailand (2026-03-12):** law or event dates used as evidence dates. Now **rejected**; they were stale anyway.
4. **G3 Malaysia → US:** Port Klang yard congestion is port evidence (L1), not chokepoint or conflict exposure.
5. **L2 Mexico → US:** Manzanillo vessel waiting time is port evidence used for the lane.
6. **L2 China → US and Taiwan → US:** blanking at 4.8%, down from 13.5%, means conditions are easing, so medium is generous. Both are stale.
7. **G3 Taiwan → India:** "continues to function as a vital artery… remains sensitive" reads close to normal, so medium is generous.
8. **G1 Taiwan, South Korea, Mexico:** the Taiwan quote only describes the elections; the South Korea source is a tier-3 blog that may describe older events; Mexico's "can occasionally involve confrontations" could be low.
9. **T2 Malaysia → US:** a proposed 18% tariff cap "for certain goods" doesn't name HS 853710, and a cap could lower rates.

## Roadmap (v2)

- **Official tariff and port data APIs:** read T1/T2 from customs and tariff portals (e.g. USITC HTS, India CBIC) and L1 from port-authority or AIS congestion feeds, instead of web search. That gives tier-1 sources with stated dates, so `low` becomes reachable.
- **Page-text verification:** fetch each cited page and check that the quote, date and value appear in the page itself, not just in the grounded search summary.
- **Keep partial state on failed runs:** save the session state of a key run that hits an error or the call cap, so its searches and any valid records are logged and kept rather than lost.
