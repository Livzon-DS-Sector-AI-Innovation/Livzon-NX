"""Runtime settings for Feishu intake of intermediate quality photos."""

import asyncio
import re
from dataclasses import dataclass, field

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.exceptions import AppException
from app.core.models import ModuleSetting
from app.core.secrets import decrypt_secret, encrypt_secret
from app.platform.integrations.feishu.auth import FeishuAuth
from app.platform.integrations.feishu.im import FeishuBotInfoResult, get_feishu_bot_info
from app.shared.config_reader import set_module_setting

_MODULE = "production"
_KEY = "ipc_photo_feishu"


class IpcPhotoFeishuApplicationView(BaseModel):
    app_id: str
    name: str
    app_secret_configured: bool


class IpcPhotoFeishuConfigView(IpcPhotoFeishuApplicationView):
    chat_id: str
    applications: list[IpcPhotoFeishuApplicationView]


class IpcPhotoFeishuConfigUpdate(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", hide_input_in_errors=True
    )

    app_id: str = Field(pattern=r"^cli_[A-Za-z0-9]+$", max_length=128)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    chat_id: str | None = Field(
        default=None, pattern=r"^oc_[A-Za-z0-9]+$", max_length=128
    )
    app_secret: SecretStr | None = Field(default=None, min_length=1, max_length=256)


class _StoredApplication(BaseModel):
    app_id: str
    encrypted_secret: str = Field(repr=False)
    name: str = ""
    legacy_chat_id: str = Field(default="", validation_alias="chat_id", exclude=True)

    def view(self) -> IpcPhotoFeishuApplicationView:
        return IpcPhotoFeishuApplicationView(
            app_id=self.app_id,
            name=self.name or self.app_id,
            app_secret_configured=bool(self.encrypted_secret),
        )


class _StoredApplications(BaseModel):
    active_app_id: str
    applications: dict[str, _StoredApplication]
    chat_id: str = ""

    def active(self) -> _StoredApplication:
        return self.applications[self.active_app_id]

    def ledger_chat_id(self) -> str:
        # Existing records stored a group on each app. Keep the active group's ID.
        return self.chat_id or self.active().legacy_chat_id

    def view(self) -> IpcPhotoFeishuConfigView:
        return IpcPhotoFeishuConfigView(
            **self.active().view().model_dump(),
            chat_id=self.ledger_chat_id(),
            applications=[
                application.view() for application in self.applications.values()
            ],
        )


_STORED: TypeAdapter[_StoredApplications | _StoredApplication] = TypeAdapter(
    _StoredApplications | _StoredApplication
)


@dataclass(frozen=True)
class IpcPhotoFeishuConfig:
    app_id: str
    chat_id: str
    app_secret: str = field(repr=False)

    def shares_equipment_connection(self, settings: Settings) -> bool:
        return (
            settings.EQUIPMENT_FEISHU_WS_ENABLED
            and bool(settings.EQUIPMENT_FEISHU_APP_SECRET)
            and bool(self.app_id)
            and self.app_id == settings.EQUIPMENT_FEISHU_APP_ID
            and bool(self.app_secret)
            and re.fullmatch(r"oc_[A-Za-z0-9]+", self.chat_id) is not None
        )


def _environment_config() -> IpcPhotoFeishuConfig:
    settings = get_settings()
    return IpcPhotoFeishuConfig(
        settings.PRODUCTION_IPC_FEISHU_APP_ID.strip(),
        settings.PRODUCTION_IPC_FEISHU_CHAT_ID.strip(),
        settings.PRODUCTION_IPC_FEISHU_APP_SECRET.strip(),
    )


async def _read_store(db: AsyncSession) -> _StoredApplications | None:
    value = await db.scalar(
        select(ModuleSetting.value).where(
            ModuleSetting.module == _MODULE,
            ModuleSetting.key == _KEY,
            ModuleSetting.is_deleted.is_(False),
        )
    )
    if value is None:
        return None
    stored = _STORED.validate_json(value)
    if isinstance(stored, _StoredApplications):
        return stored
    return _StoredApplications(
        active_app_id=stored.app_id, applications={stored.app_id: stored}
    )


