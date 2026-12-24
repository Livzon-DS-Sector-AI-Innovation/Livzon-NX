import asyncio
import os
import py_compile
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

from app.core import dev_hot, dev_reload


@pytest.fixture(autouse=True)
def loopback_listener(monkeypatch):
    monkeypatch.setattr(dev_reload, "_ADDRESS", ("127.0.0.1", 0))


@pytest.mark.asyncio
async def test_polling_tracks_fast_edits_runtime_data_and_removal(
    monkeypatch, tmp_path
):
    app = tmp_path / "app"
    runtime = tmp_path / "runtime"
    app.mkdir()
    runtime.mkdir()
    (app / "__pycache__").mkdir()
    (app / "node_modules").mkdir()
    source = app / "api.py"
    source.write_text("a")
    os.utime(source, ns=(1700000000000000000,) * 2)
    monkeypatch.setattr(dev_reload, "_source_roots", lambda: (app, runtime))
    monkeypatch.setenv("WATCHFILES_FORCE_POLLING", "true")
    monkeypatch.setenv("WATCHFILES_POLL_DELAY_MS", "20")
    changes = asyncio.Event()
    watcher = asyncio.create_task(dev_reload._watch_source(changes))

    async def changed():
        await asyncio.wait_for(changes.wait(), timeout=3)
        changes.clear()

    try:
        await changed()  # Establish the baseline before the first worker starts.
        (app / "__pycache__" / "cached.py").touch()
        (app / "node_modules" / "package.json").touch()
        (app / "notes.txt").touch()
        await asyncio.sleep(0.1)
        assert not changes.is_set()
        source.write_text("b")
        os.utime(source, ns=(1700000000100000000,) * 2)
        await changed()
        os.utime(source, ns=(1699999999000000000,) * 2)
        await changed()
        (runtime / "workflow.py").touch()
        await changed()
        (app / "catalog.json").touch()
        await changed()
        source.unlink()
        await changed()
    finally:
        watcher.cancel()
        with pytest.raises(asyncio.CancelledError):
            await watcher


@pytest.mark.asyncio
async def test_staggered_api_saves_publish_one_batch(tmp_path, monkeypatch):
    files = [tmp_path / f"{name}.py" for name in ("schema", "service", "api")]
    for path in files:
        path.write_text("old")
    monkeypatch.setattr(dev_reload, "_source_roots", lambda: (tmp_path,))
    monkeypatch.setenv("WATCHFILES_FORCE_POLLING", "true")
    monkeypatch.setenv("WATCHFILES_POLL_DELAY_MS", "20")
    changes = asyncio.Event()
    edits = set()
    detected = asyncio.Event()
    prioritize = dev_reload._FileIndex.prioritize

    def observe(index, paths):
        prioritize(index, paths)
        detected.set()

    monkeypatch.setattr(dev_reload._FileIndex, "prioritize", observe)
    watcher = asyncio.create_task(dev_reload._watch_source(changes, edits))
    try:
        async with asyncio.timeout(3):
            await changes.wait()
            changes.clear()
            files[0].write_text("first")
            await detected.wait()
            for path in files[1:]:
                await asyncio.sleep(0.033)
                path.write_text("updated")
            await changes.wait()
            assert edits == set(map(str, files))
    finally:
        watcher.cancel()
        with pytest.raises(asyncio.CancelledError):
            await watcher


def test_reload_ignores_stale_host_bytecode_from_same_second(tmp_path, capsys):
    module = tmp_path / "sample_worker.py"
    timestamp = 1700000000
    module.write_text("print('old')")
    os.utime(module, (timestamp, timestamp))
    py_compile.compile(
        str(module),
        doraise=True,
        invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP,
    )
    module.write_text("print('new')")
    os.utime(module, (timestamp, timestamp))
    loader = dev_hot.SourceLoader("sample_worker", str(module))
    exec(loader.get_code("sample_worker"), {})
    assert capsys.readouterr().out.strip() == "new"


