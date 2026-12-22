"""排产群路由、页面权限与产品范围。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.modules.production import (
    production_feishu_api,
    schedule_excel_service,
    yield_cards,
    yield_group,
    yield_operations,
)
from app.platform.identity import deps
from app.platform.identity.page_policy import api_binding_for_route
from tests.modules.production.test_page_permission_acceptance import acceptance_app

PAGE = "production:plan:scheduling"
PATH = "/api/v1/production/feishu/schedule/yield-group/"


@pytest.fixture(autouse=True)
def production_pair(monkeypatch):
    monkeypatch.setattr(
        "app.modules.production.yield_group.get_settings",
        lambda: SimpleNamespace(APP_ENV="production", is_production=True),
    )


@pytest.mark.parametrize(
    "method,suffix",
    [("GET", ""), ("PUT", ""), ("GET", "/records"), ("POST", "/command")],
)
def test_group_policy(method, suffix):
    binding = api_binding_for_route(method, PATH + "{product}" + suffix)
    assert binding.page_keys == (PAGE,)
    assert binding.permission == "operate"
    assert binding.sensitive_action == "sync_config"


async def test_ty_config_is_separate_from_fa_and_needs_no_default_time(monkeypatch):
    app, db = acceptance_app(
        production_feishu_api.router,
        monkeypatch,
        PAGE,
        actions=["sync_config"],
        visible_sections=["TY"],
    )
    db.execute = AsyncMock(
        return_value=Mock(scalar_one_or_none=Mock(return_value=None))
    )
    db.add = Mock()
    db.flush = AsyncMock()
    db.scalar = AsyncMock(return_value="测试用户")
    monkeypatch.setattr(yield_group, "record_audit_log", AsyncMock())
    monkeypatch.setattr(yield_group, "encrypt_secret", lambda _: "fernet:v1:mock")
    monkeypatch.setattr(
        yield_group.FeishuAuth, "get_token", AsyncMock(return_value="mock")
    )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": PAGE},
    ) as client:
        assert (await client.get(PATH + "FA")).status_code == 403
        assert (await client.get(PATH + "TY")).status_code == 200
        saved = await client.put(
            PATH + "TY",
            json={
                "app_id": "cli_other",
                "app_secret": "mock",
                "chat_id": "oc_ty",
                "default_time": None,
                "revision": None,
            },
        )
        assert saved.status_code == 200
        assert db.add.call_args.args[0].key == "yield_group.TY"


async def test_shared_group_keeps_credentials_and_reports_real_editor(monkeypatch):
    app, db = acceptance_app(
        production_feishu_api.router,
        monkeypatch,
        PAGE,
        actions=["sync_config"],
        visible_sections=["FA"],
    )
    first = SimpleNamespace(id=uuid4(), role="user", name="甲班")
    second = SimpleNamespace(id=uuid4(), role="user", name="乙班")
    editor = first
    app.dependency_overrides[deps.get_current_user] = lambda: editor
    names = {first.id: first.name, second.id: second.name}
    monkeypatch.setattr(
        schedule_excel_service,
        "get_user_name",
        AsyncMock(side_effect=lambda db, user_id: names.get(user_id)),
    )
    rows = []
    db.add = rows.append
    db.flush = AsyncMock()
    monkeypatch.setattr(
        yield_group,
        "group_row",
        AsyncMock(side_effect=lambda *_a, **_k: next(iter(rows), None)),
    )
    audit = AsyncMock()
    auth = AsyncMock(return_value="mock")
    monkeypatch.setattr(yield_group, "record_audit_log", audit)
    monkeypatch.setattr(yield_group.FeishuAuth, "get_token", auth)
    monkeypatch.setattr(yield_group, "encrypt_secret", lambda _: "fernet:v1:mock")
    data = {
        "chat_id": "oc_shared",
        "default_time": "10:00",
        "push_time": "14:00",
        "app_id": "cli_shared",
        "revision": None,
    }
    path = PATH + "FA"
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": PAGE},
    ) as client:
        initial = (await client.get(path)).json()["data"]
        assert initial["updated_at"] is None and initial["updated_by_name"] is None
        saved = await client.put(path, json=data | {"app_secret": "test-only"})
        assert saved.status_code == 200
        editor = second
        view = (await client.get(path)).json()["data"]
        assert view == saved.json()["data"]
        assert view["updated_by_name"] == first.name and view["updated_at"]
        assert view["app_ready"] and "app_secret" not in saved.text
        edit = data | {"revision": view["revision"]}
        assert (await client.put(path, json=edit)).json()["data"] == view
        changed = await client.put(path, json=edit | {"push_time": "16:00"})
        assert changed.status_code == 200
        editor = first
        latest = (await client.get(path)).json()["data"]
        assert latest == changed.json()["data"]
        assert latest["updated_by_name"] == second.name
        assert latest["push_time"] == "16:00" and latest["default_time"] == "10:00"
        assert latest["chat_id"] == "oc_shared" and latest["app_id"] == "cli_shared"
        assert latest["app_ready"] and "app_secret" not in changed.text
        assert "fernet:" not in changed.text and "test-only" not in rows[0].value
        assert yield_group.GroupState.model_validate_json(rows[0].value).app
        auth.assert_awaited_once()
        assert audit.await_count == 2 and str(second.id) == rows[0].updated_by
        assert (await client.put(path, json=edit)).status_code == 409
        rows[0].updated_by = "legacy"
        legacy = (await client.get(path)).json()["data"]
        assert legacy["updated_by_name"] is None and legacy["app_ready"]


@pytest.mark.parametrize("allowed", [True, False])
async def test_yield_group_route(monkeypatch, allowed):
    app, db = acceptance_app(
        production_feishu_api.router,
        monkeypatch,
        PAGE,
        actions=["sync_config"] if allowed else [],
        visible_sections=["DR"],
    )
    rows = []
    db.add = rows.append
    db.flush = AsyncMock()
    db.scalar = AsyncMock(return_value="测试用户")
    monkeypatch.setattr(yield_group, "record_audit_log", AsyncMock())
    monkeypatch.setattr(yield_group, "encrypt_secret", lambda _: "fernet:v1:mock")
    auth = AsyncMock(return_value="mock")
    monkeypatch.setattr(yield_group.FeishuAuth, "get_token", auth)
    db.execute = AsyncMock(
        side_effect=lambda stmt: SimpleNamespace(
            scalar_one_or_none=Mock(
                return_value=rows[0]
                if rows and "module_settings" in str(stmt)
                else None
            )
        )
    )
    data = {
        "chat_id": "oc_example",
        "revision": None,
        "default_time": "23:30",
        "app_id": "cli_yield",
        "app_secret": "mock-credential",
    }
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": PAGE},
    ) as client:
        result = await client.get(PATH + "DR")
        command = {
            "action": "trial",
            "revision": str(uuid4()),
            "request_id": str(uuid4()),
        }
        assert (await client.get(PATH + "FA/records")).status_code == 403
        assert (await client.post(PATH + "FA/command", json=command)).status_code == 403
        if not allowed:
            assert (await client.get(PATH + "DR/records")).status_code == 403
            assert (
                await client.post(PATH + "DR/command", json=command)
            ).status_code == 403
            assert result.status_code == 403
            assert (await client.put(PATH + "DR", json=data)).status_code == 403
            return
        assert result.status_code == 200
        assert result.json()["data"]["chat_id"] == ""
        db.scalars = AsyncMock(return_value=[])
        assert (await client.get(PATH + "DR/records")).json()["data"]["rows"] == []
        assert (await client.post(PATH + "DR/command", json=command)).status_code == 409
        assert (await client.get(PATH + "FA")).status_code == 403
        assert (await client.put(PATH + "FA", json=data)).status_code == 403
        for change in [
            {"app_secret": None},
            {"app_id": ""},
            {"chat_id": "ou_example"},
            {"default_time": None},
            {"default_time": "24:00"},
            {"push_time": "24:00"},
            {"push_time": "9:05"},
        ]:
            assert (
                await client.put(PATH + "DR", json=data | change)
            ).status_code == 422
        auth.side_effect = RuntimeError("rejected")
        assert (await client.put(PATH + "DR", json=data)).status_code == 422
        auth.side_effect = None
        saved = await client.put(PATH + "DR", json=data)
        assert saved.status_code == 200
        view = saved.json()["data"]
        assert view["revision"] and view["default_time"] == "23:30"
        assert "deliveries" not in view
        assert view["app_ready"] and view["app_id"] == "cli_yield"
        assert "app_secret" not in saved.text
        assert "mock-credential" not in rows[0].value + str(
            yield_group.record_audit_log.await_args
        )
        assert (await client.get(PATH + "DR")).json()["data"] == view
        with monkeypatch.context() as patch:
            patch.setattr(yield_operations, "decrypt_secret", lambda _: "mock")
            listener = AsyncMock(return_value=True)
            patch.setattr(yield_operations, "ensure_yield_listener", listener)
            patch.setattr(
                yield_operations,
                "get_feishu_bot_info",
                AsyncMock(return_value=SimpleNamespace(ok=True, app_name="测试机器人")),
            )
            check = command | {"revision": view["revision"], "action": "check"}
            response = await client.post(PATH + "DR/command", json=check)
            assert response.status_code == 200
            result = response.json()["data"]
            assert result["ok"] and "已连接" in result["message"]
            assert "mock" not in response.text
            listener.assert_awaited_once()
            for change, status in [
                ({"action": "trial", "revision": str(uuid4())}, 409),
                ({"action": "delete"}, 422),
                ({"request_id": "invalid"}, 422),
            ]:
                rejected = await client.post(PATH + "DR/command", json=check | change)
                assert rejected.status_code == status
            listener.assert_awaited_once()
            trial = check | {"action": "trial", "request_id": str(uuid4())}
            patch.setattr(yield_cards, "decrypt_secret", lambda _: "mock")
            settings = SimpleNamespace(APP_ENV="production", is_production=True)
            for module in (yield_operations, yield_cards):
                patch.setattr(module, "get_settings", lambda: settings)
            cache = SimpleNamespace(get=AsyncMock(return_value=None), set=AsyncMock())
            patch.setattr(yield_cards, "redis_client", cache)
            send = AsyncMock(
                return_value=SimpleNamespace(ok=True, message_id="om_test")
            )
            patch.setattr(yield_cards, "send_feishu_message", send)
            pending = AsyncMock(return_value={})
            patch.setattr(yield_cards, "_trial_batches", pending)
            path = PATH + "DR/command"
            empty = await client.post(path, json=trial)
            assert empty.status_code == 200 and not empty.json()["data"]["ok"]
            assert "批次" in empty.json()["data"]["message"]
            send.assert_not_awaited()
            pending.return_value = {"DR-2617": yield_group.beijing_now()}
            sent = await client.post(path, json=trial)
            assert sent.status_code == 200 and sent.json()["data"]["ok"]
            assert "DR-2617" in sent.json()["data"]["message"]
            assert send.await_args.kwargs["receive_id"] == data["chat_id"]
            assert "【模拟测试】" in send.await_args.kwargs["content"]
            assert rows[-1].kind == "模拟试发"
            assert not yield_group.GroupState.model_validate_json(
                rows[0].value
            ).deliveries
        assert (await client.put(PATH + "DR", json=data)).status_code == 409
        edit = {**data, "revision": view["revision"], "app_secret": None}
        assert (
            await client.put(PATH + "DR", json=edit | {"app_id": "cli_other"})
        ).status_code == 422
        assert (await client.put(PATH + "DR", json=edit)).json()["data"] == view
        old = yield_group.GroupState.model_validate_json(rows[0].value)
        old.deliveries["prior"] = yield_group.Delivery(
            batch="DR-example",
            app_id="cli_yield",
            planned_at=old.enabled_at,
            message_id="om_example",
        )
        rows[0].value = old.model_dump_json()
        timed = await client.put(PATH + "DR", json=edit | {"push_time": "14:00"})
        assert timed.status_code == 200
        clock = timed.json()["data"]
        assert clock["push_time"] == "14:00" and clock["default_time"] == "23:30"
        assert clock["revision"] != view["revision"]
        assert (await client.get(PATH + "DR")).json()["data"] == clock
        assert (
            yield_group.record_audit_log.await_args.kwargs["new_value"]["push_time"]
            == "14:00"
        )
        assert (await client.put(PATH + "DR", json=edit)).status_code == 409
        edit["revision"] = clock["revision"]
        assert (await client.put(PATH + "DR", json=edit)).json()["data"] == clock
        cleared = await client.put(PATH + "DR", json=edit | {"push_time": None})
        assert cleared.json()["data"]["push_time"] is None
        edit["revision"] = cleared.json()["data"]["revision"]
        kept = yield_group.GroupState.model_validate_json(rows[0].value)
        assert kept.deliveries == old.deliveries
        changed = await client.put(
            PATH + "DR",
            json=edit | {"app_id": "cli_other", "app_secret": "mock-replacement"},
        )
        assert changed.status_code == 200
        updated = changed.json()["data"]
        assert updated["revision"] != view["revision"]
        assert updated["app_id"] == "cli_other"
        assert updated["chat_id"] == view["chat_id"]
        assert not yield_group.GroupState.model_validate_json(rows[0].value).deliveries
        disabled = await client.put(
            PATH + "DR",
            json={
                "chat_id": "",
                "app_id": "cli_other",
                "revision": updated["revision"],
                "default_time": None,
            },
        )
        assert disabled.json()["data"]["chat_id"] == ""
        assert yield_group.record_audit_log.await_count == 5
