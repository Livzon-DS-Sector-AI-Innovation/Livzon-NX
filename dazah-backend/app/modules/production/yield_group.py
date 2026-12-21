"""按产品保存放罐填报群和专用应用，与排产同步凭据隔离。"""

from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppException
from app.core.models import ModuleSetting
from app.core.secrets import ENCRYPTED_SECRET_PREFIX, decrypt_secret, encrypt_secret
from app.modules.production import schedule_excel_service
from app.modules.production.schedule_feishu_sync import BEIJING_TZ
from app.platform.audit.service import record_audit_log
from app.platform.integrations.feishu.auth import FeishuAuth

Product = Literal["FA", "MC", "LV", "MV", "DR", "TY"]
PREFIX = "yield_group."
TIME_PATTERN = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"


class YieldGroupConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    chat_id: str = Field(max_length=128, pattern=r"^(oc_[A-Za-z0-9]+)?$")
    default_time: str | None = Field(pattern=TIME_PATTERN)
    revision: UUID | None


class YieldGroupUpdate(YieldGroupConfig):
    push_time: str | None = Field(default=None, pattern=TIME_PATTERN)
    app_id: str = Field(max_length=128, pattern=r"^(cli_[a-zA-Z0-9]+)?$")
    auto_send: bool | None = None
    app_secret: SecretStr | None = Field(default=None, max_length=256)


class YieldGroupView(YieldGroupConfig):
    push_time: str | None = Field(default=None, pattern=TIME_PATTERN)
    app_id: str
    app_ready: bool
    auto_send: bool = True
    active_count: int = 0
    active_batches: list[str] = Field(default_factory=list)
    allowed: bool = False
    development: bool = False
    connected: bool = False
    default_batches: list[str] = Field(default_factory=list)
    updated_by_name: str | None = None
    updated_at: datetime | None = None


class YieldApp(BaseModel):
    app_id: str = Field(min_length=1)
    encrypted_app_secret: str = Field(min_length=1, repr=False)


class Delivery(BaseModel):
    batch: str
    planned_at: datetime
    app_id: str
    message_id: str = ""
    reminded_hours: int = 0
    reminder_target_hours: int = 0
    reminder_attempts: int = 0
    attempts: int = 0
    closed: bool = False
    status: str = ""
    reason: str = ""
    tank: str = ""
    sent_at: datetime | None = None
    retry_at: datetime | None = None
    last_reminder: datetime | None = None
    manual_until: datetime | None = None
    use_default: bool | None = None
    submitter: str = ""
    quantity: float | None = None
    reported_at: datetime | None = None
    needs_update: bool = False


class GroupState(BaseModel):
    config: YieldGroupConfig
    # 旧版对 config 禁止额外字段，但允许忽略外层新增的调度选项。
    push_time: str | None = Field(
        default=None, pattern=TIME_PATTERN, exclude_if=lambda value: value is None
    )
    auto_send: bool = True
    enabled_at: datetime
    app: YieldApp | None = None
    deliveries: dict[str, Delivery] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def read_nested_push_time(cls, data: object) -> object:
        """兼容已在开发环境保存过的嵌套推送时刻。"""
        if isinstance(data, dict):
            config = data.get("config")
            if isinstance(config, dict) and "push_time" in config:
                fields = config.copy()
                push = fields.pop("push_time")
                return {"push_time": push, **data, "config": fields}
        return data


def beijing_now() -> datetime:
    return datetime.now(BEIJING_TZ).replace(tzinfo=None)


def permitted(app_id: str, chat_id: str) -> bool:
    """Only the local deployment can designate a test pair, never a copied DB."""
    settings = get_settings()
    if not app_id or not chat_id:
        return False
    if settings.APP_ENV == "production":
        return True
    return (
        settings.APP_ENV == "development"
        and app_id == settings.YIELD_TEST_APP_ID
        and chat_id == settings.YIELD_TEST_CHAT_ID
    )


def allowed(state: GroupState) -> bool:
    return bool(state.app and permitted(state.app.app_id, state.config.chat_id))


def default_dependent(item: Delivery, state: GroupState) -> bool:
    if item.use_default is not None:
        return item.use_default
    return state.config.default_time == item.planned_at.strftime("%H:%M")


async def _resolve_app(
    body: YieldGroupUpdate, previous: YieldApp | None
) -> YieldApp | None:
    secret = body.app_secret.get_secret_value().strip() if body.app_secret else ""
    if not body.app_id:
        if body.chat_id or secret:
            raise AppException(422, "请输入产量填报应用的 App ID")
        return None
    if not secret:
        if previous and previous.app_id == body.app_id:
            return previous
        raise AppException(422, "请输入新应用的 App Secret")
    if previous and previous.app_id == body.app_id:
        try:
            if decrypt_secret(previous.encrypted_app_secret) == secret:
                return previous
        except RuntimeError:
            # 旧凭据已不可解密时仍允许用验证通过的新凭据修复。
            pass
    try:
        await FeishuAuth(body.app_id, secret).get_token()
    except (httpx.HTTPError, RuntimeError, ValueError):
        raise AppException(
            422, "请核对产量填报应用的凭据", {"error_code": "yield_app_invalid"}
        ) from None
    encrypted = encrypt_secret(secret)
    if not encrypted.startswith(ENCRYPTED_SECRET_PREFIX):
        raise AppException(503, "服务尚未配置密钥加密")
    return YieldApp(app_id=body.app_id, encrypted_app_secret=encrypted)