def test_cached_scan_reuses_handles_and_detects_replace_rename_delete(
    tmp_path, monkeypatch
):
    source = tmp_path / "api.py"
    source.write_bytes(b"old")
    with dev_reload._FileIndex((tmp_path,)) as index:
        first = index.scan()
        scan = Mock(wraps=dev_reload._scan_directory)
        monkeypatch.setattr(dev_reload, "_scan_directory", scan)
        assert index.scan() == first
        if hasattr(os, "O_PATH"):
            scan.assert_not_called()
        source.write_bytes(b"edited")
        assert index.scan() != first
        other = tmp_path / "swap.tmp"
        other.write_bytes(b"new")
        other.replace(source)
        rebuild = Mock(wraps=index._rebuild)
        monkeypatch.setattr(index, "_rebuild", rebuild)
        assert index.scan()[str(source)][1] == 3
        if hasattr(os, "O_PATH"):
            rebuild.assert_not_called()
        source.write_bytes(b"after replace")
        assert index.scan()[str(source)][1] == 13
        directory = tmp_path / "nested"
        directory.mkdir()
        moved = source.rename(directory / "data.json")
        assert set(index.scan()) == {str(moved)}
        moved.unlink()
        directory.rmdir()
        assert index.scan() == {}
    assert not index.handles


def test_cached_scan_falls_back_when_handles_are_unavailable(tmp_path, monkeypatch):
    path = tmp_path / "a.py"
    path.write_bytes(b"a")
    with dev_reload._FileIndex((tmp_path,)) as index:
        monkeypatch.setattr(os, "open", Mock(side_effect=OSError("limit")))
        assert index.scan()[str(path)][1] == 1
        assert not index.handles
        path.write_bytes(b"ab")
        assert index.scan()[str(path)][1] == 2


@pytest.mark.skipif(not hasattr(os, "O_PATH"), reason="Linux index")
def test_periodic_audit_never_blocks_scan_or_publishes_stale_result(
    tmp_path, monkeypatch
):
    from threading import Event

    source = tmp_path / "api.py"
    source.write_bytes(b"initial")
    with dev_reload._FileIndex((tmp_path,)) as index:
        baseline = index.scan()
        blocked = Event()
        release = Event()
        scan = dev_reload._scan_directory

        def slow_scan(directory):
            result = scan(directory)
            blocked.set()
            release.wait(3)
            return result

        monkeypatch.setattr(dev_reload, "_scan_directory", slow_scan)
        monkeypatch.setattr(index, "_rebuild", Mock(side_effect=AssertionError))
        index.audit_at = 0
        try:
            assert index.scan() == baseline
            assert blocked.wait(2)
            source.write_bytes(b"new")
            current = index.scan()
            assert current[str(source)][1] == 3
            assert not release.is_set()
        finally:
            release.set()
        index.audit.result(timeout=2)
        assert index.scan() == current


@pytest.mark.skipif(not hasattr(os, "O_PATH"), reason="Linux index")
def test_cached_scan_batches_stats_without_losing_tail(tmp_path, monkeypatch):
    paths = [tmp_path / f"part{i}.py" for i in range(53)]
    for path in paths:
        path.write_bytes(b"initial")
    with dev_reload._FileIndex((tmp_path,)) as index:
        index.scan()
        submit = Mock(wraps=index.pool.submit)
        monkeypatch.setattr(index.pool, "submit", submit)
        for i, path in enumerate(paths):
            path.write_bytes(b"x" * i)
        snapshot = index.scan()
        assert [snapshot[str(p)][1] for p in paths] == list(range(len(paths)))
        assert 1 < submit.call_count < len(paths)


