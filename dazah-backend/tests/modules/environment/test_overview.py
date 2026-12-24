from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.exceptions import AppException
from app.modules.environment.monitoring_schemas import (
    FactorColumnOut,
    MonitoringReadingsOut,
    MonitoringStationOut,
    ReadingRowOut,
    ReadingValueOut,
)
from app.modules.environment.overview import (
    _hazard_item,
    _hazards,
    _inspection_from_views,
    _inspection_live,
    _monitoring,
    _percent,
    _result,
    load_overview,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")


def test_latest_hour_marks_limit_and_fault() -> None:
    assert _result("w01018", 218, "N") == "超标"
    assert _result("w01018", 180, "N") == "正常"
    assert _result("w01018", 10, "D") == "故障"
    assert _result("w01018", 10, "F") == "停运"
    assert _result("w01001", 5, "N") == "超标"
    assert _percent("w01018", 100) == 50
    assert _percent("w01001", 7) is None


def test_open_hazard_keeps_the_record_itself() -> None:
    kept = _hazard_item(
        "事业部",
        {
            "日期": "2026-12-12",
            "车间": "污水站",
            "隐患内容": "围堰渗漏",
            "隐患分级": "重大",
            "整改进度": "未整改",
            "责任人": [{"name": "张某"}],
        },
    )
    assert kept == {
        "tab": "事业部",
        "date": "2026-12-12",
        "workshop": "污水站",
        "content": "围堰渗漏",
        "level": "重大",
        "progress": "未整改",
        "owner": "张某",
    }
    assert _hazard_item("每日", {"整改进度": "已验收", "隐患内容": "已完成"}) is None


def test_inspection_keeps_today_and_gap_only() -> None:
    summary = _inspection_from_views(
        [
            (
                "发酵车间",
                {
                    "rows": [{"values": {"日期": "2026-12-14"}}],
                    "hits": [
                        {
                            "date": "2026-12-14",
                            "position": "喷淋塔",
                            "condition": "anomaly",
                            "text": "今天记录异常情况：pH 偏低",
                        },
                        {
                            "date": "2026-12-01",
                            "position": "旧点",
                            "condition": "anomaly",
                            "text": "旧异常",
                        },
                    ],
                },
            ),
            (
                "提取车间",
                {
                    "rows": [{"values": {"日期": "2026-12-12"}}],
                    "hits": [
                        {
                            "date": "2026-12-12",
                            "position": "上报",
                            "condition": "gap",
                            "text": "已有 2 天没有新的巡查记录",
                        }
                    ],
                },
            ),
        ],
        "2026-12-14",
    )
    assert summary["recorded_count"] == 1
    assert summary["exception_count"] == 2
    assert summary["items"][0]["position"] == "喷淋塔"
    assert "旧异常" not in [item["text"] for item in summary["items"]]


@pytest.mark.asyncio
async def test_monitoring_uses_today_hour_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    station = MonitoringStationOut(
        mn="mn-1",
        name="污水总排口",
        pollute_type="",
        pollute_type_name="废水",
        oper_state=1,
        oper_state_name="运行",
        is_online=True,
        latest_data_time=None,
    )

    async def stations(_session: object) -> list[MonitoringStationOut]:
        return [station]

    async def readings(_session: object, **kwargs: object) -> MonitoringReadingsOut:
        assert kwargs["granularity"] == "hour"
        assert str(kwargs["begin"]).startswith("2026-12-14")
        return MonitoringReadingsOut(
            mn="mn-1",
            station_name="污水总排口",
            is_online=True,
            granularity="hour",
            columns=[FactorColumnOut(code="w01018", name="化学需氧量", unit="mg/L")],
            rows=[
                ReadingRowOut(
                    data_time="2026-12-14 12:00:00",
                    values={
                        "w01018": ReadingValueOut(
                            value=218, flag="N", flag_label="正常"
                        )
                    },
                )
            ],
        )

    monkeypatch.setattr(
        "app.modules.environment.overview.list_local_stations", stations
    )
    monkeypatch.setattr("app.modules.environment.overview.local_readings", readings)
    result = await _monitoring(None, datetime(2026, 12, 14, 15, tzinfo=SHANGHAI))  # type: ignore[arg-type]
    assert result["attention_count"] == 1
    saved = result["stations"][0]["factors"][0]["points"][0]
    assert saved["time"] == "12:00"
    assert saved["result"] == "超标"
    assert saved["percent"] == 109


@pytest.mark.asyncio
async def test_attention_ignores_an_older_hour(monkeypatch: pytest.MonkeyPatch) -> None:
    station = MonitoringStationOut(
        mn="mn-1",
        name="污水总排口",
        pollute_type="",
        pollute_type_name="废水",
        oper_state=1,
        oper_state_name="运行",
        is_online=True,
        latest_data_time=None,
    )

    async def stations(_session: object) -> list[MonitoringStationOut]:
        return [station]

    async def readings(_session: object, **_kwargs: object) -> MonitoringReadingsOut:
        return MonitoringReadingsOut(
            mn="mn-1",
            station_name="污水总排口",
            is_online=True,
            granularity="hour",
            columns=[
                FactorColumnOut(code="w21003", name="氨氮", unit="mg/L"),
                FactorColumnOut(code="w01018", name="化学需氧量", unit="mg/L"),
            ],
            rows=[
                ReadingRowOut(
                    data_time="2026-12-14 10:00:00",
                    values={
                        "w21003": ReadingValueOut(value=30, flag="N", flag_label="正常")
                    },
                ),
                ReadingRowOut(
                    data_time="2026-12-14 14:00:00",
                    values={
                        "w01018": ReadingValueOut(
                            value=180, flag="N", flag_label="正常"
                        )
                    },
                ),
            ],
        )

    monkeypatch.setattr(
        "app.modules.environment.overview.list_local_stations", stations
    )
    monkeypatch.setattr("app.modules.environment.overview.local_readings", readings)
    result = await _monitoring(None, datetime(2026, 12, 14, 15, tzinfo=SHANGHAI))  # type: ignore[arg-type]
    assert result["attention_count"] == 0


@pytest.mark.asyncio
async def test_bound_ledger_without_a_snapshot_is_unsynced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def binding(_session: object) -> tuple[object, list[dict[str, str]]]:
        return object(), [{"table_id": "tbl", "tab_name": "每日"}]

    class _Rows:
        def scalars(self) -> _Rows:
            return self

        def all(self) -> list[object]:
            return []

    class _Session:
        async def execute(self, _query: object) -> _Rows:
            return _Rows()

    monkeypatch.setattr("app.modules.environment.overview.hazard_binding", binding)
    result = await _hazards(_Session())  # type: ignore[arg-type]
    assert result["status"] == "unsynced"


@pytest.mark.asyncio
async def test_inspection_failure_does_not_invent_a_normal_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def row(_session: object) -> SimpleNamespace:
        return SimpleNamespace(app_token="app")

    def tables(_model: object) -> list[dict[str, str]]:
        return [{"table_id": "tbl", "tab_name": "发酵车间"}]

    async def fail(_session: object, _table_id: str) -> dict[str, object]:
        raise AppException(status_code=502, message="飞书不可用")

    monkeypatch.setattr("app.modules.environment.overview.inspection_row", row)
    monkeypatch.setattr("app.modules.environment.overview.inspection_tables", tables)
    monkeypatch.setattr("app.modules.environment.overview._load_view", fail)
    result = await _inspection_live(object(), "2026-12-14")  # type: ignore[arg-type]
    assert result["status"] == "unavailable"


@pytest.mark.asyncio
async def test_inspection_without_a_snapshot_is_unsynced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def row(_session: object) -> SimpleNamespace:
        return SimpleNamespace(app_token="app")

    def tables(_model: object) -> list[dict[str, str]]:
        return [{"table_id": "tbl", "tab_name": "发酵车间"}]

    async def missing(_session: object, _table_id: str) -> dict[str, object]:
        raise AppException(
            status_code=422,
            message="巡查台账尚未同步",
            detail={"error_code": "ENVIRONMENT_INSPECTION_UNSYNCED"},
        )

    monkeypatch.setattr("app.modules.environment.overview.inspection_row", row)
    monkeypatch.setattr("app.modules.environment.overview.inspection_tables", tables)
    monkeypatch.setattr("app.modules.environment.overview._load_view", missing)
    result = await _inspection_live(object(), "2026-12-14")  # type: ignore[arg-type]
    assert result["status"] == "unsynced"


@pytest.mark.asyncio
async def test_unread_workshop_stays_in_the_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def row(_session: object) -> SimpleNamespace:
        return SimpleNamespace(app_token="app")

    def tables(_model: object) -> list[dict[str, str]]:
        return [
            {"table_id": "ok", "tab_name": "发酵车间"},
            {"table_id": "bad", "tab_name": "提取车间"},
        ]

    async def load(_session: object, table_id: str) -> dict[str, object]:
        if table_id == "bad":
            raise AppException(status_code=502, message="飞书不可用")
        return {"rows": [{"values": {"日期": "2026-12-14"}}], "hits": []}

    monkeypatch.setattr("app.modules.environment.overview.inspection_row", row)
    monkeypatch.setattr("app.modules.environment.overview.inspection_tables", tables)
    monkeypatch.setattr("app.modules.environment.overview._load_view", load)
    result = await _inspection_live(object(), "2026-12-14")  # type: ignore[arg-type]
    assert result["status"] == "ready"
    assert result["workshop_count"] == 2
    assert result["recorded_count"] == 1
    assert "没有读到" in result["items"][0]["text"]


@pytest.mark.asyncio
async def test_overview_reports_hazard_states(monkeypatch: pytest.MonkeyPatch) -> None:
    async def empty(_session: object) -> list[object]:
        return []

    async def unbound(_session: object) -> tuple[object, list[object]]:
        raise AppException(
            status_code=422,
            message="尚未绑定环保隐患台账",
            detail={"error_code": "ENVIRONMENT_HAZARD_UNBOUND"},
        )

    async def inspections(_session: object, _now: datetime) -> dict[str, object]:
        return {
            "status": "unavailable",
            "recorded_count": 0,
            "workshop_count": 0,
            "exception_count": 0,
            "items": [],
        }

    monkeypatch.setattr("app.modules.environment.overview.list_local_stations", empty)
    monkeypatch.setattr("app.modules.environment.overview.hazard_binding", unbound)
    monkeypatch.setattr("app.modules.environment.overview._inspections", inspections)
    result = await load_overview(None, datetime(2026, 12, 14, tzinfo=SHANGHAI))  # type: ignore[arg-type]
    assert result["monitoring"]["status"] == "empty"
    assert result["hazards"]["status"] == "unbound"
    assert result["inspections"]["status"] == "unavailable"


@pytest.mark.asyncio
async def test_overview_route_uses_the_home_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import asynccontextmanager

    from app.core import maintenance_middleware
    from app.core.database import get_db
    from app.main import app
    from app.platform.identity.deps import get_current_user

    @asynccontextmanager
    async def admitted(*_args: object, **_kwargs: object) -> AsyncIterator[None]:
        yield

    monkeypatch.setattr(maintenance_middleware, "business_activity", admitted)

    async def database() -> AsyncIterator[object]:
        yield object()

    async def overview(_db: object) -> dict[str, object]:
        return {"monitoring": {"status": "empty"}, "hazards": {}, "inspections": {}}

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=uuid4(), role="admin", name="管理员"
    )
    app.dependency_overrides[get_db] = database
    monkeypatch.setattr("app.modules.environment.overview_api.load_overview", overview)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            allowed = await client.get(
                "/api/v1/environment/overview",
                headers={"X-Dazah-Page-Key": "environment:home"},
            )
            denied = await client.get(
                "/api/v1/environment/overview",
                headers={"X-Dazah-Page-Key": "environment:monitoring"},
            )
        assert allowed.status_code == 200
        assert allowed.json()["data"]["monitoring"]["status"] == "empty"
        assert denied.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)
