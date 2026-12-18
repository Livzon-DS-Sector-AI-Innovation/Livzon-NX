"""Verify previously issued business reminders against current pilot access."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.procurement.public_api import rejected_office_references
from app.platform.identity.data_scope import (
    current_page_data_scope,
    resolve_user_department_scope,
)
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService

from .runtime_models import AgentInboxItem, RuntimeRun
from .tools import tool_registry
from .write_pilot import require_pilot_grant

TRAINING = "hr.backfill_monthly_training"
OFFICE_PURCHASE = "procurement.correct_rejected_office_quantities"
OPERATIONS: dict[str, str] = {
    TRAINING: "training",
    OFFICE_PURCHASE: "office_purchase",
}


async def reminder_page(
    db: AsyncSession,
    user: User,
    operation: str,
    department: str,
) -> str:
    spec = tool_registry.get(operation)
    if spec is None or len(spec.page_keys) != 1:
        raise HTTPException(403, "当前业务未开放此操作")
    page_key = spec.page_keys[0]
    if user.role == "admin":
        return page_key
    grants = await PagePermissionService().effective_grants(db, user=user)
    grant = next((item for item in grants if item.page_key == page_key), None)
    if (
        grant is not None
        and "query" in grant.permissions
        and "operate" in grant.permissions
    ):
        token = current_page_data_scope.set(grant.data_scope.model_dump())
        try:
            scope = await resolve_user_department_scope(db, user)
        finally:
            current_page_data_scope.reset(token)
        if scope.is_all or department in scope.department_names:
            return page_key
    raise HTTPException(403, "当前操作超出页面权限或部门范围")


async def verify_run_reminder(db: AsyncSession, run: RuntimeRun, user: User) -> None:
    item = await db.scalar(
        select(AgentInboxItem).where(
            AgentInboxItem.tenant_id == run.tenant_id,
            AgentInboxItem.user_id == user.id,
            AgentInboxItem.kind.in_(OPERATIONS.values()),
            AgentInboxItem.source["run_id"].as_string() == str(run.id),
        )
    )
    if item is None:
        return
    source = item.source
    department = str(source["department"])
    operation = TRAINING if item.kind == "training" else OFFICE_PURCHASE
    grant = await require_pilot_grant(
        db, user=user, operation=operation, department=department
    )
    if str(grant) != source.get("grant_id"):
        raise HTTPException(403, "原任务的试点授权已变化")
    await reminder_page(db, user, operation, department)
    if operation == OFFICE_PURCHASE:
        references = await rejected_office_references(
            db,
            owner=user.id,
            department=department,
            request_id=UUID(str(source["record_id"])),
        )
        if not references or references[0][1].isoformat() != source["rejected_at"]:
            raise HTTPException(409, "采购申请已进入另一处理状态")
