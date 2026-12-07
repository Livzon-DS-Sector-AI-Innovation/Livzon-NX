import asyncio
import socket
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from httpx import AsyncClient
from watchfiles import Change
from watchfiles._rust_notify import WatchfilesRustInternalError

from app.core import dev_reload


@pytest.mark.asyncio
async def test_source_watcher_recovers_without_requesting_a_reload_during_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    changes = asyncio.Event()
    retry_started = asyncio.Event()
    watch_ready = asyncio.Event()
    source_saved = asyncio.Event()

    async def failing_watch() -> AsyncIterator[set[tuple[Change, str]]]:
        yield set()
        raise ExceptionGroup(
            "unhandled errors in a TaskGroup",
            [WatchfilesRustInternalError("Cannot allocate memory (os error 12)")],
        )

    async def recovered_watch() -> AsyncIterator[set[tuple[Change, str]]]:
        retry_started.set()
        await watch_ready.wait()
        yield set()
        await source_saved.wait()
        yield {(Change.modified, "main.py")}
        await asyncio.Future[None]()

    watch = Mock(side_effect=[failing_watch(), recovered_watch()])
    monkeypatch.setattr(dev_reload, "awatch", watch)
    watcher = asyncio.create_task(dev_reload._watch_source(changes))
    try:
        async with asyncio.timeout(5):
            await retry_started.wait()
            assert not changes.is_set()
            assert watch.call_args.kwargs["yield_on_timeout"] is True
            watch_ready.set()
            await changes.wait()
            changes.clear()
            source_saved.set()
            await changes.wait()
    finally:
        watcher.cancel()
        with pytest.raises(asyncio.CancelledError):
            await watcher


@pytest.mark.asyncio
async def test_login_is_available_while_the_old_server_drains_its_schedulers(tmp_path):
    app = FastAPI()
    draining = asyncio.Event()
    drained = asyncio.Event()
    history_path = tmp_path / "schedule.json"
    history = {"main": {"mirror": datetime(2026, 11, 27, tzinfo=UTC)}}

    async def drain_schedulers():
        draining.set()
        await drained.wait()
        return history

    @app.get("/login")
    async def login():
        return RedirectResponse("/authorize", status_code=302)

    app.state.dev_drain_schedulers = drain_schedulers
    config = uvicorn.Config(app, access_log=False, log_config=None)
    server = dev_reload._DevelopmentServer(config, app, history_path)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        running = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with (
                asyncio.timeout(5),
                AsyncClient(base_url=f"http://127.0.0.1:{port}") as client,
            ):
                while not server.started:
                    await asyncio.sleep(0.01)
                response = await client.get("/login", headers={"Connection": "close"})
                assert response.status_code == 302
                server.should_exit = True
                await draining.wait()
                response = await client.get("/login")
                assert response.status_code == 302
                assert response.headers["location"] == "/authorize"
                assert not history_path.exists()
        finally:
            drained.set()
            server.should_exit = True
            await running
    assert (
        dev_reload._SCHEDULE_HISTORY.validate_json(history_path.read_bytes()) == history
    )


@pytest.mark.parametrize("handover", [True, False])
def test_worker_import_does_not_start_the_lifespan(monkeypatch, tmp_path, handover):
    import app.main as main

    app = SimpleNamespace(state=SimpleNamespace())
    monkeypatch.setattr(main, "app", app)
    history_path = tmp_path / "schedule.json"
    history = {"main": {"mirror": datetime(2026, 11, 27, tzinfo=UTC)}}
    config = Mock()
    server = Mock()
    start_server = Mock(return_value=server)
    monkeypatch.setattr(uvicorn, "Config", Mock(return_value=config))
    monkeypatch.setattr(dev_reload, "_DevelopmentServer", start_server)
    supervisor, worker = socket.socketpair()
    with supervisor, worker, ThreadPoolExecutor(1) as pool:
        supervisor.settimeout(3)
        task = pool.submit(dev_reload._run_worker, worker.detach(), history_path)
        try:
            assert supervisor.recv(1) == b"R"
            config.load.assert_called_once()
            start_server.assert_not_called()
            if handover:
                # The old worker finishes draining after the replacement imports.
                dev_reload._save_schedule_history(history_path, history)
                supervisor.sendall(b"S")
        finally:
            supervisor.shutdown(socket.SHUT_RDWR)
        task.result(timeout=3)
    if handover:
        start_server.assert_called_once_with(config, app, history_path)
        server.run.assert_called_once_with()
        assert app.state.dev_schedule_history == history
    else:
        start_server.assert_not_called()


