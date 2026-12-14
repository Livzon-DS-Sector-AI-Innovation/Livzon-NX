import json
from collections.abc import AsyncIterator
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from PIL import Image
from pytest import MonkeyPatch, fixture
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import secrets
from app.core.config import Settings
from app.core.database import get_db
from app.core.models import ModuleSetting
from app.modules.production import (
    ipc_photo_api,
    ipc_photo_config,
    ipc_photo_service,
    ws_client,
)
from app.modules.production.fa_stage_access import (
    FA_EXTRACTION_PAGE,
    FA_FERMENTATION_PAGE,
)
from app.platform.identity import deps
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.integrations.feishu.im import FeishuBotInfoResult
from tests.modules.production.test_page_permission_acceptance import acceptance_app

PAGE = "production:shift-log:shift-log-quality"
PATH = "/api/v1/production/ipc-photo-batches"


def _photo(color: str) -> dict[str, tuple[str, bytes, str]]:
    buffer = BytesIO()
    Image.new("RGB", (16, 16), color).save(buffer, format="JPEG")
    return {"file": ("原始照片.jpg", buffer.getvalue(), "image/jpeg")}


async def test_original_photos_round_trip_and_archive(
    db_session: AsyncSession, tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    actor = User(id=uuid4(), name="照片台账验收", role="user", auth_source="local")
    db_session.add(actor)
    await db_session.flush()
    app, _ = acceptance_app(
        ipc_photo_api.router, monkeypatch, PAGE, visible_sections=["FA"]
    )
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[deps.get_current_user] = lambda: actor
    grants = PagePermissionService.effective_grants
    grant = grants.return_value[0]
    fermentation = grant.model_copy(update={"page_key": FA_FERMENTATION_PAGE})
    extraction = grant.model_copy(update={"page_key": FA_EXTRACTION_PAGE})
    grants.return_value = [grant, fermentation]
    monkeypatch.setattr(
        ipc_photo_service, "photo_path", lambda photo_id: tmp_path / photo_id.hex
    )
    monkeypatch.setattr(ipc_photo_api, "photo_path", ipc_photo_service.photo_path)
    first, second, third = _photo("white"), _photo("gray"), _photo("black")
    batch_no = f"FA-TEST-{uuid4().hex}"
    form = {"product_code": "FA", "batch_no": batch_no, "stage": "both"}
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": PAGE},
    ) as client:
        bad = await client.post(
            PATH,
            data=form,
            files={
                "file": ("forged.jpg", b"<svg/onload=invalid>", "image/jpeg"),
            },
        )
        assert bad.status_code == 400
        created = await client.post(PATH, data=form, files=first)
        assert created.status_code == 201, created.text
        batch = created.json()["data"]
        first_id = batch["latest_photos"][0]["id"]
        target = f"{PATH}/{batch['id']}"
        assert batch["sheet_count"] == 1
        assert batch["stages"] == ["both"]
        duplicate = await client.post(PATH, data=form, files=first)
        assert duplicate.status_code == 409

        updated = await client.post(
            f"{target}/photos", data={"sheet_number": "1"}, files=second
        )
        assert updated.status_code == 200, updated.text
        new = updated.json()["data"]
        assert (new["sheet_number"], new["version"], new["stage"]) == (1, 2, "both")
        retry = await client.post(
            f"{target}/photos", data={"sheet_number": "1"}, files=second
        )
        assert retry.json()["data"]["id"] == new["id"]

        appended = await client.post(
            f"{target}/photos", data={"stage": "fermentation"}, files=third
        )
        assert appended.status_code == 200, appended.text
        assert appended.json()["data"]["sheet_number"] == 2
        assert appended.json()["data"]["version"] == 1
        details = await client.get(target)
        assert [
            (p["sheet_number"], p["version"])
            for p in details.json()["data"]["latest_photos"]
        ] == [
            (1, 2),
            (2, 1),
        ]
        history = await client.get(f"{target}/sheets/1/versions")
        assert [p["version"] for p in history.json()["data"]] == [2, 1]
        original = await client.get(f"{target}/photos/{first_id}/image")
        assert original.content == first["file"][1]
        assert original.headers["content-type"] == "image/jpeg"
        assert original.headers["cache-control"] == "private, no-store"
        unknown = await client.get(f"{PATH}/{uuid4()}/photos/{first_id}/image")
        assert unknown.status_code == 404
        listed = await client.get(
            PATH, params={"product_code": "FA", "batch_no": batch_no.lower()}
        )
        assert listed.json()["meta"]["total"] == 1
        assert listed.json()["data"][0]["sheet_count"] == 2

        archived = await client.post(f"{target}/archive")
        assert archived.status_code == 200
        assert archived.json()["data"]["archived_at"]
        late = await client.post(
            f"{target}/photos", data={"sheet_number": "1"}, files=first
        )
        assert late.status_code == 409
        denied = await client.get(
            target, headers={"X-Dazah-Page-Key": "production:overview"}
        )
        assert denied.status_code == 403

        grants.return_value = [grant, extraction]
        assert (
            await client.get(PATH, params={"product_code": "FA"})
        ).status_code == 403
        assert (await client.get(target)).status_code == 404
        assert (await client.get(f"{target}/sheets/1/versions")).status_code == 404
        assert (
            await client.get(f"{target}/photos/{first_id}/image")
        ).status_code == 404
        assert (await client.post(PATH, data=form, files=first)).status_code == 403

    scoped, _ = acceptance_app(
        ipc_photo_api.router, monkeypatch, PAGE, visible_sections=["FL"]
    )
    scoped.dependency_overrides[get_db] = lambda: db_session
    scoped.dependency_overrides[deps.get_current_user] = lambda: actor
    async with AsyncClient(
        transport=ASGITransport(app=scoped),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": PAGE},
    ) as client:
        outside = await client.get(PATH, params={"product_code": "FA"})
        assert outside.status_code == 403
        assert (await client.get(PATH, params={"batch_no": batch_no})).json()["meta"][
            "total"
        ] == 0
        for path in (
            target,
            f"{target}/sheets/1/versions",
            f"{target}/photos/{first_id}/image",
        ):
            assert (await client.get(path)).status_code == 404
        assert (await client.post(f"{target}/archive")).status_code == 404
        assert (
            await client.post(
                f"{target}/photos", data={"sheet_number": "1"}, files=first
            )
        ).status_code == 404
        assert (await client.post(PATH, data=form, files=first)).status_code == 403
        fl = await client.post(PATH, data={**form, "product_code": "FL"}, files=first)
        assert fl.status_code == 201, fl.text
        assert fl.json()["data"]["product_code"] == "FL"
        included = await client.get(PATH, params={"batch_no": batch_no})
        assert [item["product_code"] for item in included.json()["data"]] == ["FL"]


