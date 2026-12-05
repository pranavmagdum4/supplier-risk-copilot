# ADR 0001: Modular monolith with ports and adapters

- **Status:** Accepted (M0, 2026-12-06)
- **Context source:** [docs/design.md](../design.md) sections 3, 6 and 14

## Context

v1 had three top-level packages: `engine/` (pure scoring), `supplier_risk_copilot/` (agents, tools, the workflow, the CLI, the brief) and `api/`. The boundaries were conventions only, and several of v1's failures came from crossing them:

- Evidence validation lived inside the ADK `record_evidence` tool and read ADK session state (lesson L8). Revalidating saved evidence meant faking that state.
- `workflow.py` mixed orchestration, the ADK Runner, state keys, the brief and revalidation in one 500-line module.
- Rate limiting and call counting used a process-wide semaphore and counters in `llm.py` (lesson L1).
- Lane routes, aliases and source tiers were Python constants in `config.py`.

The next milestones swap infrastructure under unchanged logic: JSON files become SQL (M1), in-process execution becomes a Cloud Tasks queue (M2), and the CSV becomes an ERP adapter (M5). That only stays cheap if the logic doesn't know which infrastructure it runs on.

## Decision

One package, `src/supplier_risk/`, in four layers with one dependency rule: `domain` ← `application` ← `adapters` / `interfaces`.

- **domain/**: pure Python with no I/O, no clock and no frameworks: models, signal catalog, scoring, key planning, the evidence policy engine and brief rendering.
- **application/**: use cases (run, resume, revalidate, replay, brief) that depend only on the domain and on `ports.py` (Protocols: `Repository`, `EvidenceCollector`, `BriefWriter`, `SupplierSource`, `Clock`).
- **adapters/**: implementations of the ports: ADK agents (`AdkAgents`), JSON run files, the CSV and YAML sources, call telemetry and the system clock.
- **interfaces/**: entry points that compose adapters and call use cases: FastAPI, the CLI and the `adk web` app.

The rule is enforced in CI by import-linter: the domain imports nothing from the outer layers or from `google`, `fastapi`, `sqlalchemy`, `yaml` or `dotenv`; the application imports no adapters, interfaces or frameworks; adapters never import interfaces. Model-call resources (`ModelRuntime`) are created per run and passed explicitly. Reference data moved to validated YAML.

It stays one deployable. design.md's `api` and `worker` services will be two entrypoints of the same image.

## Consequences

- Rules, scoring and key planning are tested without ADK. Revalidation calls the same policy engine as the live tool, with no fake session state.
- M1 adds a SQL `Repository` and M2 a `TaskQueue` port. Neither touches the domain.
- An architectural violation fails CI instead of surfacing in review.
- Costs: more modules and some plumbing (agent factories take a runtime; interfaces compose adapters). Supplier rows are still CSV-shaped dicts (`Row`) inside the domain; a typed `Supplier` model is deferred to M1, when the data model changes anyway.
- The `Repository` port still carries file-era methods (`location`, read-side `get`/`readable`). M1 should revisit it rather than map SQL onto file semantics.

## Alternatives considered

- **Keep the flat layout and rely on conventions.** Cheapest, but nothing would have stopped L8 from recurring.
- **Microservices** (agents, scoring and API as separate services). Rejected in design.md section 14: one team and about 400 tasks a week don't justify the network failure modes and versioning cost.
- **A dependency-injection container.** More than four ports need. Interfaces compose adapters by hand in a few lines.
- **Package by feature** (assessment/, evidence/, briefing/). Reasonable, but the layer split is what isolates the policy from ADK, and that was the problem to solve.
