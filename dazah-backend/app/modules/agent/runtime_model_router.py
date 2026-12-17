"""Select ordered models within the platform LLM client."""

import re
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import aclosing

from dazah_agent_runtime.workflow import RecoverableAgentError
from pydantic import JsonValue, ValidationError

from app.core.config import AgentModelTask
from app.core.llm.client import ModelSelection
from app.core.llm.exceptions import (
    LLMConfigError,
    LLMEndpointError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)

MODEL_ERRORS = (LLMConfigError, LLMOutputError, LLMProviderError, ValidationError)
MODEL_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}")


def model_failure(
    error: Exception, *, interrupted: bool = False
) -> RecoverableAgentError:
    retryable = not interrupted
    if isinstance(error, LLMEndpointError):
        return RecoverableAgentError("model_endpoint_invalid")
    if isinstance(error, LLMConfigError):
        return RecoverableAgentError("model_unconfigured")
    if isinstance(error, (LLMOutputError, ValidationError)):
        return RecoverableAgentError("model_output_invalid", retryable=retryable)
    if isinstance(error, LLMRateLimitError):
        return RecoverableAgentError("model_rate_limited", retryable=retryable)
    if isinstance(error, LLMProviderError) and error.status_code in (401, 403):
        retryable = False
    return RecoverableAgentError("model_unavailable", retryable=retryable)


def _can_fallback(error: Exception) -> bool:
    if isinstance(error, LLMEndpointError):
        # All candidates share the same provider endpoint.
        return False
    if isinstance(error, LLMProviderError):
        status = error.status_code
        return status is None or status in (400, 404, 408, 422, 429) or status >= 500
    return True


class RuntimeModelRouter:
    def __init__(
        self,
        routes: Mapping[AgentModelTask, Sequence[str | None]],
        check_access: Callable[[], Awaitable[None]],
        record_event: Callable[[str, dict[str, JsonValue]], Awaitable[None]],
    ) -> None:
        self.routes = routes
        self.check_access = check_access
        self.record_event = record_event

    def _selection(
        self, task: AgentModelTask, candidate: str | None, attempt: int
    ) -> ModelSelection:
        async def selected(model_name: str) -> None:
            # Only a model identifier can enter owner-visible events.
            label = model_name if MODEL_LABEL.fullmatch(model_name) else "configured"
            await self.record_event(
                "model_attempt", {"stage": task, "model": label, "attempt": attempt}
            )

        return ModelSelection(candidate, selected, redact_messages=True)

    async def _fallback(
        self, task: AgentModelTask, attempt: int, total: int, error: Exception
    ) -> bool:
        if attempt >= total or not _can_fallback(error):
            return False
        await self.record_event("model_fallback", {
            "stage": task,
            "attempt": attempt,
            "fault_code": model_failure(error).code,
        })
        return True

    async def complete[T](
        self, task: AgentModelTask, operation: Callable[[ModelSelection], Awaitable[T]]
    ) -> T:
        candidates = self.routes.get(task, (None,))
        for attempt, candidate in enumerate(candidates, start=1):
            await self.check_access()
            try:
                return await operation(self._selection(task, candidate, attempt))
            except MODEL_ERRORS as exc:
                if not await self._fallback(task, attempt, len(candidates), exc):
                    raise
        raise AssertionError("Agent model routes have at least one candidate")

    async def stream(
        self,
        task: AgentModelTask,
        operation: Callable[[ModelSelection], AsyncGenerator[dict[str, str], None]],
    ) -> AsyncGenerator[str, None]:
        candidates = self.routes.get(task, (None,))
        for attempt, candidate in enumerate(candidates, start=1):
            await self.check_access()
            started = False
            try:
                stream = operation(self._selection(task, candidate, attempt))
                async with aclosing(stream) as chunks:
                    async for chunk in chunks:
                        if chunk["type"] != "content":
                            continue
                        content = chunk["text"]
                        if not isinstance(content, str):
                            raise LLMOutputError("LLM 流式回复结构无效")
                        if content and (started or content.strip()):
                            started = True
                            yield content
                if not started:
                    raise LLMOutputError("LLM 流式回复为空")
            except MODEL_ERRORS as exc:
                if started or not await self._fallback(
                    task, attempt, len(candidates), exc
                ):
                    raise model_failure(exc, interrupted=started) from exc
            else:
                return
