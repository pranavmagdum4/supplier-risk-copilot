"""ManagedGemini and ModelRuntime: concurrency cap, retries, fallback, per-run call counts. No live calls."""

import asyncio

import pytest
from google.adk.models import Gemini, LlmRequest
from google.genai import errors, types

from supplier_risk import config
from supplier_risk.adapters.agents.adk.models import ModelRuntime, fast_model, report_model
from tests.support.fakes import Tracker, text


def _request(model: str) -> LlmRequest:
    return LlmRequest(model=model, contents=[types.Content(role="user", parts=[types.Part(text="hi")])])


def test_managed_gemini_caps_concurrency_and_falls_back(monkeypatch):
    seen: list[str] = []
    t = Tracker()

    async def fake(self, llm_request, stream=False):
        seen.append(llm_request.model)
        t.active += 1
        t.peak = max(t.peak, t.active)
        await asyncio.sleep(0.01)
        t.active -= 1
        if llm_request.model == config.MODEL_REPORT:
            raise RuntimeError("404 preview model unavailable")
        yield text("ok")

    monkeypatch.setattr(Gemini, "generate_content_async", fake)

    async def go():
        runtime = ModelRuntime()  # one run: both models share its cap
        fast, report = fast_model(runtime), report_model(runtime)

        async def one(m):
            return [r async for r in m.generate_content_async(_request(m.model))]

        return await asyncio.gather(*(one(fast) for _ in range(5)), one(report))

    results = asyncio.run(go())
    assert t.peak == config.MAX_CONCURRENT_MODEL_CALLS == 2
    assert all(r[0].content.parts[0].text == "ok" for r in results)
    assert seen.count(config.MODEL_REPORT) == 1 and seen[-1] == config.MODEL_FAST


def test_models_from_config():
    runtime = ModelRuntime()
    m = fast_model(runtime)
    assert m.model == config.MODEL_FAST and m.retry_options is None  # retries live in ManagedGemini
    r = report_model(runtime)
    assert r.model == config.MODEL_REPORT and r.fallback_model == config.MODEL_FAST
    assert m.runtime is runtime and r.runtime is runtime
    assert not any(x.startswith("gemini-2.5") for x in (config.MODEL_FAST, config.MODEL_REPORT))


def _api_error(code: int, message: str) -> errors.APIError:
    status = {403: "PERMISSION_DENIED", 429: "RESOURCE_EXHAUSTED", 503: "UNAVAILABLE"}[code]
    cls = errors.ServerError if code >= 500 else errors.ClientError
    return cls(code, {"error": {"code": code, "message": message, "status": status}})


BILLING_403 = "Access requires an eligible paid billing account in a supported region, subject to our terms."


def _flaky(monkeypatch, failures: dict[str, list[Exception]]):
    """Patch Gemini so each model raises its queued errors in order, then answers 'ok'.
    Returns (models seen, sleeps, runtime): the runtime records sleeps instead of waiting."""
    seen: list[str] = []
    sleeps: list[float] = []

    async def fake(self, llm_request, stream=False):
        seen.append(llm_request.model)
        queue = failures.get(llm_request.model, [])
        if queue:
            raise queue.pop(0)
        yield text(f"ok from {llm_request.model}")

    async def no_wait(d):
        sleeps.append(d)

    monkeypatch.setattr(Gemini, "generate_content_async", fake)
    return seen, sleeps, ModelRuntime(sleep=no_wait, jitter=lambda lo, hi: 1.0)


def _ask(model) -> str:
    async def go():
        return [r async for r in model.generate_content_async(_request(model.model))]

    return asyncio.run(go())[0].content.parts[0].text


def test_billing_403_is_retried_with_backoff(monkeypatch):
    seen, sleeps, rt = _flaky(monkeypatch, {config.MODEL_FAST: [_api_error(403, BILLING_403)] * 2})
    assert _ask(fast_model(rt)) == f"ok from {config.MODEL_FAST}"
    assert seen == [config.MODEL_FAST] * 3 and sleeps == [2.0, 4.0]
    assert rt.stats.totals() == {"model_calls": 3, "retries": 2, "fallbacks": 0}


