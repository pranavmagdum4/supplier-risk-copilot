# Supplier Risk Copilot

**Multi-agent supplier risk assessment for data-center hardware, built on Google ADK and Gemini on Vertex AI.**
AI agents gather cited evidence from Google Search; a deterministic engine computes every score; an Angular dashboard turns it into a ranking and an executive brief.

![Dashboard: KPIs, top 3 risks and the supplier ranking](docs/screenshots/main-1440x900.png)

## Why this exists

Program teams building data centers depend on dozens of hardware suppliers across volatile regions. A supplier risk review means checking schedule slippage, geopolitics, tariffs and logistics by hand, then summarizing it all for leadership. That's slow, and it's hard to trace any conclusion back to its evidence.

**Origin.** I first built this as *Supplier Risk Advisor*, leading a 3-person team to the Top 5 of 200+ teams in Accenture's HyperProductivity AI Hackathon (M365 Copilot, Power Automate, Power Apps). It went live internally, and teams using it saw a 6-supplier risk review drop from about 2 hours to about 25 minutes. This repo is a personal rebuild **from scratch on Google Cloud**, re-architected for data-center hardware sourcing. The idea was inspired by [RiskWise](https://github.com/oh-qi-qi/azure-ai-agent-hackathon-2025); no code was copied.

## What it does

- **Ranks 8 suppliers** (GPU servers, optical transceivers, PDUs, cooling, HDDs, switches) across **4 risk areas and 11 signals**: schedule, geopolitical, tariff and logistics.
- **Gathers evidence with agents:** Google ADK agents search the web with Google Search grounding. Each record keeps its quote, source, publish date and source tier.
- **Scores deterministically:** a pure-Python engine applies explicit thresholds. The LLM never sets a number.
- **Briefs leadership:** the top 3 risks, why each matters, a mitigation and an owner, plus the data gaps.
- **Shows what it doesn't know:** missing or weak evidence lowers *coverage*; it never lowers *risk*.

## Try it in 2 minutes (no cloud credentials needed)

The dashboard and replay run on a committed sample run, so you don't need a Google Cloud account or a database server.

```bash
git clone https://github.com/pranavmagdum4/supplier-risk-copilot.git
cd supplier-risk-copilot
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"     # or: pip install -r requirements.txt (same, pinned)

scripts/dev.sh        # seeds a local SQLite database, then API on :8000 + dashboard on http://localhost:4200
```

