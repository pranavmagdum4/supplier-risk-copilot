"""Gemini wrapper: global concurrency cap, retries, optional fallback model, call counts.

Retries live here (not in genai's HttpRetryOptions) because a transient Vertex
billing 403 must be retried while every other 403 fails at once, and genai's
retry selects by status code only.
"""

import asyncio
import logging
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


STATS = CallStats()


def is_retryable(exc: BaseException) -> bool:
    """429/503, plus the transient Vertex billing 403. Any other 403 is permanent."""
    if not isinstance(exc, errors.APIError):
        return False
    if exc.code in config.RETRY_STATUS_CODES:
        return True
    return exc.code == 403 and config.TRANSIENT_403_TEXT in f"{exc.message} {exc}"


def backoff_delay(attempt: int) -> float:
    """Delay after failed attempt n (1-based): 2s, 4s, ..."""
    return config.RETRY_INITIAL_DELAY_S * config.RETRY_EXP_BASE ** (attempt - 1)


class ManagedGemini(Gemini):
    """Gemini that holds a global slot per call, retries transient errors, and can fall back.

    Responses are collected inside the slot and yielded after releasing it, so a
    tool call that triggers a nested model call (AgentTool) can't deadlock. The
    slot is released during backoff.
    """

    fallback_model: str | None = None

    async def _collect(self, llm_request: LlmRequest, stream: bool) -> list[LlmResponse]:
        async with model_call_limit():
            STATS.calls += 1
            return [r async for r in super().generate_content_async(llm_request, stream)]

    async def _with_retries(self, llm_request: LlmRequest, stream: bool) -> list[LlmResponse]:
        for attempt in range(1, config.RETRY_ATTEMPTS + 1):
            try:
                return await self._collect(llm_request, stream)
            except Exception as exc:
                if attempt == config.RETRY_ATTEMPTS or not is_retryable(exc):
                    raise
                delay = backoff_delay(attempt)
                STATS.retries += 1
                log.warning("model %s attempt %d failed (%s); retrying in %.0fs",
                            llm_request.model, attempt, str(exc)[:120], delay)
                await _sleep(delay)
        raise AssertionError("unreachable")

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        try:
            responses = await self._with_retries(llm_request, stream)
        except Exception as exc:
            if not self.fallback_model or llm_request.model == self.fallback_model:
                raise
            STATS.fallbacks += 1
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
