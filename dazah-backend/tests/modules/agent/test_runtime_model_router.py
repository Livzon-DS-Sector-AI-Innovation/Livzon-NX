from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock

import pytest
from dazah_agent_runtime.workflow import RecoverableAgentError
from pydantic import ValidationError

from app.core.config import Settings
from app.core.llm.client import ModelSelection
from app.core.llm.exceptions import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.modules.agent.runtime_model_router import RuntimeModelRouter


@pytest.mark.parametrize("route", [
    '{"unknown":["fast"]}',
    '{"planner":[]}',
    '{"planner":["one","two","three","four"]}',
    '{"reply":[""]}',
    '{"reply":[null,null]}',
])
def test_invalid_worker_routes_are_rejected(monkeypatch, route):
    monkeypatch.setenv("AGENT_RUNTIME_MODEL_ROUTES", route)
    with pytest.raises(ValidationError, match="AGENT_RUNTIME_MODEL_ROUTES"):
        Settings(_env_file=None)


@pytest.mark.parametrize(("error", "fault"), [
    (LLMConfigError("no config"), "model_unconfigured"),
    (LLMOutputError("bad output"), "model_output_invalid"),
    (LLMRateLimitError("local limit", 429), "model_rate_limited"),
    (LLMProviderError("model missing", 404), "model_unavailable"),
    (LLMProviderError("timeout", 504), "model_unavailable"),
])
async def test_task_policy_and_ordered_fallback(monkeypatch, error, fault):
    monkeypatch.setenv(
        "AGENT_RUNTIME_MODEL_ROUTES", '{"planner":["task-model",null]}'
    )
    check_access, record = AsyncMock(), AsyncMock()
    router = RuntimeModelRouter(
        Settings(_env_file=None).AGENT_RUNTIME_MODEL_ROUTES, check_access, record
    )

    async def complete(model: ModelSelection) -> str:
        name = model.model_name or "active-model"
        await model.on_selected(name)
        if model.model_name:
            raise error
        return name

    assert await router.complete("planner", complete) == "active-model"
    assert await router.complete("summary", complete) == "active-model"
    assert check_access.await_count == 3
    assert [call.args for call in record.await_args_list] == [
        ("model_attempt", {"stage": "planner", "model": "task-model", "attempt": 1}),
        ("model_fallback", {"stage": "planner", "attempt": 1, "fault_code": fault}),
        ("model_attempt", {"stage": "planner", "model": "active-model", "attempt": 2}),
        ("model_attempt", {"stage": "summary", "model": "active-model", "attempt": 1}),
    ]


@pytest.mark.parametrize("after_text", [False, True])
async def test_stream_only_falls_back_before_text(after_text):
    record = AsyncMock()
    router = RuntimeModelRouter({"reply": ["primary", "backup"]}, AsyncMock(), record)
    closed = []

    async def provider(model: ModelSelection) -> AsyncGenerator[dict[str, str], None]:
        try:
            yield {"type": "reasoning", "text": "private reasoning"}
            if model.model_name == "primary":
                if after_text:
                    yield {"type": "content", "text": "partial"}
                raise LLMProviderError("provider failed", 502)
            yield {"type": "content", "text": "fallback"}
        finally:
            closed.append(model.model_name)

    reply = []
    if after_text:
        with pytest.raises(RecoverableAgentError, match="model_unavailable") as error:
            async for content in router.stream("reply", provider):
                reply.append(content)
        assert error.value.retryable is False
        assert reply == ["partial"]
        assert closed == ["primary"]
        record.assert_not_awaited()
    else:
        assert [text async for text in router.stream("reply", provider)] == ["fallback"]
        assert closed == ["primary", "backup"]
        record.assert_awaited_once_with(
            "model_fallback",
            {"stage": "reply", "attempt": 1, "fault_code": "model_unavailable"},
        )


async def test_provider_auth_failure_does_not_call_backup():
    record = AsyncMock()
    router = RuntimeModelRouter({"reply": ["primary", "backup"]}, AsyncMock(), record)
    complete = AsyncMock(side_effect=LLMProviderError("provider rejected auth", 403))

    with pytest.raises(LLMProviderError):
        await router.complete("reply", complete)
    complete.assert_awaited_once()
    record.assert_not_awaited()


async def test_rechecks_access_before_sending_context_to_backup():
    check = AsyncMock(side_effect=[None, RecoverableAgentError("access_revoked")])
    router = RuntimeModelRouter({"summary": ["primary", None]}, check, AsyncMock())
    complete = AsyncMock(side_effect=LLMProviderError("unavailable", 504))

    with pytest.raises(RecoverableAgentError, match="access_revoked"):
        await router.complete("summary", complete)
    complete.assert_awaited_once()
