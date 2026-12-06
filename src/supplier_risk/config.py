"""Settings: all model names, rate limits, paths and the database URL live here and nowhere else."""

import os
from pathlib import Path

# Models (Vertex AI, global region). gemini-2.5-* is retired: never use it.
MODEL_FAST = "gemini-3.1-flash-lite"  # stable: coordinator, evidence agents, search agent
MODEL_REPORT = "gemini-3-flash-preview"  # preview: reporting agent only, falls back to MODEL_FAST

# Rate limits
MAX_CONCURRENT_MODEL_CALLS = 2
MAX_CONCURRENT_AGENT_RUNS = 1  # search concurrency: one evidence-agent run at a time
# Backoff before each retry. 429: 5 retries (6 tries in all), each delay with +/- jitter.
RATE_LIMIT_DELAYS_S = (5.0, 10.0, 20.0, 40.0, 60.0)
# 503 and the transient Vertex billing 403: 2 retries (3 tries in all).
RETRY_DELAYS_S = (2.0, 4.0)
RETRY_JITTER = 0.2  # each delay is multiplied by a random factor in [0.8, 1.2]
# Vertex sometimes returns this 403 transiently; it gets RETRY_DELAYS_S (3 tries, 2 s then 4 s,
# as specified in P2.2). Other 403s fail at once.
TRANSIENT_403_TEXT = "eligible paid billing account"
MAX_LLM_CALLS_PER_AGENT_RUN = 40
MAX_SEARCHES_PER_SIGNAL = 2  # search_agent calls allowed per signal in one evidence-agent run

# Reference data (aliases, lane routes, source tiers) lives in reference/*.yaml.

# Paths
ROOT = Path(__file__).resolve().parents[2]  # src/supplier_risk/config.py -> repo root
DATA_CSV = ROOT / "data" / "suppliers.csv"
RUNS_DIR = ROOT / "runs"
SAMPLE_RUN_ID = "sample_2026-11-30"  # frozen, committed run; the API falls back to it
SAMPLE_RUN_PATH = ROOT / "runs" / f"{SAMPLE_RUN_ID}.json"
ENV_FILE = ROOT / ".env"
REFERENCE_DIR = ROOT / "reference"

# Database. DATABASE_URL (environment) selects it: PostgreSQL in production, e.g.
# postgresql+psycopg://user:pass@host/db. The default is a local SQLite file under var/.
VAR_DIR = ROOT / "var"
DEFAULT_DATABASE_URL = f"sqlite:///{VAR_DIR / 'supplier_risk.db'}"
DATABASE_URL = os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL
