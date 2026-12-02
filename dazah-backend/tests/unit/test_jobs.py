import asyncio
import json
from collections.abc import Coroutine
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.core import jobs


@pytest.mark.asyncio
async def test_submit_job_persists_optional_status_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache_set = AsyncMock()
    monkeypatch.setattr(jobs, "admit_activity", AsyncMock(return_value="fixture-job"))
    monkeypatch.setattr(jobs, "cache_set", cache_set)
    monkeypatch.setattr(jobs, "cache_delete", AsyncMock())
    created: list[Coroutine[Any, Any, Any]] = []

    class _Task:
        def cancel(self) -> None:
            return None

        def add_done_callback(self, callback) -> None:
            jobs._running_tasks.discard(self)

    def create_task(coro: Coroutine[Any, Any, Any]) -> _Task:
        created.append(coro)
        return _Task()

    monkeypatch.setattr(jobs.asyncio, "create_task", create_task)

    async def work() -> str:
        return "done"

    try:
        job_id = await jobs.submit_job(
            work,
            task_id="job-with-owner",
            status_extra={"owner_id": "user-1"},
        )
    finally:
        for coroutine in created:
            coroutine.close()

    assert job_id == "job-with-owner"
    initial_status = json.loads(cache_set.await_args_list[0].args[1])
    assert initial_status["owner_id"] == "user-1"


@pytest.mark.asyncio
async def test_update_job_progress_ignores_missing_or_finished_jobs_and_updates_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache_get = AsyncMock(
        side_effect=[
            None,
            json.dumps({"state": "completed", "progress": "完成"}),
            json.dumps({"state": "running", "progress": "启动中..."}),
        ]
    )
    cache_set = AsyncMock()
    monkeypatch.setattr(jobs, "cache_get", cache_get)
    monkeypatch.setattr(jobs, "cache_set", cache_set)

    await jobs.update_job_progress("missing", "忽略")
    await jobs.update_job_progress("completed", "忽略")
    await jobs.update_job_progress("running", "处理中")

    assert cache_set.await_count == 1
    assert cache_set.await_args.args[0] == "running"
    assert json.loads(cache_set.await_args.args[1])["progress"] == "处理中"


def test_jobs_module_keeps_asyncio_available() -> None:
    assert jobs.asyncio is asyncio


@pytest.mark.asyncio
@pytest.mark.parametrize("fail", [False, True])
async def test_terminal_state_is_published_before_heartbeat_is_removed(
    monkeypatch: pytest.MonkeyPatch, fail: bool,
) -> None:
    values: dict[str, str] = {}
    job_id = "terminal-test"

    @asynccontextmanager
    async def activity(_activity_id):
        yield

    async def save(key: str, value: str, *, ex: int) -> None:
        values[key] = value

    async def remove(key: str) -> None:
        terminal = json.loads(values[job_id])
        assert terminal["state"] == ("failed" if fail else "completed")
        del values[key]

    async def work() -> str:
        if fail:
            raise ValueError("synthetic failure")
        return "done"

    monkeypatch.setattr(jobs, "admit_activity", AsyncMock(return_value="fixture"))
    monkeypatch.setattr(jobs, "admitted_activity", activity)
    monkeypatch.setattr(jobs, "cache_set", save)
    monkeypatch.setattr(jobs, "cache_delete", remove)
    await jobs.submit_job(work, task_id=job_id)
    await asyncio.gather(*jobs._running_tasks)
    assert f"{job_id}:hb" not in values


@pytest.mark.asyncio
async def test_live_job_status_detects_an_orphan_without_hiding_redis_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    running = json.dumps({"state": "running", "result": None})
    read = AsyncMock(side_effect=[(running, "1"), (running, None), TimeoutError()])
    monkeypatch.setattr(jobs.redis_client, "mget", read)

    assert (await jobs.get_live_job_status("demo")) == json.loads(running)
    assert (await jobs.get_live_job_status("demo")) == {
        "state": "interrupted", "result": None,
    }
    with pytest.raises(TimeoutError):
        await jobs.get_live_job_status("demo")
    read.assert_awaited_with(["demo", "demo:hb"])
