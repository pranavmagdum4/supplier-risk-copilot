# ADR 0002: A pure evidence policy engine with a rules_version

- **Status:** Accepted (M0, 2026-12-06)
- **Context source:** [docs/design.md](../design.md) sections 3 (L3, L5, L6, L8) and 10

## Context

Every search record must pass checks before it is scored: the source comes from grounding, the quote comes from one grounded line that names the key, the date is written in the text, a T1 rate appears in the quote, `low` needs a tier 1–2 source and normal-conditions wording, and so on. In v1 these were one 130-line function, `validate_evidence`, inside the ADK tool module. It read ADK session state and returned the first error string.

That caused three problems:

- **L8:** the policy was coupled to the agent framework. Revalidation had to build fake ADK state to call it.
- **L3:** nothing recorded which rules a record was accepted under, so records accepted by old rules survived rule changes until someone revalidated by hand.
- **L6:** checks had no names, so there was no way to measure how often each one fires or how often it is wrong.

## Decision

- **One rule = one pure function** in `domain/policy/rules.py`: `rule(candidate) -> PASS | reject(reason) | warn(reason)`, with a stable upper-snake id (for example `T1_VALUE_IN_QUOTE`, `DATE_IN_SOURCE_TEXT`, `KEY_NAMED_IN_LINE`, `LOW_NEEDS_TIER_1_2`) and an integer version.
- **Rules read a typed `Candidate`:** `EvidenceArgs` (what the agent submitted) plus `PolicyContext` (agent, as-of date, key, run signals, key terms, grounding sources, quotes already used in the session, tier table). Derived values (the resolved source, the anchoring line, parsed dates, the tier) are computed once.
- **`evaluate()` runs the 33 record rules in a fixed order and stops at the first rejection**, which preserves v1's behavior: the agent gets one actionable error per attempt. A rule may rely on earlier rules having passed. One run-level rule, `QUOTE_NOT_REUSED_IN_RUN`, judges a record against the rest of the run and is applied by the use cases.
- **Adapters only build contexts.** The ADK tool maps session state to a `PolicyContext`. Revalidation builds one from the saved run. Both call the same engine.
- **`rules_version`** is the first 12 hex characters of a SHA-256 over the ordered `(id, version)` pairs of every rule, `SHARED_VERSION` (the version of the policy code rules share, see below) and `reference_version`. `reference_version` is the same kind of hash over the validated content of `reference/*.yaml`, so comments and formatting don't change it but any data change does.
- **A rules lockfile keeps `rules_version` honest** (added in M0.1). `rules_version` hashes versions, not code, so code that changed without a version bump would leave it unchanged. `domain/policy/rules.lock.json` hashes the code behind each version, in three layers:
  1. **Per rule:** each rule's version and a SHA-256 of its function's normalized source. The hash covers the syntax tree, so whitespace, comments, the docstring, the function name and the decorator don't count.
  2. **Shared policy code, under `SHARED_VERSION`:** one hash each for `domain/policy/text.py`, `context.py`, `engine.py`, and everything in `rules.py` that isn't a rule, a rule list or a version number (constants such as `MAX_RATIONALE_WORDS`, helpers such as `_t1_value`, and the `Outcome`/`Rule` machinery). `SHARED_VERSION` lives in `rules.py` and is part of `rules_version`.
  3. **Imported constants, also under `SHARED_VERSION`:** the values of every constant the policy modules import from outside `domain/policy` (today `LOW_MAX_TIER`, `HIGH_SEVERITY_PHRASES`, `LEVEL_SCORES` and `MAX_QUOTE_WORDS`), serialized canonically. They are found by reading the import statements, so a new import is covered automatically.

  A test fails when any hash differs from the lockfile while the matching version (the rule's, or `SHARED_VERSION`) is unchanged. It names what changed and tells the developer which version to bump before running `supplier-risk rules lock`. That command regenerates the lockfile and refuses to record such a change, or a version that went down.

## Consequences

- The policy is tested on plain data (`tests/domain/test_policy*.py`), and a characterization matrix (28 saved records × 18 mutations) pins every accepted record and rejection message byte for byte against v1.
- Rule ids give M3 per-rule precision and recall, and M1 can store validation rows keyed by `rules_version`.
- Order is behavior: reordering rules changes which reason an agent sees, so order is part of the hash.
- Versions are bumped by hand, and the lockfile makes forgetting a bump fail CI. A test also pins the current `rules_version` and `reference_version`, so an unintended change fails CI and a deliberate one updates the pin in the same commit.
- One limit remains: functions and classes the policy imports from outside `domain/policy` are not hashed. Today these are `signals.signal_def`, which reads `signals.CATALOG`, so a signal's kind or origin decides which rules apply; `sources.source_tier`, whose domain lists come from the reference data and are covered by `reference_version`; and the data classes `GroundingSource`, `SignalDef`, `TierTable` and `ReferenceData`. The rest are standard library. `rules_lock.imported_callables()` lists them. Changing any of these still needs a deliberate `SHARED_VERSION` bump.
- Because evaluation stops at the first rejection, a rejected record carries one reason, not all of them. Shadow revalidation (M3) may want an evaluate-all mode. It would be an engine option, not a rule change.

## Alternatives considered

- **Rules as data (a YAML or DSL rule language).** Easy to diff, but the checks need regexes, date parsing and cross-field logic. Plain functions are easier to read and test.
- **pydantic validators on the evidence model.** That would tie the policy to one model, and pydantic can't express run-level rules or a rules version.
- **Hashing the rules' source code for the version.** Fully automatic, but formatting and refactors would change the version with no change in behavior. Explicit versions say what the author meant.
- **Always evaluating every rule.** It would give complete diagnostics, but it changes the errors agents see and the v1 behavior M0 must keep. Deferred, as above.
