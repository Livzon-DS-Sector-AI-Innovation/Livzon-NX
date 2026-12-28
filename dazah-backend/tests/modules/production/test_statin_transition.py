"""103 车间跨年转产：标题仅标月份，批号决定产品。"""

from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from httpx import ASGITransport, AsyncClient

from app.modules.production import (
    daily_report_service,
    insight_scope,
    insight_signals,
    schedule_notes,
    yield_group,
    yield_plans,
)
from app.modules.production import (
    fermentation_board_api as api,
)
from app.modules.production import (
    fermentation_board_service as board,
)
from app.modules.production import (
    schedule_change_service as changes,
)
from app.modules.production import (
    schedule_planned_events as plan,
)
from app.modules.production import (
    schedule_todo_service as todos,
)
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.schedule_change_models import ScheduleChangeEvent
from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from tests.modules.production.test_page_permission_acceptance import acceptance_app

JAN = datetime(2027, 1, 15, 12)
ROOT = "/api/v1/production"
HEADERS = {"X-Dazah-Page-Key": "production:overview"}


def transition_rows() -> list[list]:
    return [
        ["2026年12月01日～2026年12月31日103发酵美伐计划"],
        ["", "日期", 16, 17, 20, 22, 26, 28, 30, 31],
        ["种子罐", "", "MV-27001/002", "", "", "", "", "", "LV-27001", "LV-27002"],
        ["接种量", "", 400, "", "", "", "", "", 100, 65],
        ["发酵罐", "", "", "MV-27001/002", "MV-27003/004"],
        ["", "", "", "303B/305B", "304B/306B"],
        ["移种", "", "", "16:00", "16:00"],
        ["倒罐", "", "", "", "", "MV-27001/002"],
        ["倒罐时间", "", "", "", "", "303B 305B 301A"],
        ["", "", "", "", "", "23:00"],
        ["放罐", "", "", "", "", "", "MV-26121", "MV-27001/002", "", "MV-27003/004"],
        ["", "", "", "", "", "", "302B", "301A", "", "304B/306B"],
        ["放罐时间", "", "", "", "", "", "16:00", "16:00", "", "16:00"],
        ["2027年01月01日～2027年01月31日103发酵洛伐计划"],
        ["", "日期", 2, 3, 5, 11, 12, 13, 15, 16, 18, 24, 25, 27],
        ["种子罐", "", "LV-27003", "LV-27004", "LV-27005", "LV-27006", "LV-27007"],
        ["接种量", "", 100, 65, 65, 100, 65],
        ["发酵罐", "", "LV-27001", "LV-27002"],
        ["", "", "303B", "305B"],
        ["放罐", "", "", "", "", "", *[f"LV-2700{i}" for i in range(1, 9)]],
        [
            "",
            "",
            "",
            "",
            "",
            "",
            "303B",
            "305B",
            "304B",
            "306B",
            "301A",
            "302B",
            "303B",
            "301A",
        ],
        ["备注：", "01月份美伐放罐4批\n洛伐放罐5.6批"],
    ]


@pytest.mark.parametrize("remaining", [2, 4])
def test_january_statin_counts_and_alerts(remaining):
    rows = transition_rows()
    if remaining == 2:
        rows[10][7] = ""
        rows[0][0] = rows[0][0].replace("美伐", "洛伐")
    actuals = [
        {"batch_no": "MV-27001/002", "yield_kg": 201.5},
        {"batch_no": "LV-27001", "yield_kg": 130},
    ]
    for code, expected, other in [("LV", 5.6, "MV"), ("MV", remaining, "LV")]:
        payload = board.build_mp_board(rows, [], JAN, actuals=actuals, product=code)
        assert payload is not None
        assert payload["kpis"]["month_planned"] == expected
        assert payload["period"]["start"] == "2026-12-27"
        assert payload["period"]["end"] == "2027-01-26"
        assert other + "-" not in str(payload)
        assert {"LV": "美伐", "MV": "洛伐"}[code] not in str(payload["alerts"])
        if code == "LV":
            assert payload["kpis"]["month_done_yield_kg"] == 130
            assert payload["trend"]["batches"] == ["LV-27001"]
        elif remaining == 4:
            assert payload["kpis"]["month_done_yield_kg"] == 201.5
            assert payload["trend"]["outputs"] == [100.75, 100.75]
            assert len(payload["dumped_batches"]) == 3


def test_boundary_without_next_sheet_and_no_unrelated_coverage():
    rows = transition_rows()[:13]
    rows[1][7] = 27
    rows[0][0] = rows[0][0].replace("美伐", "洛伐")
    assert (
        board.build_mp_board(rows, [], JAN, product="MV")["kpis"]["month_planned"] == 4
    )
    assert (
        board.build_mp_board(rows, [], datetime(2026, 12, 26), product="MV")["kpis"][
            "month_planned"
        ]
        == 1
    )
    assert board.find_mp_period_block(rows, datetime(2027, 1, 27), "MV") is None
    assert board.find_mp_period_block(transition_rows()[13:], JAN, "MV") is None


