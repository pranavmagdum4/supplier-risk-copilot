# Supplier Risk Copilot — build spec for Claude Code

Portfolio project for a Google TPM (AI Products, ISM Product Operations) application.
Inspired by RiskWise (github.com/oh-qi-qi/azure-ai-agent-hackathon-2025). Rebuilt from scratch on Google Cloud; copy no code from it.

Target architecture: docs/design.md. Current milestone: M1 done → M2 next.

## What it does
Ranks the suppliers of data-center hardware (GPU servers, optical transceivers, PDUs, cooling units, HDDs, network switches) by delivery risk, explains each ranking, and drafts an executive brief with mitigation actions.

## Non-negotiable design rules
1. **LLMs collect evidence and never compute scores.** Agents fill a typed `Evidence` record. Only `src/supplier_risk/domain/scoring.py` turns evidence into numbers.
2. **Every input keeps its provenance**: `source` (URL or `csv:data/suppliers.csv#<supplier_id>`), `evidence_date` (the publish date of the source, ISO), `retrieved_at` (when we fetched it). If the agent can't find a publish date, `evidence_date=null`, which the engine treats as stale.
3. **Missing never means low risk.** A missing or stale signal is `status="missing"` or `"stale"` and is excluded from the average. If an area has under 2/3 of its signals known, it is `INSUFFICIENT_DATA` and the supplier gets `needs_review=true`.
4. **Reproducible demo.** Every run is stored in the database (`DATABASE_URL`, default SQLite under `var/`): its evidence (append-only), the validations it was read under, its snapshot, scores and brief. `--replay <run_id>` re-scores saved evidence without calling Gemini. The committed `runs/sample_*.json` is the seed source (`supplier-risk db seed`) and is never written. See docs/adr/0003.
5. The reporting agent may quote scores and drivers, but must not change them. If its text contradicts the engine, the engine wins.

## Environment (already set up; do not change)
- Python venv at `.venv` (Python 3.14). If `google-adk` fails to import on 3.14, stop and tell me; don't work around it.
- Gemini on **Vertex AI** via ADC. `.env` contains:
  `GOOGLE_GENAI_USE_VERTEXAI=TRUE`, `GOOGLE_CLOUD_PROJECT=supplier-risk-copilot-516213`, `GOOGLE_CLOUD_LOCATION=global`
- Verified models (global region only):
  - `MODEL_FAST = "gemini-3.1-flash-lite"`: stable; use it for the coordinator, evidence agents and search agent.
  - `MODEL_REPORT = "gemini-3-flash-preview"`: preview; use it only for the reporting agent, falling back to `MODEL_FAST` on error.
  - `gemini-2.5-*` models are retired. Never use them.
- All model names live in `src/supplier_risk/config.py` and nowhere else.
- Add any new package to `pyproject.toml` (the source of truth), then run `python scripts/gen_requirements.py` to regenerate `requirements.txt`.

## Stack
- Python, `google-adk`, Gemini on Vertex AI with Google Search grounding
- FastAPI for the dashboard API, pytest for the engine
- Angular (standalone components, Angular Material) in `/dashboard` (Phase 3)
- Cloud Run (Phase 4, optional)

