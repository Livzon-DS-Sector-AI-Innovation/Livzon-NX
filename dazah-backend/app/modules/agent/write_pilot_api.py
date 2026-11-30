"""Manage department-scoped Agent pilot grants without changing page grants."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.platform.audit.models import AuditLog
from app.platform.identity.deps import SystemAdminUser
from app.platform.identity.models import Department, User

from .models import AgentWritePilotGrant
from .tool_registration import ensure_agent_tools_registered
from .tools import tool_registry
from .write_pilot import tenant

router = APIRouter(prefix="/write-pilot-grants")
Database = Annotated[AsyncSession, Depends(get_db)]


class WritePilotGrantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: UUID
    operation: str = Field(min_length=1, max_length=120)
    department_id: UUID


class WritePilotGrantOut(WritePilotGrantIn):
    model_config = ConfigDict(from_attributes=True)

    id: UUID


@router.get(
    "", response_model=list[WritePilotGrantOut], summary="查询 Agent 写入试点授权"
)
async def list_write_pilot_grants(
    actor: SystemAdminUser,
    db: Database,
    user_id: UUID | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[AgentWritePilotGrant]:
    stmt = select(AgentWritePilotGrant).where(
        AgentWritePilotGrant.tenant_id == tenant(actor),
        AgentWritePilotGrant.is_deleted.is_(False),
    )
    if user_id is not None:
        stmt = stmt.where(AgentWritePilotGrant.user_id == user_id)
    return list(
        await db.scalars(
            stmt.order_by(
                AgentWritePilotGrant.created_at.desc(),
                AgentWritePilotGrant.id,
            )
            .offset(offset)
            .limit(limit)
        )
    )


@router.post(
    "", response_model=WritePilotGrantOut, summary="授予 Agent 部门写入试点权限"
)
async def grant_write_pilot(
    payload: WritePilotGrantIn,
    actor: SystemAdminUser,
    db: Database,
) -> AgentWritePilotGrant:
    ensure_agent_tools_registered()
    spec = tool_registry.get(payload.operation)
    if spec is None or spec.pilot_department is None:
        raise HTTPException(400, "该工具未接入部门写入试点")
    user = await db.get(User, payload.user_id)
    if (
        user is None
        or user.is_deleted
        or user.status != "active"
        or tenant(user) != tenant(actor)
    ):
        raise HTTPException(404, "有效账号不存在")
    department = await db.get(Department, payload.department_id)
    if department is None or department.is_deleted or department.status_is_deleted:
        raise HTTPException(404, "有效部门不存在")
    row = (
        await db.scalars(
            insert(AgentWritePilotGrant)
            .values(
                **payload.model_dump(),
                tenant_id=tenant(actor),
                created_by=actor.id,
                updated_by=actor.id,
            )
            .on_conflict_do_update(
                index_elements=["tenant_id", "user_id", "operation", "department_id"],
                index_where=text("NOT is_deleted"),
                set_={"id": AgentWritePilotGrant.id},
            )
            .returning(AgentWritePilotGrant)
        )
    ).one()
    _record_grant_change(db, actor=actor, grant=row, action="grant_agent_write_pilot")
    return row


@router.delete("/{grant_id}", status_code=204, summary="撤销 Agent 部门写入试点权限")
async def revoke_write_pilot(
    grant_id: UUID, actor: SystemAdminUser, db: Database
) -> Response:
    row = await db.scalar(
        select(AgentWritePilotGrant)
        .where(
            AgentWritePilotGrant.id == grant_id,
            AgentWritePilotGrant.tenant_id == tenant(actor),
        )
        .with_for_update()
    )
    if row is None:
        raise HTTPException(404, "Agent 写入试点授权不存在")
    if not row.is_deleted:
        row.is_deleted = True
        row.updated_by = actor.id
        _record_grant_change(
            db, actor=actor, grant=row, action="revoke_agent_write_pilot"
        )
    return Response(status_code=204)


def _record_grant_change(
    db: AsyncSession,
    *,
    actor: User,
    grant: AgentWritePilotGrant,
    action: str,
) -> None:
    db.add(
        AuditLog(
            user_id=actor.id,
            method="DELETE" if grant.is_deleted else "POST",
            path="/api/v1/agent/write-pilot-grants",
            status_code=204 if grant.is_deleted else 200,
            resource_type="agent_write_pilot_grant",
            resource_id=grant.id,
            action=action,
            extra={
                "tenant_id": grant.tenant_id,
                "operation": grant.operation,
                "user_id": str(grant.user_id),
                "department_id": str(grant.department_id),
            },
        )
    )