@pytest.mark.parametrize("amount", ["", 100])
def test_cross_product_title_covers_seed_before_fermentation_is_scheduled(amount):
    rows = transition_rows()[:13]
    rows[2][9] = ""
    rows[3][8] = amount
    assert board.find_mp_period_block(rows, JAN, "LV") is not None
    payload = board.build_mp_board(rows, [], JAN, product="LV")
    assert payload["kpis"]["month_planned"] == 0
    assert "MV-" not in str(payload)


@pytest.mark.asyncio
async def test_cleared_transition_dates_do_not_resurrect_older_dumps():
    new = transition_rows()
    new[10][7] = new[10][9] = ""
    old = SimpleNamespace(rows=transition_rows())
    result = Mock()
    result.scalars.return_value.all.return_value = [SimpleNamespace(rows=new), old]
    session = AsyncMock()
    session.execute.return_value = result
    assert await board.load_archive_covering(session, JAN.date(), "MV") is not old
    # 新表只保留 1 月自然日列时，12 月底的跨月安排仍可回看。
    result.scalars.return_value.all.return_value = [SimpleNamespace(rows=new[13:]), old]
    assert await board.load_archive_covering(session, JAN.date(), "MV") is old


@pytest.mark.asyncio
async def test_fallback_excludes_only_superseded_dates_and_preserves_original():
    old = transition_rows()
    old[19][2] = "MV-27005"  # 1 月 2 日，后续 1 月表已清空这天的排产。
    result = Mock()
    result.scalars.return_value.all.return_value = [
        SimpleNamespace(rows=transition_rows()[13:]),
        SimpleNamespace(rows=old),
    ]
    session = AsyncMock()
    session.execute.return_value = result
    selected = await board.load_archive_covering(session, JAN.date(), "MV")
    assert selected is not None
    payload = board.build_mp_board(selected.rows, [], JAN, product="MV")
    assert payload["kpis"]["month_planned"] == 4
    assert "MV-27005" not in str(payload)
    assert old[19][2] == "MV-27005"


def test_same_tank_and_time_do_not_create_cross_product_groups():
    rows = [
        ["2027年1月01日～2027年1月31日103发酵洛伐/美伐计划"],
        ["", "日期", 1, 2, 5, 5],
        ["倒罐", "", "MV-27001", "LV-27001"],
        ["放罐", "", "", "", "MV-27001", "LV-27001"],
        ["", "", "", "", "301A", "301A"],
    ]
    for product in ("MV", "LV"):
        assert not board.composite_batch_numbers(rows, product)
        assert board.collect_dump_tanks(rows, product) == {product + "-27001": "301A"}


