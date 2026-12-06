# Supplier Risk Copilot: system design (v2)

| | |
|---|---|
| **Author** | Pranav Magdum |
| **Status** | v1 (prototype) is implemented. v2 is built in milestones M0–M5 (section 17): M0 (restructure) and M1 (persistence) are done; M2 (async runs) is next |
| **Last updated** | 2026-12-05 |

> **How to read this doc.** Section 3 is the most important. Every v2 component exists because v1 hit a concrete failure while running it. The design is a **modular monolith on serverless GCP**, sized for about 200 suppliers. Section 15 shows what changes at 10× and 100×, and section 14 explains what we deliberately didn't build.

---

## 1. Context

Data-center build programs depend on hardware suppliers (GPU servers, optics, power, cooling, storage) spread across volatile regions. A supplier risk review combines **internal data** (purchase orders, ETAs, on-time history, alternate-supplier status) with **external signals** (geopolitics, export controls, tariffs, port and lane disruption) and produces a ranked list plus an executive brief.

v1 proved the core idea: LLM agents gather **cited evidence**, a **deterministic engine** scores it, and an Angular dashboard presents it. v1 is a batch CLI that writes one JSON file per run. This doc turns it into a service that can run on a schedule, survive failures, be audited, and be evaluated.

## 2. Goals and non-goals

**Goals**
1. **Trustworthy scores.** Every number traces back to a quoted, dated, tiered source, or to an internal record. LLMs never set scores.
2. **Reliable runs.** A run survives quota errors, crashes and redeploys, and resumes without redoing finished work.
3. **Auditability.** For any past run you can answer: what did we know, from which source, under which rule version, and why was a record rejected?
4. **Cost efficiency.** Evidence is reused while it's fresh; only stale keys are searched again.
5. **Measurable quality.** Changes to prompts, models and rules are gated by an offline eval set.
6. **Low operational cost.** Serverless, scales to zero, one deployable unit.

**Non-goals (v2)**
- Real-time streaming risk (weekly or on-demand runs are enough for procurement cadence).
- Multi-tenant SaaS (single organization; a tenant column is reserved, section 15).
- Autonomous mitigation (the system recommends; humans decide and act).
- Microservices or Kubernetes (section 14).

## 3. Lessons from v1, turned into requirements

| # | What happened in v1 | Root cause | v2 requirement |
|---|---|---|---|
| L1 | 15 of 39 key runs failed with 429s on the first full run | Rate limiting via an in-process semaphore; no shared limit or durable retry | Rate-limited, durable task queue; retries owned by the queue |
| L2 | Runs that hit the call cap lost all their state ("0 searches logged") | Agent session state lived only in memory | Each task persists its partial state and status before exiting |
| L3 | Records accepted under old rules survived rule changes | Evidence validity was a property of the run file, not of a rule version | Evidence is immutable; validation results are stored per `rules_version`; revalidation is a first-class operation |
| L4 | Every run re-searched all 39 keys | Evidence belonged to a run, not to a key | Evidence is keyed by *(signal, key)* and reused across runs while fresh (TTL = stale window) |
| L5 | The model invented a tariff rate (43.96%) and "today" dates | Free-form LLM output trusted too far | Values and dates must be anchored in the source text; enforced by a pure policy engine |
| L6 | The automated gate passed records a human then rejected (off-route chokepoints) | No labelled data to measure the rules against | Golden eval set built from human reviews; CI regression gate |
| L7 | The only way to start a run was a 15-minute CLI process | No job model | `POST /v1/assessments` returns at once; progress streams to the UI |
| L8 | Validation logic lived inside an ADK tool and read ADK session state | Domain policy coupled to the agent framework | Policy is a pure domain module; ADK is one adapter |
| L9 | Billing and model-access errors came and went on a trial account | External dependency behaves inconsistently | Error classification (transient vs permanent), model fallback, a health check endpoint |

## 4. Requirements

**Functional**
- Import suppliers and purchase orders (CSV now; ERP connector in M5).
- Start an assessment for all or some suppliers, manually or on a schedule; watch its progress.
- Collect evidence for each *(signal, key)*, reusing fresh evidence.
- Score, rank and brief deterministically; replay any past run exactly.
- Revalidate evidence when rules change (dry-run "shadow" mode first).
- Browse a supplier's drivers, evidence history per key, and rejected, stale and missing signals.

