"""Fixtures for every test. No test may reach Gemini: the autouse fixture fails any live call."""

import pytest
from google.adk.models import Gemini

from supplier_risk import config


@pytest.fixture(autouse=True)
def no_live_gemini(monkeypatch):
    async def boom(self, llm_request, stream=False):
        raise AssertionError("a test tried to call live Gemini")
        yield  # pragma: no cover

    monkeypatch.setattr(Gemini, "generate_content_async", boom)


@pytest.fixture
def runs_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RUNS_DIR", tmp_path)
    return tmp_path
