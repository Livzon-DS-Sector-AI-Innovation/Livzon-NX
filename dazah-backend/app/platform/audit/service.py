import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.core.redaction import redact_sensitive
from app.platform.audit.middleware import OPERATION_ACTION, current_audit_request_id
from app.platform.audit.models import AuditLog
from app.platform.audit.schemas import (
    AuditCategory,
    GeneralAuditLogDetail,
    GeneralAuditLogItem,
    GeneralAuditLogPage,
)
from app.platform.identity.impersonation import current_impersonation
from app.platform.identity.models import User

_CONVERSATION_ACTIONS = frozenset(
    {
        "list_agent_conversation_audit",
        "view_agent_conversation_audit",
        "feishu_agent_message",
    }
)
_PERMISSION_RESOURCE_TYPES = frozenset(
    {
        "user_module_permissions",
        "agent_access_scope",
        "identity.user_page_permissions",
        "identity.role_page_permissions",
        "identity.permission_module_rollout",
    }
)
_FEISHU_RESOURCE_TYPES = frozenset(
    {
        "feishu_card_action",
        "feishu_gateway",
        "feishu_resource",
        "feishu_resource_change",
    }
)
_CATEGORY_SUMMARY_KEYS: dict[AuditCategory, tuple[str, ...]] = {
    "operations": ("target", "audit_reason", "actor_identified"),
    "permissions": (
        "grant_version",
        "reason",
        "returned",
        "source_grant_version",
    ),
    "agent_tools": (
        "operation",
        "risk_level",
        "write",
        "status",
        "confirmation_id",
        "error_message",
    ),
    "automations": ("status", "returned", "source_grant_version"),
    "feishu": (
        "action_key",
        "status",
        "outcome",
        "result",
        "capability",
        "message_id",
        "card_id",
        "feishu_log_id",
        "feishu_record_id",
        "run_id",
    ),
    "business": (),
}


def audit_category_of(log: AuditLog) -> AuditCategory | None:
    if log.action == OPERATION_ACTION:
        return "operations"
    if log.action in _CONVERSATION_ACTIONS:
        return None
    if log.resource_type in _PERMISSION_RESOURCE_TYPES:
        return "permissions"
    if log.resource_type == "agent_tool":
        return "agent_tools"
    if log.resource_type == "agent_automation":
        return "automations"
    if (
        log.method == "FEISHU"
        or log.resource_type in _FEISHU_RESOURCE_TYPES
        or (log.resource_type or "").startswith("quality.feishu.")
    ):
        return "feishu"
    return "business"


def _category_filter(category: AuditCategory) -> ColumnElement[bool]:
    if category == "operations":
        return AuditLog.action == OPERATION_ACTION
    permissions = func.coalesce(
        AuditLog.resource_type.in_(_PERMISSION_RESOURCE_TYPES), false()
    )
    agent_tools = func.coalesce(AuditLog.resource_type == "agent_tool", false())
    automations = func.coalesce(AuditLog.resource_type == "agent_automation", false())
    feishu = func.coalesce(
        or_(
            AuditLog.method == "FEISHU",
            AuditLog.resource_type.in_(_FEISHU_RESOURCE_TYPES),
            AuditLog.resource_type.like("quality.feishu.%"),
        ),
        false(),
    )
    if category == "permissions":
        return permissions
    if category == "agent_tools":
        return agent_tools
    if category == "automations":
        return automations
    if category == "feishu":
        return feishu
    return ~(permissions | agent_tools | automations | feishu) & (
        AuditLog.action != OPERATION_ACTION
    )


def audit_retention_filter(category: AuditCategory) -> ColumnElement[bool]:
    """Category filter for retention jobs, excluding internal conversation audit."""
    return _category_filter(category) & AuditLog.action.not_in(_CONVERSATION_ACTIONS)