## Repo layout
A modular monolith with ports and adapters (docs/design.md section 6, docs/adr/0001). Dependency rule:
`domain` ← `application` ← `adapters` / `interfaces`, enforced by import-linter (`lint-imports`).
```
src/supplier_risk/
  config.py                   # MODEL_FAST, MODEL_REPORT, rate limits, paths, DATABASE_URL (settings only)
  domain/                     # pure: no ADK, FastAPI, SQLAlchemy, network, file I/O or clock
    models.py                 # pydantic: Evidence, SignalScore, AreaScore, SupplierScore, Run, ...
    signals.py                # signal catalog + thresholds + rubrics (below)
    scoring.py                # area/overall scores, drivers, renormalization
    master.py                 # Supplier, PurchaseOrder, SupplierOrder (typed master data)
    csv_signals.py            # S1, S2, S3, L3 Evidence and SupplierRef from master data
    snapshot.py               # evidence identity, Validation (verdict per rules_version), snapshot read-back
    keys.py                   # natural-grain key planning (build_jobs, GRAINS)
    reference.py              # ReferenceData models + reference_version
    sources.py                # source tiers
    brief.py                  # ranking table, brief rendering, engine-wins reconciliation
    policy/                   # evidence policy engine (docs/adr/0002)
      context.py              # EvidenceArgs, PolicyContext, Candidate (typed; no ADK state)
      rules.py                # one pure function per rule, stable id + version
      engine.py               # evaluate(), rules_version()
      text.py                 # dates, duty rates, quote anchoring, key names
  application/                # use cases; domain + ports only
    ports.py                  # Repository, UnitOfWork, EvidenceCollector, BriefWriter, SupplierSource, Clock
    assessments.py            # run_assessment (in process; queue comes in M2)
    resume.py  revalidate.py  replay.py  briefing.py
    runs.py                   # record_run, import_run (one unit of work each)
    master_data.py            # suppliers through the repository
  adapters/
    agents/adk/               # ADK agents, search isolation, grounding, record_evidence, AdkAgents
      models.py               # ManagedGemini + ModelRuntime (created per run, never global)
    persistence/sql/          # SQLAlchemy models, Alembic migrations, SqlRepository + SqlUnitOfWork
    persistence/memory/       # in-memory Repository + UnitOfWork (tests)
    persistence/files/        # run-file reader (import source)
    sources/csv/              # CsvSupplierSource
    sources/reference_files.py  # reference/*.yaml -> ReferenceData
    telemetry/call_stats.py   # per-run / per-key model-call counts
    clock.py                  # SystemClock
  interfaces/
    http/app.py               # FastAPI: /api/runs, /api/runs/{id}, /api/runs/{id}/suppliers/{sid}
    cli/main.py               # supplier-risk --live | --replay | --resume | --revalidate [--shadow]
    cli/db.py                 # supplier-risk db init | import-suppliers | import-run | seed
    adk_app/                  # adk web src/supplier_risk/interfaces/adk_app
      supplier_risk_copilot/agent.py  # root_agent
      coordinator.py  tools.py
reference/                    # aliases.yaml, lanes.yaml, source_tiers.yaml (validated at startup)
alembic.ini                   # alembic upgrade head / alembic check (URL from DATABASE_URL or -x url=...)
var/                          # local SQLite database (not committed)
data/suppliers.csv
runs/                         # the frozen sample run (seed source); runs live in the database
tests/                        # domain/ application/ adapters/ interfaces/ characterization/
  fixtures/                   # byte-for-byte snapshots of the sample run and prompts
dashboard/                    # Angular
docs/                         # design.md (v2 target), adr/, progress/, evidence-review.md
```

## ADK wiring
**Design note for README:** Gemini models before 3.0 can't combine the built-in `google_search` tool with function tools or sub-agent delegation in one agent. We isolate search in a dedicated `search_agent` exposed as `AgentTool(agent=search_agent)`. Gemini 3 lifts that limit, but we keep the pattern: it separates evidence-gathering from recording, and it works on any model.

- `root_agent` (coordinator, LlmAgent, MODEL_FAST): routes questions through `sub_agents=[schedule_agent, geo_tariff_agent, logistics_agent, reporting_agent]`. For "assess all suppliers" or "run a full review", it calls the `run_full_assessment` tool.
- `schedule_agent`: CSV tools only, no search. S1–S3 come from `domain/csv_signals.py`, so the agent only explains them.
- `geo_tariff_agent`: `AgentTool(search_agent)` + `record_evidence`. Records G1, G2, T1 and T2, each with a URL, a publish date and a quote of 25 words or fewer.
- `logistics_agent`: `AgentTool(search_agent)` + `record_evidence`. Records G3 and L2 (one run per lane) and L1. L3 comes from the CSV.
- `reporting_agent` (MODEL_REPORT): reads the scored run and writes the executive brief: the top 3 risks, why each matters, one mitigation and one owner role per risk, and a list of data gaps.
- Gather each signal once per key at its natural grain, not per supplier: G1 by `origin_country`; G2 by (`origin_country`, `item_category`); G3 and L2 by lane (origin country → destination country); T1 and T2 by (`hs_code`, `origin_country`, `destination_country`); L1 by `origin_port`. One agent run per key group may record several signals, and every supplier with that key gets the same record (2 Taiwanese suppliers means one G1 search for Taiwan).
- Rate limits: run at most 2 model calls concurrently, and retry on 429 or 503 with exponential backoff (3 tries).

