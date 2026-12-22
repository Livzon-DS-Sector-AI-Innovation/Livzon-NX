import asyncio
import socket
import sys
from types import ModuleType
from unittest.mock import AsyncMock

import pytest
import uvicorn
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core import dev_hot, dev_reload

API = """from fastapi import APIRouter
router = APIRouter()
class Service:
    def value(self):
        return 'old'
service = Service()
@router.get('/value')
async def read():
    return service.value()
"""


@pytest.fixture
def load_module(monkeypatch, tmp_path):
    monkeypatch.setattr(dev_hot, "_sources", {})

    def load(label, source):
        path = tmp_path / f"{label}.py"
        path.write_text(source)
        name = f"app.modules.sample.{label}"
        module = ModuleType(name)
        module.__file__ = str(path)
        monkeypatch.setitem(sys.modules, name, module)
        dev_hot.SourceLoader(name, str(path)).exec_module(module)
        return path, module

    return load


@pytest.fixture
def loaded(load_module):
    return load_module("api", API)


@pytest.mark.asyncio
async def test_batch_updates_imported_helpers_methods_and_registered_routes(
    loaded, load_module, tmp_path
):
    path, module = loaded
    helper, library = load_module("helper", "def text(): return 'initial'")
    module.text = library.text
    app = FastAPI()
    app.include_router(module.router)
    server = dev_reload._DevelopmentServer(uvicorn.Config(app), app, tmp_path)
    paths = {str(path), str(helper)}
    path.write_text(
        API.replace("'old'", "'new'").replace(
            "return service.value()", "return text() + service.value()"
        )
    )
    helper.write_text("def text(): return 'batch-'")
    parent, child = socket.socketpair()
    with parent, child:
        parent.setblocking(False)
        child.setblocking(False)
        server.handover_channel = child
        parent.send(dev_reload._encode_edits(paths))
        await server._receive_update(child)
        assert parent.recv(1) == dev_reload._UPDATED
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/value")).json() == "batch-new"
        helper.write_text("def text(): return 'again-'")
        path.write_text(path.read_text() + "\n# formatting only\n")
        assert await dev_hot.update_batch(paths)
        assert (await client.get("/value")).json() == "again-new"


@pytest.mark.asyncio
async def test_mixed_batch_cannot_partially_change_live_code(loaded, load_module):
    path, module = loaded
    other, second = load_module("other", API)
    before = dev_hot._sources.copy()
    path.write_text(API.replace("'old'", "'new'"))
    other.write_text(API.replace("/value", "/changed"))
    assert not await dev_hot.update_batch({str(path), str(other)})
    assert dev_hot._sources == before
    assert await module.read() == await second.read() == "old"
    other.write_text(API.replace("'old'", "'second'"))
    assert await dev_hot.update_batch({str(path), str(other)})
    assert await module.read() == "new"
    assert await second.read() == "second"


@pytest.mark.asyncio
async def test_unfinished_save_keeps_original_batch_until_corrected(
    loaded, load_module
):
    path, module = loaded
    other, second = load_module("other", API)
    path.write_text(API.replace("'old'", "'ready'"))
    other.write_text(API + "\ninvalid syntax")
    with pytest.raises(dev_hot.EditPendingError):
        await dev_hot.update_batch({str(path), str(other)})
    assert await module.read() == await second.read() == "old"
    other.write_text(API.replace("'old'", "'fixed'"))
    assert await dev_hot.update_batch({str(path), str(other)})
    assert await module.read() == "ready"
    assert await second.read() == "fixed"


@pytest.mark.asyncio
async def test_rapid_saves_reach_live_handlers_without_restarting(
    load_module, monkeypatch, tmp_path
):
    files = [load_module(f"sample{i}", API) for i in range(3)]
    app = FastAPI()
    for i, (_, module) in enumerate(files):
        app.include_router(module.router, prefix=f"/{i}")
    server = dev_reload._DevelopmentServer(uvicorn.Config(app), app, tmp_path)
    parent, child = socket.socketpair(
        type=socket.SOCK_SEQPACKET if sys.platform == "linux" else socket.SOCK_STREAM
    )
    parent.setblocking(False)
    child.setblocking(False)
    # On Windows the test stream sends just one request per acknowledgement.
    if not hasattr(socket, "SOCK_SEQPACKET"):
        monkeypatch.setattr(socket, "SOCK_SEQPACKET", socket.SOCK_STREAM, raising=False)
    monkeypatch.setattr(dev_reload, "_ADDRESS", ("127.0.0.1", 0))
    monkeypatch.setattr(dev_reload, "_source_roots", lambda: (tmp_path,))
    monkeypatch.setenv("WATCHFILES_FORCE_POLLING", "true")
    monkeypatch.setenv("WATCHFILES_POLL_DELAY_MS", "20")
    prepare = AsyncMock(return_value=(object(), parent))
    monkeypatch.setattr(dev_reload, "_prepare_worker", prepare)
    monkeypatch.setattr(dev_reload, "_stop_worker", AsyncMock())
    changed = asyncio.Event()
    edits: set[str] = set()
    barrier = dev_reload._PollBarrier()
    watcher = asyncio.create_task(dev_reload._watch_source(changed, edits, barrier))
    reload_task = asyncio.create_task(
        dev_reload._reload_on_changes(
            changed, tmp_path / "schedule.json", edits, barrier
        )
    )

    async def worker():
        while await server._receive_update(child):
            pass

    tasks = [watcher, reload_task]
    try:
        async with asyncio.timeout(6):
            assert await asyncio.get_running_loop().sock_recv(child, 1) == b"S"
            tasks.append(asyncio.create_task(worker()))
            for version in range(8):
                for i, (path, _) in enumerate(files):
                    source = API.replace("'old'", str(10 * version + i))
                    if i == 1:
                        temporary = path.with_suffix(".tmp")
                        temporary.write_text(source)
                        temporary.replace(path)
                    else:
                        path.write_text(source)
                    await asyncio.sleep(0.012)
            while any(
                module.service.value() != 70 + i for i, (_, module) in enumerate(files)
            ):
                await asyncio.sleep(0.01)
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                for i in range(3):
                    response = await client.get(f"/{i}/value")
                    assert response.status_code == 200 and response.json() == 70 + i
            prepare.assert_awaited_once()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        child.close()