@pytest.mark.asyncio
async def test_replacement_imports_before_the_old_worker_is_stopped(
    monkeypatch, tmp_path
):
    changes = asyncio.Event()
    importing = asyncio.Event()
    imported = asyncio.Event()
    second_stopped = asyncio.Event()
    workers = [SimpleNamespace(pid=1), SimpleNamespace(pid=2)]
    first_channel, first_worker = socket.socketpair()
    second_channel, second_worker = socket.socketpair()
    prepared = iter(zip(workers, [first_channel, second_channel], strict=True))

    async def prepare(_history_path):
        process, channel = next(prepared)
        if process is workers[1]:
            importing.set()
            await imported.wait()
        return process, channel

    async def stop(process):
        if process is workers[0]:
            # The replacement must remain parked until shutdown is complete.
            with pytest.raises(BlockingIOError):
                second_worker.recv(1)
        if process is workers[1]:
            second_stopped.set()

    stop_worker = AsyncMock(side_effect=stop)
    monkeypatch.setattr(dev_reload, "_prepare_worker", prepare)
    monkeypatch.setattr(dev_reload, "_stop_worker", stop_worker)
    loop = asyncio.get_running_loop()
    for channel in (first_channel, first_worker, second_channel, second_worker):
        channel.setblocking(False)

    changes.set()
    supervisor = asyncio.create_task(
        dev_reload._reload_on_changes(changes, tmp_path / "schedule.json")
    )
    try:
        async with asyncio.timeout(3):
            assert await loop.sock_recv(first_worker, 1) == b"S"
            changes.set()
            await importing.wait()
            stop_worker.assert_not_awaited()
            imported.set()
            assert await loop.sock_recv(second_worker, 1) == b"S"
            stop_worker.assert_awaited_once_with(workers[0])
    finally:
        supervisor.cancel()
        with pytest.raises(asyncio.CancelledError):
            await supervisor
        first_worker.close()
        second_worker.close()
    assert second_stopped.is_set()


@pytest.mark.asyncio
async def test_failed_import_leaves_the_current_worker_running(monkeypatch, tmp_path):
    changes = asyncio.Event()
    failed = asyncio.Event()
    worker = object()
    channel, worker_socket = socket.socketpair()
    channel.setblocking(False)
    worker_socket.setblocking(False)

    async def fail_import(_history_path):
        failed.set()
        return None

    prepare = AsyncMock(return_value=(worker, channel))
    stop = AsyncMock()
    monkeypatch.setattr(dev_reload, "_prepare_worker", prepare)
    monkeypatch.setattr(dev_reload, "_stop_worker", stop)

    changes.set()
    supervisor = asyncio.create_task(
        dev_reload._reload_on_changes(changes, tmp_path / "schedule.json")
    )
    try:
        async with asyncio.timeout(3):
            assert await asyncio.get_running_loop().sock_recv(worker_socket, 1) == b"S"
            prepare.side_effect = fail_import
            changes.set()
            await failed.wait()
            stop.assert_not_awaited()
    finally:
        supervisor.cancel()
        with pytest.raises(asyncio.CancelledError):
            await supervisor
        worker_socket.close()
    stop.assert_awaited_once_with(worker)
