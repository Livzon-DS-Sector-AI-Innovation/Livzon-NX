"""Independent, fail-closed routing for production insights."""

import hashlib
import ipaddress
import json
from dataclasses import replace
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import async_session_factory
from app.core.models import ModuleSetting

from .config import LLMConfigData, LLMConfigModel
from .exceptions import LLMConfigError
from .http_security import require_internal_provider

_KEY = "insights.model.v1"
ProductionModelStatus = Literal["unbound", "blocked", "bound"]


class ProductionModelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config_id: UUID | None
    updated_at: str | None = None


class ProductionModelBinding(BaseModel):
    status: ProductionModelStatus
    config_id: UUID | None
    eligible_ids: list[UUID]


def _eligible(row: LLMConfigModel) -> bool:
    if row.is_deleted or not row.model_name.strip() or not row.encrypted_api_key:
        return False
    # An approved network origin can still serve other models or API routes.
    # Check the exact pair both when binding and when resolving a later call.
    target = get_settings().LLM_PRODUCTION_INSIGHTS_TARGET
    base, separator, model = target.partition("|")
    if (
        not separator
        or "|" in model
        or "*" in target
        or model != row.model_name
        or base.rstrip("/") != row.api_base_url.rstrip("/")
    ):
        return False
    try:
        require_internal_provider(row.api_base_url)
        url = urlsplit(row.api_base_url)
    except (ValueError, LLMConfigError):
        return False
    if url.scheme != "https" or not url.hostname or not row.has_usable_credential():
        return False
    try:
        return not ipaddress.ip_address(url.hostname).is_global
    except ValueError:
        # ProviderTransport checks every DNS result and pins the connection.
        return True


def _pin(row: LLMConfigModel) -> str:
    # Pin the destination, model and credential independently of global activation.
    data = json.dumps([row.api_base_url, row.model_name, row.encrypted_api_key])
    return f"{row.id}:{hashlib.sha256(data.encode()).hexdigest()}"


async def _read(
    db: AsyncSession,
) -> tuple[ProductionModelStatus, LLMConfigModel | None]:
    value = await db.scalar(
        select(ModuleSetting.value).where(
            ModuleSetting.module == "production",
            ModuleSetting.key == _KEY,
            ModuleSetting.is_deleted.is_(False),
        )
    )
    if not value:
        return "unbound", None
    try:
        key = UUID(value.partition(":")[0])
    except ValueError:
        return "blocked", None
    row = await db.scalar(
        select(LLMConfigModel)
        .where(LLMConfigModel.id == key, LLMConfigModel.is_deleted.is_(False))
        .execution_options(populate_existing=True)
    )
    if row is None or not _eligible(row) or _pin(row) != value:
        return "blocked", None
    return "bound", row


async def production_model_status(db: AsyncSession) -> ProductionModelStatus:
    status, _ = await _read(db)
    return status


async def binding(db: AsyncSession) -> ProductionModelBinding:
    status, selected = await _read(db)
    rows = await db.scalars(
        select(LLMConfigModel).where(LLMConfigModel.is_deleted.is_(False))
    )
    return ProductionModelBinding(
        status=status,
        config_id=selected.id if selected else None,
        eligible_ids=[row.id for row in rows if _eligible(row)],
    )


async def bind(
    db: AsyncSession, data: ProductionModelUpdate, actor: str
) -> ProductionModelBinding:
    value = ""
    if data.config_id is not None:
        row = await db.scalar(
            select(LLMConfigModel)
            .where(
                LLMConfigModel.id == data.config_id,
                LLMConfigModel.is_deleted.is_(False),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            not row
            or not _eligible(row)
            or row.updated_at.isoformat() != data.updated_at
        ):
            raise LLMConfigError("模型连接已变更或不符合内部访问策略，请刷新后重新选择")
        value = _pin(row)
    await db.execute(
        insert(ModuleSetting)
        .values(
            module="production",
            key=_KEY,
            value=value,
            created_by=actor,
            updated_by=actor,
        )
        .on_conflict_do_update(
            index_elements=[ModuleSetting.module, ModuleSetting.key],
            index_where=ModuleSetting.is_deleted == False,  # noqa: E712
            set_={"value": value, "updated_by": actor, "updated_at": func.now()},
        )
    )
    return await binding(db)


async def resolve_production_config() -> LLMConfigData:
    async with async_session_factory() as db:
        _, selected = await _read(db)
        if not selected:
            raise LLMConfigError("未配置可用的生产分析模型")
        config = selected.to_config_data()
        if not config.api_key.strip():
            raise LLMConfigError("生产分析模型凭据不可用")
        return replace(config, custom_context=None)
