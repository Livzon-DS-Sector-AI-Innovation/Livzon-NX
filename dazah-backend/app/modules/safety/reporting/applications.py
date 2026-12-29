"""台账版本只引用应用 ID，密钥独立保存，历史单也使用轮换后的凭据。"""

import logging
from dataclasses import dataclass
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.models import ModuleSetting
from app.core.secrets import ENCRYPTED_SECRET_PREFIX, decrypt_secret, encrypt_secret
from app.modules.safety.models import SafetyFeishuAppSettings
from app.platform.integrations.feishu.auth import FeishuAuth

from .repository import ReportingRepository
from .schemas import HazardFlowConfig, HazardFlowUpdate

logger = logging.getLogger(__name__)
_KEY = "hazard_reporting.apps"


class _StoredApplication(BaseModel):
    app_id: str
    encrypted_app_secret: str = Field(repr=False)


@dataclass(frozen=True, repr=False)
class ReportingApp:
    app_id: str
    app_secret: str


def sender_id(flow: HazardFlowConfig, node: str) -> str:
    """所有节点沿用上报时绑定的应用，旧流程未绑定时才兼容原安全应用。"""
    return flow.apps[0].app_id if flow.apps else ""


async def _stored(db: AsyncSession) -> _StoredApplication | None:
    value = await db.scalar(
        select(ModuleSetting.value).where(
            ModuleSetting.module == "safety",
            ModuleSetting.key == _KEY,
            ModuleSetting.is_deleted.is_(False),
        )
    )
    if value is None:
        return None
    try:
        return _StoredApplication.model_validate_json(value)
    except ValidationError:
        raise AppException(503, "隐患台账应用配置异常，请联系管理员") from None


async def _safety_id(db: AsyncSession) -> str:
    app_id = await db.scalar(
        select(SafetyFeishuAppSettings.app_id)
        .where(SafetyFeishuAppSettings.is_deleted.is_(False))
        .order_by(SafetyFeishuAppSettings.updated_at.desc())
        .limit(1)
    )
    return (app_id or "").strip()


def _decrypt(app_id: str, stored: _StoredApplication | None) -> ReportingApp:
    if not stored or stored.app_id != app_id:
        raise AppException(503, "隐患台账应用不匹配，请核对应用配置")
    if stored.encrypted_app_secret.startswith(ENCRYPTED_SECRET_PREFIX):
        try:
            secret = decrypt_secret(stored.encrypted_app_secret)
        except (RuntimeError, ValueError):
            secret = ""
        if secret:
            return ReportingApp(app_id, secret)
    raise AppException(503, "隐患台账应用凭证不可用，请重新保存凭证")


async def resolve_app(
    repo: ReportingRepository, flow: HazardFlowConfig, node: str
) -> ReportingApp | None:
    app_id = sender_id(flow, node)
    if not app_id:
        return None
    if app_id == await _safety_id(repo.db):
        raise AppException(409, "隐患台账应用与安全模块应用冲突")
    return _decrypt(app_id, await _stored(repo.db))


async def list_apps(db: AsyncSession) -> dict[str, ReportingApp]:
    stored = await _stored(db)
    if not stored:
        return {}
    if stored.app_id == await _safety_id(db):
        logger.warning("隐患台账跳过与安全模块冲突的应用")
        return {}
    try:
        return {stored.app_id: _decrypt(stored.app_id, stored)}
    except AppException:
        logger.warning("隐患台账跳过凭证不可用的应用")
        return {}


async def _verify(app_id: str, secret: str) -> str:
    try:
        encrypted = encrypt_secret(secret)
    except (RuntimeError, ValueError):
        encrypted = ""
    if encrypted == secret or not encrypted.startswith(ENCRYPTED_SECRET_PREFIX):
        raise AppException(503, "服务未配置可用的密钥加密")
    try:
        await FeishuAuth(app_id, secret).get_token()
    except httpx.TimeoutException:
        raise AppException(504, "验证飞书应用超时，请重试") from None
    except RuntimeError:
        raise AppException(422, "请核对隐患台账应用的 App ID 和 App Secret") from None
    except (httpx.HTTPError, ValueError, AttributeError):
        raise AppException(502, "飞书应用验证失败，请稍后重试") from None
    return encrypted


async def save_apps(
    db: AsyncSession,
    update: HazardFlowUpdate,
    current: HazardFlowConfig,
    actor: UUID,
) -> None:
    previous = sender_id(current, "start")
    requested = sender_id(update, "start")
    if previous and previous != requested:
        raise AppException(422, "历史单据需要原应用，不能删除或更换 App ID")
    if not requested:
        return
    if requested == await _safety_id(db):
        raise AppException(422, "台账专用应用不能与安全模块使用相同的 App ID")
    secret = update.app_secret
    if secret is None:
        if not previous:
            raise AppException(422, "请填写新应用的 App Secret")
        _decrypt(requested, await _stored(db))
        return
    stored = _StoredApplication(
        app_id=requested,
        encrypted_app_secret=await _verify(
            requested, secret.get_secret_value().strip()
        ),
    )

    # 和流程发布在同一个事务内。并发保存由流程版本唯一约束裁决。
    stmt = insert(ModuleSetting).values(
        module="safety",
        key=_KEY,
        value=stored.model_dump_json(),
        created_by=str(actor),
        updated_by=str(actor),
    )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=[ModuleSetting.module, ModuleSetting.key],
            index_where=ModuleSetting.is_deleted == False,  # noqa: E712
            set_={
                "value": stmt.excluded.value,
                "updated_at": func.now(),
                "updated_by": str(actor),
            },
        )
    )
