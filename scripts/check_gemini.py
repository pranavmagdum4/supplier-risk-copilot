"""Check Gemini access on Vertex AI with the plain google-genai client (no ADK, no retries).

Usage: python scripts/check_gemini.py
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
sys.path.insert(0, str(ROOT))

from supplier_risk_copilot.config import MODEL_FAST, MODEL_REPORT  # noqa: E402

PROJECT = os.environ["GOOGLE_CLOUD_PROJECT"]
LOCATION = os.environ["GOOGLE_CLOUD_LOCATION"]


CLIENT = genai.Client(  # keep a reference: a temporary client is closed before the request is sent
    vertexai=True, project=PROJECT, location=LOCATION,
    http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)),
)


def check(label: str, model: str, prompt: str, search: bool = False) -> bool:
    config = types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())]) if search else None
    try:
        resp = CLIENT.models.generate_content(model=model, contents=prompt, config=config)
    except Exception as exc:
        print(f"❌ {label}: {str(exc)[:120]}")
        return False
    text = (resp.text or "").strip().replace("\n", " ")
    print(f"✅ {label}: {text[:120]}")
    if search:
        gm = resp.candidates[0].grounding_metadata if resp.candidates else None
        chunks = len(gm.grounding_chunks or []) if gm else 0
        print(f"   grounding_metadata present: {gm is not None} ({chunks} chunks)")
    return True


def main() -> None:
    print(f"Vertex AI project={PROJECT} location={LOCATION}")
    check(f"(a) {MODEL_FAST} plain", MODEL_FAST, "Reply with just: OK")
    check(f"(b) {MODEL_FAST} + google_search", MODEL_FAST,
          "One recent news item on semiconductor export controls, with its date", search=True)
    check(f"(c) {MODEL_REPORT} plain", MODEL_REPORT, "Reply with just: OK")


if __name__ == "__main__":
    main()
