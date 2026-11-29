"""All model names and paths live here and nowhere else."""

from pathlib import Path

# Models (Vertex AI, global region). gemini-2.5-* is retired: never use it.
MODEL_FAST = "gemini-3.1-flash-lite"  # stable: coordinator, evidence agents, search agent
MODEL_REPORT = "gemini-3-flash-preview"  # preview: reporting agent only, falls back to MODEL_FAST

# Rate limits
MAX_CONCURRENT_MODEL_CALLS = 2
MAX_CONCURRENT_AGENT_RUNS = 2
RETRY_ATTEMPTS = 3  # total tries per model call
RETRY_STATUS_CODES = (429, 503)
# Vertex sometimes returns this 403 transiently; it is retried like a 429. Other 403s fail at once.
TRANSIENT_403_TEXT = "eligible paid billing account"
RETRY_INITIAL_DELAY_S = 2.0
RETRY_EXP_BASE = 2.0
MAX_LLM_CALLS_PER_AGENT_RUN = 25

# Paths
ROOT = Path(__file__).resolve().parent.parent
DATA_CSV = ROOT / "data" / "suppliers.csv"
RUNS_DIR = ROOT / "runs"
ENV_FILE = ROOT / ".env"