**Non-functional (targets for the v2 scale of 200 suppliers)**

| Property | Target |
|---|---|
| Run duration, cold cache (all keys searched) | p95 ≤ 30 min |
| Run duration, warm cache (weekly run) | p95 ≤ 10 min |
| Run success | ≥ 99% of runs reach COMPLETED or PARTIAL; no run lost |
| Reproducibility | Replaying a run gives byte-identical scores |
| Dashboard API latency | p95 ≤ 300 ms on reads |
| Evidence traceability | 100% of scored search evidence has a source URL from grounding metadata |
| Cost | Tracked per run (tokens, model calls); a budget alert at the project level |

**Capacity estimate at 200 suppliers**
- Keys per run, by grain: ~40 countries (G1), ~120 country × item (G2), ~150 HS × lane (T1/T2), ~60 lanes (G3/L2), ~50 ports (L1) ≈ **420 key tasks**.
- About 10 model calls per task (v1 measured 9.8) ≈ **4,200 calls** on a cold run. With TTL reuse, a weekly run refreshes roughly 30–40% of keys ≈ **1,500 calls**.
- Storage is tiny: about 3 KB per evidence record × 400 keys × 52 weeks ≈ 60 MB/year. **The bottleneck is model quota, not compute or storage**, and that drives the design: queue-level rate limiting plus caching.

## 5. Architecture overview

```mermaid
flowchart LR
    subgraph Users
        U["Program / procurement users"]
    end
    subgraph GCP["Google Cloud (one project per environment)"]
        IAP["Identity-Aware Proxy"]
        WEB["Angular SPA<br/>(Cloud Run, static)"]
        API["api service<br/>(Cloud Run · FastAPI)"]
        SCH["Cloud Scheduler<br/>weekly run"]
        Q["Cloud Tasks queue<br/>rate-limited, retries"]
        WK["worker service<br/>(Cloud Run · ADK agents)"]
        DB[("Cloud SQL<br/>PostgreSQL")]
        VX["Vertex AI<br/>Gemini + Search grounding"]
        OBS["Cloud Logging · Trace · Monitoring"]
    end
    U --> IAP --> WEB
    IAP --> API
    SCH -->|POST /v1/assessments| API
    API -->|enqueue 1 task per key| Q
    Q -->|POST /internal/tasks| WK
    WK --> VX
    API --> DB
    WK --> DB
    API -.-> OBS
    WK -.-> OBS
```

**One codebase, two Cloud Run services.** `api` (user-facing, low latency) and `worker` (long-running agent tasks, different concurrency and timeout settings) are built from the **same image** with different entrypoints. That keeps the separation of a scaling boundary without the cost of separately versioned services.

## 6. Code structure: a modular monolith with ports and adapters

```
src/supplier_risk/
  domain/                  # pure Python: no I/O, no framework imports
    models.py              # Supplier, EvidenceKey, Evidence, Validation, SignalScore, Run...
    signals.py             # signal catalog, thresholds, rubrics
    keys.py                # natural-grain key planning (signal → key)
    policy/                # evidence rules: one rule = one function with id + version
      rules.py  engine.py  text.py
    scoring.py             # area/overall scores, drivers, renormalisation
  application/             # use cases; depends on domain + ports only
    ports.py               # Protocols: Repository, TaskQueue, EvidenceCollector, Clock, SupplierSource
    assessments.py         # start run, plan keys, cache lookup, enqueue
    collect_task.py        # handle one key task (idempotent)
    finalize.py            # score + brief when all tasks are terminal
    revalidate.py          # re-evaluate evidence under a rules version (shadow or enforce)
  adapters/
    agents/adk/            # ADK agents, search isolation, grounding capture → EvidenceCollector
    persistence/sql/       # SQLAlchemy models + Alembic migrations (SQLite locally, Postgres in cloud)
    queue/                 # InProcessQueue (local) · CloudTasksQueue (cloud)
    sources/               # CsvSupplierSource · SapODataSupplierSource (M5)
    telemetry/             # OpenTelemetry setup, cost accounting
  interfaces/
    http/                  # FastAPI: /v1 public API, /internal task handler
    cli/                   # run, replay, revalidate, eval
    adk_app/               # adk web entrypoint (chat over the same use cases)
reference/                 # versioned YAML: lanes & routes, country aliases, source tiers
evals/                     # golden set + harness
infra/terraform/           # all GCP resources
dashboard/                 # Angular
```

