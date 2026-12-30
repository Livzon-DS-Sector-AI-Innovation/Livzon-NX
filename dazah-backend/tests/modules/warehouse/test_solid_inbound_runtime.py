"""非槽车入库运行路径：选项、发卡、提交、回调和重试。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.exceptions import AppException
from app.modules.warehouse import solid_inbound
from app.modules.warehouse.models import LiquidWeighNotifySettings, SolidInboundTicket
from app.modules.warehouse.solid_inbound import (
    PAGE_KEY,
    batch_serial,
    candidate_map_rows,
    create_ledger_record,
    feishu_fields,
    find_record_by_batch,
    next_serial,
)


def _ticket(**overrides: object) -> SolidInboundTicket:
    values = {
        "id": uuid4(),
        "weight_code": f"P-SOLID-{uuid4().hex[:8]}",
        "status": "pending",
        "material_name": "覆盖硫酸铵",
        "material_code": "YS999",
        "batch_no": "2612002",
        "year_month": "2612",
        "serial": 2,
        "draft_fields": {
            "入库日期": "2026-12-30",
            "物料名称": "覆盖硫酸铵",
            "厂内代码": "YS999",
            "厂内批号": "2612002",
            "入库数量": "10000",
            "供应商": "袋装厂",
        },
        "scale_snapshot": {"car_number": "宁A1", "net_tons": "10"},
        "message_ids": ["om_1"],
        "sent_targets": [],
    }
    values.update(overrides)
    return SolidInboundTicket(**values)


def test_submitted_and_failed_cards_show_status() -> None:
    failed = _ticket(error_message="写入失败")
    pending = solid_inbound.render_card(failed)
    assert "上次提交失败" in str(pending)
    submitted = solid_inbound.render_card(
        _ticket(status="submitted", draft_fields={"物料名称": "覆盖硫酸铵"}),
        submitted=True,
    )
    assert "入库已提交" in str(submitted)


def test_batch_and_map_helpers_cover_blank_and_ambiguous_rows() -> None:
    assert batch_serial("bad", "2612") is None
    assert batch_serial("2611001", "2612") is None
    assert next_serial([]) == 1
    assert candidate_map_rows("袋", [{"名称": "袋A"}, {"名称": "袋B"}]) == []
    assert feishu_fields({"入库数量": "12.5", "入库日期": "2026-12-30"})[
        "入库数量"
    ] == 12.5
    with pytest.raises(AppException):
        feishu_fields({"入库日期": "not-a-date"})


@pytest.mark.asyncio
async def test_load_card_options_and_send_cards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket = _ticket()
    session = AsyncMock()
    monkeypatch.setattr(
        "app.modules.warehouse.liquid_weigh.load_bitable_fields",
        AsyncMock(
            return_value={
                "物料类别": {"type": 3, "options": ["原辅料类", "包材类"]},
                "供应商": {"type": 3, "options": []},
                "规格": {"type": 3, "options": []},
                "厂内代码": {"type": 3, "options": []},
            }
        ),
    )

    async def fake_rows(service, page_key):  # noqa: ANN001
        if page_key == PAGE_KEY:
            return [
                {
                    "物料名称": "覆盖硫酸铵",
                    "供应商": "袋装厂",
                    "规格": "50kg/袋",
                    "厂内代码": "YS999",
                }
            ]
        return [{"名称": "覆盖硫酸铵", "规格": "50kg/袋", "厂内代码": "YS999"}]

    monkeypatch.setattr(solid_inbound, "_page_rows", fake_rows)
    schema, options = await solid_inbound.load_card_options(session, ticket)
    assert "原辅料类" in options["物料类别"]
    assert options["供应商"] == ["袋装厂"]

    settings = LiquidWeighNotifySettings(
        recipient_open_ids=["ou_1"], recipient_chat_ids=["oc_1"]
    )
    monkeypatch.setattr(
        solid_inbound.WarehouseService,
        "get_active_feishu_config",
        AsyncMock(
            return_value=SimpleNamespace(app_id="cli_x", encrypted_app_secret="enc")
        ),
    )
    monkeypatch.setattr(solid_inbound, "decrypt_secret", lambda _value: "secret")
    monkeypatch.setattr(
        solid_inbound,
        "_send_raw_cards",
        AsyncMock(
            return_value={
                "message_ids": ["om_2"],
                "targets": ["open_id:ou_1", "chat_id:oc_1"],
            }
        ),
    )
    await solid_inbound._send_cards(session, ticket, settings)
    assert "om_2" in ticket.message_ids


@pytest.mark.asyncio
async def test_send_cards_requires_feishu_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        solid_inbound.WarehouseService,
        "get_active_feishu_config",
        AsyncMock(return_value=None),
    )
    with pytest.raises(AppException):
        await solid_inbound._send_cards(
            AsyncMock(),
            _ticket(),
            LiquidWeighNotifySettings(recipient_open_ids=["ou_1"]),
        )


@pytest.mark.asyncio
async def test_resolve_refresh_and_submit_ticket(
    db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    ticket = _ticket()
    db_session.add(ticket)
    await db_session.flush()

    monkeypatch.setattr(
        "app.modules.warehouse.liquid_weigh.load_bitable_fields",
        AsyncMock(
            return_value={
                "物料名称": {"type": 1, "options": []},
                "供应商": {"type": 3, "options": ["袋装厂", "袋装厂二部"]},
                "规格": {"type": 3, "options": ["50kg/袋"]},
            }
        ),
    )

    async def fake_rows(service, page_key):  # noqa: ANN001
        if page_key == PAGE_KEY:
            return [
                {
                    "物料名称": "覆盖硫酸铵",
                    "供应商": "袋装厂",
                    "规格": "50kg/袋",
                    "厂内代码": "YS999",
                    "厂内批号": "2612001",
                }
            ]
        return [
            {
                "名称": "覆盖硫酸铵",
                "规格": "50kg/袋",
                "厂内代码": "YS999",
                "物料类别": "原辅料类",
                "使用产品/类别": "FA",
            }
        ]

    monkeypatch.setattr(solid_inbound, "_page_rows", fake_rows)
    resolved = await solid_inbound.resolve_typed_fields(
        db_session,
        ticket,
        {"物料名称": "覆盖硫酸铵", "供应商": "袋装厂", "规格": "50kg/袋"},
    )
    assert resolved["供应商"] == "袋装厂"

    refreshed = await solid_inbound.refresh_material_fields(
        db_session,
        ticket,
        {
            "物料名称": "覆盖硫酸铵",
            "规格": "50kg/袋",
            "厂内代码": "YS999",
            "厂内批号": "2612002",
        },
    )
    assert refreshed["物料名称"] == "覆盖硫酸铵"

    class FakeClient:
        async def request(self, method, path, **kwargs):  # noqa: ANN001
            if method == "GET" and path.endswith("/records"):
                return {"items": []}
            if method == "POST":
                return {"record": {"record_id": "rec_solid"}}
            return {"items": []}

    monkeypatch.setattr(
        solid_inbound.WarehouseService,
        "get_active_feishu_config",
        AsyncMock(
            return_value=SimpleNamespace(app_id="cli_x", encrypted_app_secret="enc")
        ),
    )
    monkeypatch.setattr(
        solid_inbound.WarehouseService,
        "_get_material_client",
        AsyncMock(return_value=FakeClient()),
    )

    async def fake_page_config(self, page_key):  # noqa: ANN001
        return {"app_token": "app", "table_id": "tbl"}

    from app.modules.warehouse.repository import WarehouseRepository

    monkeypatch.setattr(
        WarehouseRepository,
        "get_page_feishu_config",
        fake_page_config,
    )
    monkeypatch.setattr(solid_inbound, "decrypt_secret", lambda _value: "secret")
    monkeypatch.setattr(
        "app.platform.integrations.feishu.auth.FeishuAuth.get_tenant_access_token",
        AsyncMock(return_value="token"),
    )

    class FakeResponse:
        def json(self) -> dict[str, int]:
            return {"code": 0}

    class FakeHttp:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def patch(self, *args, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(
        "app.platform.integrations.feishu.auth.open_feishu_client",
        lambda **_kwargs: FakeHttp(),
    )
    submitted = await solid_inbound.submit_ticket(
        db_session,
        ticket.id,
        dict(ticket.draft_fields),
        operator_open_id="ou_1",
        operator_name="仓管",
    )
    assert submitted.status == "submitted"
    assert submitted.feishu_record_id == "rec_solid"


@pytest.mark.asyncio
async def test_find_and_create_ledger_record_retries_select_option() -> None:
    calls: list[str] = []

    class FakeClient:
        async def request(self, method, path, **kwargs):  # noqa: ANN001
            calls.append(method)
            if method == "GET" and path.endswith("/records"):
                return {"items": [{"record_id": "rec_exist"}]}
            if method == "POST" and calls.count("POST") == 1:
                raise RuntimeError("Select option missing")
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
            if method == "PUT":
                return {}
            return {"record": {"record_id": "rec_new"}}

    client = FakeClient()
    assert (
        await find_record_by_batch(client, "app", "tbl", "YS100", "2612002")
        == "rec_exist"
    )
    assert await find_record_by_batch(client, "app", "tbl", "", "") == ""
    created = await create_ledger_record(
        client, "app", "tbl", {"供应商": "新手填供应商"}
    )
    assert created == "rec_new"


@pytest.mark.asyncio
async def test_card_action_refresh_and_submit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket = _ticket()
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
        solid_inbound,
        "resolve_typed_fields",
        AsyncMock(side_effect=lambda _s, _t, values: values),
    )
    monkeypatch.setattr(
        solid_inbound,
        "refresh_material_fields",
        AsyncMock(side_effect=lambda _s, _t, values: values),
    )
    monkeypatch.setattr(
        solid_inbound,
        "load_card_options",
        AsyncMock(return_value=({}, {})),
    )
    monkeypatch.setattr(
        solid_inbound.asyncio,
        "get_running_loop",
        lambda: SimpleNamespace(create_task=fake_create_task),
    )

    assert await solid_inbound.handle_solid_inbound_card_action({"event": {}}) is None
    bad = await solid_inbound.handle_solid_inbound_card_action(
        {
            "event": {
                "action": {
                    "value": {
                        "module": solid_inbound.CARD_MODULE,
                        "ticket_id": "bad",
                    }
                }
            }
        }
    )
    assert bad is not None
    refreshed = await solid_inbound.handle_solid_inbound_card_action(
        {
            "event": {
                "action": {
                    "value": {
                        "module": solid_inbound.CARD_MODULE,
                        "ticket_id": str(ticket.id),
                        "kind": "solid_inbound_field",
                        "field": "物料名称",
                    },
                    "input_value": "硫酸铵",
                }
            }
        }
    )
    assert refreshed is not None
    assert refreshed["toast"]["content"] == "已按物料更新"
    submitted = await solid_inbound.handle_solid_inbound_card_action(
        {
            "event": {
                "action": {
                    "value": {
                        "module": solid_inbound.CARD_MODULE,
                        "ticket_id": str(ticket.id),
                    },
                    "form_value": {
                        "入库日期": "2026-12-30",
                        "物料名称": "硫酸铵",
                        "入库数量": "10000",
                    },
                },
                "operator": {"open_id": "ou_1"},
            }
        }
    )
    assert submitted is not None
    assert submitted["toast"]["content"] == "已收到，正在写入入库总账"
    assert ticket.status == "submitting"
    assert started


@pytest.mark.asyncio
async def test_finish_submit_and_retry_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticket = _ticket(status="submitting", submitted_by_open_id="ou_1")
    session = AsyncMock()
    session.scalar = AsyncMock(return_value=ticket)
    session.commit = AsyncMock()
    session.get = AsyncMock(return_value=ticket)

    class SessionCtx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr("app.core.database.async_session_factory", lambda: SessionCtx())
    monkeypatch.setattr(
        solid_inbound, "submit_ticket", AsyncMock(return_value=ticket)
    )
    monkeypatch.setattr(
        solid_inbound, "_operator_name", AsyncMock(return_value="仓管")
    )
    await solid_inbound.finish_submit(ticket.id)
    solid_inbound.submit_ticket.assert_awaited_once()

    pending = _ticket(status="pending", message_ids=[], sent_targets=[])
    submitted = _ticket(status="submitted", cards_updated=False)
    retry_session = AsyncMock()

    class ScalarResult:
        def __init__(self, rows):
            self._rows = rows

        def all(self):
            return self._rows

    retry_session.scalars = AsyncMock(
        side_effect=[
            ScalarResult([]),
            ScalarResult([pending, submitted]),
        ]
    )
    monkeypatch.setattr(
        solid_inbound,
        "get_settings_row",
        AsyncMock(
            return_value=LiquidWeighNotifySettings(
                recipient_open_ids=["ou_1"], recipient_chat_ids=[]
            )
        ),
    )
    send = AsyncMock()
    patch = AsyncMock()
    monkeypatch.setattr(solid_inbound, "_send_cards", send)
    monkeypatch.setattr(solid_inbound, "_patch_cards", patch)
    await solid_inbound.retry_pending_cards(retry_session)
    send.assert_awaited()
    patch.assert_awaited()