@pytest.mark.skipif(not hasattr(os, "O_PATH"), reason="Linux index")
def test_settle_checks_neighbors_then_continues_rotation(tmp_path):
    active = tmp_path / "active"
    active.mkdir()
    source = active / "a.py"
    source.write_bytes(b"a")
    with dev_reload._FileIndex((tmp_path,)) as index:
        index.scan()
        index.prioritize({str(source)})
        neighbor = active / "new.py"
        neighbor.write_bytes(b"new")
        assert index.scan(partial=True, settle=True)[str(neighbor)][1] == 3
        other = tmp_path / "other.py"
        other.write_bytes(b"elsewhere")
        for _ in range(10):
            index.prioritize({str(source)})
            index.scan(partial=True, settle=True)
            current = index.scan(partial=True)
        assert current[str(other)][1] == 9


@pytest.mark.skipif(not hasattr(os, "O_PATH"), reason="Linux index")
def test_recent_scan_does_not_wait_for_or_regress_to_old_background_batch(
    tmp_path, monkeypatch
):
    from threading import Event

    files = [tmp_path / f"file{i}.py" for i in range(40)]
    for path in files:
        path.write_bytes(b"a")
    with dev_reload._FileIndex((tmp_path,)) as index:
        index.scan()
        first, later, cold = (
            next(p for p in part if p in index.latest) for part in index.parts[:3]
        )
        index.prioritize({later})
        started, release = Event(), Event()
        read = index._stat_group

        def slow(paths):
            result = read(paths)
            if first in paths and not started.is_set():
                started.set()
                release.wait(3)
            return result

        monkeypatch.setattr(index, "_stat_group", slow)
        try:
            index.poll()
            assert started.wait(1)
            index.prioritize({first})
            with open(first, "wb") as target:
                target.write(b"new")
            assert index.poll()[first][1] == 3
            assert not release.is_set()
        finally:
            release.set()
        for job in index.pending:
            job.result(timeout=2)
        assert index.poll()[first][1] == 3
        with open(cold, "wb") as target:
            target.write(b"cold")
        for _ in range(2):
            for job in index.pending:
                job.result(timeout=2)
            current = index.poll()
        assert current[cold][1] == 4
        assert index.scan() == dev_reload._snapshot((tmp_path,))


@pytest.mark.skipif(not hasattr(os, "O_PATH"), reason="Linux index")
def test_idle_scan_spreads_mount_reads_and_full_confirmation_sees_all(tmp_path):
    files = [tmp_path / f"file{i}.py" for i in range(55)]
    for path in files:
        path.write_bytes(b"0")
    with dev_reload._FileIndex((tmp_path,)) as index:
        index.scan()
        for path in files:
            path.write_bytes(b"12")
        first = index.scan(partial=True)
        assert 0 < sum(stamp[1] == 2 for stamp in first.values()) < len(files)
        assert index.scan() == dev_reload._snapshot((tmp_path,))
        for path in files:
            path.write_bytes(b"123")
        for _ in index.parts:
            current = index.scan(partial=True)
        assert current == dev_reload._snapshot((tmp_path,))


def test_cached_scan_prioritizes_recent_edits_without_starving_other_files(tmp_path):
    active = tmp_path / "active"
    active.mkdir()
    first, second = active / "a.py", active / "b.py"
    cold = [tmp_path / f"other{i}.py" for i in range(60)]
    for path in [first, second, *cold]:
        path.write_bytes(b"a")
    with dev_reload._FileIndex((tmp_path,)) as index:
        baseline = index.scan()
        index.prioritize({str(first)})
        second.write_bytes(b"new")
        for path in cold:
            path.write_bytes(b"new")
        current = index.scan(partial=True)
        assert current[str(second)][1] == 3
        assert baseline[str(second)][1] == 1
        for i in range(10):
            first.write_bytes(b"b" * (i + 2))
            index.prioritize({str(first)})
            current = index.scan(partial=True)
            assert current[str(first)][1] == i + 2
        assert all(current[str(path)][1] == 3 for path in cold)
        assert current == dev_reload._snapshot((tmp_path,))


