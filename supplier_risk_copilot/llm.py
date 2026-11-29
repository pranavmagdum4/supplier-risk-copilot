"""Gemini wrapper: global concurrency cap, retries with backoff, optional fallback model, call counts.

Retries live here (not in genai's HttpRetryOptions) because a transient Vertex
billing 403 must be retried while every other 403 fails at once, and 429 gets a
longer schedule than 503. genai's retry selects by status code only.
"""

import asyncio
import contextvars
import logging
import random
import weakref
from collections.abc import AsyncGenerator
from dataclasses import asdict, dataclass

from google.adk.models import Gemini, LlmRequest, LlmResponse
from google.genai import errors

from supplier_risk_copilot import config

log = logging.getLogger(__name__)

# One semaphore per event loop, so adk web, the CLI and tests never share a loop-bound lock.
_limits: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = (
    weakref.WeakKeyDictionary()
)
_sleep = asyncio.sleep  # indirection so tests can skip real waits
_jitter = random.uniform  # indirection so tests can fix the jitter


def model_call_limit() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    if loop not in _limits:
        _limits[loop] = asyncio.Semaphore(config.MAX_CONCURRENT_MODEL_CALLS)
    return _limits[loop]


@dataclass
class CallStats:
    calls: int = 0  # requests sent, retries included
    retries: int = 0
    fallbacks: int = 0

    def snapshot(self) -> "CallStats":
        return CallStats(**asdict(self))

    def since(self, before: "CallStats") -> dict[str, int]:
        d = {k: getattr(self, k) - getattr(before, k) for k in asdict(self)}
        d["model_calls"] = d.pop("calls")
        return d


STATS = CallStats()  # whole process
# Per agent run: the workflow sets a fresh CallStats here; nested ADK tasks inherit the context.
RUN_STATS: contextvars.ContextVar[CallStats | None] = contextvars.ContextVar("run_stats", default=None)


def _count(field: str) -> None:
    for s in (STATS, RUN_STATS.get()):
        if s is not None:
            setattr(s, field, getattr(s, field) + 1)


def retry_delays(exc: BaseException) -> tuple[float, ...]:
    """Backoff schedule for a retryable error, or () if it must fail at once.

    429 gets the long rate-limit schedule; 503 and the transient Vertex billing 403 get the
    short one. Any other error, including any other 403, is not retried.
    """
    if not isinstance(exc, errors.APIError):
        return ()
    if exc.code == 429:
        return config.RATE_LIMIT_DELAYS_S
    if exc.code == 503:
        return config.RETRY_DELAYS_S
    if exc.code == 403 and config.TRANSIENT_403_TEXT in f"{exc.message} {exc}":
        return config.RETRY_DELAYS_S
    return ()


def is_retryable(exc: BaseException) -> bool:
    return bool(retry_delays(exc))


def jittered(delay: float) -> float:
    return delay * _jitter(1 - config.RETRY_JITTER, 1 + config.RETRY_JITTER)


class ManagedGemini(Gemini):
    """Gemini that holds a global slot per call, retries transient errors, and can fall back.

    Responses are collected inside the slot and yielded after releasing it, so a
    tool call that triggers a nested model call (AgentTool) can't deadlock. The
    slot is released during backoff.
    """

    fallback_model: str | None = None

    async def _collect(self, llm_request: LlmRequest, stream: bool) -> list[LlmResponse]:
        async with model_call_limit():
            _count("calls")
            return [r async for r in super().generate_content_async(llm_request, stream)]

    async def _with_retries(self, llm_request: LlmRequest, stream: bool) -> list[LlmResponse]:
        attempt = 0
        while True:
            attempt += 1
            try:
                return await self._collect(llm_request, stream)
            except Exception as exc:
                delays = retry_delays(exc)
                if attempt > len(delays):
                    raise
                delay = jittered(delays[attempt - 1])
                _count("retries")
                log.warning("model %s attempt %d failed (%s); retrying in %.0fs",
                            llm_request.model, attempt, str(exc)[:120], delay)
                await _sleep(delay)

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        try:
            responses = await self._with_retries(llm_request, stream)
        except Exception as exc:
            if not self.fallback_model or llm_request.model == self.fallback_model:
                raise
            _count("fallbacks")
            log.warning("model %s failed (%s); falling back to %s",
                        llm_request.model, str(exc)[:120], self.fallback_model)
            llm_request.model = self.fallback_model
            responses = await self._with_retries(llm_request, stream)
        for r in responses:
            yield r


def fast_model() -> ManagedGemini:
    return ManagedGemini(model=config.MODEL_FAST)


def report_model() -> ManagedGemini:
    return ManagedGemini(model=config.MODEL_REPORT, fallback_model=config.MODEL_FAST)
