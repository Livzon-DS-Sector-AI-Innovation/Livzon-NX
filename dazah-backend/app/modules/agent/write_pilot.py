"""Live grants for Agent write operations that declare a pilot department."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.platform.identity.models import Department, User

from .models import AgentWritePilotGrant

PILOT_GRANT_CONTEXT_KEY = "write_pilot_grant_id"
PILOT_DENIED = "未获得该业务部门的 Agent 写入试点授权，请使用原业务页面"


def tenant(user: User) -> str:
    return user.tenant_key or "default"


def active_grants(user: User) -> tuple[ColumnElement[bool], ...]:
    return (
        AgentWritePilotGrant.tenant_id == tenant(user),
        AgentWritePilotGrant.user_id == user.id,
        AgentWritePilotGrant.is_deleted.is_(False),
        Department.is_deleted.is_(False),
        Department.status_is_deleted.is_not(True),
    )


async def pilot_operations(db: AsyncSession, user: User) -> set[str]:
    return set(
        await db.scalars(
            select(AgentWritePilotGrant.operation)
            .join(Department, Department.id == AgentWritePilotGrant.department_id)
            .where(*active_grants(user))
        )
    )


async def require_pilot_grant(
    db: AsyncSession,
    *,
    user: User | None,
    operation: str,
    department: str | None,
    confirmed_grant: str | None = None,
    executing: bool = False,
) -> UUID:
    if user is None or not department or (executing and not confirmed_grant):
        raise HTTPException(403, PILOT_DENIED)
    departments = (
        await db.scalars(
            select(Department.id)
            .where(
                Department.name == department,
                Department.is_deleted.is_(False),
                Department.status_is_deleted.is_not(True),
            )
            .limit(2)
        )
    ).all()
    if len(departments) != 1:
        raise HTTPException(403, PILOT_DENIED)
    stmt = (
        select(AgentWritePilotGrant.id)
        .join(Department, Department.id == AgentWritePilotGrant.department_id)
        .where(
            *active_grants(user),
            AgentWritePilotGrant.operation == operation,
            AgentWritePilotGrant.department_id == departments[0],
            Department.name == department,
        )
    )
    if executing:
        # Serialize a revocation or a department rename with the business commit.
        stmt = stmt.with_for_update(read=True, of=[AgentWritePilotGrant, Department])
    grant = await db.scalar(stmt)
    if grant is None or (executing and str(grant) != confirmed_grant):
        raise HTTPException(403, PILOT_DENIED)
    return grant