## Signal catalog: 4 areas, 11 signals, explicit thresholds
Scores run 0–100; higher is riskier. For S1, S2 and S3, both ends of each range are inclusive (they're whole days or one-decimal percents). T1 is the exception: each band includes its upper bound and excludes its lower bound, so 5% → 20, 15% → 50 and 25% → 75.

**Numeric signals (from the CSV or a number in the evidence):**
| ID | Area | Signal | Thresholds → score |
|----|------|--------|--------------------|
| S1 | Schedule | Slip days = current_eta − promised_date | ≤0 → 0 · 1–7 → 30 · 8–21 → 60 · >21 → 90 |
| S2 | Schedule | Float days = required_on_site − current_eta | ≥30 → 0 · 14–29 → 25 · 0–13 → 60 · <0 → 95 |
| S3 | Schedule | On-time delivery rate, last 12 months | ≥95% → 0 · 85–94.9% → 35 · 70–84.9% → 65 · <70% → 90 |
| T1 | Tariff | Current tariff rate for HS code, origin → destination | 0% → 0 · >0 to ≤5% → 20 · >5 to ≤15% → 50 · >15 to ≤25% → 75 · >25% → 95 |
| L3 | Logistics | Qualified alternate supplier exists | yes → 0 · no → 80 |

**Categorical signals (from search):** the agent must pick one level from the enum `low | medium | high | severe` and cite the quote that justifies it. The engine maps the level to a score: low → 10, medium → 40, high → 70, severe → 90.
*Design note for README:* this is the one place an LLM makes a judgment. It's constrained to a 4-level enum and must cite evidence, and the number itself is still computed by the engine.

| ID | Area | Signal | Stale after |
|----|------|--------|-------------|
| G1 | Geopolitical | Origin-country political stability / unrest | 30 d |
| G2 | Geopolitical | Export-control or sanctions exposure for the item category | 90 d |
| G3 | Geopolitical | Conflict or chokepoint exposure on the route | 30 d |
| T2 | Tariff | Announced or pending tariff change with an effective date | 30 d |
| L1 | Logistics | Origin-port congestion or disruption | 14 d |
| L2 | Logistics | Shipping-lane disruption (reroutes, strikes) | 14 d |

T1 goes stale after 90 days. CSV signals never go stale. Staleness is measured against the run's `as_of` date, which is passed into the engine and never read from the clock inside `scoring.py`.

**Aggregation:** area score = mean of known signals. Overall = weighted mean over known areas (Schedule 0.35, Geopolitical 0.25, Tariff 0.15, Logistics 0.25), with weights renormalized when an area is INSUFFICIENT_DATA. Always report `coverage = known_signals / 11`. Each `SupplierScore` lists its top 3 drivers (signal, score, quote, source, date). Risk band: <30 Low · 30–59 Medium · 60–79 High · ≥80 Critical.

## Sample data: `data/suppliers.csv`
8 fictional suppliers (invented company names). Columns:
`supplier_id, supplier_name, item_category, hs_code, origin_country, origin_port, destination_site, destination_country, po_value_usd, promised_date, current_eta, required_on_site, otd_rate_12m, alternate_supplier_qualified`
- Origins: Taiwan (×2), Malaysia, Vietnam, Mexico, China, South Korea, Thailand
- Destinations: two fictional data-center sites, `DC-IA-01` (US) and `DC-HYD-01` (India)
- Dates relative to 2026-11-29
- 2 suppliers clearly high-risk on schedule, 1 with blank `current_eta` and `otd_rate_12m` (to demonstrate `needs_review`), and the rest moderate or low

## Tests that must pass
- A missing signal never lowers an area score; an all-missing area is `INSUFFICIENT_DATA` and sets `needs_review`.
- Stale evidence (including a null `evidence_date`) is excluded and flagged.
- Threshold boundaries for S1, S2, S3 and T1 (test the exact edge values).
- Overall-score weights renormalize when an area is missing.
- Replaying a saved run gives identical scores.

## Phases (each ends with a commit)
- **P1 Engine:** models, signals, csv_signals, scoring, CSV, tests green. No LLM. Print a ranked table for the 8 suppliers using CSV signals only (search signals missing), so the missing-data handling is visible.
- **P2 Agents:** ADK agents + tools; `adk web` runs a full assessment and saves `runs/<id>.json`; replay works. Save one good run as `runs/sample_<date>.json`.
- **P3 API + Angular:** FastAPI serves runs (falls back to the sample run); Angular shows a ranking table (score, band, coverage, needs-review badge), a drivers panel with source links and dates, the executive brief, and a run-history list.
- **P4 (optional):** Cloud Run deploy. README with a Mermaid architecture diagram, design decisions, a RiskWise credit, and screenshots.

## Conventions
- Never commit `.env` or keys. Keep `.env.example` current.
- Keep functions small and typed. Domain code has no network calls, file I/O or clock reads (mypy is strict there).
- Before committing: `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `alembic check`, `pytest` (CI runs all of them, with PostgreSQL). Change the schema only with a migration.
- After every phase: run `pytest`, update the README "Status" section, and commit with a clear message.
- Work one phase at a time. Don't start the next phase until I say so.
