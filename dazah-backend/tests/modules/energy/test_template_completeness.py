from decimal import Decimal
from io import BytesIO
from uuid import uuid4

import openpyxl
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.main import app
from app.modules.energy.ledger_imports import (
    inspect_xlsx,
    prepare_import,
    preview_import,
)
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.ledger_template import extract_template, stable_code
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User


def preview(workbook: openpyxl.Workbook):
    output = BytesIO()
    workbook.save(output)
    return inspect_xlsx(output.getvalue(), 2026)


def test_chilled_water_temperatures_have_independent_overview_roots() -> None:
    book = openpyxl.Workbook()
    source = book.active
    assert source is not None
    source.title = "冰水码"
    source.append(["日期", "201一车间-5℃", "103一车间7℃"])
    source.append(["7/1", 100, 200])
    source.append(["7/2", 110, 220])
    usage = book.create_sheet("冰水量")
    usage.append(["日期", "7℃冰水总量", "-5℃冰水总量"])
    usage.append(["7/1", "='冰水码'!C3-'冰水码'!C2", "='冰水码'!B3-'冰水码'!B2"])
    daily = book.create_sheet("日总量")
    daily.append(["日期", "7℃冰水日总量"])
    daily.append(["7/1", "='冰水量'!B2"])
    draft = extract_template(preview(book))
    overview = [rule for rule in draft.rules if rule.report_scope == "plant"]
    assert sorted(rule.temperature for rule in overview) == ["-5℃", "7℃"]
    assert len({rule.code for rule in overview}) == 2
    assert all(not rule.enabled for rule in overview)


def test_empty_named_source_is_preserved_in_subtotal_dependencies() -> None:
    book = openpyxl.Workbook()
    source = book.active
    assert source is not None
    source.title = "电量"
    source.append(["日期", "已填设备", "待核设备", "小计"])
    source.append(["7/1", 10, None, "=SUM(B2:C2)"])
    draft = extract_template(preview(book))
    assert len(draft.meters) == 2
    assert all(not point.enabled for point in draft.meters)
    assert {term.metric_key for term in draft.rules[0].terms} == {
        "point:" + stable_code("电量", 2),
        "point:" + stable_code("电量", 3),
    }
    assert any("待核设备" in issue and "无原始读数" in issue for issue in draft.issues)


def test_october_filter_is_a_daily_counter_despite_its_label() -> None:
    book = openpyxl.Workbook()
    source = book.active
    source.title = "饮用水码"
    source.append(["日期", None, None, None, None, "202过滤(月底抄表)"])
    source.append(["10/1", None, None, None, None, 100])
    source.append(["10/2", None, None, None, None, 110])
    usage = book.create_sheet("饮用水量")
    usage.append(["日期", None, None, None, None, None, None, "202过滤(月底抄表)"])
    usage.append(
        ["10/1", None, None, None, None, None, None, "=饮用水码!F3-饮用水码!F2"]
    )

    draft = extract_template(preview(book))

    assert draft.meters[0].frequency == "daily"
    assert draft.rules[0].frequency == "daily"
    assert draft.rules[0].terms[0].metric_key == "point:" + stable_code("饮用水码", 6)


def test_reordered_steam_difference_terms_share_one_calculation() -> None:
    book = openpyxl.Workbook()
    steam = book.active
    steam.title = "蒸汽码"
    steam.append(["日期", "来汽", "锅炉", "分表1", "分表2"])
    for day in range(1, 4):
        steam.append([f"10/{day}", 100 * day, 60 * day, 20 * day, 30 * day])
    usage = book.create_sheet("蒸汽量")
    usage.append(["日期", "来汽", "锅炉", "分表1", "分表2", "差值"])
    for row, difference in ((2, "=B2+C2-E2-D2"), (3, "=B3+C3-D3-E3")):
        usage.append(
            [
                f"10/{row - 1}",
                *(f"=蒸汽码!{c}{row + 1}-蒸汽码!{c}{row}" for c in "BCDE"),
                difference,
            ]
        )

    draft = extract_template(preview(book))

    rule = next(rule for rule in draft.rules if rule.source_column == 6)
    assert [(term.metric_key, term.coefficient) for term in rule.terms] == [
        ("rule:" + stable_code("蒸汽量", column), coefficient)
        for column, coefficient in ((2, 1), (3, 1), (5, -1), (4, -1))
    ]
    assert not any("计算组成变化" in issue for issue in draft.issues)


def test_unnamed_output_keeps_source_identity_and_downstream_sum() -> None:
    book = openpyxl.Workbook()
    source = book.active
    assert source is not None
    source.title = "饮用水码"
    source.append(["日期", "103-2车间", "103-2车间"])
    source.append(["7/1", 100, 200])
    source.append(["7/2", 110, 220])
    usage = book.create_sheet("饮用水量")
    usage.append(["日期", "103-2车间", None, "分表和"])
    usage.append(
        [
            "7/1",
            "='饮用水码'!B3-'饮用水码'!B2",
            "='饮用水码'!C3-'饮用水码'!C2",
            "=B2+C2",
        ]
    )
    draft = extract_template(preview(book))
    unnamed = next(rule for rule in draft.rules if rule.source_column == 3)
    assert "103-2车间" in unnamed.name and "C列无表头" in unnamed.name
    assert unnamed.terms[0].metric_key == "point:" + stable_code("饮用水码", 3)
    subtotal = next(rule for rule in draft.rules if rule.source_column == 4)
    assert len(subtotal.terms) == 2


