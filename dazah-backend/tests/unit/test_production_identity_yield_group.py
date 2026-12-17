"""排产群路由、页面权限与产品范围。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from httpx import ASGITransport, AsyncClient

from app.modules.production import production_feishu_api, yield_group
from app.platform.identity.page_policy import api_binding_for_route
from tests.modules.production.test_page_permission_acceptance import acceptance_app

PAGE = "production:plan:scheduling"
PATH = "/api/v1/production/feishu/schedule/yield-group/"


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_group_policy(method):
    binding = api_binding_for_route(method, PATH + "{product}")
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
        if not allowed:
            assert result.status_code == 403
            assert (await client.put(PATH + "DR", json=data)).status_code == 403
            return
        assert result.status_code == 200
        assert result.json()["data"]["chat_id"] == ""
        assert (await client.get(PATH + "FA")).status_code == 403
        assert (await client.put(PATH + "FA", json=data)).status_code == 403
        for change in [
            {"app_secret": None},
            {"app_id": ""},
            {"chat_id": "ou_example"},
            {"default_time": None},
            {"default_time": "24:00"},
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
        assert (await client.put(PATH + "DR", json=data)).status_code == 409
        edit = {**data, "revision": view["revision"], "app_secret": None}
        assert (
            await client.put(PATH + "DR", json=edit | {"app_id": "cli_other"})
        ).status_code == 422
        assert (await client.put(PATH + "DR", json=edit)).json()["data"] == view
        old = yield_group.GroupState.model_validate_json(rows[0].value)
        old.deliveries["prior"] = yield_group.Delivery(
            batch="DR-example", app_id="cli_yield", planned_at=old.enabled_at
        )
        rows[0].value = old.model_dump_json()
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
        assert yield_group.record_audit_log.await_count == 3