@pytest.mark.asyncio
async def test_poll_check_merges_saves_before_falling_back(monkeypatch, tmp_path):
    changes = asyncio.Event()
    edits = set()
    barrier = dev_reload._PollBarrier()
    parent, child = socket.socketpair()
    parent.setblocking(False)
    child.setblocking(False)
    prepared = AsyncMock(return_value=(object(), parent))
    applied = asyncio.Event()
    seen = []

    async def attempt(channel, paths):
        assert not barrier.idle.is_set()
        seen.append(paths)
        if len(seen) == 1:
            return False
        applied.set()
        return True

    monkeypatch.setattr(dev_reload, "_prepare_worker", prepared)
    monkeypatch.setattr(dev_reload, "_stop_worker", AsyncMock())
    monkeypatch.setattr(dev_reload, "_try_update", attempt)
    task = asyncio.create_task(
        dev_reload._reload_on_changes(
            changes, tmp_path / "schedule.json", edits, barrier
        )
    )
    try:
        async with asyncio.timeout(3):
            changes.set()
            await asyncio.get_running_loop().sock_recv(child, 1)
            edits.add("a.py")
            changes.set()
            await barrier.requested.wait()
            assert barrier.idle.is_set()
            edits.add("b.py")
            changes.set()
            barrier.complete.set()
            await applied.wait()
            assert seen == [{"a.py"}, {"a.py", "b.py"}]
            prepared.assert_awaited_once()
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        child.close()


@pytest.mark.asyncio
async def test_control_socket_does_not_wait_for_server_tick(tmp_path, monkeypatch):
    app = FastAPI()
    server = dev_reload._DevelopmentServer(uvicorn.Config(app), app, tmp_path)
    blocked = asyncio.Event()
    monkeypatch.setattr(uvicorn.Server, "main_loop", lambda self: blocked.wait())
    update = AsyncMock(return_value=True)
    monkeypatch.setattr(dev_hot, "update_batch", update)
    parent, child = socket.socketpair()
    with parent, child:
        parent.setblocking(False)
        child.setblocking(False)
        server.handover_channel = child
        running = asyncio.create_task(server.main_loop())
        try:
            async with asyncio.timeout(2):
                parent.send(b"a.py\0b.py")
                assert await asyncio.get_running_loop().sock_recv(parent, 1) == b"U"
                update.assert_awaited_once_with({"a.py", "b.py"}, application=app)
        finally:
            blocked.set()
            await running


@pytest.mark.asyncio
async def test_background_burst_coalesces_until_quiet_with_deadline():
    changes = asyncio.Event()
    async with asyncio.timeout(2):
        waiting = asyncio.create_task(
            dev_reload._settle_background(changes, quiet=0.1, limit=1)
        )
        for _ in range(4):
            await asyncio.sleep(0.04)
            assert not waiting.done()
            changes.set()
        await waiting
        assert not changes.is_set()
        await dev_reload._settle_background(changes, quiet=10, limit=0.05)


@pytest.mark.asyncio
async def test_background_worker_drains_before_restarting(monkeypatch, tmp_path):
    changes = asyncio.Event()
    draining = asyncio.Event()
    release = asyncio.Event()
    restarted = asyncio.Event()
    first = Mock(pid=1, returncode=None, wait=AsyncMock(side_effect=release.wait))
    first.terminate.side_effect = draining.set
    second_done = asyncio.Event()
    second = Mock(pid=2, returncode=None, wait=AsyncMock(side_effect=second_done.wait))
    second.terminate.side_effect = second_done.set

    async def launch(*args):
        assert args[-3:] == ("-m", "app.core.dev_hot", "sample.worker")
        if not draining.is_set():
            return first
        assert release.is_set()
        restarted.set()
        return second

    spawn = AsyncMock(side_effect=launch)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    task = asyncio.create_task(dev_reload._run_background(changes, "sample.worker"))
    try:
        async with asyncio.timeout(3):
            await asyncio.sleep(0)
            changes.set()
            await draining.wait()
            changes.set()
            assert spawn.await_count == 1
            release.set()
            await restarted.wait()
            await asyncio.sleep(0)
            second.terminate.assert_not_called()
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    second.terminate.assert_called_once()
    assert spawn.await_count == 2


