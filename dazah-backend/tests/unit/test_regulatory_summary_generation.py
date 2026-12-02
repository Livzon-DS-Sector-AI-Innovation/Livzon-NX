"""Exercise regulatory summary coordination against isolated Redis."""

from __future__ import annotations

import asyncio
from hashlib import sha256
from unittest.mock import AsyncMock

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.core.llm import LLMRateLimitError
from app.modules.regulatory_tracker.services import content_summary_service as summary
from app.modules.regulatory_tracker.services import (
    model_request_coordination as coordination,
)

pytest_plugins = ("tests.maintenance_fixtures",)

_TITLE = "Fixture GDP guidance"
_RAW = {"detail_content": "Good distribution practice requires a written policy."}
_SUMMARY_KEY_PREFIX = f"{coordination._KEY_PREFIX}summary:v1:"
_RESULT = "指导原则要求建立书面的质量管理制度"


@pytest.fixture
def summary_redis(isolated_redis, monkeypatch):
    monkeypatch.setattr(coordination, "redis_client", isolated_redis)
    monkeypatch.setattr(coordination, "_POLL_SECONDS", 0.01)
    return isolated_redis


@pytest.fixture
def peer_waiting(monkeypatch):
    waiting = asyncio.Event()
    original = coordination.lease_transition

    async def observe(*args):
        state = await original(*args)
        if isinstance(state, str) and state.startswith("running:"):
            waiting.set()
        return state

    monkeypatch.setattr(coordination, "lease_transition", observe)
    return waiting


def _key(request: bytes) -> str:
    return f"{_SUMMARY_KEY_PREFIX}{sha256(request).hexdigest()}"


async def _coordinate_summary(request, produce):
    return (
        await coordination.coordinate_model_request("summary", request, produce)
    ).value


async def _summarize_fixture() -> str | None:
    return await summary.generate_short_summary(title=_TITLE, raw_data=_RAW)


@pytest.mark.asyncio
async def test_identical_prompts_share_one_validated_result(
    summary_redis, peer_waiting, monkeypatch,
):
    started = asyncio.Event()
    release = asyncio.Event()

    async def model(*args, **kwargs):
        started.set()
        await release.wait()
        return {"summary": f"{_RESULT}。"}

    provider = AsyncMock(side_effect=model)
    monkeypatch.setattr(summary.llm_client, "chat_json", provider)
    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        owner = group.create_task(_summarize_fixture())
        await started.wait()
        peers = [group.create_task(_summarize_fixture()) for _ in range(5)]
        await peer_waiting.wait()
        assert provider.await_count == 1
        release.set()
    assert {task.result() for task in [owner, *peers]} == {_RESULT}
    assert await _summarize_fixture() == _RESULT
    provider.assert_awaited_once()
    pattern = f"{_SUMMARY_KEY_PREFIX}*"
    key, = [key async for key in summary_redis.scan_iter(pattern)]
    assert 0 < await summary_redis.pttl(key) <= coordination._RESULT_TTL_MS
    assert _TITLE not in key and _RAW["detail_content"] not in key
    assert await summary_redis.get(key) == f"ready:{_RESULT}"

    assert await summary.generate_short_summary(
        title=f"{_TITLE} revised", raw_data=_RAW,
    ) == _RESULT
    assert provider.await_count == 2


@pytest.mark.asyncio
async def test_failed_owner_shares_fallback_then_can_retry(
    summary_redis, peer_waiting, monkeypatch,
):
    started = asyncio.Event()
    release = asyncio.Event()

    async def provider_failure(*args, **kwargs):
        started.set()
        await release.wait()
        raise LLMRateLimitError("synthetic diagnostic")

    provider = AsyncMock(side_effect=provider_failure)
    monkeypatch.setattr(summary.llm_client, "chat_json", provider)
    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        owner = group.create_task(_summarize_fixture())
        await started.wait()
        peer = group.create_task(_summarize_fixture())
        await peer_waiting.wait()
        release.set()
    assert owner.result() == peer.result()
    assert "流通" in (peer.result() or "")
    provider.assert_awaited_once()
    pattern = f"{_SUMMARY_KEY_PREFIX}*"
    key, = [key async for key in summary_redis.scan_iter(pattern)]
    assert await summary_redis.get(key) == "fallback"
    assert 0 < await summary_redis.pttl(key) <= coordination._FALLBACK_TTL_MS
    await summary_redis.pexpire(key, 20)
    async with asyncio.timeout(5):
        while await summary_redis.exists(key):
            await asyncio.sleep(0.01)
    provider.side_effect = None
    provider.return_value = {"summary": _RESULT}
    assert await _summarize_fixture() == _RESULT
    assert provider.await_count == 2