**Dependency rule:** `domain` ← `application` ← `adapters` / `interfaces`. Domain code never imports ADK, FastAPI or SQLAlchemy. This rule is enforced in CI with `import-linter`.

**Why this shape?** v1's hardest bugs were policy bugs (L3, L5, L8). Isolating the policy as pure functions makes it testable without agents, re-runnable over history, and versionable. Ports let the same use case run locally (SQLite + in-process queue, no cloud) and in production (Postgres + Cloud Tasks).

**Reference data moves out of code.** Lane routes, country aliases and source tiers become versioned YAML, validated by pydantic at startup. Each run records the `reference_version` it used.

## 7. Data model

```mermaid
erDiagram
    SUPPLIER ||--o{ PURCHASE_ORDER : has
    ASSESSMENT_RUN ||--o{ RUN_TASK : "fans out to"
    ASSESSMENT_RUN ||--o{ SUPPLIER_SCORE : produces
    ASSESSMENT_RUN ||--o{ RUN_EVIDENCE : "snapshots"
    EVIDENCE_KEY ||--o{ EVIDENCE : "collected for"
    EVIDENCE ||--o{ EVIDENCE_VALIDATION : "judged by"
    RUN_TASK }o--|| EVIDENCE_KEY : "targets"
    RUN_EVIDENCE }o--|| EVIDENCE : references
    ASSESSMENT_RUN ||--o| BRIEF : has
```

| Table | Key columns | Notes |
|---|---|---|
| `supplier` | id, name, item_category, hs_code, origin_country, origin_port, alternate_qualified | Master data, imported via `SupplierSource` |
| `purchase_order` | id, supplier_id, destination_site, promised_date, current_eta, required_on_site, value_usd | Schedule signals come from here |
| `evidence_key` | id, signal_group, grain, key_hash, key_json | e.g. `country|Taiwan`; unique on (grain, key_hash) |
| `evidence` | id, key_id, signal_id, level/value, quote, source_url, source_domain, source_tier, evidence_date, date_basis, effective_date, collected_at, model, prompt_version | **Immutable**, append-only |
| `evidence_validation` | evidence_id, rules_version, status (accepted / rejected / warning), reasons[] | One row per (evidence, rules_version). Revalidation adds rows; it never edits evidence |
| `assessment_run` | id, status, as_of, trigger, rules_version, reference_version, scope, created_by, stats_json | State machine (section 8) |
| `run_task` | id, run_id, key_id, status, attempts, idempotency_key, partial_state_json, error_class, calls, tokens | `idempotency_key = run_id:key_id` |
| `run_evidence` | run_id, evidence_id | **The snapshot:** the exact evidence set used to score this run, which makes replay exact |
| `supplier_score` | run_id, supplier_id, overall, band, coverage, areas_json, drivers_json | Derived; can always be recomputed from the snapshot |
| `brief` | run_id, model, narrative_json, engine_checks_json | Narrative plus the engine-checked facts it was allowed to state |

**Key decisions**
- **Evidence belongs to a key, not a run (L4).** A run *references* evidence. Two runs in the same week share Taiwan's G1 record instead of searching twice.
- **Immutability plus versioned validation (L3).** "Was this record accepted?" depends on `rules_version`. Old runs remain explainable under the rules they used, and new rules can be tried in shadow mode without rewriting history.
- **Postgres over Firestore:** the access patterns are relational (runs ↔ evidence ↔ keys ↔ suppliers), integrity constraints matter (uniqueness on keys and idempotency keys), and the volume is small. SQLite with the same SQLAlchemy models keeps local setup at zero.

## 8. Run lifecycle

```mermaid
stateDiagram-v2
    [*] --> PLANNED: POST /v1/assessments
    PLANNED --> COLLECTING: keys planned, fresh evidence reused, tasks enqueued
    COLLECTING --> SCORING: all tasks terminal
    SCORING --> BRIEFING: scores written
    BRIEFING --> COMPLETED: brief ok
    BRIEFING --> COMPLETED_NO_BRIEF: brief failed (engine drivers shown instead)
    SCORING --> PARTIAL: some tasks failed permanently (scored with gaps)
    COLLECTING --> CANCELLED: user cancels
    PLANNED --> FAILED: planning error
```

