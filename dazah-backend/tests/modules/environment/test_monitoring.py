from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.exceptions import AppException
from app.main import app
from app.modules.environment.monitoring_client import MonitoringClient
from app.modules.environment.monitoring_service import MonitoringService
from app.platform.identity.deps import get_current_user


def _factor(
    code: str, name: str, unit: str, value: float, flag: str = "N"
) -> dict[str, Any]:
    return {"code": code, "name": name, "unit": unit, "value": value, "flag": flag}


class FakeClient:
    def __init__(self, pages: dict[tuple[str, int, int], list[dict[str, Any]]]) -> None:
        self.pages = pages
        self.online = True

    async def login(self) -> str:
        return "token"

    async def list_stations(self, token: str) -> list[dict[str, Any]]:
        assert token == "token"
        return [
            {
                "mcusn": "61510002100979",
                "stationName": "RTO烟气在线数据",
                "polluteType": "GAS",
                "polluteTypeName": "废气",
                "operState": 1,
            },
            {
                "mcusn": "40164001201528",
                "stationName": "热动站烟气检测数据",
                "polluteType": "GAS",
                "polluteTypeName": "废气",
                "operState": 1,
            },
        ]

    async def history_page(
        self,
        token: str,
        *,
        mn: str,
        data_type: int,
        page: int,
        size: int,
        begin: str,
        end: str,
    ) -> tuple[list[dict[str, Any]], bool]:
        assert token == "token"
        return self.pages.get((mn, data_type, page), []), self.online


def _service(
    pages: dict[tuple[str, int, int], list[dict[str, Any]]],
) -> MonitoringService:
    return MonitoringService(FakeClient(pages))  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_stations_use_corrected_order_and_latest_time() -> None:
    thermal = {
        "dataTime": "2026-12-11 12:45:00",
        "dataList": [_factor("a00000", "废气流量", "mg/m³", 34.1)],
    }
    service = _service({("40164001201528", 1, 1): [thermal]})
    stations = await service.list_stations()
    assert [item.mn for item in stations] == ["40164001201528", "61510002100979"]
    assert stations[0].latest_data_time == "2026-12-11 12:45:00"
    assert stations[0].is_online is True
    assert stations[1].is_online is True
    assert stations[1].latest_data_time is None


@pytest.mark.asyncio
async def test_readings_replace_platform_units_and_stop_on_short_page() -> None:
    full = [
        {
            "dataTime": f"2026-12-11 12:{index:02d}:00",
            "dataList": [_factor("a01014", "烟气湿度", "℃", 4.1)],
        }
        for index in range(50)
    ]
    short = [
        {
            "dataTime": "2026-12-11 11:00:00",
            "dataList": [_factor("a01014", "烟气湿度", "℃", 3.2, "D")],
        }
    ]
    service = _service(
        {
            ("40164001201528", 2, 1): full,
            ("40164001201528", 2, 2): short,
        }
    )
    result = await service.readings(
        mn="40164001201528",
        granularity="minute",
        begin="2026-12-11 00:00:00",
        end="2026-12-11 23:59:59",
    )
    assert result.columns[0].unit == "%"
    assert result.columns[0].name == "烟气湿度"
    assert len(result.rows) == 51
    assert result.rows[-1].values["a01014"].flag_label == "故障"


@pytest.mark.asyncio
async def test_minute_range_over_one_day_is_rejected() -> None:
    service = _service({})
    with pytest.raises(AppException) as caught:
        await service.readings(
            mn="40164001201528",
            granularity="minute",
            begin="2026-12-10 00:00:00",
            end="2026-12-11 00:00:01",
        )
    assert caught.value.status_code == 422


@pytest.mark.asyncio
async def test_unknown_station_is_not_found() -> None:
    service = _service({})
    with pytest.raises(AppException) as caught:
        await service.readings(
            mn="missing",
            granularity="hour",
            begin="2026-12-01 00:00:00",
            end="2026-12-02 00:00:00",
        )
    assert caught.value.status_code == 404


@pytest.mark.asyncio
async def test_offline_station_still_returns_last_row() -> None:
    client = FakeClient(
        {
            ("61510002100979", 1, 1): [
                {
                    "dataTime": "2026-12-02 14:04:00",
                    "dataList": [_factor("a19001", "O2", "%", 18.4)],
                }
            ]
        }
    )
    client.online = False
    service = MonitoringService(client)  # type: ignore[arg-type]
    result = await service.readings(
        mn="61510002100979",
        granularity="realtime",
        begin=None,
        end=None,
    )
    assert result.is_online is False
    assert result.rows[0].data_time == "2026-12-02 14:04:00"
    assert result.columns[0].name == "氧含量"


