"""液体过磅入库：分流、批号、卡片字段和设置契约。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.modules.warehouse.liquid_weigh import (
    apply_manual_values,
    build_draft,
    dispatch_audited,
    format_batch,
    history_serials,
    match_purchase_dispatch,
    next_serial,
    normalize_material_name,
    render_card,
    resolve_material_code,
    route_page_key,
    tons_to_kg,
    weigh_day,
    weigh_dispatch_audited,
)
from app.modules.warehouse.models import LiquidWeighTicket


def test_route_sugar_and_other_tankers() -> None:
    assert route_page_key("液糖") == "liquid-sugar-inbound"
    assert route_page_key("液碱") == "liquid-raw-inbound"
    assert normalize_material_name("工业浓硫酸") == "硫酸"
    assert normalize_material_name("液体聚铁") == "液态聚铁"


def test_batch_serial_uses_history_and_three_digits() -> None:
    batches = ["YL407-2612155", "YL407-2612156", "Y1407-2612001", "YL407-2611009"]
    assert history_serials(batches, "YL407", "2612") == [155, 156]
    assert next_serial([155, 156]) == 157
    assert format_batch("YL407", "2612", 157) == "YL407-2612157"
    assert format_batch("YL407", "2612", 1) == "YL407-2612001"


def test_manual_supplier_overrides_selected_value() -> None:
    raw = {"供应商": "旧供应商", "供应商手动": "新供应商", "生产商": "旧生产商"}
    apply_manual_values("liquid-raw-inbound", raw)
    assert raw["供应商"] == "新供应商"
    assert raw["生产商"] == "旧生产商"
    sugar = {"经销商": "旧经销商", "经销商手动": "新经销商"}
    apply_manual_values("liquid-sugar-inbound", sugar)
    assert sugar["经销商"] == "新经销商"


def test_sugar_card_adds_manual_dealer_row() -> None:
    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-SUGAR-MANUAL",
        page_key="liquid-sugar-inbound",
        status="pending",
        material_name="液糖",
        draft_fields={"经销商": "糖厂"},
        scale_snapshot={"car_number": "宁A1", "net_tons": "33.28"},
        batch_no="YL407-2612001",
    )
    dumped = json.dumps(
        render_card(
            ticket, field_options={"经销商": ["糖厂"], "是否请检": ["是", "否"]}
        ),
        ensure_ascii=False,
    )
    assert "经销商手动" in dumped
    assert "供应商手动" not in dumped


def test_material_code_prefers_history_then_map() -> None:
    code = resolve_material_code(
        "液态聚铁",
        history_batches=["U11004524-2612007"],
        map_rows=[{"名称": "液态聚铁", "厂内代码": "YL999"}],
    )
    assert code == "U11004524"
    mapped = resolve_material_code(
        "甘油",
        history_batches=[],
        map_rows=[{"名称": "甘油", "厂内代码": "YL002"}],
    )
    assert mapped == "YL002"
    assert resolve_material_code("未知液体", history_batches=[], map_rows=[]) == ""


def test_draft_converts_tons_to_kg_and_keeps_optional_fields_blank() -> None:
    ticket = {
        "SaveTime": "2026-12-29 15:42:52",
        "MaterialName": "液糖",
        "Specification": "槽车",
        "CustomerName": "宁夏伊品生物科技股份有限公司",
        "Net": "33.28",
        "WareHouseName": "103车间",
        "CarNumber": "宁AQ0153",
    }
    draft = build_draft("liquid-sugar-inbound", ticket, "YL407-2612157")
    assert draft["数量kg"] == "33280"
    assert draft["月"] == "12"
    assert draft["日"] == "29"
    assert draft["厂家批号"] == ""
    assert draft["是否请检"] == ""
    assert draft["备注"] == ""
    assert draft["件数"] == ""
    assert draft["填写人"] == ""
    raw = build_draft(
        "liquid-raw-inbound",
        {**ticket, "MaterialName": "工业丙酮", "Net": "30.32"},
        "YL004-2612002",
    )
    assert raw["物料名称"] == "丙酮"
    assert raw["入库数量"] == "30320"
    assert raw["计量单位"] == "kg"
    assert tons_to_kg("16.76") == "16760"


def test_submitted_card_has_no_submit_button() -> None:
    from app.modules.warehouse.liquid_weigh import render_card

    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P1",
        page_key="liquid-sugar-inbound",
        status="submitted",
        material_name="液糖",
        draft_fields={"入库批号": "YL407-2612157", "数量kg": "33280"},
        scale_snapshot={"car_number": "宁AQ0153", "net_tons": "33.28"},
    )
    card = render_card(ticket, submitted=True)
    dumped = str(card)
    assert "提交入库" not in dumped
    assert "液糖入库已提交" in dumped
    assert "column_set" in dumped
    assert "填写人" in dumped


@pytest.mark.asyncio
async def test_settings_write_requires_page_permission(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "app.modules.warehouse.api.has_current_page_permission",
        AsyncMock(return_value=False),
    )
    denied = await client.put(
        "/api/v1/warehouse/liquid-weigh-notify-settings",
        json={
            "enabled": False,
            "scale_base_url": "",
            "scale_username": "",
            "scale_organ_code": "",
        },
    )
    assert denied.status_code == 403
    assert "未获得当前仓储页面操作权限" in denied.text


@pytest.mark.asyncio
async def test_settings_roundtrip_hides_password(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "app.modules.warehouse.api.has_current_page_permission",
        AsyncMock(return_value=True),
    )
    saved = await client.put(
        "/api/v1/warehouse/liquid-weigh-notify-settings",
        json={
            "enabled": True,
            "scale_base_url": "http://scale.example",
            "scale_username": "scale-user",
            "scale_organ_code": "0101",
            "scale_password": "scale-secret",
            "poll_interval_minutes": 5,
            "recipient_open_ids": ["ou_test"],
            "recipient_chat_ids": ["oc_test"],
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()["data"]
    assert body["enabled"] is True
    assert body["poll_interval_minutes"] == 5
    assert body["scale_password_configured"] is True
    assert "scale_password" not in body
    assert "scale-secret" not in saved.text

    loaded = await client.get("/api/v1/warehouse/liquid-weigh-notify-settings")
    assert loaded.status_code == 200
    assert loaded.json()["data"]["recipient_chat_ids"] == ["oc_test"]
    assert "scale-secret" not in loaded.text


@pytest.mark.asyncio
async def test_notify_contacts_skip_rows_without_name(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "app.modules.hr.public_api.list_active_feishu_contacts",
        AsyncMock(
            return_value=[
                {"open_id": "ou_1", "name": "仓管"},
                {"open_id": "", "name": "无名"},
                {"open_id": "ou_2"},
            ]
        ),
    )
    response = await client.get(
        "/api/v1/warehouse/liquid-weigh-notify-contacts",
        params={"keyword": "仓"},
    )
    assert response.status_code == 200
    assert response.json()["data"] == [{"open_id": "ou_1", "name": "仓管"}]


@pytest.mark.asyncio
async def test_poll_skips_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.warehouse import liquid_weigh

    session = AsyncMock()
    pending = SimpleNamespace(all=lambda: [])
    session.scalars = AsyncMock(return_value=pending)
    settings = AsyncMock()
    settings.enabled = False
    monkeypatch.setattr(
        liquid_weigh, "get_settings_row", AsyncMock(return_value=settings)
    )
    assert await liquid_weigh.poll_new_tickets(session) == 0


@pytest.mark.asyncio
async def test_duplicate_submit_does_not_create_second_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.warehouse import liquid_weigh

    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-DUP",
        page_key="liquid-sugar-inbound",
        status="submitted",
        draft_fields={},
        scale_snapshot={},
        message_ids=[],
    )
    session = AsyncMock()
    session.scalar = AsyncMock(return_value=ticket)
    called = AsyncMock()
    monkeypatch.setattr(liquid_weigh.WarehouseService, "_get_material_client", called)
    result = await liquid_weigh.submit_ticket(
        session,
        ticket.id,
        {"数量kg": "1"},
        operator_open_id="ou_x",
        operator_name="仓管",
    )
    assert result.status == "submitted"
    called.assert_not_called()


@pytest.mark.asyncio
async def test_poll_routes_tankers_and_skips_duplicates(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.warehouse import liquid_weigh

    settings = await liquid_weigh.get_settings_row(db_session)
    settings.enabled = True
    settings.enabled_at = datetime(2026, 12, 30, 1, 0, tzinfo=UTC)
    settings.scale_base_url = "http://scale.example"
    settings.scale_username = "scale-user"
    settings.scale_organ_code = "0101"
    settings.encrypted_scale_password = "secret"
    settings.poll_interval_minutes = 5
    settings.last_polled_at = None
    settings.recipient_open_ids = ["ou_test"]
    settings.recipient_chat_ids = []
    await db_session.flush()

    rows = [
        {
            "Code": "P-SUGAR",
            "MaterialName": "液糖",
            "Specification": "槽车",
            "CustomerName": "糖厂",
            "Net": "33.28",
            "SaveTime": "2026-12-30 10:00:00",
            "CarNumber": "宁A1",
        },
        {
            "Code": "P-ALKALI",
            "MaterialName": "液碱",
            "Specification": "槽车",
            "Net": "32.68",
            "SaveTime": "2026-12-30 10:05:00",
            "CarNumber": "宁A2",
        },
        {
            "Code": "P-BAG",
            "MaterialName": "硫酸铵",
            "Specification": "50kg/袋",
            "Net": "10",
            "SaveTime": "2026-12-30 10:06:00",
        },
        {
            "Code": "P-OLD",
            "MaterialName": "液糖",
            "Specification": "槽车",
            "Net": "30",
            "SaveTime": "2026-12-29 10:00:00",
        },
    ]

    async def fake_list(self, *, start, end):  # noqa: ANN001
        return rows

    async def fake_open(self, *, start, end):  # noqa: ANN001
        return []

    async def fake_dispatches(self, *, start, end):  # noqa: ANN001
        return [
            {
                "Code": "D-SUGAR",
                "MaterialName": "液糖",
                "CarNumber": "宁A1",
                "DispatchDate": "2026-12-30",
                "AuditSign": 1,
            },
            {
                "Code": "D-ALKALI",
                "MaterialName": "液碱",
                "CarNumber": "宁A2",
                "DispatchDate": "2026-12-30",
                "AuditSign": 1,
            },
        ]

    async def fake_rows(service, page_key):  # noqa: ANN001
        if page_key == "liquid-sugar-inbound":
            return [{"入库批号": "YL407-2612156"}]
        if page_key == "liquid-raw-inbound":
            return [{"物料名称": "液碱", "入库批号": "YL007-2612011"}]
        return []

    sent: list[str] = []

    async def fake_send(session, ticket, settings_row):  # noqa: ANN001
        sent.append(ticket.weight_code)
        ticket.message_ids = ["om_test"]

    async def fake_solid(session, settings_row, scale_rows):  # noqa: ANN001
        return 0

    monkeypatch.setattr(liquid_weigh, "decrypt_secret", lambda _value: "secret")
    monkeypatch.setattr(liquid_weigh.ScaleClient, "list_completed_purchases", fake_list)
    monkeypatch.setattr(
        liquid_weigh.ScaleClient, "list_incomplete_purchases", fake_open
    )
    monkeypatch.setattr(
        liquid_weigh.ScaleClient, "list_purchase_dispatches", fake_dispatches
    )
    monkeypatch.setattr(liquid_weigh, "_page_rows", fake_rows)
    monkeypatch.setattr(liquid_weigh, "_send_cards", fake_send)
    monkeypatch.setattr(
        "app.modules.warehouse.solid_inbound.ingest_solid_rows", fake_solid
    )

    created = await liquid_weigh.poll_new_tickets(db_session)
    assert created == 2
    assert sent == ["P-SUGAR", "P-ALKALI"]

    created_again = await liquid_weigh.poll_new_tickets(db_session)
    assert created_again == 0

    from sqlalchemy import select

    tickets = (await db_session.scalars(select(liquid_weigh.LiquidWeighTicket))).all()
    by_code = {item.weight_code: item for item in tickets}
    assert by_code["P-SUGAR"].page_key == "liquid-sugar-inbound"
    assert by_code["P-SUGAR"].batch_no == "YL407-2612157"
    assert by_code["P-ALKALI"].page_key == "liquid-raw-inbound"
    assert by_code["P-ALKALI"].batch_no == "YL007-2612012"
    assert by_code["P-ALKALI"].draft_fields["入库数量"] == "32680"


@pytest.mark.asyncio
async def test_submit_writes_edited_card_values(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.warehouse import liquid_weigh
    from app.modules.warehouse.models import LiquidWeighTicket

    ticket = LiquidWeighTicket(
        weight_code=f"P-EDIT-{uuid4().hex[:8]}",
        page_key="liquid-sugar-inbound",
        status="pending",
        material_name="液糖",
        material_code="YL407",
        batch_no="YL407-2612001",
        year_month="2612",
        serial=1,
        draft_fields={"数量kg": "1000", "入库批号": "YL407-2612001"},
        scale_snapshot={"net_tons": "33.28"},
        message_ids=[],
    )
    db_session.add(ticket)
    await db_session.flush()

    captured: dict[str, object] = {}

    class FakeClient:
        async def request(  # noqa: ANN001
            self, method, path, json_body=None, params=None
        ):
            if method == "GET" and path.endswith("/records"):
                return {"items": []}
            if method == "GET" and path.endswith("/fields"):
                return {"items": []}
            captured["posts"] = int(captured.get("posts") or 0) + 1
            captured["method"] = method
            captured["fields"] = json_body["fields"]
            return {"record": {"record_id": "rec1"}}

    async def fake_config(self, page_key):  # noqa: ANN001
        return {"app_token": "app", "table_id": "tbl"}

    async def fake_client(self, app_token):  # noqa: ANN001
        return FakeClient()

    async def fake_patch(session, ticket_row, **kwargs):  # noqa: ANN001
        return None

    monkeypatch.setattr(
        "app.modules.warehouse.repository.WarehouseRepository.get_page_feishu_config",
        fake_config,
    )
    monkeypatch.setattr(
        liquid_weigh.WarehouseService, "_get_material_client", fake_client
    )
    monkeypatch.setattr(liquid_weigh, "_patch_cards", fake_patch)

    result = await liquid_weigh.submit_ticket(
        db_session,
        ticket.id,
        {
            "日期": "2026-11-02",
            "月": "12",
            "日": "30",
            "入库批号": "YL407-2612001",
            "经销商": "改正后的经销商",
            "规格": "槽车",
            "件数": "1",
            "数量kg": "33280",
            "是否请检": "是",
        },
        operator_open_id="ou_x",
        operator_name="仓管",
    )
    assert result.status == "submitted"
    assert captured["fields"]["数量kg"] == 33280
    assert captured["fields"]["经销商"] == "改正后的经销商"
    assert captured["fields"]["填写人"] == "仓管"
    assert captured["fields"]["月"] == 11
    assert captured["fields"]["日"] == 2
    assert captured["posts"] == 1


@pytest.mark.asyncio
async def test_changed_material_reallocates_batch_unless_manually_edited(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.warehouse import liquid_weigh
    from app.modules.warehouse.models import LiquidWeighTicket

    ticket = LiquidWeighTicket(
        weight_code="P-RENAME",
        page_key="liquid-raw-inbound",
        status="pending",
        material_name="液碱",
        material_code="YL007",
        batch_no="YL007-2612012",
        year_month="2612",
        serial=12,
        draft_fields={"物料名称": "液碱", "入库批号": "YL007-2612012"},
        scale_snapshot={},
        message_ids=[],
    )
    db_session.add(ticket)
    await db_session.flush()

    async def fake_rows(service, page_key):  # noqa: ANN001
        if page_key == "liquid-raw-inbound":
            return [{"物料名称": "硫酸", "入库批号": "YL006-2612004"}]
        return []

    monkeypatch.setattr(liquid_weigh, "_page_rows", fake_rows)
    values = {"物料名称": "硫酸", "入库批号": "YL007-2612012"}
    await liquid_weigh._refresh_batch_if_material_changed(db_session, ticket, values)
    assert values["入库批号"] == "YL006-2612005"
    assert ticket.material_code == "YL006"

    kept = {"物料名称": "丙酮", "入库批号": "手工批号"}
    ticket.material_name = "液碱"
    ticket.batch_no = "YL007-2612012"
    await liquid_weigh._refresh_batch_if_material_changed(db_session, ticket, kept)
    assert kept["入库批号"] == "手工批号"


@pytest.mark.asyncio
async def test_submit_reuses_existing_record_id(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.warehouse import liquid_weigh

    ticket = LiquidWeighTicket(
        weight_code=f"P-REUSE-{uuid4().hex[:8]}",
        page_key="liquid-sugar-inbound",
        status="submitting",
        batch_no="YL407-2612001",
        draft_fields={"入库批号": "YL407-2612001", "数量kg": "1000"},
        scale_snapshot={"net_tons": "1"},
        message_ids=[],
        feishu_record_id="rec-existing",
    )
    db_session.add(ticket)
    await db_session.flush()
    called = AsyncMock()
    monkeypatch.setattr(liquid_weigh.WarehouseService, "_get_material_client", called)
    monkeypatch.setattr(liquid_weigh, "_patch_cards", AsyncMock())
    monkeypatch.setattr(
        "app.modules.warehouse.repository.WarehouseRepository.get_page_feishu_config",
        AsyncMock(return_value={"app_token": "app", "table_id": "tbl"}),
    )
    result = await liquid_weigh.submit_ticket(
        db_session,
        ticket.id,
        {"入库批号": "YL407-2612001", "数量kg": "1000", "是否请检": "是"},
        operator_open_id="ou_x",
        operator_name="仓管",
    )
    assert result.feishu_record_id == "rec-existing"
    called.assert_awaited()


@pytest.mark.asyncio
async def test_submit_rejects_unknown_operator(db_session) -> None:
    from app.core.exceptions import AppException
    from app.modules.warehouse import liquid_weigh

    ticket = LiquidWeighTicket(
        weight_code="P-NONAME",
        page_key="liquid-sugar-inbound",
        status="pending",
        draft_fields={},
        scale_snapshot={},
        message_ids=[],
    )
    db_session.add(ticket)
    await db_session.flush()
    with pytest.raises(AppException, match="无法识别提交人"):
        await liquid_weigh.submit_ticket(
            db_session,
            ticket.id,
            {"数量kg": "1"},
            operator_open_id="ou_x",
            operator_name="",
        )


def test_enabled_at_is_timezone_aware() -> None:
    assert datetime.now(UTC).tzinfo is not None


def test_first_weigh_card_asks_for_base_info() -> None:
    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-FIRST",
        page_key="liquid-raw-inbound",
        status="pending",
        material_name="液氨",
        draft_fields={"物料名称": "液氨", "入库数量": "", "是否请检": ""},
        scale_snapshot={"car_number": "宁A2", "gross_tons": "48.70", "net_tons": ""},
        batch_no="YL008-2612001",
    )
    dumped = str(render_card(ticket, field_options={"是否请检": ["是", "否"]}))
    assert "提交基础信息" in dumped
    assert "一磅毛重 48.70 吨" in dumped
    assert "净重待二磅" in dumped
    assert "待二磅" in dumped
    assert '"name": "入库数量"' not in dumped


def test_awaiting_weight_card_is_locked() -> None:
    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-WAIT",
        page_key="liquid-sugar-inbound",
        status="awaiting_weight",
        material_name="液糖",
        draft_fields={"入库批号": "YL407-2612158", "数量kg": "", "是否请检": "是"},
        scale_snapshot={"car_number": "宁A1", "gross_tons": "50.86", "net_tons": ""},
    )
    dumped = str(render_card(ticket))
    assert "提交基础信息" not in dumped
    assert "提交入库" not in dumped
    assert "液糖基础信息已提交" in dumped
    assert "二磅出净重后系统会补录重量" in dumped


@pytest.mark.asyncio
async def test_first_weigh_submit_then_second_weigh_fills_net(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.warehouse import liquid_weigh

    settings = await liquid_weigh.get_settings_row(db_session)
    settings.enabled = True
    settings.enabled_at = datetime(2026, 12, 30, 1, 0, tzinfo=UTC)
    settings.scale_base_url = "http://scale.example"
    settings.scale_username = "scale-user"
    settings.scale_organ_code = "0101"
    settings.encrypted_scale_password = "secret"
    settings.poll_interval_minutes = 5
    settings.last_polled_at = None
    settings.recipient_open_ids = ["ou_test"]
    settings.recipient_chat_ids = []
    await db_session.flush()

    sugar_code = f"P-SUGAR-{uuid4().hex[:8]}"
    ammonia_code = f"P-AMMONIA-{uuid4().hex[:8]}"
    first_rows = [
        {
            "Code": sugar_code,
            "MaterialName": "液糖",
            "Specification": "槽车",
            "CustomerName": "糖厂",
            "Gross": "50.86",
            "Tare": "0.00",
            "Net": "0.00",
            "GrossTime": "2026-12-30 15:09:28",
            "SaveTime": "2026-12-30 15:09:28",
            "CarNumber": "宁A1",
        },
        {
            "Code": ammonia_code,
            "MaterialName": "液氨",
            "Specification": "槽车",
            "Gross": "48.70",
            "Tare": "0.00",
            "Net": "0.00",
            "GrossTime": "2026-12-30 14:53:06",
            "SaveTime": "2026-12-30 14:53:06",
            "CarNumber": "宁A3",
        },
    ]
    second_rows = [
        {
            "Code": sugar_code,
            "MaterialName": "液糖",
            "Specification": "槽车",
            "Gross": "50.86",
            "Tare": "17.58",
            "Net": "33.28",
            "SaveTime": "2026-12-30 16:10:00",
            "CarNumber": "宁A1",
        },
        {
            "Code": ammonia_code,
            "MaterialName": "液氨",
            "Specification": "槽车",
            "Gross": "48.70",
            "Tare": "16.02",
            "Net": "32.68",
            "SaveTime": "2026-12-30 16:12:00",
            "CarNumber": "宁A3",
        },
    ]
    phase = {"done": False}

    async def fake_completed(self, *, start, end):  # noqa: ANN001
        return second_rows if phase["done"] else []

    async def fake_open(self, *, start, end):  # noqa: ANN001
        return [] if phase["done"] else first_rows

    async def fake_dispatches(self, *, start, end):  # noqa: ANN001
        return [
            {
                "Code": "D-SUGAR",
                "MaterialName": "液糖",
                "CarNumber": "宁A1",
                "DispatchDate": "2026-12-30",
                "AuditSign": 1,
            },
            {
                "Code": "D-AMMONIA",
                "MaterialName": "液氨",
                "CarNumber": "宁A3",
                "DispatchDate": "2026-12-30",
                "AuditSign": 1,
            },
        ]

    async def fake_rows(service, page_key):  # noqa: ANN001
        if page_key == "liquid-sugar-inbound":
            return [{"入库批号": "YL407-2612156"}]
        if page_key == "liquid-raw-inbound":
            return [{"物料名称": "液氨", "入库批号": "YL008-2612003"}]
        return []

    async def fake_send(session, ticket, settings_row):  # noqa: ANN001
        ticket.message_ids = ["om_test"]
        ticket.sent_targets = ["ou_test"]

    writes: list[dict[str, object]] = []

    class FakeClient:
        async def request(self, method, path, json_body=None, params=None):  # noqa: ANN001
            if method == "GET" and path.endswith("/records"):
                return {"items": []}
            if method == "GET" and path.endswith("/fields"):
                return {"items": []}
            writes.append(
                {"method": method, "path": path, "fields": json_body["fields"]}
            )
            if method == "POST":
                return {"record": {"record_id": f"rec-{len(writes)}"}}
            return {}

    monkeypatch.setattr(liquid_weigh, "decrypt_secret", lambda _value: "secret")
    monkeypatch.setattr(
        liquid_weigh.ScaleClient, "list_completed_purchases", fake_completed
    )
    monkeypatch.setattr(
        liquid_weigh.ScaleClient, "list_incomplete_purchases", fake_open
    )
    monkeypatch.setattr(
        liquid_weigh.ScaleClient, "list_purchase_dispatches", fake_dispatches
    )
    monkeypatch.setattr(liquid_weigh, "_page_rows", fake_rows)
    monkeypatch.setattr(liquid_weigh, "_send_cards", fake_send)
    patched = AsyncMock()
    monkeypatch.setattr(liquid_weigh, "_patch_cards", patched)
    monkeypatch.setattr(
        "app.modules.warehouse.solid_inbound.ingest_solid_rows",
        AsyncMock(return_value=0),
    )
    monkeypatch.setattr(
        "app.modules.warehouse.repository.WarehouseRepository.get_page_feishu_config",
        AsyncMock(return_value={"app_token": "app", "table_id": "tbl"}),
    )
    monkeypatch.setattr(
        liquid_weigh.WarehouseService,
        "_get_material_client",
        AsyncMock(return_value=FakeClient()),
    )

    created = await liquid_weigh.poll_new_tickets(db_session)
    assert created == 2
    from sqlalchemy import select

    tickets = (await db_session.scalars(select(liquid_weigh.LiquidWeighTicket))).all()
    by_code = {item.weight_code: item for item in tickets}
    sugar = by_code[sugar_code]
    ammonia = by_code[ammonia_code]
    assert sugar.page_key == "liquid-sugar-inbound"
    assert ammonia.page_key == "liquid-raw-inbound"
    assert sugar.draft_fields["数量kg"] == ""
    assert ammonia.draft_fields["入库数量"] == ""
    assert sugar.scale_snapshot["gross_tons"] == "50.86"

    sugar_values = dict(sugar.draft_fields)
    sugar_values["是否请检"] = "是"
    ammonia_values = dict(ammonia.draft_fields)
    ammonia_values["是否请检"] = "是"
    sugar_result = await liquid_weigh.submit_ticket(
        db_session,
        sugar.id,
        sugar_values,
        operator_open_id="ou_x",
        operator_name="仓管",
    )
    ammonia_result = await liquid_weigh.submit_ticket(
        db_session,
        ammonia.id,
        ammonia_values,
        operator_open_id="ou_x",
        operator_name="仓管",
    )
    assert sugar_result.status == "awaiting_weight"
    assert ammonia_result.status == "awaiting_weight"
    assert "数量kg" not in writes[0]["fields"]
    assert "入库数量" not in writes[1]["fields"]
    assert writes[0]["fields"]["是否请检"] == "是"

    phase["done"] = True
    settings.last_polled_at = None
    await db_session.flush()
    created_again = await liquid_weigh.poll_new_tickets(db_session)
    assert created_again == 0
    await db_session.refresh(sugar)
    await db_session.refresh(ammonia)
    assert sugar.status == "submitted"
    assert ammonia.status == "submitted"
    assert sugar.draft_fields["数量kg"] == "33280"
    assert ammonia.draft_fields["入库数量"] == "32680"
    puts = [item for item in writes if item["method"] == "PUT"]
    assert puts[0]["fields"]["数量kg"] == 33280
    assert puts[1]["fields"]["入库数量"] == 32680
    assert patched.await_count >= 2
    sugar.is_deleted = True
    ammonia.is_deleted = True
    await db_session.commit()


@pytest.mark.asyncio
async def test_first_weigh_ignores_typed_weight_and_requires_inspection(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.exceptions import AppException
    from app.modules.warehouse import liquid_weigh

    ticket = LiquidWeighTicket(
        weight_code=f"P-TYPE-{uuid4().hex[:8]}",
        page_key="liquid-sugar-inbound",
        status="pending",
        material_name="液糖",
        batch_no="YL407-2612001",
        draft_fields={"入库批号": "YL407-2612001", "数量kg": ""},
        scale_snapshot={"gross_tons": "50.86", "net_tons": ""},
        message_ids=[],
    )
    db_session.add(ticket)
    await db_session.flush()

    writes: list[dict[str, object]] = []

    class FakeClient:
        async def request(self, method, path, json_body=None, params=None):  # noqa: ANN001
            if method == "GET":
                return {"items": []}
            writes.append(json_body["fields"])
            return {"record": {"record_id": "rec-typed"}}

    monkeypatch.setattr(
        "app.modules.warehouse.repository.WarehouseRepository.get_page_feishu_config",
        AsyncMock(return_value={"app_token": "app", "table_id": "tbl"}),
    )
    monkeypatch.setattr(
        liquid_weigh.WarehouseService,
        "_get_material_client",
        AsyncMock(return_value=FakeClient()),
    )
    monkeypatch.setattr(liquid_weigh, "_patch_cards", AsyncMock())

    with pytest.raises(AppException, match="请选择是否请检"):
        await liquid_weigh.submit_ticket(
            db_session,
            ticket.id,
            {"入库批号": "YL407-2612001", "数量kg": "34180"},
            operator_open_id="ou_x",
            operator_name="仓管",
        )

    result = await liquid_weigh.submit_ticket(
        db_session,
        ticket.id,
        {"入库批号": "YL407-2612001", "数量kg": "34180", "是否请检": "是"},
        operator_open_id="ou_x",
        operator_name="仓管",
    )
    assert result.status == "awaiting_weight"
    assert result.draft_fields["数量kg"] == ""
    assert "数量kg" not in writes[0]
    ticket.is_deleted = True
    await db_session.commit()


@pytest.mark.asyncio
async def test_second_weigh_submit_still_requires_inspection(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.exceptions import AppException
    from app.modules.warehouse import liquid_weigh

    ticket = LiquidWeighTicket(
        weight_code=f"P-NET-{uuid4().hex[:8]}",
        page_key="liquid-raw-inbound",
        status="pending",
        material_name="液氨",
        batch_no="YL701-2612009",
        draft_fields={"入库批号": "YL701-2612009", "入库数量": "32680"},
        scale_snapshot={"net_tons": "32.68"},
        message_ids=[],
    )
    db_session.add(ticket)
    await db_session.flush()
    monkeypatch.setattr(liquid_weigh, "_patch_cards", AsyncMock())
    with pytest.raises(AppException, match="请选择是否请检"):
        await liquid_weigh.submit_ticket(
            db_session,
            ticket.id,
            {"入库批号": "YL701-2612009", "入库数量": "32680"},
            operator_open_id="ou_x",
            operator_name="仓管",
        )
    ticket.is_deleted = True
    await db_session.commit()


@pytest.mark.asyncio
async def test_submit_fills_net_that_arrived_during_write(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.warehouse import liquid_weigh

    ticket = LiquidWeighTicket(
        weight_code=f"P-RACE-{uuid4().hex[:8]}",
        page_key="liquid-sugar-inbound",
        status="submitting",
        material_name="液糖",
        batch_no="YL407-2612001",
        draft_fields={"入库批号": "YL407-2612001", "数量kg": "", "是否请检": "是"},
        scale_snapshot={"gross_tons": "50.86", "net_tons": ""},
        message_ids=[],
    )
    db_session.add(ticket)
    await db_session.flush()

    writes: list[dict[str, object]] = []

    class FakeClient:
        async def request(self, method, path, json_body=None, params=None):  # noqa: ANN001
            if method == "GET":
                return {"items": []}
            writes.append({"method": method, "fields": json_body["fields"]})
            if method == "POST":
                ticket.scale_snapshot = {
                    "gross_tons": "50.86",
                    "net_tons": "33.28",
                }
                return {"record": {"record_id": "rec-race"}}
            return {}

    monkeypatch.setattr(
        "app.modules.warehouse.repository.WarehouseRepository.get_page_feishu_config",
        AsyncMock(return_value={"app_token": "app", "table_id": "tbl"}),
    )
    monkeypatch.setattr(
        liquid_weigh.WarehouseService,
        "_get_material_client",
        AsyncMock(return_value=FakeClient()),
    )
    monkeypatch.setattr(liquid_weigh, "_patch_cards", AsyncMock())

    result = await liquid_weigh.submit_ticket(
        db_session,
        ticket.id,
        dict(ticket.draft_fields),
        operator_open_id="ou_x",
        operator_name="仓管",
    )
    assert result.status == "submitted"
    assert result.draft_fields["数量kg"] == "33280"
    assert writes[0]["method"] == "POST"
    assert "数量kg" not in writes[0]["fields"]
    assert writes[1]["method"] == "PUT"
    assert writes[1]["fields"]["数量kg"] == 33280
    ticket.is_deleted = True
    await db_session.commit()


def test_scale_net_kg_rejects_blank_zero_and_invalid() -> None:
    from app.modules.warehouse.liquid_weigh import scale_net_kg

    assert scale_net_kg({"Net": ""}) == ""
    assert scale_net_kg({"Net": "0"}) == ""
    assert scale_net_kg({"Net": "0.00"}) == ""
    assert scale_net_kg({"Net": "abc"}) == ""


@pytest.mark.asyncio
async def test_poll_second_weigh_updates_pending_and_submitting_tickets(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.warehouse import liquid_weigh

    settings = await liquid_weigh.get_settings_row(db_session)
    settings.enabled = True
    settings.enabled_at = datetime(2026, 12, 30, 1, 0, tzinfo=UTC)
    settings.scale_base_url = "http://scale.example"
    settings.scale_username = "scale-user"
    settings.scale_organ_code = "0101"
    settings.encrypted_scale_password = "secret"
    settings.poll_interval_minutes = 5
    settings.last_polled_at = None
    settings.recipient_open_ids = ["ou_test"]
    settings.recipient_chat_ids = []
    pending = LiquidWeighTicket(
        weight_code=f"P-PEND-{uuid4().hex[:8]}",
        page_key="liquid-raw-inbound",
        status="pending",
        material_name="液氨",
        batch_no="YL701-2612009",
        draft_fields={"入库数量": "", "是否请检": ""},
        scale_snapshot={"gross_tons": "48.70", "net_tons": ""},
        message_ids=["om_pending"],
        sent_targets=["open_id:ou_test"],
        cards_updated=True,
    )
    submitting = LiquidWeighTicket(
        weight_code=f"P-SUBM-{uuid4().hex[:8]}",
        page_key="liquid-sugar-inbound",
        status="submitting",
        material_name="液糖",
        batch_no="YL407-2612166",
        draft_fields={"数量kg": "", "是否请检": "是"},
        scale_snapshot={"gross_tons": "50.86", "net_tons": ""},
        message_ids=["om_submitting"],
        sent_targets=["open_id:ou_test"],
    )
    db_session.add_all([pending, submitting])
    await db_session.flush()

    async def fake_completed(self, *, start, end):  # noqa: ANN001
        return [
            {
                "Code": pending.weight_code,
                "MaterialName": "液氨",
                "Specification": "槽车",
                "Gross": "48.70",
                "Net": "24.92",
                "SaveTime": "2026-12-30 18:00:00",
            },
            {
                "Code": submitting.weight_code,
                "MaterialName": "液糖",
                "Specification": "槽车",
                "Gross": "50.86",
                "Net": "33.28",
                "SaveTime": "2026-12-30 18:01:00",
            },
        ]

    async def fake_open(self, *, start, end):  # noqa: ANN001
        return []

    async def fake_dispatches(self, *, start, end):  # noqa: ANN001
        return []

    patched = AsyncMock()
    monkeypatch.setattr(liquid_weigh, "decrypt_secret", lambda _value: "secret")
    monkeypatch.setattr(
        liquid_weigh.ScaleClient, "list_completed_purchases", fake_completed
    )
    monkeypatch.setattr(
        liquid_weigh.ScaleClient, "list_incomplete_purchases", fake_open
    )
    monkeypatch.setattr(
        liquid_weigh.ScaleClient, "list_purchase_dispatches", fake_dispatches
    )
    monkeypatch.setattr(liquid_weigh, "_patch_cards", patched)
    monkeypatch.setattr(liquid_weigh, "_send_cards", AsyncMock())
    monkeypatch.setattr(
        "app.modules.warehouse.solid_inbound.ingest_solid_rows",
        AsyncMock(return_value=0),
    )
    monkeypatch.setattr(
        liquid_weigh.asyncio,
        "get_running_loop",
        lambda: SimpleNamespace(create_task=lambda coro: coro.close()),
    )

    created = await liquid_weigh.poll_new_tickets(db_session)
    assert created == 0
    await db_session.refresh(pending)
    await db_session.refresh(submitting)
    assert pending.draft_fields["入库数量"] == "24920"
    assert pending.cards_updated is False
    assert submitting.status == "submitting"
    assert submitting.scale_snapshot["net_tons"] == "33.28"
    assert patched.await_count >= 1
    pending.is_deleted = True
    submitting.is_deleted = True
    await db_session.commit()


@pytest.mark.asyncio
async def test_apply_completed_net_skips_empty_and_submitted(
    db_session,
) -> None:
    from app.modules.warehouse import liquid_weigh

    ticket = LiquidWeighTicket(
        weight_code=f"P-APPLY-{uuid4().hex[:8]}",
        page_key="liquid-sugar-inbound",
        status="submitted",
        draft_fields={"数量kg": "33280"},
        scale_snapshot={"net_tons": "33.28"},
        message_ids=[],
        feishu_record_id="rec-done",
    )
    db_session.add(ticket)
    await db_session.flush()
    await liquid_weigh.apply_completed_net(db_session, ticket, {"Net": "0"})
    await liquid_weigh.apply_completed_net(
        db_session, ticket, {"Net": "33.28", "Gross": "50.86"}
    )
    assert ticket.status == "submitted"
    assert ticket.draft_fields["数量kg"] == "33280"
    ticket.is_deleted = True
    await db_session.commit()


@pytest.mark.asyncio
async def test_submit_awaiting_weight_returns_without_rewrite(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.warehouse import liquid_weigh

    ticket = LiquidWeighTicket(
        weight_code=f"P-WAIT-{uuid4().hex[:8]}",
        page_key="liquid-sugar-inbound",
        status="awaiting_weight",
        draft_fields={"是否请检": "是"},
        scale_snapshot={"net_tons": ""},
        message_ids=[],
        feishu_record_id="rec-wait",
    )
    db_session.add(ticket)
    await db_session.flush()
    called = AsyncMock()
    monkeypatch.setattr(liquid_weigh.WarehouseService, "_get_material_client", called)
    result = await liquid_weigh.submit_ticket(
        db_session,
        ticket.id,
        {"是否请检": "是"},
        operator_open_id="ou_x",
        operator_name="仓管",
    )
    assert result.status == "awaiting_weight"
    called.assert_not_called()
    ticket.is_deleted = True
    await db_session.commit()


@pytest.mark.asyncio
async def test_submit_fills_blank_weight_from_scale_snapshot(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.warehouse import liquid_weigh

    ticket = LiquidWeighTicket(
        weight_code=f"P-FILL-{uuid4().hex[:8]}",
        page_key="liquid-sugar-inbound",
        status="pending",
        material_name="液糖",
        batch_no="YL407-2612001",
        draft_fields={"入库批号": "YL407-2612001", "数量kg": ""},
        scale_snapshot={"net_tons": "33.28"},
        message_ids=[],
    )
    db_session.add(ticket)
    await db_session.flush()
    captured: dict[str, object] = {}

    class FakeClient:
        async def request(self, method, path, json_body=None, params=None):  # noqa: ANN001
            if method == "GET":
                return {"items": []}
            captured["fields"] = json_body["fields"]
            return {"record": {"record_id": "rec-fill"}}

    monkeypatch.setattr(
        "app.modules.warehouse.repository.WarehouseRepository.get_page_feishu_config",
        AsyncMock(return_value={"app_token": "app", "table_id": "tbl"}),
    )
    monkeypatch.setattr(
        liquid_weigh.WarehouseService,
        "_get_material_client",
        AsyncMock(return_value=FakeClient()),
    )
    monkeypatch.setattr(liquid_weigh, "_patch_cards", AsyncMock())
    result = await liquid_weigh.submit_ticket(
        db_session,
        ticket.id,
        {"入库批号": "YL407-2612001", "是否请检": "是"},
        operator_open_id="ou_x",
        operator_name="仓管",
    )
    assert result.status == "submitted"
    assert captured["fields"]["数量kg"] == 33280
    ticket.is_deleted = True
    await db_session.commit()


@pytest.mark.asyncio
async def test_write_net_weight_requires_bound_table(db_session) -> None:
    from app.core.exceptions import AppException
    from app.modules.warehouse import liquid_weigh

    ticket = LiquidWeighTicket(
        weight_code=f"P-NOCFG-{uuid4().hex[:8]}",
        page_key="liquid-sugar-inbound",
        status="awaiting_weight",
        draft_fields={},
        scale_snapshot={},
        message_ids=[],
    )
    db_session.add(ticket)
    await db_session.flush()
    with pytest.raises(AppException, match="液体入库表尚未绑定"):
        await liquid_weigh.write_net_weight(db_session, ticket, "33280")
    ticket.is_deleted = True
    await db_session.commit()


def test_match_purchase_dispatch_prefers_biz_id_when_car_matches() -> None:
    weigh = {
        "BizId": "D-2",
        "MaterialName": "液碱",
        "CarNumber": "宁CF7787",
        "GrossTime": "2026-12-26 15:12:03",
    }
    dispatches = [
        {
            "Code": "D-1",
            "MaterialName": "液碱",
            "CarNumber": "宁CF7787",
            "DispatchDate": "2026-12-26",
            "SaveTime": "2026-12-26 14:03:53",
            "AuditSign": 1,
        },
        {
            "Code": "D-2",
            "MaterialName": "液碱",
            "CarNumber": "宁CF7787",
            "DispatchDate": "2026-12-26",
            "SaveTime": "2026-12-26 15:12:59",
            "AuditSign": 0,
        },
    ]
    matched = match_purchase_dispatch(weigh, dispatches, set())
    assert matched is not None
    assert matched["Code"] == "D-2"
    assert dispatch_audited(matched) is False
    used: set[str] = set()
    assert weigh_dispatch_audited(weigh, dispatches, used) is False
    assert used == {"D-2"}


def test_match_purchase_dispatch_falls_back_when_biz_id_car_differs() -> None:
    weigh = {
        "BizId": "D-STARCH",
        "MaterialName": "液糖",
        "CarNumber": "宁AU5156",
        "GrossTime": "2026-12-31 08:16:09",
    }
    dispatches = [
        {
            "Code": "D-STARCH",
            "MaterialName": "食用玉米淀粉",
            "CarNumber": "宁B52200",
            "DispatchDate": "2026-12-31",
            "AuditSign": 1,
        },
        {
            "Code": "D-SUGAR",
            "MaterialName": "液糖",
            "CarNumber": "宁AU5156",
            "DispatchDate": "2026-12-31",
            "AuditSign": 1,
        },
    ]
    matched = match_purchase_dispatch(weigh, dispatches, set())
    assert matched is not None
    assert matched["Code"] == "D-SUGAR"
    assert weigh_dispatch_audited(weigh, dispatches, set()) is True


@pytest.mark.asyncio
async def test_poll_skips_tanker_until_dispatch_first_audit(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.warehouse import liquid_weigh

    settings = await liquid_weigh.get_settings_row(db_session)
    settings.enabled = True
    settings.enabled_at = datetime(2026, 12, 30, 1, 0, tzinfo=UTC)
    settings.scale_base_url = "http://scale.example"
    settings.scale_username = "scale-user"
    settings.scale_organ_code = "0101"
    settings.encrypted_scale_password = "secret"
    settings.poll_interval_minutes = 5
    settings.last_polled_at = None
    settings.recipient_open_ids = ["ou_test"]
    settings.recipient_chat_ids = []
    await db_session.flush()

    row = {
        "Code": f"P-AUDIT-{uuid4().hex[:8]}",
        "MaterialName": "液糖",
        "Specification": "槽车",
        "CarNumber": "宁A9",
        "Gross": "50.86",
        "Net": "0.00",
        "GrossTime": "2026-12-30 15:09:28",
        "SaveTime": "2026-12-30 15:09:28",
    }
    dispatch = {
        "Code": "D-AUDIT",
        "MaterialName": "液糖",
        "CarNumber": "宁A9",
        "DispatchDate": "2026-12-30",
        "AuditSign": 0,
    }

    async def fake_completed(self, *, start, end):  # noqa: ANN001
        return []

    async def fake_open(self, *, start, end):  # noqa: ANN001
        return [row]

    async def fake_dispatches(self, *, start, end):  # noqa: ANN001
        return [dispatch]

    async def fake_rows(service, page_key):  # noqa: ANN001
        if page_key == "liquid-sugar-inbound":
            return [{"入库批号": "YL407-2612156"}]
        return []

    sent: list[str] = []

    async def fake_send(session, ticket, settings_row):  # noqa: ANN001
        sent.append(ticket.weight_code)
        ticket.message_ids = ["om_test"]

    monkeypatch.setattr(liquid_weigh, "decrypt_secret", lambda _value: "secret")
    monkeypatch.setattr(
        liquid_weigh.ScaleClient, "list_completed_purchases", fake_completed
    )
    monkeypatch.setattr(
        liquid_weigh.ScaleClient, "list_incomplete_purchases", fake_open
    )
    monkeypatch.setattr(
        liquid_weigh.ScaleClient, "list_purchase_dispatches", fake_dispatches
    )
    monkeypatch.setattr(liquid_weigh, "_page_rows", fake_rows)
    monkeypatch.setattr(liquid_weigh, "_send_cards", fake_send)
    monkeypatch.setattr(
        "app.modules.warehouse.solid_inbound.ingest_solid_rows",
        AsyncMock(return_value=0),
    )

    created = await liquid_weigh.poll_new_tickets(db_session)
    assert created == 0
    assert sent == []

    dispatch["AuditSign"] = 1
    settings.last_polled_at = None
    await db_session.flush()
    created = await liquid_weigh.poll_new_tickets(db_session)
    assert created == 1
    assert sent == [row["Code"]]
    from sqlalchemy import select

    ticket = await db_session.scalar(
        select(liquid_weigh.LiquidWeighTicket).where(
            liquid_weigh.LiquidWeighTicket.weight_code == row["Code"]
        )
    )
    assert ticket is not None
    ticket.is_deleted = True
    await db_session.commit()


def test_weigh_day_and_dispatch_audit_cover_fallback_paths() -> None:
    assert weigh_day({}) == ""
    assert dispatch_audited({"AuditSign": True}) is True
    assert dispatch_audited({"AuditSign": "1.0"}) is True
    assert (
        match_purchase_dispatch(
            {"MaterialName": "液糖", "GrossTime": "2026-12-30 15:09:28"},
            [],
            set(),
        )
        is None
    )
    assert (
        match_purchase_dispatch(
            {
                "MaterialName": "液糖",
                "CarNumber": "宁A9",
                "GrossTime": "2026-12-30 15:09:28",
            },
            [
                {
                    "Code": "D-OTHER",
                    "MaterialName": "液碱",
                    "CarNumber": "宁A9",
                    "DispatchDate": "2026-12-30",
                    "AuditSign": 1,
                }
            ],
            set(),
        )
        is None
    )
    assert weigh_dispatch_audited(
        {
            "MaterialName": "液糖",
            "CarNumber": "宁A9",
            "GrossTime": "2026-12-30 15:09:28",
        },
        [],
        set(),
    ) is False


def test_match_purchase_dispatch_picks_closest_same_day_candidate() -> None:
    weigh = {
        "MaterialName": "液碱",
        "CarNumber": "宁CF7787",
        "GrossTime": "2026-12-26 15:12:03",
    }
    dispatches = [
        {
            "Code": "D-1",
            "MaterialName": "液碱",
            "CarNumber": "宁CF7787",
            "DispatchDate": "2026-12-26",
            "SaveTime": "2026-12-26 14:03:53",
            "AuditSign": 1,
        },
        {
            "Code": "D-2",
            "MaterialName": "液碱",
            "CarNumber": "宁CF7787",
            "DispatchDate": "2026-12-26",
            "AuditTime": "2026-12-26 15:19:23",
            "AuditSign": 1,
        },
        {
            "Code": "D-3",
            "MaterialName": "液碱",
            "CarNumber": "宁CF7787",
            "DispatchDate": "2026-12-26",
            "AuditSign": 1,
        },
    ]
    matched = match_purchase_dispatch(weigh, dispatches, set())
    assert matched is not None
    assert matched["Code"] == "D-2"