```mermaid
sequenceDiagram
    participant UI as Angular
    participant API as api (FastAPI)
    participant DB as Postgres
    participant Q as Cloud Tasks
    participant W as worker
    participant G as Gemini (Vertex AI)
    UI->>API: POST /v1/assessments (Idempotency-Key)
    API->>DB: insert run (PLANNED); plan keys
    API->>DB: link fresh evidence (cache hits) to run
    API->>Q: enqueue task per stale/missing key (name = run_id:key_id)
    API-->>UI: 202 Accepted {run_id}
    UI->>API: GET /v1/assessments/{id}/events (SSE)
    Q->>W: POST /internal/tasks/collect
    W->>DB: load task; if terminal → 200 (idempotent)
    W->>G: evidence agent (search agent via AgentTool)
    W->>DB: insert evidence + validation; task DONE
    W->>DB: if last terminal task → mark run SCORING (single atomic UPDATE)
    W->>W: finalize: score → brief → COMPLETED
    API-->>UI: progress events → final state
```

**Idempotency and exactly-once effects**
- Tasks are **named** `run_id:key_id`, so Cloud Tasks drops duplicate enqueues.
- The worker treats redelivery as normal. If the task row is already terminal, it returns 200 without doing anything.
- Evidence inserts carry `(task_id, signal_id)` uniqueness, so a retried task can't double-write.
- **Finalizer election:** whichever worker's update flips `COLLECTING → SCORING` (`UPDATE ... WHERE status='COLLECTING' AND pending_tasks=0 RETURNING id`) runs finalization. Exactly one worker wins, with no distributed lock.
- `POST /v1/assessments` accepts an `Idempotency-Key` header, so a double-click or a scheduler retry doesn't create two runs.

## 9. Evidence collection

1. **Planning:** each supplier is expanded into its *(signal group, grain, key)* tuples. Duplicate keys collapse, so suppliers that share a fact share one task.
2. **Cache lookup:** for each key, reuse the newest evidence whose validation under the **current** `rules_version` is accepted and that isn't past its stale window. Only the remaining keys become tasks. Each run records hits and misses.
3. **Rate limiting lives in the queue (L1).** The Cloud Tasks queue has `max_dispatches_per_second` and `max_concurrent_dispatches` tuned to the Gemini quota, plus a retry config with exponential backoff. The worker has no global semaphore; the queue is the single throttle, whatever the number of instances.
4. **Error classes (L9):** `TRANSIENT` (429, 503, the billing-flap 403) returns 5xx so the queue retries. `BUDGET` (call or token cap) and `PERMANENT` (validation impossible, bad key) return 200, mark the task FAILED with a reason, and persist partial state (L2).
5. **Per-task budgets:** at most N model calls and T tokens, and at most 2 searches per signal. A budget exceeded is a recorded outcome, not a crash.
6. **Search isolation:** the `google_search` tool runs in a dedicated agent behind `AgentTool`. A callback captures grounding chunks (URL, title, domain) into task state, and agents cite `src-…` IDs that resolve against that captured set.

## 10. Evidence policy engine

- **One rule = one pure function:** `rule(evidence, context) -> Pass | Reject(reason) | Warn(reason)`, with a stable `id` (e.g. `T1_VALUE_IN_QUOTE`) and a version.
- **`rules_version`** = a hash of the rule set plus the reference data. It's stored on every validation row and run.
- **The current rules include:** source must come from grounding; quote anchored to one grounded line; key named in that line (lanes: on-route places only); date present in the source text; T1 value present in the quote; no quote reused across signals; `low` requires a tier 1–2 source and normal-conditions wording; level/severity phrase mismatch → warning.
- **Shadow mode:** `revalidate --shadow` evaluates a new rule set over historical evidence and reports the diff (newly rejected or accepted, score deltas per supplier) **without enforcing it**. A rule change gets merged with its blast radius known.
- **Prompt-injection posture:** web text is untrusted input. Agents have exactly one side-effecting tool (`record_evidence`), its arguments pass the policy engine, and nothing a page says can trigger another action. Briefs can only state engine-checked facts; free text that contradicts the engine is replaced (as in v1).

