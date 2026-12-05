"""Gemini wrapper: a concurrency cap, retries with backoff, optional fallback model, call counts.

Nothing here is process-wide. A ModelRuntime holds one run's resources (the concurrency cap, the
call counters, the sleep and jitter functions) and is passed explicitly to every model it governs.
Create one per run; give each key run `runtime.for_key()`, which shares the cap and counts into
the run's totals.

Retries live here (not in genai's HttpRetryOptions) because a transient Vertex
billing 403 must be retried while every other 403 fails at once, and 429 gets a
longer schedule than 503. genai's retry selects by status code only.
"""

import asyncio
import logging
import random
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field

from google.adk.models import Gemini, LlmRequest, LlmResponse
from google.genai import errors
from pydantic import ConfigDict

from supplier_risk import config
from supplier_risk.adapters.telemetry.call_stats import CallStats

log = logging.getLogger(__name__)


@dataclass
class ModelRuntime:
    """One run's model-call resources. Explicitly passed; never global."""

    max_concurrent: int = config.MAX_CONCURRENT_MODEL_CALLS
    stats: CallStats = field(default_factory=CallStats)
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep  # tests pass a no-op
    jitter: Callable[[float, float], float] = random.uniform  # tests fix it
    limit: asyncio.Semaphore = field(init=False)

    def __post_init__(self) -> None:
        # Binds to an event loop on first contended use, so create runtimes inside the run.
        self.limit = asyncio.Semaphore(self.max_concurrent)

    def for_key(self) -> "ModelRuntime":
        """A runtime for one key run: same concurrency cap, its own counters that roll up to this one."""
        child = ModelRuntime(self.max_concurrent, self.stats.child(), self.sleep, self.jitter)
        child.limit = self.limit
        return child

    def jittered(self, delay: float) -> float:
        return delay * self.jitter(1 - config.RETRY_JITTER, 1 + config.RETRY_JITTER)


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


class ManagedGemini(Gemini):
    """Gemini that holds a slot of its runtime's cap per call, retries transient errors, and can fall back.

    Responses are collected inside the slot and yielded after releasing it, so a
    tool call that triggers a nested model call (AgentTool) can't deadlock. The
    slot is released during backoff.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    runtime: ModelRuntime
    fallback_model: str | None = None

    async def _collect(self, llm_request: LlmRequest, stream: bool) -> list[LlmResponse]:
        async with self.runtime.limit:
            self.runtime.stats.count("calls")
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
                delay = self.runtime.jittered(delays[attempt - 1])
                self.runtime.stats.count("retries")
                log.warning(
                    "model %s attempt %d failed (%s); retrying in %.0fs",
                    llm_request.model,
                    attempt,
                    str(exc)[:120],
                    delay,
                )
                await self.runtime.sleep(delay)

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        try:
            responses = await self._with_retries(llm_request, stream)
        except Exception as exc:
            if not self.fallback_model or llm_request.model == self.fallback_model:
                raise
            self.runtime.stats.count("fallbacks")
            log.warning(
                "model %s failed (%s); falling back to %s", llm_request.model, str(exc)[:120], self.fallback_model
            )
            llm_request.model = self.fallback_model
            responses = await self._with_retries(llm_request, stream)
        for r in responses:
            yield r


def fast_model(runtime: ModelRuntime) -> ManagedGemini:
    return ManagedGemini(model=config.MODEL_FAST, runtime=runtime)


def report_model(runtime: ModelRuntime) -> ManagedGemini:
    return ManagedGemini(model=config.MODEL_REPORT, fallback_model=config.MODEL_FAST, runtime=runtime)
