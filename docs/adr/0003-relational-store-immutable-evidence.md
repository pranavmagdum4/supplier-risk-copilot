# ADR 0003: A relational store with immutable evidence, versioned validations and run snapshots

- **Status:** Accepted (M1, 2026-12-06)
- **Context source:** [docs/design.md](../design.md) sections 3 (L2, L3, L4), 7 and 14; [ADR 0002](0002-pure-policy-engine-and-rules-version.md)

## Context

v1 and M0 stored each run as one JSON file. Evidence, its verdict (accepted or rejected, warning, source tier) and the scores lived together in that file, so:

- **The verdict was part of the record (L3).** Revalidating a run rewrote its evidence. Nothing kept the rules a record had been accepted under, so an old run could not be explained after the rules changed.
- **Evidence belonged to a run (L4).** Two runs in the same week searched Taiwan's G1 twice. The next milestone (M2) needs to reuse fresh evidence by key, which means evidence needs to exist outside runs.
- **Nothing kept partial work (L2).** A file only exists once a run finishes.
- **Queries were impossible.** "Every G1 record we have for Taiwan" or "which records does rules_version X reject" meant parsing every file.

## Decision

A relational database, accessed through intent-based ports (`Repository`, `UnitOfWork`), with SQLAlchemy 2.0 and Alembic: **SQLite** locally and for the demo (a file under `var/`, WAL, foreign keys on), **PostgreSQL** in production. `DATABASE_URL` selects it.

- **Master data** (`supplier`, `purchase_order`) is typed in the domain and upserted from the CSV.
- **Evidence is immutable and append-only.** `evidence` rows are only ever inserted: the repository has no method that updates or deletes them, and triggers reject UPDATE and DELETE in PostgreSQL and SQLite. A record's identity is a hash of its content without verdict fields, so the same record is stored once and importing it again is a no-op. `evidence_key` holds the key each record was gathered for (unique on grain and key hash).
- **Verdicts are versioned.** `evidence_validation` has one row per (evidence, rules_version): status, the rule ids that rejected or warned, reasons, warnings and source tier. Revalidation adds rows and never changes evidence or runs. `--revalidate --shadow` evaluates without writing. A run file doesn't say which rules produced its verdicts, so an imported run's verdicts are stored under `imported:<run_id>`.
- **A run is a snapshot.** `assessment_run` records status, as_of, trigger, rules_version and reference_version. `run_evidence` is the ordered list of (evidence, supplier) pairs the run scored, read under the run's rules_version. `supplier_score` and `brief` store what the run produced. All of it is written in one unit of work, and the store refuses a run whose verdicts disagree with the stored validations, so a stored run always reads back exactly. Replaying the sample from the database is byte-identical to replaying it from its JSON.

## Consequences

- **Old runs stay explainable.** A run is read under the rules it was scored with, and the same snapshot can be read under any later rules_version (`get_run(run_id, rules_version=...)`) to see what changed.
- **Evidence is ready to be shared across runs.** M2 can link a fresh record into a new run instead of searching again.
- **Rule changes have a measurable blast radius.** Shadow revalidation reports newly rejected and accepted records and score deltas per supplier, and stores nothing.
- **Costs.** There is a schema to migrate (Alembic, checked in CI on both databases for drift), and two backends to test (the repository contract runs on in-memory, SQLite and PostgreSQL). Run-level fields that are only read back whole (stats, call log, grounding sources, the supplier snapshot) are JSON columns (`JSON`, not `JSONB`, which would reorder keys and break byte-identical replay). Scores are stored rather than recomputed on read, so a snapshot read under another rules_version shows new verdicts next to the original scores.
- **Limits.** One open purchase order per supplier for now (the domain scores a supplier and its PO). Records don't yet carry the model and prompt version that produced them.

## Alternatives considered

- **Firestore.** Serverless and schemaless, but the access patterns are relational (runs ↔ evidence ↔ keys ↔ suppliers ↔ validations), uniqueness constraints carry correctness (one validation per evidence and rules_version, one evidence key per grain and key), and the volume is small. Design.md section 14 rejects it for the same reasons.
- **Mutable evidence rows** (update the record's status when the rules change). Simpler, but it erases what a past run was scored with, and that loss is exactly what lesson L3 is about. A verdict that depends on a rules_version is data about the evidence, not part of it.
- **Keep JSON run files, add an index.** Cheap, but it leaves evidence owned by runs (no reuse, L4), gives no transactional writes, and can't enforce immutability.
- **Event sourcing.** Append-only evidence and validations already provide the audit trail that matters here. A full event store would add projection machinery with no current consumer.
