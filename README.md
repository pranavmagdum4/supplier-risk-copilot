# Supplier Risk Copilot

Ranks data-center hardware suppliers by delivery risk, explains each ranking, and drafts an executive brief. LLM agents collect evidence; a deterministic engine (`engine/`) computes every score.

## Status

- **P1 Engine: done.** Typed models, an 11-signal catalog with explicit thresholds, CSV-derived signals (S1, S2, S3, L3), and pure scoring with missing/stale handling, 2/3 coverage rule, weight renormalization and replay. 8 fictional suppliers in `data/suppliers.csv`. Drivers include known risks in areas that aren't scored yet, labeled `area_scored=false`. Run the tests with `.venv/bin/python -m pytest`; print the CSV-only ranking with `.venv/bin/python scripts/rank.py`.
- **P2 Agents: built, live run pending.** ADK coordinator plus schedule, geo/tariff, logistics, search and reporting agents. `run_full_assessment` is a deterministic Python workflow (group by each signal's natural grain → one agent run per key, 2 at a time → engine → brief). The 8 sample suppliers need 39 agent runs covering 55 (signal, key) scopes. Sources come from Google Search grounding metadata (`source_verified`). CLI: `python -m supplier_risk_copilot.run --live [--supplier SUP-002]` and `--replay <run_id>`. Mocked workflow tests need no Gemini.
- P3 API + Angular dashboard: not started.
- P4 Cloud Run: not started.
