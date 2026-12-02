"""Reviewed local deviation-ledger scope; draft modules keep legacy behavior."""

from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ForbiddenException
from app.platform.identity.data_scope import (
    DepartmentScope,
    current_page_actor,
    current_page_data_scope,
    current_page_key,
    resolve_user_department_scope,
)
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService

DEVIATION_LEDGER_PAGE = "quality:deviations:deviation-ledger"
CAPA_LEDGER_PAGE = "quality:capas:capa-ledger"

_CHANGE_LEDGER_TYPES = {
    "quality:change:change-ledger": "technical",
    "quality:change:file-change-ledger": "file",
}
_VALIDATION_EXECUTION_TYPES = {
    "quality:validation:equipment-qualification": "equipment_qualification",
    "quality:validation:process-validation": "process_validation",
    "quality:validation:cleaning-validation": "cleaning_validation",
    "quality:validation:other-validations": "other_validation",
}


def current_change_ledger_type() -> str | None:
    page_key = current_page_key.get()
    return _CHANGE_LEDGER_TYPES.get(page_key) if page_key else None


def resolve_validation_page_type(validation_type: str | None) -> str | None:
    page_type = _VALIDATION_EXECUTION_TYPES.get(current_page_key.get() or "")
    if page_type is not None and validation_type and validation_type != page_type:
        raise ForbiddenException(message="当前页面无权访问该验证类型")
    return validation_type or page_type


async def deviation_page_scope(db: AsyncSession) -> DepartmentScope | None:
    page_key = current_page_key.get()
    if page_key is None:
        return None
    if page_key != DEVIATION_LEDGER_PAGE:
        raise HTTPException(403, "当前页面未登记偏差台账访问能力")
    actor = current_page_actor.get()
    if actor is None:
        raise HTTPException(403, "页面授权缺少可信用户身份")
    configured = current_page_data_scope.get()
    if getattr(actor, "role", None) != "admin" and (
        configured is None
        or configured.get("scope_type") not in {"all", "departments", "department_tree"}
    ):
        raise HTTPException(403, "偏差台账缺少有效页面数据范围")
    scope = await resolve_user_department_scope(db, actor)
    if not scope.is_all and not scope.department_names:
        raise HTTPException(403, "当前偏差台账没有可访问的部门范围")
    return scope


def assert_deviation_department(
    scope: DepartmentScope | None, department: str | None
) -> None:
    if scope is not None and not scope.allows(department):
        raise HTTPException(403, "偏差记录不在当前页面授权的部门范围内")


async def quality_record_page_scope(db: AsyncSession) -> DepartmentScope | None:
    """Resolve the trusted department scope for a page-backed quality operation."""
    if current_page_key.get() is None:
        return None
    actor = current_page_actor.get()
    if actor is None:
        raise HTTPException(403, "页面授权缺少可信用户身份")
    return await resolve_user_department_scope(db, actor)


async def assert_quality_record_department(
    db: AsyncSession, department: str | None
) -> None:
    """Enforce the record's owner on detail and mutation paths."""
    scope = await quality_record_page_scope(db)
    if scope is not None and not scope.allows(department):
        raise HTTPException(403, "记录不在当前页面授权的部门范围内")


@dataclass(frozen=True, slots=True)
class AttachmentReviewScope:
    deviation: DepartmentScope
    capa: DepartmentScope
    reviewer_id: UUID


async def attachment_review_scope(
    db: AsyncSession, actor: User | None
) -> AttachmentReviewScope | None:
    actor = actor or current_page_actor.get()
    if actor is None or actor.role == "admin":
        return None
    scopes: dict[str, DepartmentScope] = {}
    for grant in await PagePermissionService().effective_grants(db, user=actor):
        if (
            grant.page_key not in {DEVIATION_LEDGER_PAGE, CAPA_LEDGER_PAGE}
            or "query" not in grant.permissions
            or grant.data_scope.scope_type
            not in {"all", "departments", "department_tree"}
        ):
            continue
        token = current_page_data_scope.set(grant.data_scope.model_dump())
        try:
            scopes[grant.page_key] = await resolve_user_department_scope(db, actor)
        finally:
            current_page_data_scope.reset(token)
    return AttachmentReviewScope(
        deviation=scopes.get(DEVIATION_LEDGER_PAGE, DepartmentScope()),
        capa=scopes.get(CAPA_LEDGER_PAGE, DepartmentScope()),
        reviewer_id=actor.id,
    )
