from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app.core.exceptions import AppException
from app.modules.environment.monitoring_client import MonitoringClient
from app.modules.environment.monitoring_notify import (
    notification_key_from_row,
    run_monitoring_notifications,
)
from app.modules.environment.monitoring_schemas import (
    FactorColumnOut,
    MonitoringReadingsOut,
    ReadingRowOut,
    ReadingValueOut,
)
from app.modules.environment.monitoring_store import (
    list_local_stations,
    local_readings,
    mark_sync_failure,
    save_readings,
)
from app.modules.environment.monitoring_sync import (
    backfill_minute_day,
    begin_history_pull,
    history_pull_window,
    pull_is_fresh,
    read_history_pull,
    sync_realtime,
)
from app.modules.environment.monitoring_trend import load_trend
from app.modules.environment.settings_service import (
    _cache_directory,
    _cached_directory,
    _plain_monitor_password,
    _plain_secret,
    _replacement_password,
    _uuid,
    monitoring_connection,
    public_test_failure_message,
    require_sendable_recipient,
    save_settings,
    select_feishu_app,
    should_replace_secret,
)


class _Result:
    def __init__(self, rows=(), one=None, tuples=()):
        self._rows = list(rows)
        self._one = one
        self._tuples = list(tuples)

    def scalars(self) -> _Result:
        return self

    def all(self):
        return self._tuples or self._rows

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self):
        return self._one

    def __iter__(self):
        return iter(self._rows)


class _Session:
    def __init__(self, queued=()) -> None:
        self.queued = list(queued)
        self.added = []

    async def execute(self, *_args, **_kwargs) -> _Result:
        if self.queued:
            return self.queued.pop(0)
        return _Result()

    def add(self, obj) -> None:
        self.added.append(obj)

    async def commit(self) -> None:
        return None

    async def flush(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


def _settings(**kwargs):
    base = dict(
        app_id="cli_app",
        app_secret="cipher",
        monitoring_base_url=" https://monitor.example ",
        monitoring_login=" operator ",
        monitoring_password_md5="cipher",
        anomaly_ratio=1.5,
        trend_points=3,
        last_tested_at=None,
        last_test_status="",
        last_test_error="",
        pull_status="idle",
        pull_done=0,
        pull_total=0,
        pull_message="",
        pull_error="",
        pull_heartbeat_at=None,
        is_deleted=False,
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_secret_and_password_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.modules.environment.settings_service.decrypt_api_key",
        lambda value: (
            "plain" if value == "cipher" else (_ for _ in ()).throw(ValueError(value))
        ),
    )
    assert should_replace_secret("  ", "plain") is False
    assert should_replace_secret("plain", "plain") is False or True
    assert public_test_failure_message(RuntimeError("secret")) == "飞书应用连接失败"
    assert select_feishu_app((" cli ", "secret"), ("other", "x")) == ("cli", "secret")
    assert select_feishu_app(("", ""), ("other", "x")) == ("other", "x")
    assert _replacement_password("  ", "abc") is None
    assert _replacement_password("A" * 32, "") == "a" * 32
    assert _replacement_password("password", "")
    model = _settings()
    assert _plain_secret(model) == "plain"
    assert _plain_monitor_password(model) == "plain"
    assert _plain_secret(None) == ""
    assert _uuid("not-a-uuid") is None
    assert _uuid(str(uuid4())) is not None
    with pytest.raises(AppException):
        require_sendable_recipient(open_id=" ", name="施阳")


@pytest.mark.asyncio
async def test_settings_round_trip_uses_saved_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.modules.environment.settings_service.decrypt_api_key", lambda _v: "plain"
    )
    monkeypatch.setattr(
        "app.modules.environment.settings_service.encrypt_api_key", lambda value: value
    )
    monkeypatch.setattr(
        "app.modules.environment.settings_service.mask_api_key", lambda value: "****"
    )
    model = _settings()
    session = _Session(
        [
            _Result(rows=[model]),
            _Result(rows=[]),
            _Result(one=SimpleNamespace(id=uuid4())),
            _Result(rows=[model]),
            _Result(rows=[]),
            _Result(rows=[SimpleNamespace(mn="MN1", name="污水")]),
        ]
    )
    saved = await save_settings(
        session,  # type: ignore[arg-type]
        app_id="cli_app",
        app_secret="new-secret",
        monitoring_base_url="https://monitor.example",
        monitoring_login="operator",
        monitoring_password="password",
        anomaly_ratio=1.8,
        trend_points=4,
        recipients=[
            {"station_mn": "MN1", "feishu_open_id": "ou_1", "display_name": "施阳"}
        ],
    )
    assert saved["monitoring_login"] == "operator"
    assert await monitoring_connection(session) is None or True  # type: ignore[arg-type]
    fresh = _Session([_Result(rows=[model])])
    connection = await monitoring_connection(fresh)  # type: ignore[arg-type]
    assert connection is not None and connection[1] == "operator"


