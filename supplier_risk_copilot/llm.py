"""Gemini wrapper: global concurrency cap, retry on 429/503, optional fallback model."""

import asyncio
import logging
import weakref
from collections.abc import AsyncGenerator

from google.adk.models import Gemini, LlmRequest, LlmResponse
from google.genai import types

from supplier_risk_copilot import config

log = logging.getLogger(__name__)

# One semaphore per event loop, so adk web, the CLI and tests never share a loop-bound lock.
_limits: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = (
    weakref.WeakKeyDictionary()
)


def model_call_limit() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    if loop not in _limits:
        _limits[loop] = asyncio.Semaphore(config.MAX_CONCURRENT_MODEL_CALLS)
    return _limits[loop]


def retry_options() -> types.HttpRetryOptions:
    return types.HttpRetryOptions(
        attempts=config.RETRY_ATTEMPTS,
        initial_delay=config.RETRY_INITIAL_DELAY_S,
        exp_base=config.RETRY_EXP_BASE,
        http_status_codes=list(config.RETRY_STATUS_CODES),
    )


class ManagedGemini(Gemini):
    """Gemini that holds a global slot per call and can fall back to another model.

    Responses are collected inside the slot and yielded after releasing it, so a
    tool call that triggers a nested model call (AgentTool) can't deadlock.
    """

    fallback_model: str | None = None

    async def _collect(self, llm_request: LlmRequest, stream: bool) -> list[LlmResponse]:
        async with model_call_limit():
            return [r async for r in super().generate_content_async(llm_request, stream)]

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        try:
            responses = await self._collect(llm_request, stream)
        except Exception as exc:
            if not self.fallback_model or llm_request.model == self.fallback_model:
                raise
            log.warning("model %s failed (%s); falling back to %s",
                        llm_request.model, exc, self.fallback_model)
            llm_request.model = self.fallback_model
            responses = await self._collect(llm_request, stream)
        for r in responses:
            yield r


def fast_model() -> ManagedGemini:
    return ManagedGemini(model=config.MODEL_FAST, retry_options=retry_options())


def report_model() -> ManagedGemini:
    return ManagedGemini(
        model=config.MODEL_REPORT,
        fallback_model=config.MODEL_FAST,
        retry_options=retry_options(),
    )