async def group_row(
    db: AsyncSession, product: Product, *, lock: bool = False
) -> ModuleSetting | None:
    query = select(ModuleSetting).where(
        ModuleSetting.module == "production",
        ModuleSetting.key == PREFIX + product,
        ModuleSetting.is_deleted.is_(False),
    )
    result = await db.execute(query.with_for_update() if lock else query)
    return result.scalar_one_or_none()


async def _view(db: AsyncSession, row: ModuleSetting | None) -> YieldGroupView:
    state = GroupState.model_validate_json(row.value) if row else None
    # 配置表的修改人是文本，历史记录可能没有可关联的用户。
    editor = None
    if row and row.updated_by:
        try:
            actor_id = UUID(row.updated_by)
        except ValueError:
            pass
        else:
            editor = await schedule_excel_service.get_user_name(db, actor_id)
    current = (
        state.config
        if state
        else YieldGroupConfig(chat_id="", default_time=None, revision=None)
    )
    app = state.app if state else None
    from app.modules.production.ws_client import yield_connected

    active = (
        [i for i in state.deliveries.values() if i.message_id and not i.closed]
        if state
        else []
    )
    return YieldGroupView(
        **current.model_dump(),
        push_time=state.push_time if state else None,
        app_id=app.app_id if app else "",
        app_ready=app is not None,
        auto_send=state.auto_send if state else get_settings().is_production,
        development=not get_settings().is_production,
        allowed=bool(state and allowed(state)),
        connected=bool(app and yield_connected(app.app_id)),
        active_count=len(active),
        active_batches=sorted(i.batch for i in active),
        default_batches=sorted(
            i.batch for i in active if state and default_dependent(i, state)
        ),
        updated_by_name=editor,
        updated_at=row.updated_at if row else None,
    )


async def read_config(db: AsyncSession, product: Product) -> YieldGroupView:
    row = await group_row(db, product)
    return await _view(db, row)


async def save_config(
    db: AsyncSession, product: Product, body: YieldGroupUpdate, actor_id: UUID
) -> YieldGroupView:
    if product == "DR" and body.chat_id and not body.default_time:
        raise AppException(422, "请设置多拉菌素默认放罐时刻")
    row = await group_row(db, product, lock=True)
    state = GroupState.model_validate_json(row.value) if row else None
    if body.revision != (state.config.revision if state else None):
        raise AppException(409, "配置已变更，请重新打开")
    if body.chat_id and body.app_id and not permitted(body.app_id, body.chat_id):
        raise AppException(
            403, "开发环境仅允许专用测试应用和群", {"error_code": "yield_test_only"}
        )
    app = await _resolve_app(body, state.app if state else None)
    push_time = (
        state.push_time
        if state and "push_time" not in body.model_fields_set
        else body.push_time
    )
    config = YieldGroupConfig(
        chat_id=body.chat_id,
        default_time=body.default_time,
        revision=body.revision,
    )
    if not row:
        row = ModuleSetting(
            module="production", key=PREFIX + product, created_by=str(actor_id)
        )
        db.add(row)
    auto = (
        body.auto_send
        if body.auto_send is not None
        else (state.auto_send if state else get_settings().is_production)
    )
    changes: list[str] = []
    if not state or state.config.chat_id != body.chat_id:
        changes.append("填报群")
    if not state or state.app != app:
        changes.append(
            "填报应用"
            if not state or not app or not state.app or app.app_id != state.app.app_id
            else "应用凭据已更新"
        )
    if not state or state.config.default_time != body.default_time:
        changes.append("默认放罐时刻")
    if not state or state.push_time != push_time:
        changes.append("推送时间")
    if not state or auto != state.auto_send:
        changes.append("自动推送")
    if changes:
        from app.modules.production.yield_cards import retire_binding

        rebound = (
            not state
            or state.config.chat_id != body.chat_id
            or (state.app.app_id if state.app else "") != body.app_id
        )
        if state and rebound:
            await retire_binding(db, product, state)
        now = beijing_now()
        config.revision = uuid4()
        state = GroupState(
            config=config,
            push_time=push_time,
            auto_send=auto,
            enabled_at=now
            if not state
            or rebound
            or (auto and not state.auto_send)
            or state.push_time != push_time
            else state.enabled_at,
            app=app,
            deliveries=state.deliveries if state and not rebound else {},
        )
        row.value = state.model_dump_json()
        row.updated_by = str(actor_id)
        row.updated_at = datetime.now(BEIJING_TZ)
        try:
            await db.flush()
        except IntegrityError as exc:
            await db.rollback()
            raise AppException(409, "配置已变更，请重新打开") from exc
        await record_audit_log(
            db,
            action="production.yield_group.configure",
            user_id=actor_id,
            resource_type="production.yield_group",
            resource_id=row.id,
            new_value={
                "product": product,
                "enabled": bool(body.chat_id),
                "changes": changes,
                "auto_send": auto,
                "group_suffix": body.chat_id[-4:],
                "app_suffix": body.app_id[-4:],
                "default_time": body.default_time,
                "push_time": push_time,
            },
        )
    return await _view(db, row)