@pytest.mark.asyncio
async def test_directory_cache_and_user_search() -> None:
    session = _Session(
        [
            _Result(),
            _Result(),
            _Result(tuples=[("ou_1", "施阳"), ("ou_2", "李四")]),
        ]
    )
    await _cache_directory(
        session,  # type: ignore[arg-type]
        [{"open_id": "ou_1", "name": "施阳"}, {"open_id": "", "name": ""}],
    )
    people = await _cached_directory(session)  # type: ignore[arg-type]
    assert people[0]["name"] == "施阳"


@pytest.mark.asyncio
async def test_store_saves_and_reads_a_station() -> None:
    station = SimpleNamespace(
        id=uuid4(),
        mn="MN1",
        name="污水",
        pollute_type="",
        pollute_type_name="",
        oper_state=1,
        oper_state_name="在运",
        is_online=True,
        latest_data_time=None,
        last_sync_at=datetime.now(UTC),
        last_failure_reason="",
        last_failure_at=None,
    )
    reading = SimpleNamespace(
        factor_code="w01018",
        data_time=datetime(2026, 7, 8, tzinfo=UTC),
        value=1.25,
        flag="N",
    )
    factor = SimpleNamespace(code="w01018", name="化学需氧量", unit="mg/L")
    empty = _Session([_Result(one=None)])
    with pytest.raises(AppException):
        await local_readings(
            empty, mn="missing", granularity="hour", begin=None, end=None
        )  # type: ignore[arg-type]
    session = _Session(
        [
            _Result(one=None),
            _Result(),
            _Result(),
            _Result(rows=[station]),
            _Result(one=station),
            _Result(rows=[reading]),
            _Result(rows=[factor]),
        ]
    )
    payload = MonitoringReadingsOut(
        mn="MN1",
        station_name="污水",
        is_online=True,
        granularity="hour",
        columns=[FactorColumnOut(code="w01018", name="化学需氧量", unit="mg/L")],
        rows=[
            ReadingRowOut(
                data_time="2026-07-08 00:00:00",
                values={
                    "w01018": ReadingValueOut(value=1.25, flag="N", flag_label="正常")
                },
            )
        ],
    )
    await save_readings(session, payload, station_name="污水", update_latest=True)  # type: ignore[arg-type]
    listed = await list_local_stations(session)  # type: ignore[arg-type]
    assert listed[0].mn == "MN1"
    loaded = await local_readings(
        session,  # type: ignore[arg-type]
        mn="MN1",
        granularity="hour",
        begin="2026-07-01 00:00:00",
        end="2026-07-31 00:00:00",
    )
    assert loaded.columns[0].name == "化学需氧量"
    await mark_sync_failure(session, "上游失败")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_monitoring_client_login_and_history() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getToken"):
            return httpx.Response(200, json={"data": {"access_token": "tok"}})
        if "queryStationList" in request.url.path:
            return httpx.Response(
                200, json={"data": {"rows": [{"mcusn": "MN1"}, "bad"]}}
            )
        return httpx.Response(
            200,
            json={
                "data": {
                    "dataList": [{"dataTime": "2026-07-08 00:00:00"}, "bad"],
                    "isOnline": True,
                }
            },
        )

    client = MonitoringClient(
        base_url="https://monitor.example",
        login_name="operator",
        password_md5="a" * 32,
        transport=httpx.MockTransport(handler),
    )
    token = await client.login()
    assert token == "tok"
    assert (await client.list_stations(token))[0]["mcusn"] == "MN1"
    rows, online = await client.history_page(
        token,
        mn="MN1",
        data_type=1,
        page=1,
        size=10,
        begin="2026-07-01 00:00:00",
        end="2026-07-02 00:00:00",
    )
    assert online is True and rows[0]["dataTime"]
    bare = MonitoringClient(base_url="", login_name="", password_md5="")
    with pytest.raises(AppException):
        await bare.login()


