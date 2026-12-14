from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
from pytest import MonkeyPatch
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.production import fermentation_board_service as board
from app.modules.production.api import router
from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from tests.modules.production.test_page_permission_acceptance import acceptance_app

_PATH = "/api/v1/production/mv/fermentation/details"
_HEADER = {"X-Dazah-Page-Key": "production:overview"}


def _actual(batch_no: str, **overrides):
    values = {
        "inoculated_at": None,
        "dumped_at": None,
        "dump_date": None,
        "yield_kg": None,
        "remark": None,
        "extract_kg": 123,
        **overrides,
    }
    return SimpleNamespace(batch_no=batch_no, **values)


async def test_mv_details_include_plan_and_compound_measurement(
    monkeypatch: MonkeyPatch,
):
    dump = datetime(2026, 12, 11, 8)
    turn = datetime(2026, 12, 7, 17)
    first = "MV-26001"
    second = "MV-26002"
    compound = "MV-26001/002"
    planned = "MV-26003"
    touch = {"dump": dump, "turn_at": turn, "turn_to": "301A", "dump_tank": "301A"}
    timeline = {
        first: {"batch_no": first, "ferm_tank": "303B", **touch},
        second: {"batch_no": second, "ferm_tank": "305B", **touch},
        planned: {"batch_no": planned, "ferm_tank": "301A", "inoculate": turn},
        "LV-26001": {"batch_no": "LV-26001", "ferm_tank": "301A", **touch},
    }
    archive = SimpleNamespace(rows=[], file_name="MV计划.xlsx")
    monkeypatch.setattr(board, "load_latest_archive", AsyncMock(return_value=archive))
    monkeypatch.setattr(board, "_statin_batch_timeline", lambda _: timeline)
    monkeypatch.setattr(
        board,
        "list_batch_actuals",
        AsyncMock(
            return_value=[
                _actual(compound, yield_kg=120.5, dump_date=dump.date()),
                _actual(first, inoculated_at=turn),
                _actual("MV-26999", yield_kg=0, dump_date=date(2026, 11, 30)),
            ]
        ),
    )
    app, _ = acceptance_app(
        router,
        monkeypatch,
        "production:overview",
        scope_type="production_fermentation",
        visible_sections=["MV"],
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(_PATH, headers=_HEADER)

    assert response.status_code == 200
    data = response.json()["data"]
    rows = {row["batch_no"]: row for row in data["batches"]}
    assert set(rows) == {compound, planned, "MV-26999"}
    assert data["archive_name"] == "MV计划.xlsx"
    group = rows[compound]
    assert group["actual"]["yield_kg"] == 120.5
    assert "extract_kg" not in group["actual"]
    assert [m["batch_no"] for m in group["members"]] == [first, second]
    assert group["members"][0]["actual"]["yield_kg"] is None
    assert group["members"][0]["planned_transfer_date"] == "2026-12-07"
    assert rows[planned]["actual"] is None
    assert rows["MV-26999"]["actual"]["yield_kg"] == 0


async def test_mv_details_require_both_mv_and_fermentation_permissions(
    monkeypatch: MonkeyPatch,
):
    for scope, sections in [
        ("production_extraction", ["MV"]),
        ("production_fermentation", ["LV"]),
    ]:
        app, _ = acceptance_app(
            router,
            monkeypatch,
            "production:overview",
            scope_type=scope,
            visible_sections=sections,
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get(_PATH, headers=_HEADER)
        assert response.status_code == 403


async def test_lv_details_read_lv_only_from_an_mv_archive(
    monkeypatch: MonkeyPatch,
):
    archive = SimpleNamespace(rows=[], file_name="排产.xlsx")
    archives = AsyncMock(side_effect=[None, archive])
    actuals = AsyncMock(return_value=[])
    monkeypatch.setattr(board, "load_latest_archive", archives)
    monkeypatch.setattr(board, "list_batch_actuals", actuals)
    monkeypatch.setattr(
        board,
        "_statin_batch_timeline",
        lambda _: {
            "LV-26001": {
                "batch_no": "LV-26001",
                "inoculate": datetime(2026, 12, 7),
                "ferm_tank": "303B",
            },
            "MV-26001": {
                "batch_no": "MV-26001",
                "inoculate": datetime(2026, 12, 7),
                "ferm_tank": "304B",
            },
        },
    )
    endpoint = "/api/v1/production/lv/fermentation/details"
    for product, expected in [("LV", 200), ("MV", 403)]:
        app, _ = acceptance_app(
            router,
            monkeypatch,
            "production:overview",
            scope_type="production_fermentation",
            visible_sections=[product],
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get(endpoint, headers=_HEADER)
        assert response.status_code == expected
        if expected == 200:
            batches = response.json()["data"]["batches"]
            assert [batch["batch_no"] for batch in batches] == ["LV-26001"]
            assert batches[0]["members"][0]["fermenter"] == "303B"
            assert batches[0]["actual"] is None
    assert [call.args[1] for call in archives.await_args_list] == ["LV", "MV"]
    assert actuals.await_args.kwargs["product_code"] == "LV"


async def test_history_reads_old_archives_and_collapses_identical_resaves(
    monkeypatch: MonkeyPatch,
    db_session: AsyncSession,
):
    batch_no = "LV-99501"
    old_only = "LV-99502"
    archived_names = ["旧版.xls", "换罐.xls", "同内容重存.xls", "已删除.xls"]
    last = datetime.now(UTC)
    for index, name in enumerate(archived_names):
        old = name == "旧版.xls"
        tank = "304B" if old else "301B"
        if name == "已删除.xls":
            tank = "306B"
        rows = [
            ["2026年8月01日～2026年8月31日103发酵洛伐/美伐计划"],
            ["", "日期", "5", "8", "10"],
            ["发酵罐", "", batch_no, old_only if old else "", "MV-99501"],
            ["", "", tank, "304B" if old else "", "301B"],
        ]
        db_session.add(
            ScheduleExcelArchive(
                id=uuid4(),
                created_at=last + timedelta(seconds=index),
                file_name=name,
                product_code="MV",
                sheet_name="测试排产",
                original_path="fixture.xls",
                rows=rows,
                is_deleted=name == "已删除.xls",
            )
        )
    await db_session.flush()

    monkeypatch.setattr(board, "list_batch_actuals", AsyncMock(return_value=[]))
    app, _ = acceptance_app(
        router,
        monkeypatch,
        "production:overview",
        scope_type="production_fermentation",
        visible_sections=["LV"],
    )
    app.dependency_overrides[get_db] = lambda: db_session
    path = "/api/v1/production/lv/fermentation/details"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            path, params={"include_history": "true"}, headers=_HEADER
        )
        detail = await client.get(
            path,
            params={"include_history": "true", "batch_no": old_only},
            headers=_HEADER,
        )
        invalid = await client.get(path, params={"batch_no": "X" * 65}, headers=_HEADER)
        forbidden = await client.get(
            _PATH, params={"include_history": "true"}, headers=_HEADER
        )

    assert response.status_code == detail.status_code == 200
    assert invalid.status_code == 422
    assert forbidden.status_code == 403
    data = {item["batch_no"]: item for item in response.json()["data"]["batches"]}
    assert {batch_no, old_only} <= data.keys()
    assert all(number.startswith("LV-") for number in data)
    assert [
        (item["archive_name"], item["fermenter"])
        for item in data[batch_no]["plan_history"]
    ] == [
        ("同内容重存.xls", "301B"),
        ("旧版.xls", "304B"),
    ]
    assert detail.json()["data"]["batches"] == [data[old_only]]