@pytest.mark.asyncio
async def test_worker_crash_propagates_to_compose(monkeypatch, tmp_path):
    worker = Mock(pid=1, returncode=1, wait=AsyncMock(return_value=1))
    monkeypatch.setattr(
        asyncio, "create_subprocess_exec", AsyncMock(return_value=worker)
    )
    with pytest.raises(RuntimeError, match="exited with code 1"):
        await dev_reload._run_background(asyncio.Event(), "sample.worker")
    worker.terminate.assert_not_called()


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
    monkeypatch.setenv("WATCHFILES_FORCE_POLLING", "false")
    monkeypatch.setattr(dev_reload, "awatch", watch)
    watcher = asyncio.create_task(dev_reload._watch_source(changes))
    try:
        async with asyncio.timeout(5):
            await changes.wait()
            changes.clear()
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
    supervisor, channel = socket.socketpair()
    server.handover_channel = channel
    channel.setblocking(False)
    supervisor.setblocking(False)
    with socket.socket() as listener, supervisor, channel:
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
                with pytest.raises(BlockingIOError):
                    supervisor.recv(1)
        finally:
            drained.set()
            server.should_exit = True
            await running
        assert supervisor.recv(1) == b"D"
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
    with supervisor, worker, socket.socket() as listener, ThreadPoolExecutor(1) as pool:
        supervisor.settimeout(3)
        task = pool.submit(
            dev_reload._run_worker, worker.detach(), history_path, listener
        )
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
        server.run.assert_called_once_with(sockets=[listener])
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
    release_process = asyncio.Event()
    workers = [SimpleNamespace(pid=1), SimpleNamespace(pid=2)]
    first_channel, first_worker = socket.socketpair()
    second_channel, second_worker = socket.socketpair()
    prepared = iter(zip(workers, [first_channel, second_channel], strict=True))

    async def prepare(_history_path, _listener):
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
            first_worker.send(b"D")
            await release_process.wait()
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
            assert await loop.sock_recv(second_worker, 1) == b"P"
            stop_worker.assert_not_awaited()
            await loop.sock_sendall(second_worker, b"W")
            # The API can start after lifespan shutdown, before interpreter exit.
            assert await loop.sock_recv(second_worker, 1) == b"S"
            release_process.set()
            assert await loop.sock_recv(first_worker, 1) == b""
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

    async def fail_import(_history_path, _listener):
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


@pytest.mark.asyncio
async def test_workbook_connection_survives_gap_between_workers(monkeypatch, tmp_path):
    """A new connection must queue even after the old worker closes its copy."""
    changes = asyncio.Event()
    workers = [SimpleNamespace(pid=1), SimpleNamespace(pid=2)]
    channels = [socket.socketpair(), socket.socketpair()]
    listeners = []
    loop = asyncio.get_running_loop()
    for pair in channels:
        for endpoint in pair:
            endpoint.setblocking(False)

    async def prepare(_history, listener):
        index = len(listeners)
        listeners.append(listener.dup())
        return workers[index], channels[index][0]

    async def stop(worker):
        if worker:
            index = workers.index(worker)
            listeners[index].close()
            channels[index][1].close()

    monkeypatch.setattr(dev_reload, "_prepare_worker", prepare)
    monkeypatch.setattr(dev_reload, "_stop_worker", stop)
    changes.set()
    task = asyncio.create_task(
        dev_reload._reload_on_changes(changes, tmp_path / "schedule.json")
    )
    try:
        async with asyncio.timeout(5):
            assert await loop.sock_recv(channels[0][1], 1) == b"S"
            address = listeners[0].getsockname()
            changes.set()
            assert await loop.sock_recv(channels[1][1], 1) == b"P"
            await loop.sock_sendall(channels[1][1], b"W")
            assert await loop.sock_recv(channels[1][1], 1) == b"S"
            assert listeners[0].fileno() == -1
            # The replacement has not started accepting traffic yet.
            with socket.socket() as client:
                client.setblocking(False)
                await loop.sock_connect(client, address)
                await loop.sock_sendall(
                    client, b"GET /api/v1/energy/reporting/workbook HTTP/1.0\r\n\r\n"
                )
                listeners[1].setblocking(False)
                connection, _ = await loop.sock_accept(listeners[1])
                with connection:
                    assert await loop.sock_recv(connection, 4) == b"GET "
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        for _, child in channels:
            child.close()