def test_plan_change_and_yield_groups_are_product_specific():
    rows = transition_rows()
    for code in ("MV", "LV"):
        planned = plan.planned_events(code, rows)
        assert planned.events and all(
            e.batch_no.startswith(code + "-") for e in planned.events
        )
        assert all(
            e.batch_no.startswith(code + "-") for e in plan.planned_dumps(code, rows)
        )
        assert all(
            n.startswith(code + "-") for n in board.collect_dump_tanks(rows, code)
        )
    old = transition_rows()
    old[10][9] = ""
    assert (
        changes.diff_archive_rows(product_code="LV", old_rows=old, new_rows=rows) == []
    )
    assert (
        len(changes.diff_archive_rows(product_code="MV", old_rows=old, new_rows=rows))
        == 2
    )
    state = yield_group.GroupState(
        config=yield_group.YieldGroupConfig(
            chat_id="", default_time=None, revision=None
        ),
        enabled_at=datetime(2026, 12, 27),
    )
    info = yield_plans.collect("MV", rows, state, [])
    eligible = yield_plans.eligible(state, datetime(2026, 12, 31, 17), info)
    assert set(eligible) == {"MV-27001/002", "MV-27003", "MV-27004"}
    assert board.current_yield_alerts(
        rows, "MV", datetime(2026, 12, 30, 19), {"MV-27001/002": None}
    )
    assert not board.current_yield_alerts(
        rows, "LV", datetime(2026, 12, 30, 19), {"MV-27001/002": None}
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("product,other,count", [("MV", "LV", 4), ("LV", "MV", 5.6)])
async def test_statin_overview_and_summary_permissions(
    monkeypatch, product, other, count
):
    app, db = acceptance_app(
        api.router,
        monkeypatch,
        "production:overview",
        scope_type="production_fermentation",
        visible_sections=[product],
    )
    archive = SimpleNamespace(rows=transition_rows(), product_code=product)
    archive_query = Mock()
    archive_query.scalars.return_value.all.return_value = [archive]
    empty = Mock()
    empty.scalars.return_value.all.return_value = []
    db.execute.side_effect = lambda q: (
        archive_query if "schedule_excel_archives" in str(q) else empty
    )
    for name, value in [
        ("list_batch_actuals", []),
        ("get_month_setting", None),
        ("get_line_halted_map", {}),
        ("list_active_maintenance", []),
        ("load_latest_archive", archive),
    ]:
        monkeypatch.setattr(board, name, AsyncMock(return_value=value))
    monkeypatch.setattr(
        api.schedule_anomaly_service,
        "list_anomalies_for_export",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        api.schedule_todo_service, "list_open_changes", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(
        api.schedule_todo_service,
        "list_missing_inoculations",
        AsyncMock(return_value=[]),
    )
    upsert = AsyncMock()
    monkeypatch.setattr(board, "upsert_batch_actual", upsert)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers=HEADERS
    ) as client:
        route = f"{ROOT}/fermentation-board?date=2027-01-15&product="
        assert (await client.get(route + other)).status_code == 403
        assert (
            await client.get(f"{ROOT}/fermentation-batch-actuals?product={other}")
        ).status_code == 403
        res = await client.get(route + product)
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["kpis"]["month_planned"] == count
        assert other + "-" not in str(data)
        assert data["extraction"] is None
        summary = await client.get(f"{ROOT}/production-summary?date=2027-01-15")
        assert summary.status_code == 200
        products = summary.json()["data"]["rows"]
        assert [
            (r["product_code"], r["ferment"]["planned_batches"]) for r in products
        ] == [(product, count)]
        assert other + "-" not in str(products)
        invalid = await client.post(
            f"{ROOT}/fermentation-batch-actuals?product={product}",
            json={"batch_no": other + "-27001", "yield_kg": 1.5},
        )
        assert invalid.status_code == 400
        upsert.assert_not_awaited()


@pytest.mark.parametrize("code,other", [("LV", "美伐"), ("MV", "洛伐")])
def test_mixed_notes_keep_each_products_reason_and_date(code, other):
    rows = transition_rows()
    rows[-1][1] = "美伐3号减1批，检修\n洛伐5号减1批，调整"
    drafts = schedule_notes.extract_note_drafts(rows, product_code=code)
    assert len(drafts) == 1
    assert drafts[0].text == (
        "美伐3号减1批，检修" if code == "MV" else "洛伐5号减1批，调整"
    )
    assert drafts[0].event_date == date(2027, 1, 3 if code == "MV" else 5)
    alerts = str(board.build_mp_board(rows, [], JAN, product=code)["alerts"])
    assert drafts[0].text in alerts and other not in alerts


@pytest.mark.asyncio
async def test_shared_archives_daily_and_insights(db_session):
    for code in ("MV", "LV"):
        db_session.add(
            ScheduleExcelArchive(
                product_code=code,
                rows=transition_rows(),
                file_name="mixed.xlsx",
                sheet_name="plan",
                original_path="mixed.xlsx",
            )
        )
    await db_session.flush()
    for day, expected in [
        (date(2026, 12, 28), [2, 0]),
        (date(2026, 12, 31), [2, 0]),
        (date(2027, 1, 12), [0, 1]),
    ]:
        report = await daily_report_service._live(
            db_session, day, ["MV", "LV"], JAN.date()
        )
        assert [r.planned for r in report.items] == expected
        for item in report.items:
            assert all(
                row.batch_no.startswith(item.product + "-") for row in item.batches
            )
    for product in ("MV", "LV"):
        signals, found, _ = await insight_signals.collect(
            db_session, Mock(), [], JAN.date(), insight_scope.resolve("103", product)
        )
        missing = [signal.target for signal in signals if signal.kind == "产量漏报"]
        assert found and product + "-27001" in missing
        assert all(n.startswith(product + "-") for n in missing)


@pytest.mark.asyncio
async def test_misfiled_history_is_not_visible_or_editable(db_session):
    archive = ScheduleExcelArchive(
        product_code="LV",
        rows=transition_rows(),
        file_name="mixed.xlsx",
        sheet_name="plan",
        original_path="mixed.xlsx",
    )
    db_session.add(archive)
    await db_session.flush()
    day = date(2026, 12, 31)
    change = ScheduleChangeEvent(
        product_code="LV",
        batch_no="MV-27003",
        stage="dump",
        change_kind="removed",
        event_date=day,
        source_archive_id=archive.id,
    )
    actual = FermentationBatchActual(
        product_code="LV", batch_no="MV-27003", dump_date=day, yield_kg=10
    )
    db_session.add_all([change, actual])
    await db_session.flush()
    assert actual not in await board.list_batch_actuals(db_session, product_code="LV")
    visible = await changes.list_changes(
        db_session, product_code="LV", date_from=day, date_to=day
    )
    assert all(row.event.id != change.id for row in visible)
    with pytest.raises(todos.TodoNotFoundError):
        await todos.dismiss_change(
            db_session, product_code="LV", change_id=change.id, user_id=None
        )
    with pytest.raises(todos.TodoNotFoundError):
        await todos.restore_change(db_session, product_code="LV", change_id=change.id)
    assert await board.get_batch_actual(db_session, actual.id) is None
