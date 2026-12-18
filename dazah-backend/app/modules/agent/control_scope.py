"""Tenant ownership predicates for Agent control-plane diagnostics."""

from uuid import UUID

from sqlalchemy import (
    Select,
    SQLColumnExpression,
    String,
    and_,
    cast,
    func,
    or_,
    select,
)
from sqlalchemy.orm.util import AliasedClass
from sqlalchemy.sql.elements import ColumnElement

from app.platform.identity.models import User

from .models import AgentAutomationRun, AgentPushDelivery, AgentSession, AgentToolCall
from .runtime_models import RuntimeRun


def tenant_user_ids(tenant_id: str) -> Select[tuple[UUID]]:
    return select(User.id).where(
        func.coalesce(func.nullif(User.tenant_key, ""), "default") == tenant_id,
    )


def tenant_session_ids(tenant_id: str) -> Select[tuple[UUID]]:
    return select(AgentSession.id).where(
        AgentSession.user_id.in_(tenant_user_ids(tenant_id)),
    )


def visible_trace(
    trace_id: UUID | SQLColumnExpression[UUID],
    tenant_id: str,
) -> ColumnElement[bool]:
    return (
        ~select(RuntimeRun.id)
        .where(
            RuntimeRun.id == trace_id,
            RuntimeRun.tenant_id != tenant_id,
        )
        .exists()
    )


def tool_call_in_tenant(
    call: type[AgentToolCall] | AliasedClass[AgentToolCall],
    tenant_id: str,
) -> ColumnElement[bool]:
    subject = call.request_payload["subject"]
    actor_id = subject["user_id"].as_string()
    recorded_tenant = subject["tenant_id"].as_string()
    actor_in_tenant = actor_id.in_(
        tenant_user_ids(tenant_id).with_only_columns(cast(User.id, String)),
    )
    session_in_tenant = call.session_id.in_(tenant_session_ids(tenant_id))
    return and_(
        or_(call.session_id.is_(None), session_in_tenant),
        or_(actor_in_tenant, and_(actor_id.is_(None), session_in_tenant)),
        or_(recorded_tenant.is_(None), recorded_tenant == tenant_id),
        visible_trace(call.correlation_id, tenant_id),
    )


def delivery_in_tenant(tenant_id: str) -> ColumnElement[bool]:
    users = tenant_user_ids(tenant_id)
    return and_(
        AgentPushDelivery.recipient_user_id.in_(users),
        AgentPushDelivery.run_id.in_(
            select(AgentAutomationRun.id).where(
                AgentAutomationRun.owner_user_id.in_(users),
            )
        ),
    )