@pytest.mark.asyncio
async def test_cancelled_owner_leaves_lease_for_bounded_takeover(summary_redis):
    request = b"cancelled owner"
    started = asyncio.Event()

    async def blocked():
        started.set()
        await asyncio.Event().wait()

    owner = asyncio.create_task(_coordinate_summary(request, blocked))
    replacement = AsyncMock(return_value=_RESULT)
    try:
        async with asyncio.timeout(5):
            await started.wait()
            owner.cancel()
            with pytest.raises(asyncio.CancelledError):
                await owner
            key = _key(request)
            assert (await summary_redis.get(key)).startswith("running:")
            assert await summary_redis.pttl(key) > 0
            await summary_redis.pexpire(key, 20)
            result = await _coordinate_summary(request, replacement)
            assert result == _RESULT
    finally:
        if not owner.done():
            owner.cancel()
            await asyncio.gather(owner, return_exceptions=True)
    replacement.assert_awaited_once()
    assert await summary_redis.get(key) == f"ready:{_RESULT}"


@pytest.mark.asyncio
async def test_expired_owner_cannot_overwrite_replacement(summary_redis):
    request = b"lost original lease"
    started = asyncio.Event()
    release = asyncio.Event()

    async def first_result():
        started.set()
        await release.wait()
        return "较早的摘要"

    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        owner = group.create_task(
            _coordinate_summary(request, first_result),
        )
        await started.wait()
        key = _key(request)
        await summary_redis.pexpire(key, 20)
        result = await _coordinate_summary(
            request, AsyncMock(return_value=_RESULT),
        )
        assert result == _RESULT
        release.set()
    assert owner.result() == "较早的摘要"
    assert await summary_redis.get(key) == f"ready:{_RESULT}"


@pytest.mark.asyncio
async def test_wait_timeout_does_not_start_another_model(summary_redis, monkeypatch):
    request = b"contended summary"
    monkeypatch.setattr(coordination, "_WAIT_SECONDS", 0.05)
    key = _key(request)
    await summary_redis.set(key, "running:existing-owner", ex=15)
    model = AsyncMock()
    assert await _coordinate_summary(request, model) is None
    model.assert_not_awaited()
    assert await summary_redis.get(key) == "running:existing-owner"


@pytest.mark.asyncio
async def test_model_timeout_cancels_owner_and_shares_fallback(
    summary_redis, monkeypatch,
):
    request = b"slow summary"
    monkeypatch.setattr(coordination, "_MODEL_TIMEOUT_SECONDS", 0.05)
    stopped = asyncio.Event()

    async def blocked():
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async with asyncio.timeout(5):
        outcome = await _coordinate_summary(request, blocked)
        assert outcome is coordination.ModelOutcome.FALLBACK
    assert stopped.is_set()
    model = AsyncMock()
    outcome = await _coordinate_summary(request, model)
    assert outcome is coordination.ModelOutcome.FALLBACK
    model.assert_not_awaited()
    assert await summary_redis.get(_key(request)) == "fallback"


@pytest.mark.asyncio
async def test_placeholder_response_shares_empty_outcome(summary_redis, monkeypatch):
    model = AsyncMock(return_value={"summary": "系统已完成抓取整理"})
    monkeypatch.setattr(summary.llm_client, "chat_json", model)
    assert await _summarize_fixture() is None
    assert await _summarize_fixture() is None
    model.assert_awaited_once()


@pytest.mark.asyncio
async def test_redis_outage_uses_local_summary_without_model(monkeypatch, caplog):
    redis = AsyncMock()
    redis.eval.side_effect = RedisConnectionError("synthetic internal address")
    model = AsyncMock()
    monkeypatch.setattr(coordination, "redis_client", redis)
    monkeypatch.setattr(summary.llm_client, "chat_json", model)
    result = await _summarize_fixture()
    assert "流通" in (result or "")
    model.assert_not_awaited()
    assert "synthetic internal address" not in caplog.text
