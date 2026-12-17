"""Reauthorize metric-bearing messages before replay, including admin tool switches."""

from collections.abc import Iterable, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService

from .models import AgentToolCatalog
from .tools import tool_registry


def metric_operations(sources: object) -> set[str]:
    if not isinstance(sources, list):
        return set()
    return {
        str(source.get("operation", ""))
        for source in sources
        if isinstance(source, dict) and source.get("metrics")
    }


def message_metadata(result: object) -> Mapping[str, object]:
    if isinstance(result, dict) and isinstance(message := result.get("message"), dict):
        if isinstance(metadata := message.get("metadata"), dict):
            return metadata
    return {}


def visible_metrics(
    metadata: Mapping[str, object], user: User, allowed: set[str]
) -> bool:
    operations = metric_operations(metadata.get("query_sources"))
    return not operations or (
        metadata.get("grant_version") == user.grant_version
        and metadata.get("metric_tenant") == (user.tenant_key or "default")
        and operations <= allowed
    )


async def permitted_metrics(
    db: AsyncSession, user: User, sources: Iterable[object]
) -> set[str]:
    operations = {op for group in sources for op in metric_operations(group)}
    if not operations or user.is_deleted or user.status != "active":
        return set()
    pages = None
    if user.role != "admin":
        pages = {
            (g.page_key, g.data_scope.scope_type)
            for g in await PagePermissionService().effective_grants(db, user=user)
            if "query" in g.permissions
            and not g.visible_sections
            and g.data_scope.scope_type in ("all", "not_applicable")
            and not g.data_scope.department_ids
        }
    enabled = await db.scalars(
        select(AgentToolCatalog.operation).where(
            AgentToolCatalog.operation.in_(operations),
            AgentToolCatalog.status == "active",
            AgentToolCatalog.admin_enabled.is_(True),
            AgentToolCatalog.is_deleted.is_(False),
        )
    )
    return {
        op
        for op in enabled
        if (spec := tool_registry.get(op))
        and not spec.write
        and spec.output_schema.get("x-metrics")
        and (
            pages is None
            or any(
                (page, spec.output_schema.get("x-metric-scope")) in pages
                for page in spec.page_keys
            )
        )
    }