@pytest.mark.asyncio
async def test_overlapping_save_retries_without_third_edit(loaded, monkeypatch):
    path, module = loaded
    path.write_text(API.replace("'old'", "'intermediate'"))
    prepare = dev_hot._prepare_batch

    def save_during_validation(sources):
        changes = prepare(sources)
        path.write_text(API.replace("'old'", "'last'"))
        return changes

    monkeypatch.setattr(dev_hot, "_prepare_batch", save_during_validation)
    with pytest.raises(dev_hot.EditConflictError):
        await dev_hot.update_batch({str(path)})
    assert await module.read() == "old"
    assert await dev_hot.update_batch({str(path)})
    assert await module.read() == "last"


@pytest.mark.asyncio
async def test_pending_batch_merges_saves_during_validation(monkeypatch, tmp_path):
    edits: set[str] = set()
    changes = asyncio.Event()
    changed = asyncio.Event()
    parent, child = socket.socketpair()
    parent.setblocking(False)
    child.setblocking(False)
    batches = []

    async def update(channel, paths):
        assert channel is parent
        batches.append(paths)
        if len(batches) == 1:
            edits.add("second.py")
            changes.set()
            raise dev_hot.EditPendingError
        changed.set()
        return True

    prepare = AsyncMock(return_value=(object(), parent))
    monkeypatch.setattr(dev_reload, "_prepare_worker", prepare)
    monkeypatch.setattr(dev_reload, "_stop_worker", AsyncMock())
    monkeypatch.setattr(dev_reload, "_ADDRESS", ("127.0.0.1", 0))
    monkeypatch.setattr(dev_reload, "_try_update", update)
    task = asyncio.create_task(
        dev_reload._reload_on_changes(changes, tmp_path / "history", edits)
    )
    try:
        async with asyncio.timeout(3):
            changes.set()
            assert await asyncio.get_running_loop().sock_recv(child, 1) == b"S"
            edits.add("first.py")
            changes.set()
            await changed.wait()
            assert batches == [{"first.py"}, {"first.py", "second.py"}]
            prepare.assert_awaited_once()
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        child.close()


@pytest.mark.asyncio
async def test_batch_rejects_incompatible_second_body_in_same_module(loaded):
    path, module = loaded
    path.write_text(
        API.replace("'old'", "'new'").replace("return service.value()", "yield 1")
    )
    assert not await dev_hot.update_batch({str(path)})
    assert await module.read() == "old"


@pytest.mark.asyncio
async def test_body_edit_reaches_registered_routes_and_existing_instances(loaded):
    path, module = loaded
    app = FastAPI()
    app.include_router(module.router)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        assert (await c.get("/value")).json() == "old"
        path.write_text(API.replace("'old'", "'new'"))
        assert await dev_hot.update_batch({str(path)})
        assert (await c.get("/value")).json() == "new"
        path.write_text(path.read_text().replace("return service.value()", "return 42"))
        assert await dev_hot.update_batch({str(path)})
        assert (await c.get("/value")).json() == 42
        assert module.service.value() == "new"


@pytest.mark.asyncio
async def test_worker_control_channel_acknowledges_only_compatible_edits(
    loaded, tmp_path
):
    path, module = loaded
    app = FastAPI()
    server = dev_reload._DevelopmentServer(uvicorn.Config(app), app, tmp_path)
    parent, child = socket.socketpair()
    with parent, child:
        parent.setblocking(False)
        child.setblocking(False)
        server.handover_channel = child
        path.write_text(API.replace("'old'", "'new'"))
        parent.send(bytes(path))
        await server._receive_update(child)
        assert parent.recv(1) == dev_reload._UPDATED
        assert module.service.value() == "new"
        path.write_text(API.replace("/value", "/other"))
        parent.send(bytes(path))
        await server._receive_update(child)
        assert parent.recv(1) != dev_reload._UPDATED
        assert module.service.value() == "new"


@pytest.mark.parametrize(
    "change",
    [
        API.replace("read()", "read(user: str)"),
        API.replace("/value", "/other"),
        API.replace("class Service:", "class Service:\n    active = True"),
        API.replace("return service.value()", "yield 42"),
        API + "\nraise RuntimeError()",
    ],
)
@pytest.mark.asyncio
async def test_unsafe_changes_leave_active_handlers_intact(loaded, change):
    path, module = loaded
    path.write_text(change.replace("'old'", "'new'"))
    assert not await dev_hot.update_batch({str(path)})
    assert module.service.value() == "old"
    assert await module.read() == "old"