class GeneralAuditLogService:
    async def list_logs(
        self,
        db: AsyncSession,
        *,
        category: AuditCategory,
        page: int,
        page_size: int,
        keyword: str | None = None,
        started_at: datetime | None = None,
        ended_at: datetime | None = None,
        module: str | None = None,
    ) -> GeneralAuditLogPage:
        filters = [
            AuditLog.action.not_in(_CONVERSATION_ACTIONS),
            _category_filter(category),
        ]
        if keyword and keyword.strip():
            pattern = f"%{keyword.strip()}%"
            keyword_fields = [
                AuditLog.action,
                AuditLog.resource_type,
                AuditLog.path,
                AuditLog.extra["operation"].as_string(),
                AuditLog.extra["target"].as_string(),
                AuditLog.request_id,
                User.name,
                User.username,
            ]
            if category == "feishu":
                keyword_fields.append(AuditLog.extra["feishu_record_id"].as_string())
            filters.append(or_(*(field.ilike(pattern) for field in keyword_fields)))
        if started_at:
            filters.append(AuditLog.created_at >= started_at)
        if ended_at:
            filters.append(AuditLog.created_at <= ended_at)
        if module and category == "operations":
            filters.append(AuditLog.resource_type == module)

        total = await db.scalar(
            select(func.count(AuditLog.id))
            .select_from(AuditLog)
            .outerjoin(User, User.id == AuditLog.user_id)
            .where(*filters)
        )
        rows = await db.execute(
            select(AuditLog, User.name, User.username)
            .outerjoin(User, User.id == AuditLog.user_id)
            .where(*filters)
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        items = [
            self._item(log, actor_name=name, actor_username=username)
            for log, name, username in rows.all()
        ]
        return GeneralAuditLogPage(
            items=items,
            page=page,
            page_size=page_size,
            total=total or 0,
        )

    async def get_log(
        self,
        db: AsyncSession,
        *,
        log_id: uuid.UUID,
    ) -> GeneralAuditLogDetail | None:
        row = (
            await db.execute(
                select(AuditLog, User.name, User.username)
                .outerjoin(User, User.id == AuditLog.user_id)
                .where(
                    AuditLog.id == log_id,
                    AuditLog.action.not_in(_CONVERSATION_ACTIONS),
                )
            )
        ).one_or_none()
        if row is None:
            return None
        log, actor_name, actor_username = row
        item = self._item(
            log,
            actor_name=actor_name,
            actor_username=actor_username,
        )
        extra = redact_sensitive(log.extra) or {}
        if log.action == OPERATION_ACTION and log.request_id:
            related_logs = (
                await db.scalars(
                    select(AuditLog)
                    .where(
                        AuditLog.request_id == log.request_id,
                        AuditLog.id != log.id,
                        AuditLog.action.not_in(_CONVERSATION_ACTIONS),
                    )
                    .order_by(AuditLog.created_at, AuditLog.id)
                    .limit(21)
                )
            ).all()
            extra["related_events_truncated"] = len(related_logs) > 20
            extra["related_events"] = [
                {
                    "id": str(related.id),
                    "action": related.action,
                    "resource_type": related.resource_type,
                    "resource_id": (
                        str(related.resource_id) if related.resource_id else None
                    ),
                    "old_value": redact_sensitive(related.old_value),
                    "new_value": redact_sensitive(related.new_value),
                    "extra": redact_sensitive(related.extra),
                    "created_at": related.created_at.isoformat(),
                }
                for related in related_logs[:20]
            ]
        detail = GeneralAuditLogDetail(
            **item.model_dump(),
            request_id=log.request_id,
            duration_ms=log.duration_ms,
            old_value=redact_sensitive(log.old_value),
            new_value=redact_sensitive(log.new_value),
            ip_address=log.ip_address,
            user_agent=log.user_agent,
            extra=extra,
        )
        if item.category != "operations" and log.request_id:
            operation = await db.scalar(
                select(AuditLog)
                .where(
                    AuditLog.request_id == log.request_id,
                    AuditLog.action == OPERATION_ACTION,
                    AuditLog.user_id == log.user_id,
                )
                .order_by(AuditLog.created_at, AuditLog.id)
                .limit(1)
            )
            if operation is not None:
                # Preserve event-specific values; only fill missing HTTP metadata.
                detail.method = detail.method or operation.method
                detail.path = detail.path or operation.path
                if detail.status_code is None:
                    detail.status_code = operation.status_code
                if detail.duration_ms is None:
                    detail.duration_ms = operation.duration_ms
                detail.ip_address = detail.ip_address or operation.ip_address
                detail.user_agent = detail.user_agent or operation.user_agent
                operation_extra = redact_sensitive(operation.extra) or {}
                for key in ("request", "response", "impersonation"):
                    if extra.get(key) is None and key in operation_extra:
                        extra[key] = operation_extra[key]
                detail.extra = extra
        return detail

    @staticmethod
    def _item(
        log: AuditLog,
        *,
        actor_name: str | None,
        actor_username: str | None,
    ) -> GeneralAuditLogItem:
        category = audit_category_of(log)
        if category is None:
            raise ValueError("Conversation audit entries are not general audit logs")
        extra = redact_sensitive(log.extra or {}, max_string_length=500)
        summary = {
            key: extra[key] for key in _CATEGORY_SUMMARY_KEYS[category] if key in extra
        }
        return GeneralAuditLogItem(
            id=log.id,
            category=category,
            actor_user_id=log.user_id,
            actor_name=actor_name,
            actor_username=actor_username,
            action=log.action,
            operation=extra.get("operation") if category == "operations" else None,
            method=log.method,
            path=log.path,
            status_code=log.status_code,
            resource_type=log.resource_type,
            resource_id=log.resource_id,
            summary=summary,
            created_at=log.created_at,
        )


async def record_audit_log(
    db: AsyncSession,
    *,
    action: str,
    request_id: str | None = None,
    user_id: uuid.UUID | None = None,
    resource_type: str | None = None,
    resource_id: uuid.UUID | None = None,
    old_value: dict[str, Any] | None = None,
    new_value: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> AuditLog:
    switch = current_impersonation.get()
    if switch is not None:
        extra = {**(extra or {}), "impersonation": switch.audit_fields()}
    audit_log = AuditLog(
        request_id=request_id or current_audit_request_id.get(),
        user_id=user_id,
        resource_type=resource_type,
        resource_id=resource_id,
        action=action,
        old_value=old_value,
        new_value=new_value,
        extra=extra,
    )
    db.add(audit_log)
    await db.flush()
    return audit_log