def test_counter_conversion_and_concrete_formula_variation_evidence() -> None:
    book = openpyxl.Workbook()
    source = book.active
    assert source is not None
    source.title = "蒸汽码"
    source.append(["日期", "余热回收"])
    source.append(["7/1", 100])
    source.append(["7/2", 110])
    source.append(["7/3", 120])
    usage = book.create_sheet("蒸汽量")
    usage.append(["日期", "余热折算", "排空量"])
    usage.append(["7/1", "=('蒸汽码'!B3-'蒸汽码'!B2)*1000*3600/2756.4/1000", "=B2"])
    usage.append(["7/2", "=('蒸汽码'!B4-'蒸汽码'!B3)*1000*3600/2756.4/1000", "=B2"])
    draft = extract_template(preview(book))
    conversion = next(rule for rule in draft.rules if rule.source_column == 2)
    assert conversion.terms[0].coefficient == Decimal("1.30605137")
    assert "2756.4" in conversion.notes
    assert any(
        "C3" in issue and "2026-07-02" in issue and "=B2" in issue
        for issue in draft.issues
    )


def test_cancelled_tank_columns_do_not_create_configuration_warnings() -> None:
    book = openpyxl.Workbook()
    source = book.active
    assert source is not None
    source.title = "电量"
    source.append(["日期", "101车间"])
    source.append(["7/1", 10])
    output = book.create_sheet("101车间")
    output.append(["日期", "电", "大罐数量"])
    output.append(["7/1", "='电量'!B2", "=B2"])
    draft = extract_template(preview(book))
    assert len(draft.rules) == 1
    assert not any("大罐" in issue for issue in draft.issues)


def test_blank_reading_rows_do_not_create_false_formula_changes() -> None:
    book = openpyxl.Workbook()
    source = book.active
    assert source is not None
    source.title = "饮用水码"
    source.append(["日期", "水表"])
    source.append(["7/1", 100])
    source.append(["7/2", None])
    usage = book.create_sheet("饮用水量")
    usage.append(["日期", "水量"])
    usage.append(["7/1", "='饮用水码'!B3-'饮用水码'!B2"])
    usage.append(["7/2", "='饮用水码'!B4-'饮用水码'!B3"])
    assert not extract_template(preview(book)).issues


def test_manual_output_zero_is_reviewed_and_not_created_as_a_raw_meter() -> None:
    book = openpyxl.Workbook()
    source = book.active
    assert source is not None
    source.title = "蒸汽码"
    source.append(["日期", "污水车间"])
    source.append(["7/1", 100])
    output = book.create_sheet("蒸汽量")
    output.append(["日期", "污水车间"])
    output.append(["7/1", 0])
    draft = extract_template(preview(book))
    assert len(draft.meters) == 1 and not draft.rules
    assert any("B2=0" in issue and "独立调整" in issue for issue in draft.issues)


@pytest.mark.asyncio
async def test_excel_preview_and_offline_template_preserve_empty_source(
    db_session: AsyncSession,
) -> None:
    actor = User(
        id=uuid4(),
        username="draft-" + uuid4().hex,
        name="能源配置管理员",
        role="admin",
        status="active",
        auth_source="local",
    )
    db_session.add(actor)
    await db_session.flush()

    async def user():
        return actor

    async def database():
        yield db_session

    book = openpyxl.Workbook()
    source = book.active
    assert source is not None
    source.title = "电量"
    source.append(["日期", "已填设备", "待核设备", "小计"])
    source.append(["7/1", 10, None, "=SUM(B2:C2)"])
    output = BytesIO()
    book.save(output)
    app.dependency_overrides[get_current_user] = user
    app.dependency_overrides[get_db] = database
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Dazah-Page-Key": "energy:settings"},
        ) as client:
            uploaded = await client.post(
                "/api/v1/energy/imports/preview",
                params={"year": 2026},
                files={
                    "file": (
                        "source.xlsx",
                        output.getvalue(),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                },
            )
            assert uploaded.status_code == 200, uploaded.text
            batch = uploaded.json()["data"]
            drafted = await client.post(
                f"/api/v1/energy/imports/{batch['id']}/prepare"
            )
            assert drafted.status_code == 404
            service = EnergyLedgerService(db_session, actor)
            source_batch = await preview_import(service, output.getvalue(), 2026)
            draft = await prepare_import(service, source_batch.id)
            assert len(draft.meters) == 2
            assert len(draft.rules[0].terms) == 2
            invalid = await client.post(
                "/api/v1/energy/imports/preview",
                params={"year": 2026},
                files={"file": ("bad.xlsx", b"invalid", "application/octet-stream")},
            )
            assert invalid.status_code == 422
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)