@fixture
async def ipc_settings_key(
    db_session: AsyncSession, monkeypatch: MonkeyPatch
) -> AsyncIterator[str]:
    key = f"ipc_photo_feishu_test_{uuid4().hex}"
    monkeypatch.setattr(ipc_photo_config, "_KEY", key)
    try:
        yield key
    finally:
        await db_session.rollback()
        await db_session.execute(
            delete(ModuleSetting).where(
                ModuleSetting.module == "production", ModuleSetting.key == key
            )
        )
        await db_session.commit()


async def test_photo_robot_settings_require_admin_action_and_encrypt_secret(
    db_session: AsyncSession, monkeypatch: MonkeyPatch, ipc_settings_key: str
) -> None:
    settings = Settings(
        ENCRYPTION_KEY=Fernet.generate_key().decode(),
        PRODUCTION_IPC_FEISHU_APP_ID="cli_existing",
        PRODUCTION_IPC_FEISHU_APP_SECRET="local-fixture-secret",
        PRODUCTION_IPC_FEISHU_CHAT_ID="oc_existing",
    )
    monkeypatch.setattr(ipc_photo_config, "get_settings", lambda: settings)
    monkeypatch.setattr(secrets, "get_settings", lambda: settings)
    token = AsyncMock(return_value="mock-token")
    monkeypatch.setattr(ipc_photo_config.FeishuAuth, "get_token", token)
    monkeypatch.setattr(
        ipc_photo_config,
        "get_feishu_bot_info",
        AsyncMock(
            return_value=FeishuBotInfoResult(
                ok=True, open_id="ou_bot", app_name="原质控机器人"
            )
        ),
    )
    reload_ws = AsyncMock()
    monkeypatch.setattr(ws_client, "restart_ws_from_db", reload_ws)
    denied_app, _ = acceptance_app(ipc_photo_api.router, monkeypatch, PAGE)
    denied_app.dependency_overrides[get_db] = lambda: db_session
    target = f"{PATH}/settings/feishu"
    headers = {"X-Dazah-Page-Key": PAGE}
    async with AsyncClient(
        transport=ASGITransport(app=denied_app), base_url="http://test", headers=headers
    ) as client:
        assert (await client.get(target)).status_code == 403

    app, _ = acceptance_app(
        ipc_photo_api.router, monkeypatch, PAGE, actions=("sync_config",)
    )
    app.dependency_overrides[get_db] = lambda: db_session
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers=headers
    ) as client:
        defaults = await client.get(target)
        assert defaults.status_code == 200
        existing_app = {
            "app_id": "cli_existing",
            "name": "原质控机器人",
            "app_secret_configured": True,
        }
        assert defaults.json()["data"] == {
            **existing_app,
            "chat_id": "oc_existing",
            "applications": [existing_app],
        }
        missing_secret = await client.put(
            target, json={"app_id": "cli_new", "chat_id": "oc_new"}
        )
        assert missing_secret.status_code == 422
        reload_ws.assert_not_awaited()
        preserved = await client.put(
            target, json={"app_id": "cli_existing", "chat_id": "oc_reconfigured"}
        )
        assert preserved.status_code == 200
        assert "local-fixture-secret" not in preserved.text
        assert (await client.get(target)).json()["data"]["chat_id"] == "oc_reconfigured"
        saved = await db_session.scalar(
            select(ModuleSetting.value).where(
                ModuleSetting.module == "production",
                ModuleSetting.key == ipc_settings_key,
            )
        )
        assert saved is not None and "local-fixture-secret" not in saved
        assert "fernet:v1:" in saved
        assert (
            await ipc_photo_config.read_ipc_photo_feishu_config(db_session)
        ).app_secret == ("local-fixture-secret")
        reload_ws.assert_awaited_once()
        added = await client.put(
            target,
            json={
                "name": "备用质控机器人",
                "app_id": "cli_backup",
                "app_secret": "backup-fixture-secret",
            },
        )
        assert added.status_code == 200, added.text
        assert "backup-fixture-secret" not in added.text
        assert added.json()["data"]["chat_id"] == "oc_reconfigured"
        options = added.json()["data"]["applications"]
        assert all("chat_id" not in app for app in options)
        assert {app["name"] for app in options} == {"原质控机器人", "备用质控机器人"}
        assert (
            await ipc_photo_config.read_ipc_photo_feishu_config(db_session)
        ).app_id == ("cli_backup")
        duplicate = await client.put(
            target,
            json={
                "name": "备用质控机器人",
                "app_id": "cli_existing",
                "chat_id": "oc_reconfigured",
            },
        )
        assert duplicate.status_code == 409
        selected = await client.put(
            target,
            json={
                "name": "原质控机器人",
                "app_id": "cli_existing",
            },
        )
        assert selected.status_code == 200
        config = await ipc_photo_config.read_ipc_photo_feishu_config(db_session)
        assert config.chat_id == "oc_reconfigured"
        assert config.app_secret == "local-fixture-secret"
        assert len(selected.json()["data"]["applications"]) == 2
        assert reload_ws.await_count == 3


