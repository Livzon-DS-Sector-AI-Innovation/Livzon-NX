import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import secrets
from app.core.exceptions import AppException
from app.modules.safety.reporting import applications as apps
from app.modules.safety.reporting.repository import ReportingRepository
from app.modules.safety.reporting.schemas import HazardFlowConfig, HazardFlowUpdate

FIRST, SECOND = "cli_first", "cli_second"
ACTOR = uuid4()


def update(**changes: object) -> HazardFlowUpdate:
    data = HazardFlowConfig.empty().model_dump()
    data.update(apps=[{"app_id": FIRST, "name": "上报"}])
    return HazardFlowUpdate.model_validate(data | changes)


@pytest.fixture(autouse=True)
def auth(monkeypatch: pytest.MonkeyPatch) -> Mock:
    settings = SimpleNamespace(ENCRYPTION_KEY=Fernet.generate_key())
    monkeypatch.setattr(secrets, "get_settings", lambda: settings)
    client = Mock()
    client.return_value.get_token = AsyncMock(return_value="mocked")
    monkeypatch.setattr(apps, "FeishuAuth", client)
    return client


def test_every_node_uses_the_same_dedicated_app() -> None:
    flow = update()
    for key in ("start", "copy:01.01", "01.06", "initial_rejection", str(uuid4())):
        assert apps.sender_id(flow, key) == FIRST


async def test_existing_flow_uses_safety_without_loading_private_apps() -> None:
    db = AsyncMock(spec=AsyncSession)
    original = HazardFlowConfig.empty()
    assert await apps.resolve_app(ReportingRepository(db), original, "start") is None
    await apps.save_apps(db, HazardFlowUpdate.empty(), original, ACTOR)
    db.scalar.assert_not_awaited()
    db.execute.assert_not_awaited()


async def test_encrypted_save_rename_and_rotate_for_old_flow(auth: Mock) -> None:
    db = AsyncMock(spec=AsyncSession)
    db.scalar.return_value = None
    secret = uuid4().hex
    flow = update(app_secret=secret)
    await apps.save_apps(db, flow, HazardFlowConfig.empty(), ACTOR)
    auth.assert_called_once_with(FIRST, secret)
    auth.return_value.get_token.assert_awaited_once()
    params = db.execute.await_args.args[0].compile().params
    assert params["module"] == "safety" and params["key"] == "hazard_reporting.apps"
    assert params["created_by"] == params["updated_by"] == str(ACTOR)
    assert secret not in repr(params) and secret not in repr(flow)
    assert "app_secret" not in flow.model_dump()
    stored = params["value"]
    assert json.loads(stored)["encrypted_app_secret"].startswith(
        secrets.ENCRYPTED_SECRET_PREFIX
    )
    db.scalar.side_effect = [stored, None, None, stored]
    original = (await apps.list_apps(db))[FIRST]
    assert original.app_id == FIRST and original.app_secret == secret
    assert secret not in repr(original) and FIRST not in repr(original)
    renamed = update(apps=[{"app_id": FIRST, "name": "上报应用"}])
    await apps.save_apps(db, renamed, flow, ACTOR)
    auth.assert_called_once()
    db.execute.assert_awaited_once()

    rotated = uuid4().hex
    db.scalar.side_effect = [None]
    await apps.save_apps(db, update(app_secret=rotated), renamed, ACTOR)
    auth.assert_called_with(FIRST, rotated)
    db.commit.assert_not_awaited()
    stored = db.execute.await_args.args[0].compile().params["value"]
    db.scalar.side_effect = [None, stored]
    assert await apps.resolve_app(ReportingRepository(db), flow, "start") == (
        apps.ReportingApp(FIRST, rotated)
    )


async def test_reject_removed_missing_and_conflicting_apps(auth: Mock) -> None:
    db = AsyncMock(spec=AsyncSession)
    for new, current, reserved in (
        (HazardFlowUpdate.empty(), update(), None),
        (update(apps=[{"app_id": SECOND, "name": "更换"}]), update(), None),
        (update(), HazardFlowConfig.empty(), None),
        (update(app_secret=uuid4().hex), update(), FIRST),
    ):
        db.scalar.return_value = reserved
        with pytest.raises(AppException) as exc:
            await apps.save_apps(db, new, current, ACTOR)
        assert exc.value.status_code == 422
    auth.assert_not_called()
    db.execute.assert_not_awaited()


@pytest.mark.parametrize(
    ("exception", "status"),
    [(RuntimeError, 422), (httpx.ReadTimeout, 504), (httpx.ConnectError, 502)],
)
async def test_validation_errors_hide_credentials(
    auth: Mock, exception: type[Exception], status: int
) -> None:
    db = AsyncMock(spec=AsyncSession)
    db.scalar.return_value = None
    secret = uuid4().hex
    auth.return_value.get_token.side_effect = exception(secret)
    with pytest.raises(AppException) as exc:
        await apps.save_apps(
            db, update(app_secret=secret), HazardFlowConfig.empty(), ACTOR
        )
    assert exc.value.status_code == status
    assert secret not in str(exc.value)
    db.execute.assert_not_awaited()


async def test_no_plaintext_fallback(
    monkeypatch: pytest.MonkeyPatch, auth: Mock
) -> None:
    db = AsyncMock(spec=AsyncSession)
    db.scalar.return_value = None
    monkeypatch.setattr(secrets, "get_settings", lambda: SimpleNamespace())
    with pytest.raises(AppException) as exc:
        await apps.save_apps(
            db,
            update(app_secret=uuid4().hex),
            HazardFlowConfig.empty(),
            ACTOR,
        )
    assert exc.value.status_code == 503
    db.execute.assert_not_awaited()
    auth.assert_not_called()


@pytest.mark.parametrize("reserved", [FIRST, None])
async def test_unusable_credentials_never_fall_back_to_safety(
    reserved: str | None,
) -> None:
    db = AsyncMock(spec=AsyncSession)
    encrypted = secrets.encrypt_secret(uuid4().hex)
    stored = json.dumps(
        {
            "app_id": FIRST,
            "encrypted_app_secret": encrypted if reserved else "fernet:v1:invalid",
        }
    )
    db.scalar.side_effect = [stored, reserved, reserved, stored]
    assert await apps.list_apps(db) == {}
    with pytest.raises(AppException) as exc:
        await apps.resolve_app(ReportingRepository(db), update(), "01.06")
    assert exc.value.status_code == (409 if reserved else 503)
    assert encrypted not in str(exc.value)


async def test_missing_or_inconsistent_credentials_never_use_another_bot() -> None:
    db = AsyncMock(spec=AsyncSession)
    wrong = json.dumps(
        {
            "app_id": SECOND,
            "encrypted_app_secret": secrets.encrypt_secret(uuid4().hex),
        }
    )
    for value in (None, wrong, "bad json"):
        db.scalar.side_effect = [None, value]
        with pytest.raises(AppException) as exc:
            await apps.resolve_app(ReportingRepository(db), update(), "start")
        assert exc.value.status_code == 503