def test_429_and_503_are_retried(monkeypatch):
    seen, sleeps, rt = _flaky(monkeypatch, {config.MODEL_FAST: [_api_error(429, "quota"), _api_error(503, "busy")]})
    assert _ask(fast_model(rt)).startswith("ok")
    assert len(seen) == 3 and sleeps == [5.0, 4.0]  # 429 uses the long schedule, 503 the short one


def test_429_backs_off_5_10_20_40_60_then_gives_up(monkeypatch):
    seen, sleeps, rt = _flaky(monkeypatch, {config.MODEL_FAST: [_api_error(429, "quota")] * 6})
    with pytest.raises(errors.ClientError):
        _ask(fast_model(rt))
    assert sleeps == [5.0, 10.0, 20.0, 40.0, 60.0] and len(seen) == 6


def test_429_recovers_within_the_schedule(monkeypatch):
    seen, sleeps, rt = _flaky(monkeypatch, {config.MODEL_FAST: [_api_error(429, "quota")] * 4})
    assert _ask(fast_model(rt)).startswith("ok")
    assert sleeps == [5.0, 10.0, 20.0, 40.0]


def test_backoff_has_jitter():
    assert ModelRuntime(jitter=lambda lo, hi: hi).jittered(10.0) == pytest.approx(12.0)
    assert ModelRuntime(jitter=lambda lo, hi: lo).jittered(10.0) == pytest.approx(8.0)


def test_other_403_fails_immediately(monkeypatch):
    seen, sleeps, rt = _flaky(monkeypatch, {config.MODEL_FAST: [_api_error(403, "Permission denied on resource")]})
    with pytest.raises(errors.ClientError):
        _ask(fast_model(rt))
    assert seen == [config.MODEL_FAST] and sleeps == []


def test_other_403_on_report_model_falls_back_at_once(monkeypatch):
    seen, sleeps, rt = _flaky(monkeypatch, {config.MODEL_REPORT: [_api_error(403, "Permission denied")]})
    assert _ask(report_model(rt)) == f"ok from {config.MODEL_FAST}"
    assert seen == [config.MODEL_REPORT, config.MODEL_FAST] and sleeps == []


def test_billing_403_exhausts_retries_then_falls_back(monkeypatch):
    seen, sleeps, rt = _flaky(monkeypatch, {config.MODEL_REPORT: [_api_error(403, BILLING_403)] * 3})
    assert _ask(report_model(rt)) == f"ok from {config.MODEL_FAST}"
    assert seen == [config.MODEL_REPORT] * 3 + [config.MODEL_FAST] and sleeps == [2.0, 4.0]
    assert rt.stats.totals() == {"model_calls": 4, "retries": 2, "fallbacks": 1}


# --- No process-wide state ---------------------------------------------------------------------------


def test_runs_do_not_share_counters_or_caps(monkeypatch):
    seen, _, _ = _flaky(monkeypatch, {})
    a, b = ModelRuntime(), ModelRuntime()
    _ask(fast_model(a))
    _ask(fast_model(a))
    _ask(fast_model(b))
    assert a.stats.calls == 2 and b.stats.calls == 1
    assert a.limit is not b.limit


def test_key_runtime_shares_the_run_cap_and_rolls_up_counts(monkeypatch):
    _flaky(monkeypatch, {config.MODEL_FAST: [_api_error(503, "busy")]})
    run = ModelRuntime(sleep=_no_sleep)
    key = run.for_key()
    assert key.limit is run.limit and key.sleep is run.sleep
    _ask(fast_model(key))
    assert key.stats.totals() == {"retries": 1, "fallbacks": 0, "model_calls": 2}
    assert run.stats.totals() == key.stats.totals()
    other = run.for_key()
    _ask(fast_model(other))
    assert other.stats.calls == 1 and run.stats.calls == 3


async def _no_sleep(_: float) -> None:
    pass