## 11. LLM layer

| Concern | Design |
|---|---|
| Model routing | `fast` (Flash-Lite: evidence, routing) and `report` (Flash: brief), defined in config, with fallback from `report` to `fast` |
| Versioning | `prompt_version` and `model` stored on every evidence record and brief, so quality changes can be attributed |
| Structured output | Evidence is recorded only through typed tool arguments; the brief uses a response schema |
| Cost accounting | Tokens and calls per task, rolled up per run, and exported as metrics |
| Health | `/internal/health/models` runs one cheap call per configured model (from v1's `check_gemini.py`) |

## 12. Evaluation (L6)

- **Golden set** (`evals/golden/*.jsonl`): labelled evidence judgments, seeded from the v1 hand review (`docs/evidence-review.md`), each labelled *accept / reject / correct level*. The target is 150 or more items across all 9 search signals.
- **Offline evals (CI, no network):** replay recorded agent outputs through the policy engine. Report per-rule precision and recall, level agreement with labels, and the false-accept rate. **The CI gate:** the false-accept rate can't rise, and accepted-evidence recall can't drop by more than 2 points.
- **Online evals (nightly, live, on a small key sample):** coverage, tier mix, rejection rate per rule, cost per key. Drift alerts when these move.
- **Why this matters:** "the gate passed but a human rejected it" (L6) becomes a test case instead of a one-off fix.

## 13. API, frontend and platform

**API (`/v1`, JSON, errors as RFC 7807 problem details, cursor pagination)**

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/assessments` | Start a run (scope, as_of). Idempotency-Key header. Returns 202 |
| GET | `/v1/assessments`, `/v1/assessments/{id}` | List runs / get one run with status and stats |
| GET | `/v1/assessments/{id}/events` | SSE progress stream (task counts, state changes) |
| POST | `/v1/assessments/{id}:cancel` | Cancel |
| GET | `/v1/assessments/{id}/suppliers/{sid}` | Supplier detail: areas, drivers, evidence, gaps |
| GET | `/v1/evidence-keys/{id}/history` | A key's evidence over time |
| POST | `/v1/revalidations` | Shadow or enforce a rules version; returns the diff |
| POST | `/v1/suppliers:import` | CSV upload (later: ERP sync) |
| POST | `/internal/tasks/collect` | Cloud Tasks target (OIDC-authenticated, not public) |

Display labels such as "Float −5 days" are computed **server-side**, so the UI doesn't have to understand evidence internals.

**Frontend:** a "Run assessment" button with live progress (SSE), an evidence history view per key, a shadow-revalidation diff view, and an Ops page (run durations, cost, rejection rates).

**Observability:** OpenTelemetry traces `run → task → agent → model call` exported to Cloud Trace (ADK emits OTel spans). Structured JSON logs carry `run_id`, `task_id` and `key`. Metrics: run success rate, run duration, tasks by outcome, rejection rate per rule, cache hit rate, tokens and cost per run.

**SLOs and alerts:** run success ≥ 99% per 28 days; p95 warm-run duration ≤ 10 min; alert when cache hit rate drops below 40% on weekly runs (a sign of rule or TTL regressions) or when the 429 rate stays above 20% for 15 minutes.

**Security:** IAP in front of the API and UI (Google identities); roles viewer / analyst (start runs) / admin (rules and imports); a separate service account per service with least privilege (worker: Vertex AI user, Cloud SQL client; api: Cloud SQL client, Cloud Tasks enqueuer); no API keys (ADC / workload identity); Cloud Tasks → worker over OIDC; audit fields on runs and revalidations.

**Delivery:** one Docker image, Terraform for every resource (`infra/terraform`), and two environments (dev, prod). GitHub Actions CI runs ruff, mypy, import-linter, pytest, the offline evals, and Angular lint, test and build. CD builds to Artifact Registry and deploys to Cloud Run, migrating with Alembic first and rolling out with a traffic split.

## 14. Alternatives considered

| Option | Decision | Why |
|---|---|---|
| Microservices (separate agent, scoring and API services) | ❌ | One team, one domain, about 400 tasks a week. Extra services add network failure modes and versioning cost with no scaling benefit; the api/worker split already covers the one real scaling difference |
| Kubernetes (GKE) | ❌ | Cloud Run gives autoscaling, scale-to-zero and revisions without cluster operations |
| Pub/Sub instead of Cloud Tasks | ❌ | Need per-queue **rate limiting**, named-task dedupe and per-task retry policy; Cloud Tasks has all three built in |
| Cloud Workflows for fan-out | Considered | Good for fixed step graphs; dynamic fan-out of about 400 keys, tuned to a model quota, fits a rate-limited queue better |
| Vertex AI Agent Engine as the agent runtime | Considered | Strong for hosted conversational agents with managed sessions. Our agents are bounded, single-shot tasks inside a deterministic workflow, and we need control over retries, budgets and persistence. Revisit for the chat interface |
| LLM planner deciding which agents to run | ❌ | Non-deterministic cost and coverage; the plan is a pure function of the supplier list |
| Firestore | ❌ | Relational joins and uniqueness constraints dominate the access patterns (section 7) |
| Vector DB / RAG over evidence | Not now | No retrieval problem yet; evidence is looked up by exact key |

## 15. Scaling path

| Scale | What changes |
|---|---|
| **1× (200 suppliers)** | As designed |
| **10× (2,000 suppliers, ~2,500 keys)** | Raise the Gemini quota or add provisioned throughput; split queues by signal group, each with its own rate; Cloud SQL read replica for the dashboard; materialized supplier-score views |
| **100× (multiple business units)** | `tenant_id` on every table plus row-level security; per-tenant queues and budgets; evidence for public keys (country, lane) shared **across tenants**, which multiplies cache hits; move from the weekly batch to event-driven refresh (e.g. a port-disruption alert re-runs only the affected keys) |

## 16. Failure modes

| Failure | Detection | Handling |
|---|---|---|
| Gemini 429 or quota exhaustion | Task 5xx rate; 429 metric | Queue backoff; a sustained rate triggers an alert; the run continues and ends PARTIAL if retries run out |
| Worker crash mid-task | Task redelivered | Idempotent handler; partial state persisted at every step |
| Model unavailable or retired (v1 hit this with 2.5 Flash) | Health check; 404 error class | Fall back to another model; a config-only switch |
| Search returns irrelevant or low-tier sources | Rejection rate per rule; tier mix | Recorded as missing (never low); visible as coverage gaps |
| Bad rule change | Shadow diff before enforcing | Reviewed diff; rules version rollback |
| Duplicate run start | Idempotency-Key | Same run_id returned |
| DB unavailable | Health check; API 503 | Tasks retry via the queue; no lost work |

## 17. Milestones

| M | Scope | Exit criteria |
|---|---|---|
| **M0** Restructure | src layout, domain/application/adapters split, policy engine extracted from the ADK tool, YAML reference data, pyproject, ruff, mypy, import-linter, GitHub Actions CI | All existing tests green; **sample replay byte-identical** (the safety net for the refactor) |
| **M1** Persistence | SQLAlchemy + Alembic, immutable evidence and versioned validations, sample run imported, API reads the DB | Replay from DB matches the JSON replay; revalidation writes validation rows only |
| **M2** Async runs | Run state machine, TaskQueue port (in-process + Cloud Tasks), idempotent task handler, finalizer election, evidence cache, `/v1` API, SSE, UI run button and progress | Kill the worker mid-run → the run still completes; a second run within the TTL makes 0 calls for fresh keys |
| **M3** Quality & ops | Golden set and eval harness in CI, shadow revalidation, OTel tracing, cost metrics, Ops page | The CI eval gate is active; a trace shows run → task → model call |
| **M4** Cloud | Docker, Terraform, Cloud Run api + worker, Cloud SQL, Cloud Tasks, Scheduler, IAP, CD | Weekly scheduled run completes in prod; dashboard behind IAP |
| **M5** Integrations | `SupplierSource` ERP adapter (SAP S/4HANA OData, against a mock), an official tariff adapter (e.g. USITC HTS) as a tier-1 T1 source | Tariff area scored from official data; supplier import from the OData mock |

## 18. Open questions

1. Should the evidence TTL be the stale window itself, or shorter, so refreshes come before records go stale?
2. Do weekly runs need a "materiality" filter, so a change triggers a brief update only when a band changes?
3. How should human overrides (an analyst marking a record wrong) feed into the golden set, and should they override scoring immediately?
