"""液体过磅运行路径：地磅查询、发卡、卡片回调和字段转换。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from app.core.exceptions import AppException
from app.modules.warehouse import liquid_weigh
from app.modules.warehouse.liquid_weigh import (
    ScaleClient,
    cell_text,
    feishu_fields,
    match_bitable_option,
    parse_scale_time,
    render_card,
    tons_to_kg,
)
from app.modules.warehouse.models import LiquidWeighNotifySettings, LiquidWeighTicket


def test_cell_and_time_helpers_cover_blank_and_invalid_values() -> None:
    assert cell_text(None) == ""
    assert cell_text([{"text": "液碱"}, {"name": "槽车"}]) == "液碱、槽车"
    assert cell_text({"name": "硫酸"}) == "硫酸"
    assert tons_to_kg("bad") == ""
    assert tons_to_kg("1.234") == "1234"
    assert parse_scale_time("") is None
    assert parse_scale_time("not-a-date") is None
    assert parse_scale_time("2026-12-30") is not None
    picked = parse_scale_time("2026-12-30 +0800")
    assert picked is not None
    assert picked.strftime("%Y-%m-%d") == "2026-12-30"


def test_card_drops_oversized_select_options() -> None:
    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-BIG",
        page_key="liquid-raw-inbound",
        status="pending",
        draft_fields={"物料名称": "液碱", "是否请检": ""},
        scale_snapshot={"car_number": "宁A1", "net_tons": "32.68"},
        batch_no="YL007-2612001",
    )
    huge = [f"供应商{index:03d}某某有限公司" for index in range(400)]
    card = render_card(
        ticket,
        field_options={"供应商": huge, "是否请检": ["是", "否"]},
    )
    dumped = json.dumps(card, ensure_ascii=False)
    assert "是否请检" in dumped
    assert '"tag": "select_static"' in dumped
    assert '"name": "供应商"' in dumped
    assert "供应商399" not in dumped
    assert "供应商手填" not in dumped
    assert "下页" not in dumped
    assert "供应商手动" in dumped
    supplier_row = next(
        item
        for item in card["body"]["elements"][1]["elements"]
        if item["columns"][0]["elements"][0]["content"] == "供应商"
    )
    assert supplier_row["columns"][1]["elements"][0]["tag"] == "select_static"


def test_pending_card_keeps_editable_submit_form() -> None:
    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-CARD",
        page_key="liquid-raw-inbound",
        status="pending",
        material_name="液碱",
        draft_fields={"物料名称": "液碱", "入库数量": "32680"},
        scale_snapshot={"car_number": "宁A1", "net_tons": "32.68"},
        error_message="上次失败",
    )
    card = render_card(
        ticket,
        field_options={
            "是否请检": ["是", "否"],
            "计量单位": ["kg", "袋"],
            "备注": ["扣皮", "复测"],
        },
    )
    dumped = str(card)
    assert "提交入库" in dumped
    assert "上次失败" in dumped
    assert "液碱过磅待入库" in dumped
    assert "液碱" in dumped
    assert "未匹配到物料代码" in dumped
    assert "date_picker" in dumped
    assert "select_static" in dumped
    assert "multi_select_static" in dumped
    assert "column_set" in dumped
    assert "是否请检" in dumped
    assert "入库人" not in dumped


def test_open_select_stays_on_the_original_row() -> None:
    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-OPEN",
        page_key="liquid-raw-inbound",
        status="pending",
        material_name="液碱",
        draft_fields={"物料名称": "液碱", "供应商": "宁夏天兆源新能源化工有限公司"},
        scale_snapshot={"car_number": "宁A1", "net_tons": "32.68"},
        batch_no="YL007-2612013",
    )
    card = render_card(
        ticket,
        field_options={
            "物料名称": ["液碱", "硫酸"],
            "供应商": ["宁夏天兆源新能源化工有限公司"],
            "生产商": ["宁夏天兆源新能源化工有限公司"],
            "规格": ["槽车"],
            "是否请检": ["是", "否"],
        },
    )
    dumped = json.dumps(card, ensure_ascii=False)
    assert '"name": "供应商"' in dumped
    assert '"tag": "select_static"' in dumped
    assert "供应商手动" in dumped
    assert "生产商手动" in dumped
    supplier_row = next(
        item
        for item in card["body"]["elements"][1]["elements"]
        if item["columns"][0]["elements"][0]["content"] == "供应商"
    )
    assert len(supplier_row["columns"]) == 2
    assert supplier_row["columns"][1]["elements"][0]["tag"] == "select_static"
    manual_row = next(
        item
        for item in card["body"]["elements"][1]["elements"]
        if item["columns"][0]["elements"][0]["content"] == "供应商手动"
    )
    assert manual_row["columns"][1]["elements"][0]["tag"] == "input"


@pytest.mark.asyncio
async def test_supplier_options_match_current_material(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-ALL",
        page_key="liquid-raw-inbound",
        status="pending",
        material_name="液碱",
        draft_fields={"物料名称": "液碱", "供应商": "宁夏天兆源新能源化工有限公司"},
        scale_snapshot={},
    )

    async def fake_schema(session, page_key):  # noqa: ANN001
        return {
            "物料名称": {"type": 3, "options": ["液碱", "硫酸"]},
            "供应商": {
                "type": 3,
                "options": [
                    "宁夏天兆源新能源化工有限公司",
                    "山东瑞祥医药销售有限公司",
                ],
            },
            "生产商": {
                "type": 3,
                "options": [
                    "宁夏英力特化工股份有限公司",
                    "山东英轩实业股份有限公司",
                ],
            },
            "入库批号": {"type": 1, "options": []},
        }

    async def fake_rows(service, page_key):  # noqa: ANN001
        return [
            {
                "物料名称": "液碱",
                "供应商": "宁夏天兆源新能源化工有限公司",
                "生产商": "宁夏英力特化工股份有限公司",
            },
            {
                "物料名称": "硫酸",
                "供应商": "山东瑞祥医药销售有限公司",
                "生产商": "山东英轩实业股份有限公司",
            },
        ]

    monkeypatch.setattr(liquid_weigh, "load_bitable_fields", fake_schema)
    monkeypatch.setattr(liquid_weigh, "_page_rows", fake_rows)
    options = await liquid_weigh.load_card_options(AsyncMock(), ticket)
    assert options["供应商"] == ["宁夏天兆源新能源化工有限公司"]
    assert options["生产商"] == ["宁夏英力特化工股份有限公司"]
    assert "山东瑞祥医药销售有限公司" not in options["供应商"]
    assert "山东英轩实业股份有限公司" not in options["生产商"]
    assert "入库批号" not in options


def test_text_bitable_field_stays_input() -> None:
    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-TEXT",
        page_key="liquid-sugar-inbound",
        status="pending",
        material_name="液糖",
        draft_fields={"入库批号": "YL407-2612157", "备注": "槽车"},
        scale_snapshot={"car_number": "宁A1", "net_tons": "32.68"},
        batch_no="YL407-2612157",
    )
    card = render_card(
        ticket,
        field_options={"备注": ["槽车", "扣皮"], "是否请检": ["是", "否"]},
        field_schema={
            "入库批号": {"type": 1, "options": []},
            "备注": {"type": 1, "options": []},
            "是否请检": {"type": 3, "options": ["是", "否"]},
            "经销商": {"type": 3, "options": ["宁夏伊品生物科技股份有限公司"]},
        },
    )
    dumped = json.dumps(card, ensure_ascii=False)
    remark_row = next(
        item
        for item in card["body"]["elements"][1]["elements"]
        if item["columns"][0]["elements"][0]["content"] == "备注"
    )
    batch_row = next(
        item
        for item in card["body"]["elements"][1]["elements"]
        if item["columns"][0]["elements"][0]["content"] == "入库批号"
    )
    assert remark_row["columns"][1]["elements"][0]["tag"] == "input"
    assert batch_row["columns"][1]["elements"][0]["tag"] == "input"
    assert '"name": "是否请检"' in dumped
    assert "select_static" in dumped


def test_typed_text_matches_unique_bitable_option() -> None:
    options = [
        "宁夏天兆源新能源化工有限公司",
        "宁夏英力特化工股份有限公司",
        "山东瑞祥医药销售有限公司",
    ]
    matched, candidates = match_bitable_option("天兆源", options)
    assert matched == "宁夏天兆源新能源化工有限公司"
    assert candidates == ["宁夏天兆源新能源化工有限公司"]
    exact, _ = match_bitable_option("宁夏英力特化工股份有限公司", options)
    assert exact == "宁夏英力特化工股份有限公司"
    missed, empty = match_bitable_option("新供应商", options)
    assert missed == "新供应商"
    assert empty == []
    ambiguous, many = match_bitable_option("宁夏", options)
    assert ambiguous == ""
    assert many == [
        "宁夏天兆源新能源化工有限公司",
        "宁夏英力特化工股份有限公司",
    ]


def test_feishu_fields_reject_bad_date_and_number() -> None:
    with pytest.raises(AppException, match="日期格式"):
        feishu_fields("liquid-sugar-inbound", {"日期": "昨天"})
    with pytest.raises(AppException, match="数量kg必须是数字"):
        feishu_fields("liquid-sugar-inbound", {"数量kg": "很多"})
    parsed = feishu_fields(
        "liquid-sugar-inbound", {"日期": "2026-12-30 +0800", "是否请检": "是"}
    )
    assert parsed["是否请检"] == "是"
    raw_fields = feishu_fields("liquid-raw-inbound", {"备注": "扣皮、复测"})
    assert raw_fields["备注"] == ["扣皮", "复测"]


@pytest.mark.asyncio
async def test_scale_client_reads_completed_purchase_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/api/token"):
            return httpx.Response(200, json={"access_token": "token"})
        if request.url.path.endswith("/GetQuery1List"):
            return httpx.Response(
                200, json={"result": [{"Code": "001", "Identifier": "Weight"}]}
            )
        return httpx.Response(
            200,
            json={
                "errCode": 0,
                "result": {
                    "total": 1,
                    "list": [{"Code": "P1", "MaterialName": "液糖"}],
                },
            },
        )

    transport = httpx.MockTransport(handler)
    original = httpx.AsyncClient

    def factory(*args, **kwargs):  # noqa: ANN001
        kwargs["transport"] = transport
        return original(*args, **kwargs)

    monkeypatch.setattr(liquid_weigh.httpx, "AsyncClient", factory)
    rows = await ScaleClient(
        "http://scale.example", "user", "pass", "0101"
    ).list_completed_purchases(
        start=datetime(2026, 12, 30, tzinfo=UTC),
        end=datetime(2026, 12, 30, 12, tzinfo=UTC),
    )
    assert rows[0]["Code"] == "P1"
    assert any(path.endswith("/GetWeightList") for path in calls)

    open_rows = await ScaleClient(
        "http://scale.example", "user", "pass", "0101"
    ).list_incomplete_purchases(
        start=datetime(2026, 12, 30, tzinfo=UTC),
        end=datetime(2026, 12, 30, 12, tzinfo=UTC),
    )
    assert open_rows[0]["Code"] == "P1"


@pytest.mark.asyncio
async def test_scale_client_reads_purchase_dispatch_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/api/token"):
            return httpx.Response(200, json={"access_token": "token"})
        page = request.url.params.get("pageIndex")
        if page == "1":
            return httpx.Response(
                200,
                json={
                    "errCode": 0,
                    "totalCount": 2,
                    "result": [
                        {
                            "Code": "D1",
                            "MaterialName": "液糖",
                            "AuditSign": 1,
                        }
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "errCode": 0,
                "result": {
                    "total": 2,
                    "list": [
                        {
                            "Code": "D2",
                            "MaterialName": "液碱",
                            "AuditSign": 0,
                        }
                    ],
                },
            },
        )

    transport = httpx.MockTransport(handler)
    original = httpx.AsyncClient

    def factory(*args, **kwargs):  # noqa: ANN001
        kwargs["transport"] = transport
        return original(*args, **kwargs)

    monkeypatch.setattr(liquid_weigh.httpx, "AsyncClient", factory)
    rows = await ScaleClient(
        "http://scale.example", "user", "pass", "0101"
    ).list_purchase_dispatches(
        start=datetime(2026, 12, 30, tzinfo=UTC),
        end=datetime(2026, 12, 30, 12, tzinfo=UTC),
    )
    assert [row["Code"] for row in rows] == ["D1", "D2"]
    assert any(path.endswith("/GetDispatchList") for path in calls)


@pytest.mark.asyncio
async def test_scale_client_dispatch_list_login_and_query_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mode = {"value": "login"}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/api/token"):
            if mode["value"] == "login":
                return httpx.Response(401, json={"error": "denied"})
            if mode["value"] == "token":
                return httpx.Response(200, json={})
            return httpx.Response(200, json={"access_token": "token"})
        return httpx.Response(
            200, json={"errCode": 1, "errMsg": "派车查询失败", "result": []}
        )

    transport = httpx.MockTransport(handler)
    original = httpx.AsyncClient

    def factory(*args, **kwargs):  # noqa: ANN001
        kwargs["transport"] = transport
        return original(*args, **kwargs)

    monkeypatch.setattr(liquid_weigh.httpx, "AsyncClient", factory)
    client = ScaleClient("http://scale.example", "user", "pass", "0101")
    start = datetime(2026, 12, 30, tzinfo=UTC)
    end = datetime(2026, 12, 30, 12, tzinfo=UTC)
    with pytest.raises(AppException, match="地磅登录失败"):
        await client.list_purchase_dispatches(start=start, end=end)
    mode["value"] = "token"
    with pytest.raises(AppException, match="地磅登录未返回凭证"):
        await client.list_purchase_dispatches(start=start, end=end)
    mode["value"] = "query"
    with pytest.raises(AppException, match="派车查询失败"):
        await client.list_purchase_dispatches(start=start, end=end)


@pytest.mark.asyncio
async def test_send_cards_records_message_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-SEND",
        page_key="liquid-sugar-inbound",
        status="pending",
        draft_fields={},
        scale_snapshot={},
        message_ids=[],
    )
    settings = LiquidWeighNotifySettings(
        recipient_open_ids=["ou_1"],
        recipient_chat_ids=["oc_1"],
    )
    config = SimpleNamespace(app_id="cli_x", encrypted_app_secret="enc")
    monkeypatch.setattr(
        liquid_weigh.WarehouseService,
        "get_active_feishu_config",
        AsyncMock(return_value=config),
    )
    monkeypatch.setattr(liquid_weigh, "decrypt_secret", lambda _value: "secret")
    monkeypatch.setattr(
        liquid_weigh,
        "_send_raw_cards",
        AsyncMock(
            return_value={
                "message_ids": ["om_1", "om_2"],
                "targets": ["open_id:ou_1", "chat_id:oc_1"],
            }
        ),
    )
    await liquid_weigh._send_cards(AsyncMock(), ticket, settings)
    assert ticket.message_ids == ["om_1", "om_2"]


@pytest.mark.asyncio
async def test_card_action_ignores_other_modules_and_rejects_bad_id() -> None:
    assert await liquid_weigh.handle_liquid_weigh_card_action({"event": {}}) is None
    result = await liquid_weigh.handle_liquid_weigh_card_action(
        {
            "event": {
                "action": {
                    "value": {
                        "module": liquid_weigh.CARD_MODULE,
                        "ticket_id": "bad",
                    }
                }
            }
        }
    )
    assert result is not None
    assert result["toast"]["type"] == "error"


@pytest.mark.asyncio
async def test_card_callback_accepts_before_feishu_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-CB",
        page_key="liquid-sugar-inbound",
        status="pending",
        draft_fields={"数量kg": "33280"},
        scale_snapshot={"net_tons": "33.28"},
        message_ids=[],
    )
    session = AsyncMock()
    session.scalar = AsyncMock(return_value=ticket)
    session.commit = AsyncMock()

    class SessionCtx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *args):
            return None

    started: list[object] = []

    def fake_create_task(coro):  # noqa: ANN001
        started.append(coro)
        coro.close()
        return AsyncMock()

    monkeypatch.setattr("app.core.database.async_session_factory", lambda: SessionCtx())
    monkeypatch.setattr(
        liquid_weigh.asyncio,
        "get_running_loop",
        lambda: SimpleNamespace(create_task=fake_create_task),
    )

    result = await liquid_weigh.handle_liquid_weigh_card_action(
        {
            "event": {
                "action": {
                    "value": {
                        "module": liquid_weigh.CARD_MODULE,
                        "ticket_id": str(ticket.id),
                    },
                    "form_value": {
                        "数量kg": "33280",
                        "日期": "2026-12-30",
                        "是否请检": "是",
                    },
                },
                "operator": {"open_id": "ou_1"},
            }
        }
    )
    assert result is not None
    assert result["toast"]["content"] == "已收到，正在写入入库表"
    assert ticket.status == "submitting"
    assert ticket.draft_fields["数量kg"] == "33280"
    assert ticket.draft_fields["月"] == "12"
    assert ticket.draft_fields["日"] == "30"
    assert started


@pytest.mark.asyncio
async def test_finish_submit_writes_saved_card_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-FIN",
        page_key="liquid-sugar-inbound",
        status="submitting",
        draft_fields={"数量kg": "33280", "入库批号": "YL407-2612157"},
        scale_snapshot={},
        message_ids=[],
        submitted_by_open_id="ou_1",
    )
    session = AsyncMock()
    session.scalar = AsyncMock(return_value=ticket)
    session.commit = AsyncMock()

    class SessionCtx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *args):
            return None

    submitted = AsyncMock(return_value=ticket)
    monkeypatch.setattr("app.core.database.async_session_factory", lambda: SessionCtx())
    monkeypatch.setattr(liquid_weigh, "submit_ticket", submitted)
    monkeypatch.setattr(liquid_weigh, "_operator_name", AsyncMock(return_value="仓管"))
    await liquid_weigh.finish_submit(ticket.id)
    submitted.assert_awaited_once()
    assert submitted.await_args.args[2]["数量kg"] == "33280"


@pytest.mark.asyncio
async def test_operator_name_matches_contact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        liquid_weigh.WarehouseService,
        "get_active_feishu_config",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        "app.modules.hr.public_api.list_active_feishu_contacts",
        AsyncMock(return_value=[{"open_id": "ou_1", "name": "仓管"}]),
    )
    assert await liquid_weigh._operator_name(AsyncMock(), "ou_1") == "仓管"
    assert await liquid_weigh._operator_name(AsyncMock(), "") == ""


@pytest.mark.asyncio
async def test_operator_name_reads_feishu_submitter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = SimpleNamespace(app_id="cli_x", encrypted_app_secret="enc")
    monkeypatch.setattr(
        liquid_weigh.WarehouseService,
        "get_active_feishu_config",
        AsyncMock(return_value=config),
    )
    monkeypatch.setattr(liquid_weigh, "decrypt_secret", lambda _value: "secret")

    class FakeResponse:
        def json(self) -> dict[str, object]:
            return {"code": 0, "data": {"user": {"name": "张起智"}}}

    class FakeClient:
        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def get(self, *args: object, **kwargs: object) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setattr(
        "app.platform.integrations.feishu.auth.FeishuAuth.get_tenant_access_token",
        AsyncMock(return_value="token"),
    )
    monkeypatch.setattr(
        "app.platform.integrations.feishu.auth.open_feishu_client",
        lambda **_kwargs: FakeClient(),
    )
    assert await liquid_weigh._operator_name(AsyncMock(), "ou_submitter") == "张起智"


def test_match_helpers_cover_alias_and_ambiguous_options() -> None:
    assert liquid_weigh.material_matches("", "液碱") is False
    assert liquid_weigh.match_bitable_option("", ["液碱"]) == ("", [])
    assert liquid_weigh.match_bitable_option("液碱", ["液碱"]) == ("液碱", ["液碱"])
    value, candidates = liquid_weigh.match_bitable_option("碱", ["液碱", "片碱"])
    assert value == ""
    assert candidates == ["液碱", "片碱"]
    assert liquid_weigh.tons_to_kg("1.001") == "1001"
    dated = liquid_weigh._field_control(
        "liquid-sugar-inbound",
        "日期",
        "2026-12-30",
        [],
        use_select=False,
        kind="date",
    )
    assert dated["initial_date"] == "2026-12-30"
    multi = liquid_weigh._field_control(
        "liquid-raw-inbound",
        "使用产品",
        "FA、LV",
        ["FA"],
        use_select=True,
        kind="multi",
    )
    assert "LV" in multi["selected_values"]
    with pytest.raises(AppException):
        liquid_weigh.feishu_fields("liquid-sugar-inbound", {"日期": "bad-date"})


@pytest.mark.asyncio
async def test_load_bitable_fields_reads_select_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeClient:
        async def request(self, *args, **kwargs):  # noqa: ANN001
            return {
                "items": [
                    {
                        "field_name": "供应商",
                        "type": 3,
                        "ui_type": "SingleSelect",
                        "property": {"options": [{"name": "袋装厂"}]},
                    }
                ]
            }

    monkeypatch.setattr(
        liquid_weigh.WarehouseService,
        "_get_material_client",
        AsyncMock(return_value=FakeClient()),
    )
    from app.modules.warehouse.repository import WarehouseRepository

    monkeypatch.setattr(
        WarehouseRepository,
        "get_page_feishu_config",
        AsyncMock(return_value={"app_token": "app", "table_id": "tbl"}),
    )
    schema = await liquid_weigh.load_bitable_fields(AsyncMock(), "liquid-raw-inbound")
    assert schema["供应商"]["options"] == ["袋装厂"]


@pytest.mark.asyncio
async def test_poll_submit_and_refresh_liquid_card(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = await liquid_weigh.get_settings_row(db_session)
    settings.enabled = True
    settings.enabled_at = datetime(2026, 12, 30, 1, 0, tzinfo=UTC)
    settings.scale_base_url = "http://scale.example"
    settings.scale_username = "user"
    settings.encrypted_scale_password = "enc"
    settings.poll_interval_minutes = 1
    settings.last_polled_at = None
    await db_session.flush()

    monkeypatch.setattr(liquid_weigh, "decrypt_secret", lambda _value: "secret")

    weight_code = f"P-TANK-{uuid4().hex[:8]}"

    class FakeScale:
        def __init__(self, *args, **kwargs):  # noqa: ANN001
            return None

        async def list_completed_purchases(self, **kwargs):  # noqa: ANN001
            return [
                {
                    "Code": weight_code,
                    "MaterialName": "液碱",
                    "Specification": "槽车",
                    "Net": "30",
                    "SaveTime": "2026-12-30 10:00:00",
                    "CarNumber": "宁A1",
                }
            ]

        async def list_incomplete_purchases(self, **kwargs):  # noqa: ANN001
            return []

        async def list_purchase_dispatches(self, **kwargs):  # noqa: ANN001
            return [
                {
                    "Code": "D-ALKALI",
                    "MaterialName": "液碱",
                    "CarNumber": "宁A1",
                    "DispatchDate": "2026-12-30",
                    "AuditSign": 1,
                }
            ]

    monkeypatch.setattr(liquid_weigh, "ScaleClient", FakeScale)

    async def fake_rows(service, page_key):  # noqa: ANN001
        if page_key == liquid_weigh.MAP_PAGE:
            return [{"名称": "液碱", "厂内代码": "YL007"}]
        return [{"物料名称": "液碱", "入库批号": "YL007-2612001"}]

    monkeypatch.setattr(liquid_weigh, "_page_rows", fake_rows)
    monkeypatch.setattr(liquid_weigh, "_send_cards", AsyncMock())
    monkeypatch.setattr(
        "app.modules.warehouse.solid_inbound.ingest_solid_rows",
        AsyncMock(return_value=0),
    )
    created = await liquid_weigh.poll_new_tickets(db_session)
    assert created == 1
    ticket = await db_session.scalar(
        select(LiquidWeighTicket).where(LiquidWeighTicket.weight_code == weight_code)
    )
    assert ticket is not None

    class FakeClient:
        async def request(self, method, path, **kwargs):  # noqa: ANN001
            if method == "GET":
                return {"items": []}
            return {"record": {"record_id": "rec_liquid"}}

    from app.modules.warehouse.repository import WarehouseRepository

    monkeypatch.setattr(
        WarehouseRepository,
        "get_page_feishu_config",
        AsyncMock(return_value={"app_token": "app", "table_id": "tbl"}),
    )
    monkeypatch.setattr(
        liquid_weigh.WarehouseService,
        "_get_material_client",
        AsyncMock(return_value=FakeClient()),
    )
    monkeypatch.setattr(
        liquid_weigh,
        "load_bitable_fields",
        AsyncMock(return_value={}),
    )
    monkeypatch.setattr(
        liquid_weigh.WarehouseService,
        "get_active_feishu_config",
        AsyncMock(return_value=None),
    )
    values = dict(ticket.draft_fields or {})
    values["是否请检"] = "是"
    submitted = await liquid_weigh.submit_ticket(
        db_session,
        ticket.id,
        values,
        operator_open_id="ou_1",
        operator_name="仓管",
    )
    assert submitted.status == "submitted"
    assert submitted.feishu_record_id == "rec_liquid"


@pytest.mark.asyncio
async def test_find_create_and_ensure_select_option() -> None:
    class FakeClient:
        def __init__(self) -> None:
            self.posts = 0

        async def request(self, method, path, **kwargs):  # noqa: ANN001
            if method == "GET" and path.endswith("/records"):
                return {"items": [{"record_id": "rec_exist"}]}
            if method == "GET" and path.endswith("/fields"):
                return {
                    "items": [
                        {
                            "field_name": "供应商",
                            "field_id": "fld",
                            "type": 3,
                            "property": {"options": []},
                        }
                    ]
                }
            if method == "POST":
                self.posts += 1
                if self.posts == 1:
                    raise RuntimeError("Select option missing")
                return {"record": {"record_id": "rec_new"}}
            return {}

    client = FakeClient()
    assert (
        await liquid_weigh.find_record_by_batch(client, "app", "tbl", "YL007-2612001")
        == "rec_exist"
    )
    assert await liquid_weigh.find_record_by_batch(client, "app", "tbl", "") == ""
    created = await liquid_weigh.create_inbound_record(
        client,
        "app",
        "tbl",
        "liquid-raw-inbound",
        {"供应商": "新手填"},
    )
    assert created == "rec_new"


@pytest.mark.asyncio
async def test_awaiting_weight_card_actions_stay_locked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-LOCK",
        page_key="liquid-sugar-inbound",
        status="awaiting_weight",
        draft_fields={"是否请检": "是", "数量kg": ""},
        scale_snapshot={"net_tons": ""},
        message_ids=[],
    )
    session = AsyncMock()
    session.scalar = AsyncMock(return_value=ticket)
    session.commit = AsyncMock()

    class SessionCtx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr("app.core.database.async_session_factory", lambda: SessionCtx())
    submitted = await liquid_weigh.handle_liquid_weigh_card_action(
        {
            "event": {
                "action": {
                    "value": {
                        "module": liquid_weigh.CARD_MODULE,
                        "ticket_id": str(ticket.id),
                    },
                    "form_value": {"是否请检": "是"},
                },
                "operator": {"open_id": "ou_1"},
            }
        }
    )
    refreshed = await liquid_weigh.handle_liquid_weigh_card_action(
        {
            "event": {
                "action": {
                    "value": {
                        "module": liquid_weigh.CARD_MODULE,
                        "ticket_id": str(ticket.id),
                        "kind": "liquid_weigh_field",
                        "field": "经销商",
                    },
                    "form_value": {"经销商": "糖厂"},
                }
            }
        }
    )
    assert submitted is not None
    assert submitted["toast"]["content"] == "基础信息已提交，等待二磅净重"
    assert refreshed is not None
    assert refreshed["toast"]["content"] == "基础信息已提交，等待二磅净重"


@pytest.mark.asyncio
async def test_first_weigh_callback_requires_inspection_and_clears_weight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket = LiquidWeighTicket(
        id=uuid4(),
        weight_code="P-FIRST-CB",
        page_key="liquid-sugar-inbound",
        status="pending",
        draft_fields={"数量kg": "", "是否请检": ""},
        scale_snapshot={"gross_tons": "50.86", "net_tons": ""},
        message_ids=[],
    )
    session = AsyncMock()
    session.scalar = AsyncMock(return_value=ticket)
    session.commit = AsyncMock()

    class SessionCtx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *args):
            return None

    started: list[object] = []

    def fake_create_task(coro):  # noqa: ANN001
        started.append(coro)
        coro.close()
        return AsyncMock()

    monkeypatch.setattr("app.core.database.async_session_factory", lambda: SessionCtx())
    monkeypatch.setattr(
        liquid_weigh.asyncio,
        "get_running_loop",
        lambda: SimpleNamespace(create_task=fake_create_task),
    )
    missing = await liquid_weigh.handle_liquid_weigh_card_action(
        {
            "event": {
                "action": {
                    "value": {
                        "module": liquid_weigh.CARD_MODULE,
                        "ticket_id": str(ticket.id),
                    },
                    "form_value": {"数量kg": "34180", "日期": "2026-12-30"},
                },
                "operator": {"open_id": "ou_1"},
            }
        }
    )
    assert missing is not None
    assert missing["toast"]["content"] == "请选择是否请检"

    accepted = await liquid_weigh.handle_liquid_weigh_card_action(
        {
            "event": {
                "action": {
                    "value": {
                        "module": liquid_weigh.CARD_MODULE,
                        "ticket_id": str(ticket.id),
                    },
                    "form_value": {
                        "数量kg": "34180",
                        "日期": "2026-12-30",
                        "是否请检": "是",
                    },
                },
                "operator": {"open_id": "ou_1"},
            }
        }
    )
    assert accepted is not None
    assert accepted["toast"]["content"] == "已收到，正在写入基础信息"
    assert ticket.draft_fields["数量kg"] == ""
    assert started
