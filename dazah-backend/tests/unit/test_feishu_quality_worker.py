from datetime import UTC, datetime, timedelta, tzinfo
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.core.exceptions import AppException
from app.modules.quality import read_mirror
from app.modules.quality.api import read_mirror as read_mirror_api
from app.platform.scheduler import SchedulerRegistry


def test_quality_mirror_registration_switch_and_rollback() -> None:
    settings = Settings(_env_file=None)
    generator = read_mirror.QualityFeishuReadDailySyncGenerator

    def registrations() -> tuple[set[str], set[str]]:
        api, worker = SchedulerRegistry(), SchedulerRegistry()
        read_mirror.register_quality_read_mirror(api, settings, owner="api")
        read_mirror.register_quality_read_mirror(worker, settings, owner="worker")
        return set(api.generators), set(worker.generators)

    assert registrations() == ({generator.name}, set())
    settings.QUALITY_READ_MIRROR_SCHEDULER = "worker"
    assert registrations() == (set(), {generator.name})
    settings.QUALITY_READ_MIRROR_SCHEDULER = "api"
    assert registrations() == ({generator.name}, set())


@pytest.mark.asyncio
async def test_quality_mirror_scans_shanghai_start_and_utc_rollover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # At 02:00 Shanghai it is still the previous UTC day.
    utc_rollover = datetime(2026, 11, 24, tzinfo=UTC)
    completed = SimpleNamespace(
        id=uuid4(), last_complete_sync_at=utc_rollover - timedelta(hours=8)
    )
    never_synced = SimpleNamespace(id=uuid4(), last_complete_sync_at=None)
    now = utc_rollover - timedelta(hours=6, minutes=1)

    class Clock:
        @staticmethod
        def now(tz: tzinfo) -> datetime:
            return now.astimezone(tz)

    monkeypatch.setattr(read_mirror, "datetime", Clock)
    session = SimpleNamespace(
        execute=AsyncMock(
            return_value=SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: [completed, never_synced])
            )
        )
    )
    generator = read_mirror.QualityFeishuReadDailySyncGenerator()
    assert await generator.find_due(session) == []
    now += timedelta(minutes=1)
    assert await generator.find_due(session) == [str(never_synced.id)]
    now = utc_rollover
    assert await generator.find_due(session) == [
        str(completed.id),
        str(never_synced.id),
    ]


@pytest.mark.asyncio
async def test_quality_api_and_scheduler_use_same_config_and_fenced_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = SimpleNamespace(app_id="quality-app", app_secret="encrypted")
    session = SimpleNamespace(scalar=AsyncMock(return_value=config))
    resource_id = uuid4()
    mirror = SimpleNamespace(
        sync_due_resource=AsyncMock(return_value={"record_count": 3})
    )
    construct = Mock(return_value=mirror)
    decrypt = Mock(return_value="decrypted")
    reference = datetime(2026, 11, 24, 8, tzinfo=UTC)

    class Clock:
        @staticmethod
        def now(tz: tzinfo) -> datetime:
            return reference.astimezone(tz)

    monkeypatch.setattr(read_mirror, "datetime", Clock)
    monkeypatch.setattr(read_mirror, "ModuleFeishuReadMirrorService", construct)
    monkeypatch.setattr(read_mirror, "decrypt_api_key", decrypt)

    assert await read_mirror_api._service(session) == (mirror, config)
    await read_mirror.QualityFeishuReadDailySyncGenerator().execute_one(
        session, str(resource_id)
    )

    api_query, worker_query = [item.args[0] for item in session.scalar.await_args_list]
    assert api_query.compare(worker_query)
    assert (
        api_query.column_descriptions[0]["entity"]
        is read_mirror.QualityFeishuAppSettings
    )
    assert read_mirror.QUALITY_MODELS.fence_sync_runs is True
    expected = call(
        session,
        module_code="quality",
        app_id="quality-app",
        app_secret="decrypted",
        models=read_mirror.QUALITY_MODELS,
    )
    assert construct.call_args_list == [expected, expected]
    assert decrypt.call_args_list == [call("encrypted"), call("encrypted")]
    mirror.sync_due_resource.assert_awaited_once_with(resource_id, reference.date())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "config", [None, SimpleNamespace(app_id="quality-app", app_secret="")]
)
async def test_quality_api_reports_missing_config_and_scheduler_skips(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    config: SimpleNamespace | None,
) -> None:
    session = SimpleNamespace(scalar=AsyncMock(return_value=config))
    construct = Mock()
    monkeypatch.setattr(read_mirror, "ModuleFeishuReadMirrorService", construct)

    with pytest.raises(AppException) as error:
        await read_mirror_api._service(session)
    assert error.value.status_code == 400
    assert error.value.message == "质量飞书应用凭据未配置"

    await read_mirror.QualityFeishuReadDailySyncGenerator().execute_one(
        session, str(uuid4())
    )

    construct.assert_not_called()
    assert "app configuration missing" in caplog.text


@pytest.mark.asyncio
async def test_quality_scheduler_rolls_back_and_sanitizes_config_failure() -> None:
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=OSError("private provider details")),
        rollback=AsyncMock(),
    )
    resource_id = uuid4()

    with pytest.raises(
        RuntimeError, match=f"{resource_id} sync failed \\(OSError,"
    ) as error:
        await read_mirror.QualityFeishuReadDailySyncGenerator().execute_one(
            session, str(resource_id)
        )

    session.rollback.assert_awaited_once_with()
    assert "private provider details" not in str(error.value)
    assert error.value.__suppress_context__ is True
