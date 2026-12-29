import asyncio
import sys
from contextlib import asynccontextmanager

import pytest

from app import main
from app.core import feishu_worker


async def test_worker_recovers_and_closes(monkeypatch):
    worker = feishu_worker.FeishuWorker()

    async def spawn():
        return await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            "from app.shared.feishu_worker import serve; import asyncio,sys;"
            "import app.shared.feishu_worker as worker;"
            "from unittest.mock import AsyncMock;"
            "worker.dispatch=AsyncMock(return_value=dict(ok=True));"
            "asyncio.run(serve(sys.stdout.buffer))",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )

    monkeypatch.setattr(worker, "_spawn", spawn)
    await worker.start()
    try:
        assert await worker.call("safety.status") == {"ok": True}
        old = worker._process
        old.kill()
        await old.wait()
        async with asyncio.timeout(15):
            while worker._process in (None, old):
                await asyncio.sleep(0.1)
        new = worker._process
        assert await worker.call("hr.restart") == {"ok": True}
    finally:
        await worker.close()
    assert new.returncode == 0
    with pytest.raises(RuntimeError):
        await worker.call("hr.restart")


async def test_failed_startup_releases_worker(monkeypatch):
    from unittest.mock import AsyncMock

    worker = AsyncMock()

    @asynccontextmanager
    async def failing(app):
        feishu_worker.worker = worker
        raise ValueError
        yield

    monkeypatch.setattr(main, "lifespan", failing)
    with pytest.raises(ValueError):
        async with main.managed_lifespan(main.app):
            pytest.fail()
    worker.close.assert_awaited_once()
    assert feishu_worker.worker is None


async def test_cancelled_status_does_not_restart_or_leak_reply():
    from unittest.mock import AsyncMock, Mock

    worker = feishu_worker.FeishuWorker()
    reader = asyncio.StreamReader()
    writer = Mock(is_closing=Mock(return_value=False), drain=AsyncMock())
    process = Mock(returncode=None, stdin=writer, stdout=reader)
    worker._process = process
    call = asyncio.create_task(worker.call("safety.status"))
    await asyncio.sleep(0)
    writer.write.assert_called_once()
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    reader.feed_data(b'{"old":true}\n{"started":true}\n')
    assert await worker.call("hr.restart") == {"started": True}
    writer.close.assert_not_called()


async def test_worker_dispatch_is_limited_to_listener_operations(monkeypatch):
    from unittest.mock import AsyncMock

    from app.modules.hr.feishu import ws_client as hr
    from app.modules.safety.feishu import event_client as safety
    from app.modules.safety.reporting import listener as reporting
    from app.modules.warehouse import ws_client as warehouse
    from app.shared.feishu_worker import dispatch

    status = warehouse.WarehouseFeishuWsStatus(connected=True)
    monkeypatch.setattr(warehouse, "restart_ws_from_db", AsyncMock(return_value=status))
    monkeypatch.setattr(warehouse, "get_ws_status", AsyncMock(return_value=status))
    monkeypatch.setattr(warehouse, "stop_ws", AsyncMock())
    monkeypatch.setattr(hr, "start_hr_ws_if_configured", AsyncMock(return_value=True))
    monkeypatch.setattr(safety, "restart_ws", AsyncMock(return_value={"ok": True}))
    monkeypatch.setattr(reporting, "is_connected", AsyncMock(return_value=True))
    monkeypatch.setattr(
        safety, "get_ws_status", AsyncMock(return_value={"alive": True})
    )
    assert (await dispatch("warehouse.status"))["connected"]
    assert (await dispatch("warehouse.restart"))["connected"]
    assert await dispatch("warehouse.stop") == {}
    assert await dispatch("hr.restart") == {"started": True}
    assert await dispatch("safety.status") == {"alive": True}
    assert await dispatch("safety.reporting.status") == {"connected": True}
    assert await dispatch("safety.restart") == {"ok": True}
    with pytest.raises(ValueError):
        await dispatch("unknown")


async def test_listener_imports_do_not_build_http_routes():
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        """
import sys
from sqlalchemy.orm import configure_mappers
from app.modules.hr.feishu import ws_client
from app.modules.hr.feishu_settings_service import try_get_hr_feishu_app_credentials
from app.modules.safety.feishu import event_client
from app.modules.warehouse import ws_client
from app.modules.warehouse.repository import WarehouseRepository
from app.modules.warehouse.feishu_events import register_feishu_event_handlers

configure_mappers()
for module in ("hr", "warehouse", "safety"):
    assert f"app.modules.{module}.api" not in sys.modules
assert "app.modules.warehouse.service" not in sys.modules
""",
    )
    assert await child.wait() == 0