@pytest.mark.asyncio
async def test_replacement_restores_latest_history_only_after_release(tmp_path):
    path = tmp_path / "schedule.json"
    app = FastAPI()
    loop = asyncio.get_running_loop()
    supervisor, worker = socket.socketpair()
    with supervisor, worker:
        supervisor.setblocking(False)
        worker.setblocking(False)
        async with asyncio.timeout(3):
            wait = asyncio.create_task(dev_reload._wait_for_handover(app, worker, path))
            assert await loop.sock_recv(supervisor, 1) == b"W"
            assert not wait.done()
            assert not hasattr(app.state, "dev_schedule_history")
            history = {"main": {"mirror": datetime(2026, 12, 1, tzinfo=UTC)}}
            dev_reload._save_schedule_history(path, history)
            await loop.sock_sendall(supervisor, b"S")
            await wait
            assert app.state.dev_schedule_history == history


@pytest.mark.asyncio
async def test_failed_preflight_keeps_active_api(monkeypatch, tmp_path):
    changes = asyncio.Event()
    pairs = [socket.socketpair(), socket.socketpair()]
    for pair in pairs:
        for sock in pair:
            sock.setblocking(False)
    first, second = object(), object()
    prepare = AsyncMock(side_effect=[(first, pairs[0][0]), (second, pairs[1][0])])
    discarded = asyncio.Event()

    async def stop(worker):
        if worker is second:
            discarded.set()

    stopped = AsyncMock(side_effect=stop)
    monkeypatch.setattr(dev_reload, "_prepare_worker", prepare)
    monkeypatch.setattr(dev_reload, "_stop_worker", stopped)
    loop = asyncio.get_running_loop()
    task = asyncio.create_task(
        dev_reload._reload_on_changes(changes, tmp_path / "history")
    )
    try:
        async with asyncio.timeout(3):
            changes.set()
            assert await loop.sock_recv(pairs[0][1], 1) == b"S"
            changes.set()
            assert await loop.sock_recv(pairs[1][1], 1) == b"P"
            pairs[1][1].close()
            await discarded.wait()
            stopped.assert_awaited_once_with(second)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        for _, child in pairs:
            child.close()


@pytest.mark.asyncio
async def test_dev_preflight_stops_before_orphan_reconciliation(monkeypatch):
    import app.main as main
    from app.core import database, schema_guard
    from app.modules.quality.service import validation_review
    from app.platform.identity import rbac, service

    application = FastAPI()
    monkeypatch.setattr(
        main,
        "settings",
        SimpleNamespace(APP_ENV="development", APP_NAME="test", is_production=False),
    )
    monkeypatch.setattr(
        database, "async_session_factory", Mock(return_value=AsyncMock())
    )
    guard = AsyncMock()
    bootstrap = AsyncMock()
    permissions = AsyncMock()
    menus = AsyncMock()
    reconcile = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(schema_guard, "assert_database_schema_current", guard)
    monkeypatch.setattr(service, "bootstrap_local_users", bootstrap)
    monkeypatch.setattr(rbac, "seed_permissions", permissions)
    monkeypatch.setattr(rbac, "seed_menus", menus)
    monkeypatch.setattr(validation_review, "reconcile_orphaned_reviews", reconcile)
    application.state.dev_wait_for_handover = AsyncMock(
        side_effect=asyncio.CancelledError
    )
    with pytest.raises(asyncio.CancelledError):
        async with main.lifespan(application):
            pytest.fail("replacement must not serve before handover")
    for stage in (
        guard,
        bootstrap,
        permissions,
        menus,
        application.state.dev_wait_for_handover,
    ):
        stage.assert_awaited_once()
    reconcile.assert_not_awaited()