@pytest.mark.asyncio
async def test_string_factor_values_from_the_platform_are_kept() -> None:
    service = _service(
        {
            ("40164001201528", 1, 1): [
                {
                    "dataTime": "2026-12-11 13:30:45",
                    "dataList": [
                        {
                            "code": "a00000",
                            "name": "废气流量",
                            "unit": "mg/m³",
                            "value": "25.165",
                            "flag": "N",
                        }
                    ],
                }
            ]
        }
    )
    result = await service.readings(
        mn="40164001201528",
        granularity="realtime",
        begin=None,
        end=None,
    )
    assert result.rows[0].values["a00000"].value == 25.165


def test_login_timeout_and_missing_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("slow", request=request)

    client = MonitoringClient(
        base_url="http://monitor.test",
        login_name="user",
        password_md5="md5",
        transport=httpx.MockTransport(handler),
    )

    async def run() -> None:
        with pytest.raises(AppException) as caught:
            await client.login()
        assert caught.value.status_code == 504

    import asyncio

    asyncio.run(run())
    empty = MonitoringClient(base_url="", login_name="", password_md5="")

    async def missing() -> None:
        with pytest.raises(AppException) as caught:
            await empty.login()
        assert caught.value.status_code == 503

    asyncio.run(missing())


@pytest.fixture(autouse=True)
def isolate_maintenance(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import maintenance_middleware

    @asynccontextmanager
    async def admitted(*args: Any, **kwargs: Any) -> AsyncIterator[None]:
        yield

    monkeypatch.setattr(maintenance_middleware, "business_activity", admitted)


@pytest.mark.asyncio
async def test_monitoring_routes_return_validated_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def stations(_db: object = None) -> list[Any]:
        from app.modules.environment.monitoring_schemas import MonitoringStationOut

        return [
            MonitoringStationOut(
                mn="40164001201528",
                name="热动站烟气检测数据",
                pollute_type="GAS",
                pollute_type_name="废气",
                oper_state=1,
                oper_state_name="在运",
                is_online=True,
                latest_data_time="2026-12-11 12:45:00",
            )
        ]

    monkeypatch.setattr(
        "app.modules.environment.monitoring_api.list_local_stations", stations
    )

    async def database() -> AsyncIterator[None]:
        yield None

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=uuid4(), role="admin", name="管理员"
    )
    app.dependency_overrides[get_db] = database
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Dazah-Page-Key": "environment:monitoring"},
        ) as client:
            response = await client.get("/api/v1/environment/monitoring/stations")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == 200
    assert body["data"][0]["name"] == "热动站烟气检测数据"
    assert body["data"][0]["is_online"] is True


@pytest.mark.asyncio
async def test_failed_sync_does_not_replace_stored_readings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.exceptions import AppException
    from app.modules.environment import monitoring_sync

    saved: list[str] = []

    async def save(*args: object, **kwargs: object) -> None:
        saved.append("saved")

    async def fail(_session: object, reason: str) -> None:
        saved.append(reason)

    monkeypatch.setattr(monitoring_sync, "save_readings", save)
    monkeypatch.setattr(monitoring_sync, "mark_sync_failure", fail)

    class Broken:
        async def list_stations(self) -> list[object]:
            raise AppException(status_code=502, message="污染源监控平台连接失败")

    await monitoring_sync.sync_realtime(None, Broken())  # type: ignore[arg-type]
    assert saved == ["污染源监控平台连接失败"]


def test_history_pull_window_stays_inside_the_platform_limit() -> None:
    from app.modules.environment.monitoring_service import RANGE_LIMIT
    from app.modules.environment.monitoring_sync import history_pull_window

    day_begin, hour_begin, end = history_pull_window(
        datetime(2026, 12, 11, 16, 51, tzinfo=ZoneInfo("Asia/Shanghai"))
    )
    pattern = "%Y-%m-%d %H:%M:%S"
    stop = datetime.strptime(end, pattern)
    assert stop - datetime.strptime(day_begin, pattern) <= RANGE_LIMIT["day"]
    assert stop - datetime.strptime(hour_begin, pattern) <= RANGE_LIMIT["hour"]
    assert stop - datetime.strptime(day_begin, pattern) > timedelta(days=300)


def test_pull_progress_goes_stale_after_the_lease() -> None:
    from app.modules.environment.monitoring_sync import pull_is_fresh

    now = datetime(2026, 12, 11, 8, 0, tzinfo=ZoneInfo("UTC"))
    assert pull_is_fresh("running", now - timedelta(minutes=5), now) is True
    assert pull_is_fresh("running", now - timedelta(minutes=21), now) is False
    assert pull_is_fresh("success", now, now) is False