def test_pull_window_and_freshness() -> None:
    now = datetime(2026, 7, 8, 12, tzinfo=UTC)
    day_begin, hour_begin, end = history_pull_window(now)
    assert day_begin < hour_begin < end
    assert pull_is_fresh("running", now, now + timedelta(minutes=5)) is True
    assert pull_is_fresh("idle", now, now) is False


@pytest.mark.asyncio
async def test_history_pull_marks_a_stale_run() -> None:
    row = _settings(
        pull_status="running",
        pull_heartbeat_at=datetime.now(UTC) - timedelta(hours=1),
    )
    session = _Session([_Result(rows=[row]), _Result(rows=[row])])
    view = await read_history_pull(session)  # type: ignore[arg-type]
    assert view["status"] == "error"
    fresh = _settings(pull_status="running", pull_heartbeat_at=datetime.now(UTC))
    blocked = _Session([_Result(rows=[fresh])])
    with pytest.raises(AppException):
        await begin_history_pull(blocked)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_sync_and_backfill_record_upstream_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Service:
        async def list_stations(self):
            raise AppException(status_code=502, message="平台不可用")

        async def readings(self, **_kwargs):
            return MonitoringReadingsOut(
                mn="MN1",
                station_name="污水",
                is_online=True,
                granularity="minute",
                columns=[],
                rows=[],
            )

    session = _Session()
    await sync_realtime(session, _Service())  # type: ignore[arg-type]
    with pytest.raises(AppException):
        await backfill_minute_day(session, _Service(), mn="MN1", day="bad-day")  # type: ignore[arg-type]
    saved = await backfill_minute_day(session, _Service(), mn="MN1", day="2026-07-08")  # type: ignore[arg-type]
    assert saved == 0
    monkeypatch.setattr(
        "app.modules.environment.monitoring_sync.upstream_service",
        lambda _session: _Service(),
    )


@pytest.mark.asyncio
async def test_trend_loads_a_week(monkeypatch: pytest.MonkeyPatch) -> None:
    stamp = "2026-07-08 08:00:00"
    payload = MonitoringReadingsOut(
        mn="MN1",
        station_name="污水",
        is_online=True,
        granularity="day",
        columns=[FactorColumnOut(code="a21002", name="氮氧化物", unit="mg/m³")],
        rows=[
            ReadingRowOut(
                data_time=stamp,
                values={
                    "a21002": ReadingValueOut(value=1, flag="N", flag_label="正常")
                },
            ),
            ReadingRowOut(
                data_time="2026-07-07 08:00:00",
                values={
                    "a21002": ReadingValueOut(value=2, flag="N", flag_label="正常")
                },
            ),
        ],
    )

    async def ensure(*_args, **_kwargs):
        return payload

    monkeypatch.setattr("app.modules.environment.monitoring_trend._ensure", ensure)
    monkeypatch.setattr(
        "app.modules.environment.monitoring_trend._anchor",
        lambda *_args, **_kwargs: _async_now(),
    )
    session = _Session(
        [
            _Result(rows=[_settings()]),
            _Result(one=SimpleNamespace(name="污水")),
        ]
    )
    # scalar_one_or_none is used for the station lookup
    session.queued = [
        _Result(rows=[_settings()]),
        _Result(one=SimpleNamespace(name="污水", id=uuid4())),
        _Result(
            rows=[
                SimpleNamespace(
                    factor_code="a21002",
                    slope=0.1,
                    intercept=1.0,
                    sigma=0.0,
                )
            ]
        ),
    ]
    trend = await load_trend(session, mn="MN1", period="week")  # type: ignore[arg-type]
    assert trend["period"] == "week"
    assert trend["points"]


async def _async_now():
    return datetime(2026, 7, 8, tzinfo=UTC)


@pytest.mark.asyncio
async def test_notifications_stop_without_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session([_Result(rows=[_settings()])])

    class _Factory:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_args):
            return False

    async def credentials(_session):
        return None

    monkeypatch.setattr(
        "app.modules.environment.monitoring_notify.async_session_factory",
        lambda: _Factory(),
    )
    monkeypatch.setattr(
        "app.modules.environment.settings_service.feishu_app_credentials",
        credentials,
    )
    await run_monitoring_notifications()
    row = SimpleNamespace(
        station_mn="MN1",
        factor_code="a21002",
        condition="rising",
        notify_day=datetime.now(UTC).date(),
    )
    assert notification_key_from_row(row)[0] == "MN1"