async def test_legacy_app_groups_follow_the_active_ledger_group_on_switch(
    db_session: AsyncSession, monkeypatch: MonkeyPatch, ipc_settings_key: str
) -> None:
    settings = Settings(ENCRYPTION_KEY=Fernet.generate_key().decode())
    monkeypatch.setattr(ipc_photo_config, "get_settings", lambda: settings)
    monkeypatch.setattr(secrets, "get_settings", lambda: settings)
    secret = secrets.encrypt_secret("fixture-secret")
    legacy = {
        "active_app_id": "cli_active",
        "applications": {
            "cli_active": {
                "app_id": "cli_active",
                "name": "当前应用",
                "chat_id": "oc_ledger",
                "encrypted_secret": secret,
            },
            "cli_backup": {
                "app_id": "cli_backup",
                "name": "备用应用",
                "chat_id": "oc_other",
                "encrypted_secret": secret,
            },
        },
    }
    await ipc_photo_config.set_module_setting(
        db_session, "production", ipc_settings_key, json.dumps(legacy)
    )
    monkeypatch.setattr(
        ipc_photo_config,
        "_bot_info",
        AsyncMock(return_value=FeishuBotInfoResult(ok=True, open_id="ou_bot")),
    )

    view = await ipc_photo_config.write_ipc_photo_feishu_config(
        db_session, ipc_photo_config.IpcPhotoFeishuConfigUpdate(app_id="cli_backup")
    )
    assert view.app_id == "cli_backup"
    assert view.chat_id == "oc_ledger"
    assert (
        await ipc_photo_config.read_ipc_photo_feishu_config(db_session)
    ).chat_id == ("oc_ledger")
    raw = await db_session.scalar(
        select(ModuleSetting.value).where(
            ModuleSetting.module == "production", ModuleSetting.key == ipc_settings_key
        )
    )
    assert raw is not None
    record = json.loads(raw)
    assert record["chat_id"] == "oc_ledger"
    assert all("chat_id" not in item for item in record["applications"].values())
