"""Administrator inventory; page binding coverage is not functional completeness."""

from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.energy.public_api import electricity_quality
from app.modules.production.public_api import plan_quality
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_policy import PAGE_DEFINITIONS
from app.shared.module_registry import BUSINESS_MODULES

from .catalog import ToolCatalogService
from .models import AgentToolCatalog
from .runtime_business import write_tool
from .runtime_experience import query_tool
from .scenarios import PREREQUISITES, scenarios
from .schemas import (
    AgentCoveragePageOut,
    AgentCoverageToolOut,
    AgentModuleCoverageOut,
    AgentModuleCoverageViewOut,
)
from .tool_policy import tool_exclusion_reason
from .tools import AgentToolSpec, tool_registry


def _tool_view(
    spec: AgentToolSpec,
    enabled: set[str],
    *,
    reason: str | None = None,
) -> AgentCoverageToolOut:
    if reason is not None:
        mode, web_reason = "unsupported", reason
    elif spec.human_decision_required:
        mode, web_reason = "human_only", "须由授权人员在业务页面处理"
    elif query_tool(spec.name):
        mode, web_reason = "query", None
    elif write_tool(spec.name):
        mode = "confirmed_write"
        web_reason = "还需目标部门的写入试点授权" if spec.pilot_department else None
    else:
        mode, web_reason = "unsupported", "普通 Web 对话未开放此操作"
    if spec.name == "agent.inspect_attachment":
        web_reason = "需要开启运行时沙箱并提供受支持的附件"
    return AgentCoverageToolOut(
        operation=spec.name,
        summary=spec.summary,
        state="excluded"
        if reason is not None
        else "enabled"
        if spec.name in enabled
        else "disabled",
        reason=reason,
        write=spec.write,
        human_decision_required=spec.human_decision_required,
        web_mode=mode,
        web_reason=web_reason,
    )


class AgentModuleCoverageService:
    async def view(
        self, db: AsyncSession, *, actor: User
    ) -> AgentModuleCoverageViewOut:
        if actor.role != "admin" or actor.status != "active" or actor.is_deleted:
            raise HTTPException(403, "仅管理员可查看模块接入情况")
        await ToolCatalogService().synchronize(db)
        active_pages = {
            grant.page_key
            for grant in await PagePermissionService().effective_grants(db, user=actor)
        }
        rows = (await db.execute(select(AgentToolCatalog))).scalars().all()
        enabled = {
            row.operation
            for row in rows
            if row.status == "active" and row.admin_enabled and not row.is_deleted
        }
        live = tool_registry.list()
        excluded = tool_registry.excluded()
        inventory = {spec.name: _tool_view(spec, enabled) for spec in live}
        web_enabled = {
            tool.operation
            for tool in inventory.values()
            if tool.state == "enabled" and tool.web_mode in {"query", "confirmed_write"}
        }
        by_name = {spec.name: spec for spec in live}
        assessments = {
            "production": await plan_quality(db, actor),
            "energy": await electricity_quality(db, actor),
        }
        modules = []
        for module in BUSINESS_MODULES:
            specs = [spec for spec in live if spec.module == module.code]
            enabled_specs = [spec for spec in specs if spec.name in enabled]
            web_specs = [spec for spec in specs if spec.name in web_enabled]
            closed = [
                (spec, reason)
                for spec, reason in excluded
                if spec.module == module.code
            ]
            pages = []
            for page in PAGE_DEFINITIONS:
                if page.module_code != module.code or page.page_key not in active_pages:
                    continue
                # Administrative business pages have a legacy /admin/ menu URL.
                policy_path = page.route_path
                if module.code == "administration" and policy_path.startswith(
                    "/admin/"
                ):
                    policy_path = module.path + policy_path.removeprefix("/admin")
                if tool_exclusion_reason(
                    name="",
                    path=policy_path,
                    page_keys=(page.page_key,),
                    module=module.code,
                ):
                    continue
                candidates = [
                    spec for spec in specs
                    if page.page_key in spec.page_keys and query_tool(spec.name)
                ]
                queries = [spec.summary for spec in candidates if spec.name in enabled]
                gap = None
                priority = None
                if not queries:
                    if candidates:
                        gap, priority = "查询工具已停用，需核对启用策略", "P1"
                    else:
                        gap, priority = "缺少页面只读工具，需核对数据源并绑定", "P2"
                pages.append(
                    AgentCoveragePageOut(
                        queries=queries, query_count=len(queries),
                        gap=gap, priority=priority,
                        page_key=page.page_key,
                        page_name=page.page_name,
                        route_path=page.route_path,
                        registered_count=sum(
                            page.page_key in spec.page_keys for spec in specs
                        ),
                        enabled_count=sum(
                            page.page_key in spec.page_keys for spec in enabled_specs
                        ),
                        web_enabled_count=sum(
                            page.page_key in spec.page_keys for spec in web_specs
                        ),
                    )
                )
            covered = sum(page.registered_count > 0 for page in pages)
            enabled_pages = sum(page.enabled_count > 0 for page in pages)
            tools = [inventory[spec.name] for spec in specs]
            tools.extend(
                _tool_view(spec, enabled, reason=reason) for spec, reason in closed
            )
            modules.append(
                AgentModuleCoverageOut(
                    module_code=module.code,
                    module_name=module.name,
                    scenarios=scenarios(module.code, inventory, by_name, active_pages),
                    prerequisite=PREREQUISITES.get(module.code),
                    quality=assessments.get(module.code, []),
                    state="not_integrated"
                    if not specs
                    else "disabled"
                    if not enabled_specs
                    else "integrated"
                    if pages and covered == len(pages)
                    else "partial",
                    registered_count=len(specs),
                    enabled_count=len(enabled_specs),
                    excluded_count=len(closed),
                    total_pages=len(pages),
                    covered_pages=covered,
                    enabled_pages=enabled_pages,
                    web_enabled_count=len(web_specs),
                    web_enabled_pages=sum(page.web_enabled_count > 0 for page in pages),
                    coverage_percent=round(covered * 100 / len(pages), 1)
                    if pages
                    else None,
                    pages=pages,
                    tools=tools,
                )
            )
        total = sum(module.total_pages for module in modules)
        covered = sum(module.covered_pages for module in modules)
        return AgentModuleCoverageViewOut(
            generated_at=datetime.now(UTC),
            registered_count=len(live),
            enabled_count=sum(spec.name in enabled for spec in live),
            excluded_count=len(excluded),
            personal_count=sum(spec.module is None for spec in live),
            total_pages=total,
            covered_pages=covered,
            enabled_pages=sum(module.enabled_pages for module in modules),
            web_enabled_count=len(web_enabled),
            web_enabled_pages=sum(module.web_enabled_pages for module in modules),
            coverage_percent=round(covered * 100 / total, 1) if total else None,
            modules=modules,
            personal_tools=[
                inventory[spec.name] for spec in live if spec.module is None
            ],
        )
