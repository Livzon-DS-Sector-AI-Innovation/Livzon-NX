"""非槽车原辅料及包材入库：批号、卡片字段和地磅分流。"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.modules.warehouse.liquid_weigh import apply_manual_values
from app.modules.warehouse.models import SolidInboundTicket
from app.modules.warehouse.solid_inbound import (
    PAGE_KEY,
    build_draft,
    feishu_fields,
    format_batch,
    history_serials,
    next_serial,
    render_card,
    resolve_map_row,
    resolve_material_code,
)


def test_batch_uses_year_month_and_three_digit_serial() -> None:
    rows = [
        {"物料名称": "柠檬酸钠", "厂内代码": "YS520", "厂内批号": "2612001"},
        {"物料名称": "柠檬酸钠", "厂内代码": "YS520", "厂内批号": "2612002"},
        {"物料名称": "富马酸", "厂内代码": "YS024", "厂内批号": "2612001"},
        {"物料名称": "胶带", "厂内代码": "-", "厂内批号": "2612002"},
    ]
    assert history_serials(
        rows, material_code="YS520", material_name="柠檬酸钠", year_month="2612"
    ) == [1, 2]
    assert next_serial([1, 2]) == 3
    assert format_batch("2612", 3) == "2612003"
    assert history_serials(
        rows, material_code="", material_name="胶带", year_month="2612"
    ) == [2]


def test_map_row_leaves_spec_blank_when_same_name_has_many_specs() -> None:
    rows = [
        {"名称": "聚乙烯袋", "规格": "0.08*250*370mm", "厂内代码": "-"},
        {"名称": "聚乙烯袋", "规格": "0.10*410*650mm", "厂内代码": "-"},
    ]
    blank = resolve_map_row("聚乙烯袋", rows)
    assert blank["名称"] == "聚乙烯袋"
    assert blank["规格"] == ""
    matched = resolve_map_row("聚乙烯袋", rows, "0.10*410*650mm")
    assert matched["规格"] == "0.10*410*650mm"


def test_map_row_matches_unique_scale_name_prefix() -> None:
    row = resolve_map_row(
        "生石灰",
        [
            {"名称": "生石灰（氧化钙）", "厂内代码": "-", "物料类别": "原辅料类"},
            {"名称": "柠檬酸钠", "厂内代码": "YS520"},
        ],
    )
    assert row["名称"] == "生石灰（氧化钙）"


def test_manual_supplier_and_maker_override_selection() -> None:
    values = {
        "供应商": "旧供应商",
        "供应商手动": "手填供应商",
        "生产商": "旧生产商",
        "生产商手动": "手填生产商",
    }
    apply_manual_values(PAGE_KEY, values)
    assert values["供应商"] == "手填供应商"
    assert values["生产商"] == "手填生产商"


def test_material_code_prefers_map_then_ledger() -> None:
    code = resolve_material_code(
        "柠檬酸钠",
        map_rows=[{"名称": "柠檬酸钠", "厂内代码": "YS520"}],
        ledger_rows=[],
    )
    assert code == "YS520"
    fallback = resolve_material_code(
        "胶带",
        map_rows=[{"名称": "胶带", "厂内代码": "-"}],
        ledger_rows=[{"物料名称": "胶带", "厂内代码": "BZ001"}],
    )
    assert fallback == "BZ001"


def test_draft_prefills_map_fields_and_converts_tons() -> None:
    draft = build_draft(
        {
            "SaveTime": "2026-12-29 14:13:14",
            "MaterialName": "富马酸",
            "Specification": "25kg/袋",
            "CustomerName": "烟台恒源生物股份有限公司",
            "Net": "3.10",
        },
        batch_no="2612002",
        map_row={
            "名称": "富马酸",
            "物料类别": "原辅料类",
            "使用产品/类别": "FA",
            "规格": "25kg/袋",
            "厂内代码": "YS024",
        },
        material_code="YS024",
    )
    assert draft["入库日期"] == "2026-12-29"
    assert draft["物料类别"] == "原辅料类"
    assert draft["厂内代码"] == "YS024"
    assert draft["厂内批号"] == "2612002"
    assert draft["入库数量"] == "3100"
    assert draft["计量单位"] == "kg"
    assert draft["供应商"] == "烟台恒源生物股份有限公司"
    assert draft["厂家批号"] == ""


def test_card_keeps_ledger_field_types() -> None:
    ticket = SolidInboundTicket(
        id=uuid4(),
        weight_code="P-SOLID",
        status="pending",
        material_name="富马酸",
        draft_fields={
            "入库日期": "2026-12-29",
            "物料名称": "富马酸",
            "厂内代码": "YS024",
            "厂内批号": "2612002",
            "是否请检": "",
        },
        scale_snapshot={"car_number": "宁A1", "net_tons": "3.10"},
        batch_no="2612002",
    )
    card = render_card(
        ticket,
        field_options={
            "物料类别": ["原辅料类", "包材类"],
            "物料名称": ["富马酸", "柠檬酸钠"],
            "是否请检": ["是", "否"],
            "供应商": ["烟台恒源生物股份有限公司"],
        },
        field_schema={
            "入库日期": {"type": 5},
            "物料类别": {"type": 3},
            "物料名称": {"type": 3},
            "厂内批号": {"type": 1},
            "入库数量": {"type": 2},
            "是否请检": {"type": 3},
            "供应商": {"type": 3},
        },
    )
    dumped = str(card)
    assert "富马酸过磅待入库" in dumped
    assert "date_picker" in dumped
    assert "select_static" in dumped
    assert "提交入库" in dumped
    assert "入库人" not in dumped
    assert "物料编号" not in dumped
    assert "供应商手动" in dumped
    assert "生产商手动" in dumped
    name_row = next(
        item
        for item in card["body"]["elements"][-1]["elements"]
        if item.get("tag") == "column_set"
        and item["columns"][0]["elements"][0]["content"] == "物料名称"
    )
    assert name_row["columns"][1]["elements"][0]["tag"] == "input"
    fields = feishu_fields(
        {"入库日期": "2026-12-29", "入库数量": "3100", "是否请检": "是"}
    )
    assert fields["入库数量"] == 3100
    assert fields["是否请检"] == "是"


@pytest.mark.asyncio
async def test_ingest_skips_tankers_and_creates_bag_ticket(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.warehouse import liquid_weigh, solid_inbound

    settings = await liquid_weigh.get_settings_row(db_session)
    settings.enabled = True
    settings.enabled_at = datetime(2026, 12, 30, 1, 0, tzinfo=UTC)
    await db_session.flush()

    async def fake_rows(service, page_key):  # noqa: ANN001
        if page_key == "material-name-code-map":
            return [
                {
                    "名称": "硫酸铵",
                    "厂内代码": "YS100",
                    "物料类别": "原辅料类",
                    "规格": "50kg/袋",
                    "使用产品/类别": "FA",
                }
            ]
        if page_key == "inbound-ledger":
            return [
                {
                    "物料名称": "硫酸铵",
                    "厂内代码": "YS100",
                    "厂内批号": "2612001",
                }
            ]
        return []

    sent: list[str] = []

    async def fake_send(session, ticket, settings_row):  # noqa: ANN001
        sent.append(ticket.weight_code)
        ticket.message_ids = ["om_solid"]

    monkeypatch.setattr(solid_inbound, "_page_rows", fake_rows)
    monkeypatch.setattr(solid_inbound, "_send_cards", fake_send)
    created = await solid_inbound.ingest_solid_rows(
        db_session,
        settings,
        [
            {
                "Code": "P-TANK",
                "MaterialName": "液碱",
                "Specification": "槽车",
                "Net": "30",
                "SaveTime": "2026-12-30 10:00:00",
            },
            {
                "Code": "P-BAG",
                "MaterialName": "硫酸铵",
                "Specification": "50kg/袋",
                "CustomerName": "袋装厂",
                "Net": "10",
                "SaveTime": "2026-12-30 10:06:00",
            },
        ],
    )
    assert created == 1
    assert sent == ["P-BAG"]
    ticket = await db_session.scalar(
        select(SolidInboundTicket).where(SolidInboundTicket.weight_code == "P-BAG")
    )
    assert ticket is not None
    assert ticket.batch_no == "2612002"
    assert ticket.material_code == "YS100"