async def read_ipc_photo_feishu_config(db: AsyncSession) -> IpcPhotoFeishuConfig:
    stored = await _read_store(db)
    if stored is None:
        return _environment_config()
    app = stored.active()
    return IpcPhotoFeishuConfig(
        app.app_id, stored.ledger_chat_id(), decrypt_secret(app.encrypted_secret)
    )


async def _bot_info(app_id: str, secret: str) -> FeishuBotInfoResult:
    token = await FeishuAuth(app_id, secret).get_token()
    return await get_feishu_bot_info(tenant_access_token=token)


async def _existing_app_name(app_id: str, secret: str) -> str:
    if not app_id or not secret:
        return app_id
    try:
        async with asyncio.timeout(4):
            bot = await _bot_info(app_id, secret)
    except (httpx.HTTPError, RuntimeError, ValueError, TimeoutError):
        return app_id
    return (bot.app_name or app_id)[:80]


async def view_ipc_photo_feishu_config(db: AsyncSession) -> IpcPhotoFeishuConfigView:
    stored = await _read_store(db)
    if stored is not None:
        active = stored.active()
        if not active.name:
            secret = decrypt_secret(active.encrypted_secret)
            active.name = await _existing_app_name(active.app_id, secret)
        return stored.view()
    env = _environment_config()
    app = IpcPhotoFeishuApplicationView(
        app_id=env.app_id,
        name=await _existing_app_name(env.app_id, env.app_secret),
        app_secret_configured=bool(env.app_secret),
    )
    return IpcPhotoFeishuConfigView(
        **app.model_dump(),
        chat_id=env.chat_id,
        applications=[app] if env.app_id else [],
    )


async def write_ipc_photo_feishu_config(
    db: AsyncSession, body: IpcPhotoFeishuConfigUpdate
) -> IpcPhotoFeishuConfigView:
    stored = await _read_store(db)
    env = _environment_config()
    apps = stored.applications if stored else {}
    previous = apps.get(body.app_id)
    if body.app_secret is not None:
        secret = body.app_secret.get_secret_value().strip()
    elif previous is not None:
        secret = decrypt_secret(previous.encrypted_secret)
    else:
        secret = env.app_secret if stored is None and body.app_id == env.app_id else ""
    if not secret:
        raise AppException(
            422,
            "请输入新应用的 App Secret",
            {"error_code": "ipc_feishu_secret_required"},
        )
    if not get_settings().ENCRYPTION_KEY:
        raise AppException(
            503,
            "服务尚未配置密钥加密",
            {"error_code": "ipc_feishu_encryption_unavailable"},
        )
    try:
        bot = await _bot_info(body.app_id, secret)
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        raise AppException(
            422,
            "飞书应用校验失败，请核对 App ID 和 App Secret",
            {"error_code": "ipc_feishu_app_invalid"},
        ) from exc
    if not bot.ok or not bot.open_id:
        raise AppException(
            422,
            "飞书应用尚未启用机器人",
            {"error_code": "ipc_feishu_bot_unavailable"},
        )
    name = (
        body.name
        or (previous.name if previous else "")
        or (bot.app_name or body.app_id)[:80]
    )
    if stored is None and env.app_id and env.app_secret and env.app_id != body.app_id:
        env_name = await _existing_app_name(env.app_id, env.app_secret)
        apps[env.app_id] = _StoredApplication(
            app_id=env.app_id,
            name=env_name if env_name.casefold() != name.casefold() else env.app_id,
            encrypted_secret=encrypt_secret(env.app_secret),
        )
    if any(
        app.app_id != body.app_id and app.view().name.casefold() == name.casefold()
        for app in apps.values()
    ):
        raise AppException(
            409,
            "已有同名应用，请换一个名称",
            {"error_code": "ipc_feishu_name_taken"},
        )
    chat_id = body.chat_id or (stored.ledger_chat_id() if stored else env.chat_id)
    apps[body.app_id] = _StoredApplication(
        app_id=body.app_id,
        name=name,
        encrypted_secret=encrypt_secret(secret),
    )
    stored = _StoredApplications(
        active_app_id=body.app_id, applications=apps, chat_id=chat_id
    )
    from app.shared.sync_control import log_change

    log_change(db, "production:ipc:ipc", "保存群照片归档设置")
    await set_module_setting(db, _MODULE, _KEY, stored.model_dump_json())
    return stored.view()
