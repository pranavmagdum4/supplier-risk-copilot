# Supplier Risk Copilot

Ranks data-center hardware suppliers by delivery risk, explains each ranking, and drafts an executive brief. LLM agents collect evidence; a deterministic engine (`engine/`) computes every score.

## Status

- **P1 Engine: done.** Typed models, an 11-signal catalog with explicit thresholds, CSV-derived signals (S1, S2, S3, L3), and pure scoring with missing/stale handling, 2/3 coverage rule, weight renormalization and replay. 8 fictional suppliers in `data/suppliers.csv`. Drivers include known risks in areas that aren't scored yet, labeled `area_scored=false`. Run the tests with `.venv/bin/python -m pytest`; print the CSV-only ranking with `.venv/bin/python scripts/rank.py`.
- P2 Agents: not started.
- P3 API + Angular dashboard: not started.
- P4 Cloud Run: not started.