Needs Python 3.12+ (developed on 3.14; CI tests 3.12 and 3.14) and Node.js 22.22+ or 24.15+ (Angular 22). On every start, `dev.sh` runs `supplier-risk db seed`: it creates `var/supplier_risk.db` if needed and loads the suppliers and the sample run (a no-op once they're there). The first run also installs the dashboard's npm packages. Click any supplier row to see its evidence.

## Architecture

```mermaid
flowchart LR
    CSV["data/suppliers.csv<br/>POs, ETAs, on-time rate"] --> WF
    WF["run_full_assessment<br/>deterministic workflow"] --> GT["geo_tariff_agent"]
    WF --> LG["logistics_agent"]
    GT -->|AgentTool| SA["search_agent<br/>Google Search grounding"]
    LG -->|AgentTool| SA
    GT -->|record_evidence → policy engine| EV[("Evidence<br/>quote · source · date · tier")]
    LG -->|record_evidence → policy engine| EV
    CSV --> ENG
    EV --> ENG["Deterministic engine<br/>11 signals · 4 areas"]
    ENG --> RP["reporting_agent<br/>executive brief"]
    ENG --> RUN[("runs/*.json")]
    RP --> RUN
    RUN --> API["FastAPI"] --> UI["Angular dashboard"]
    CO["ADK coordinator<br/>(adk web chat)"] -.->|triggers| WF
```

The code is a modular monolith with ports and adapters: a pure `domain` (scoring, key planning, the evidence policy engine), `application` use cases behind ports, and `adapters` / `interfaces` for ADK, files, CSV, FastAPI, the CLI and `adk web`. See [docs/design.md](docs/design.md) for the target architecture and [docs/adr/](docs/adr/) for the decisions.

Agents run on Gemini through Vertex AI: `gemini-3.1-flash-lite` for evidence and routing, and `gemini-3-flash-preview` for the brief, falling back to Flash-Lite.

## Design decisions

| Decision | Why |
|---|---|
| **LLMs gather evidence; the engine computes scores.** | Scores are reproducible and explainable. The one LLM judgment, a 4-level category for news signals, must cite a quote, and the engine maps it to a number. |
| **Missing never means low risk, and a known risk is never hidden.** | A signal with no evidence is excluded and lowers *coverage*. An area under 2/3 coverage isn't scored and flags the supplier for review, but its known high signals still appear as drivers. |
| **Weak sources can raise risk but never lower it.** | Sources are tiered (official / established press / other) from a domain table. A `low` level needs a tier 1–2 source. |
| **Values are quoted, and dates come from the source text.** | T1 tariff rates must appear verbatim in the quote, so the LLM does no arithmetic. Evidence dates must be written in the source. No date means stale, never "today". |
| **Citations come from grounding metadata, not model text.** | Search results are tagged with source IDs; agents cite the ID, and the URL is looked up from Google's grounding chunks. A typed-in URL is marked unverified. |
| **Evidence is gathered where the fact lives.** | Political stability is keyed by country, tariffs by HS code + lane, port congestion by port. Suppliers that share a fact share one record and can't get contradictory answers. |
| **Orchestration is plain Python, not an LLM planner.** | The workflow decides which agent runs for which key, at most 2 at a time, with 429 backoff and resume. Agents only do bounded evidence tasks. |
| **When the rules change, saved evidence gets re-checked.** | Every evidence rule is a pure function with a stable id and version, and `rules_version` hashes them with the reference data. `--revalidate` re-runs today's rules over saved evidence without calling Gemini. In the sample run, it rejected 4 records that older rules had let through. |
| **Search is isolated in its own agent.** | Before Gemini 3, the built-in `google_search` tool couldn't be combined with other tools in one agent. Gemini 3 lifts that limit, but a dedicated search agent behind `AgentTool` still keeps searching separate from recording. |

## The sample run

`runs/sample_2026-11-30.json` is a frozen live run: **39 agent runs, 28 evidence records, 4 rejected on revalidation, 100% source-linked.** `supplier-risk db seed` imports it into the database (the file is the seed source and is never written), and it replays to identical scores without calling Gemini:

```bash
.venv/bin/supplier-risk db seed                       # once (dev.sh does this)
.venv/bin/supplier-risk --replay sample_2026-11-30
.venv/bin/supplier-risk --revalidate sample_2026-11-30 --shadow   # what today's rules would change; records nothing
```

The Tariff area scored for no supplier in this run. Tariff pages rarely state a publish date, and search rarely surfaces official tariff sources, so the rules rejected or aged out what the agent found. That's deliberate: an empty column beats a confident-looking number nobody can defend. The fix (official tariff data) is on the roadmap. A record-by-record review of debatable evidence is in [docs/evidence-review.md](docs/evidence-review.md).

![Supplier detail: area scores, cited drivers, and rejected, stale and missing signals](docs/screenshots/drawer-sup-001.png)

Full page, including data gaps and run history: [main-full.png](docs/screenshots/main-full.png)

## Run a live assessment (needs Google Cloud)

1. Create a GCP project with billing, then enable Vertex AI: `gcloud services enable aiplatform.googleapis.com`
2. Authenticate: `gcloud auth application-default login`
3. `cp .env.example .env` and set `GOOGLE_CLOUD_PROJECT`. Keep `GOOGLE_CLOUD_LOCATION=global`, since the configured Gemini 3 models are served there.
4. Check model access: `.venv/bin/python scripts/check_gemini.py`

```bash
.venv/bin/supplier-risk --live --supplier SUP-002   # one supplier (~1–2 min)
.venv/bin/supplier-risk --live                      # all 8 (~15 min)
.venv/bin/supplier-risk --resume <run_id>           # retry failed keys only, as a new run (--in-place to replace it)
.venv/bin/supplier-risk --revalidate <run_id>       # judge evidence under today's rules; records validations only
.venv/bin/adk web --port 8080 src/supplier_risk/interfaces/adk_app   # chat with the coordinator agent
```

`supplier-risk` is the installed console script; `python -m supplier_risk.interfaces.cli` is the same CLI. Every command reads and writes the database at `DATABASE_URL` (default `sqlite:///var/supplier_risk.db`; PostgreSQL in production, e.g. `postgresql+psycopg://user:pass@host/db`). `supplier-risk db init | import-suppliers | import-run <file.json> | seed` manage it; importing the same run twice changes nothing.

**What is stored** ([ADR 0003](docs/adr/0003-relational-store-immutable-evidence.md)): evidence is append-only (database triggers reject updates and deletes), verdicts are separate validation rows per rules version, and each run is a snapshot of the evidence it scored, read under the rules it was scored with. Revalidation adds validations and never changes evidence or runs.

## Tests

```bash
.venv/bin/python -m pytest                     # 352 tests: domain, use cases, adapters, interfaces, snapshots
TEST_POSTGRES_URL=postgresql+psycopg://... .venv/bin/python -m pytest   # also on PostgreSQL (else 16 skip)
.venv/bin/alembic check                        # the models have no migration pending
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/mypy                                 # strict for src/supplier_risk/domain
.venv/bin/lint-imports                         # the layering rule: domain <- application <- adapters/interfaces
cd dashboard && npx ng test --watch=false      # dashboard unit tests
```

None of the tests call Gemini: a fixture fails any live model call, and agent workflows run through the real ADK Runner with scripted fake models. Characterization tests pin the sample run's replay, revalidation, API payloads, CLI output and every agent prompt byte for byte (`tests/fixtures/`); since M1 they read the sample from a seeded database. The repository contract runs on an in-memory store, SQLite and PostgreSQL. GitHub Actions runs all of the above, with a PostgreSQL service and migration checks, on every push and pull request.

## Project structure

```
src/supplier_risk/
  domain/          pure: models, signal catalog and thresholds, scoring, key planning,
                   evidence policy engine (policy/), brief rendering. No I/O, no frameworks.
  application/     use cases (run, resume, revalidate, replay, brief, store/import runs) and ports.py
                   (Repository, UnitOfWork, EvidenceCollector, ...)
  adapters/        ADK agents and record_evidence (agents/adk); persistence: sql/ (SQLAlchemy models,
                   Alembic migrations, repository), memory/ (tests), files/ (run-file import);
                   CSV and YAML sources, call telemetry, clock
  interfaces/      FastAPI (http), CLI incl. `db` commands (cli), adk web app (adk_app)
  config.py        model names, rate limits, paths, DATABASE_URL
reference/         lane routes, country/item/port aliases, source tiers (YAML, validated at startup)
data/suppliers.csv 8 fictional suppliers
runs/              the frozen sample run (seed source for the database)
var/               the local SQLite database (created by `supplier-risk db seed`, not committed)
tests/             domain/, application/, adapters/, interfaces/, characterization/ (+ fixtures/)
dashboard/         Angular 22 + Angular Material (standalone components, signals)
docs/              design.md (v2 system design), adr/, evidence-review.md
scripts/           dev.sh, rank.py, check_gemini.py, gen_requirements.py, screenshot.mjs
CLAUDE.md          the build spec
```

## Status

v1 (engine → agents → API and dashboard) is complete. v2 follows [docs/design.md](docs/design.md) in milestones: **M0 (restructure into a modular monolith) and M1 (persistence: SQLite/PostgreSQL, immutable evidence, versioned validations, run snapshots) are done**; M2 (async runs on a task queue, with the evidence cache) is next.

## Known limitations

- **Search rarely finds official sources.** 27 of 28 sample records are tier 3, so `low` is effectively unreachable from search. Search signals can raise risk, but in practice never lower it.
- **Legal and tariff pages rarely state publish dates**, so G2 and T1 evidence often ends up stale, and Tariff is rarely scored.
- **Quotes come from Google's grounded search summary, not the page text.** They're close to the source but not guaranteed verbatim.
- **T1 is the quoted customs duty, not a landed cost.** VAT and GST are excluded, and duties levied on other duties aren't modelled.
- **Relevance checks are lexical.** A quote must name its key (country, port, HS code, or a place on the lane's route). That doesn't prove the evidence is material; the level rubric in `src/supplier_risk/domain/signals.py` still relies on the agent.
- **The source tier list is hand-curated** (`reference/source_tiers.yaml`), and source URLs are Vertex redirect links that may expire.

## Roadmap

- **Official data sources:** tariffs from customs portals (USITC HTS, India CBIC) and port congestion from port-authority or AIS feeds. This gives tier-1, dated sources, so `low` becomes reachable and Tariff gets scored.
- **Page-text verification:** fetch each cited page and confirm the quote, date and value appear on it.
- **Cloud Run deployment** of the API and dashboard, plus scheduled weekly runs.
- **Keep partial state on failed runs**, so their searches are logged rather than lost.

## How this was built

A spec-driven build in phases (engine → agents → API and dashboard), with Claude Code as the implementation partner. [`CLAUDE.md`](CLAUDE.md) is the spec. Each phase ended with tests and a commit, and every live run's evidence was reviewed by hand before moving on. Several of the design decisions above came from that review: cases where the automated checks passed but the evidence was wrong, such as LLM-calculated tariff rates, invented dates, and quotes about chokepoints that aren't on the route.
