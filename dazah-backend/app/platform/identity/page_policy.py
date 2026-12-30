"""Stable business-page permission catalog.

The existing menu seed remains the source of page identity.  This module adds
security metadata without replacing the menu or RBAC systems.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from starlette.routing import BaseRoute, Mount, Route

from app.platform.identity.equipment_api_contract import (
    EQUIPMENT_DEPRECATED_ADMIN_ROUTES,
)
from app.platform.identity.integration_gaps import IntegrationGaps
from app.platform.identity.menu_seed_data import SEED_MENUS
from app.platform.identity.page_lifecycle import load_ledger, page_lifecycle_errors
from app.platform.identity.page_route_catalog import load_reviewed_route_aliases
from app.platform.identity.quality_api_contract import QUALITY_REVIEWED_API_ROUTES
from app.platform.identity.rbac import REGISTRATION_TRACKER_API_PREFIXES
from app.platform.identity.safety_api_contract import (
    SAFETY_DECISION_ROUTES,
    SAFETY_SIGNATURE_ROUTES,
    safety_route_rules,
)

PAGE_PERMISSION_ORDER = ("access", "query", "operate")
PAGE_PERMISSION_SET = frozenset(PAGE_PERMISSION_ORDER)
PRODUCTION_OVERVIEW_VISIBLE_SECTIONS = frozenset(
    {"MC", "LN", "DR", "FA", "LV", "MV", "TY", "FL", "sales_plan"}
)
IPC_PHOTO_PAGE_KEY = "production:shift-log:shift-log-quality"
PAGE_VISIBLE_SECTIONS = {
    IPC_PHOTO_PAGE_KEY: PRODUCTION_OVERVIEW_VISIBLE_SECTIONS - {"sales_plan"},
    "production:overview": PRODUCTION_OVERVIEW_VISIBLE_SECTIONS,
    "production:plan:scheduling": PRODUCTION_OVERVIEW_VISIBLE_SECTIONS
    - {"FL", "sales_plan"},
    "production:anomalies": PRODUCTION_OVERVIEW_VISIBLE_SECTIONS - {"FL", "sales_plan"},
}
EQUIPMENT_WORKSHOP_SCOPE_PAGES = frozenset(
    {
        "equipment:summary",
        "equipment:inspection",
        "equipment:maintenance",
        "equipment:assets",
    }
)
PAGE_SCOPE_TYPES = frozenset(
    {
        "not_applicable",
        "department_tree",
        "departments",
        "all",
        "self",
        "production_fermentation",
        "production_extraction",
    }
)
FIRST_BATCH_MODULES = frozenset({"hr", "warehouse", "quality", "procurement"})
PENDING_SCOPE_MODULES = frozenset({"equipment", "energy", "safety", "research"})
# Preserve department scopes already accepted for grants on these pages.
LEGACY_DEPARTMENT_SCOPE_PAGES = frozenset(
    {
        "equipment:maintenance",
        "safety:risk-hazard:hazard-inspection:hazard-inspection-ledger",
        "safety:risk-hazard:hazard-inspection:hazard-reporting",
        "safety:emergency-accident:accident-ledger",
        "safety:training-check:safety-check",
    }
)
QUALITY_INSPECTION_GLOBAL_PAGES = (
    frozenset(
        f"quality:inspection:inspection-items:inspection-items-{suffix}"
        for suffix in ("inventory", "inbound", "outbound")
    )
    | frozenset(
        f"quality:inspection:inspection-instruments:inspection-instruments-{suffix}"
        for suffix in (
            "equipment",
            "maintenance",
            "repair",
            "contracts",
            "plans",
            "calibration",
            "cal-plan",
            "cal-external",
        )
    )
    | frozenset(
        f"quality:inspection:inspection-finished:inspection-finished-{suffix}"
        for suffix in (
            "mpa",
            "mvt",
            "lft",
            "dls",
            "lkms",
            "bbas",
            "formulations",
            "tryptophan",
            "water",
            "pf",
        )
    )
    | frozenset(
        {
            "quality:inspection:inspection-solid",
            "quality:inspection:inspection-liquid",
        }
    )
)
QUALITY_VALIDATION_GLOBAL_PAGES = frozenset(
    {
        "quality:validation:validation-plans",
        "quality:validation:equipment-qualification",
        "quality:validation:process-validation",
        "quality:validation:cleaning-validation",
        "quality:validation:other-validations",
        "quality:validation:qc-validation",
        "quality:validation:validation-ai-review",
    }
)
GLOBAL_RESOURCE_PAGES = (
    frozenset(
        {
            "warehouse:ai-analysis",
            "warehouse:warehouse-settings",
            "hr:employee-management:feishu-contacts",
            "hr:hr-settings:hr-settings-feishu",
            "hr:hr-settings:hr-settings-reminder",
            "hr:hr-settings:hr-settings-approval",
            "hr:hr-settings:hr-settings-dept-mapping",
            "hr:hr-settings:hr-settings-dept-scopes",
            "quality:complaints:complaint-ledger",
            "quality:deviations:deviation-records",
            "quality:deviations:deviation-investigations",
            "quality:deviations:deviation-history",
            "quality:deviations:deviation-workbench",
            "quality:oos-oot:oot-limits",
            "quality:oos-oot:product-departments",
            "quality:oos-oot:oos-ledger",
            "quality:oos-oot:oot-ledger",
            "quality:oos-oot:oos-oot-report-records",
            "quality:oos-oot:oos-oot-investigation-push",
            "quality:anomaly-report:anomaly-report-ledger",
            "quality:return-recalls:return-application",
            "quality:return-recalls:return-ledger",
        }
    )
    | QUALITY_INSPECTION_GLOBAL_PAGES
    | QUALITY_VALIDATION_GLOBAL_PAGES
)
QUALITY_PRODUCT_PAGES = tuple(
    f"quality:product-quality:product-quality-{code}"
    for code in ("mfn", "dljs", "lftt", "mftt", "yslkms", "bbas", "sas")
)
QUALITY_SUPPLIER_PAGE = "quality:suppliers:supplier-qualification"
QUALITY_SHARED_LEDGER_PAGES = frozenset((*QUALITY_PRODUCT_PAGES, QUALITY_SUPPLIER_PAGE))

# Reviewed aliases used by the warehouse material-page API, not URL inference.
WAREHOUSE_DEPARTMENT_DATA_PAGES = frozenset(
    "hardware-" + suffix
    for suffix in (
        "101-1-workshop",
        "101-2-workshop",
        "102-workshop",
        "103-workshop",
        "201-1-workshop",
        "201-2-workshop",
        "201-3-workshop",
        "202-workshop",
        "203-workshop",
        "203-3-workshop",
        "thermal-station",
        "power-department",
        "wastewater",
        "warehouse",
        "rd-center",
        "others",
    )
)
WAREHOUSE_MATERIAL_PAGE_ALIASES = {
    **{
        f"warehouse:materials:{alias}": alias
        for alias in (
            "raw-summary",
            "raw-detail",
            "raw-ledger",
            "packaging-summary",
            "packaging-detail",
            "packaging-ledger",
            "inbound-ledger",
            "liquid-raw-inbound",
            "liquid-sugar-inbound",
            "qualified-suppliers",
            "material-name-code-map",
        )
    },
    **{
        f"warehouse:hardware:hardware-{alias}": alias
        for alias in sorted(
            WAREHOUSE_DEPARTMENT_DATA_PAGES
            | {
                "hardware-summary",
                "hardware-electrical",
                "hardware-inbound-ledger",
                "hardware-outbound-ledger",
            }
        )
    },
    **{
        f"warehouse:product-inventory:{alias}": alias
        for alias in (
            "product-summary",
            "product-inbound-detail",
            "product-inbound-ledger",
            "product-outbound-ledger",
            "product-shipping",
        )
    },
    **{
        f"warehouse:product-inventory:product-details:{alias}": alias
        for alias in (
            "product-detail-l-phenylalanine",
            "product-detail-fumaric-acid",
            "product-detail-l-tryptophan",
            "product-detail-mevastatin",
            "product-detail-kitasamycin-hcl",
            "product-detail-doramectin",
            "product-detail-lovastatin",
            "product-detail-florfenicol-premix",
            "product-detail-demeclocycline-hcl",
            "product-detail-fenbendazole-powder",
        )
    },
}

MENU_MODULE_TO_BUSINESS_MODULE = {
    "purchasing": "procurement",
    "rd": "research",
    "admin": "administration",
}
BUSINESS_MODULE_TO_MENU_MODULE = {
    value: key for key, value in MENU_MODULE_TO_BUSINESS_MODULE.items()
}


@dataclass(frozen=True)
class SensitiveActionDefinition:
    key: str
    name: str
    category: str
    description: str


@dataclass(frozen=True)
class PageDefinition:
    page_key: str
    module_code: str
    page_name: str
    route_path: str
    supported_scope_types: tuple[str, ...]
    sensitive_actions: tuple[SensitiveActionDefinition, ...]


@dataclass(frozen=True)
class BooleanActionSelector:
    """A reviewed boolean request field selecting one of two decision grants."""

    field: str
    when_true: str
    when_false: str
    default: bool = True


@dataclass(frozen=True)
class EnumActionSelector:
    """An exact request value selecting a separately granted decision action."""

    field: str
    actions: tuple[tuple[str, str], ...]
    from_query: bool = False


@dataclass(frozen=True)
class PageApiBinding:
    """Reviewed exact route contract; never inferred from resource name or verb."""

    route_path: str
    method: str
    page_keys: tuple[str, ...]
    permission: str
    sensitive_action: str | None = None
    scope_adapter: str | None = None
    action_selector: BooleanActionSelector | EnumActionSelector | None = None


# Add entries only after the endpoint's list/detail/write scope adapter has
# been verified. Draft configuration is usable before these contracts exist;
# both publication and runtime enforcement fail closed for missing contracts.
PAGE_API_BINDINGS: tuple[PageApiBinding, ...] = ()


@dataclass(frozen=True)
class ToolPageBinding:
    module_code: str | None
    name: str
    summary: str
    page_keys: tuple[str, ...]
    sensitive_action: str | None


_tool_catalog_provider: Callable[[], list[ToolPageBinding]] | None = None
_api_catalog_provider: Callable[[], list[tuple[str, str]]] | None = None


def register_api_catalog_provider(
    provider: Callable[[], list[tuple[str, str]]],
) -> None:
    global _api_catalog_provider
    _api_catalog_provider = provider


def register_tool_catalog_provider(
    provider: Callable[[], list[ToolPageBinding]],
) -> None:
    """Agent registers its projection; platform does not import business code."""
    global _tool_catalog_provider
    _tool_catalog_provider = provider


def tool_page_bindings() -> list[ToolPageBinding] | None:
    return _tool_catalog_provider() if _tool_catalog_provider else None


def collect_http_route_catalog(
    routes: Sequence[BaseRoute], *, prefix: str = ""
) -> list[tuple[str, str]]:
    """Inspect mounted routes, including hidden routes and duplicates, not docs."""
    catalog: list[tuple[str, str]] = []
    for route in routes:
        if isinstance(route, Mount):
            path = prefix + route.path
            if route.routes:
                catalog.extend(collect_http_route_catalog(route.routes, prefix=path))
            else:
                # An opaque ASGI mount cannot be certified as a reviewed HTTP API.
                catalog.append(("MOUNT", path))
        elif isinstance(route, Route):
            catalog.extend(
                (method.upper(), prefix + route.path)
                for method in sorted(route.methods or {"*"})
            )
    return catalog


def _api_prefixes(module_code: str) -> tuple[str, ...]:
    if module_code == "registration":
        return (
            "/api/v1/registration",
            "/api/v1/dossier-writer",
            *REGISTRATION_TRACKER_API_PREFIXES,
        )
    return (f"/api/v1/{module_code}",)


@dataclass(frozen=True)
class ApiRouteCatalog:
    routes: tuple[tuple[str, str], ...] | None

    def for_module(self, module_code: str) -> list[tuple[str, str]] | None:
        if self.routes is None:
            return None
        prefixes = _api_prefixes(module_code)
        return sorted(
            (method, path)
            for method, path in self.routes
            if any(
                path == prefix or path.startswith(prefix + "/") for prefix in prefixes
            )
        )


def load_api_route_catalog() -> ApiRouteCatalog:
    return ApiRouteCatalog(
        tuple(_api_catalog_provider()) if _api_catalog_provider else None
    )


def api_route_catalog(module_code: str) -> list[tuple[str, str]] | None:
    return load_api_route_catalog().for_module(module_code)


def api_bindings_for_module(module_code: str) -> tuple[PageApiBinding, ...]:
    prefixes = _api_prefixes(module_code)
    return tuple(
        item
        for item in PAGE_API_BINDINGS
        if any(
            item.route_path == prefix or item.route_path.startswith(prefix + "/")
            for prefix in prefixes
        )
    )


def _api_binding_errors(binding: PageApiBinding) -> list[str]:
    errors: list[str] = []
    parts = binding.route_path.split("/")
    module_code = parts[3] if len(parts) >= 4 and parts[1:3] == ["api", "v1"] else None
    if (binding.method, binding.route_path) in SAFETY_SIGNATURE_ROUTES:
        errors.append("签名专用接口不能绑定后台页面")
    if (binding.method, binding.route_path) in EQUIPMENT_DEPRECATED_ADMIN_ROUTES:
        errors.append("管理员兼容接口不能绑定在用页面")
    if module_code == "dossier-writer":
        module_code = "registration"
        if binding.page_keys != ("registration:dossier-writer",):
            errors.append("申报资料接口必须绑定独立撰写页面")
    if any(
        binding.route_path == prefix or binding.route_path.startswith(prefix + "/")
        for prefix in REGISTRATION_TRACKER_API_PREFIXES
    ):
        module_code = "registration"
    if module_code not in PAGES_BY_MODULE:
        errors.append("业务模块未登记")
    if binding.method not in {
        "GET",
        "HEAD",
        "POST",
        "PUT",
        "PATCH",
        "DELETE",
        "OPTIONS",
    }:
        errors.append("请求类型未登记")
    if binding.permission not in PAGE_PERMISSION_SET:
        errors.append("页面主权限无效")
    if not binding.scope_adapter or not binding.scope_adapter.strip():
        errors.append("尚未完成数据范围适配")
    if not binding.page_keys or len(set(binding.page_keys)) != len(binding.page_keys):
        errors.append("关联页面为空或重复")
    actions = {binding.sensitive_action} if binding.sensitive_action else set()
    if binding.action_selector is not None:
        selector = binding.action_selector
        if isinstance(selector, EnumActionSelector):
            actions.update(action for _, action in selector.actions)
            values = [value for value, _ in selector.actions]
            if not values or len(values) != len(set(values)) or not all(values):
                errors.append("动态责任动作枚举配置无效")
        else:
            actions.update((selector.when_true, selector.when_false))
        if not selector.field or binding.sensitive_action is not None:
            errors.append("动态责任动作配置无效")
    if actions and binding.permission != "operate":
        errors.append("高风险业务动作必须要求操作权限")
    if binding.method in {"PUT", "PATCH", "DELETE"} and binding.permission != "operate":
        errors.append("业务写入必须要求操作权限")
    if binding.method == "DELETE" and binding.sensitive_action != "delete":
        errors.append("删除业务记录必须登记独立删除权限")
    for key in binding.page_keys:
        page = PAGES_BY_KEY.get(key)
        if page is None or page.module_code != module_code:
            errors.append("关联页面无效或不属于目标业务模块")
        elif not actions.issubset({action.key for action in page.sensitive_actions}):
            errors.append(f"高风险业务动作未登记：{page.page_name}")
    return list(dict.fromkeys(errors))


def api_binding_for_route(method: str, route_path: str) -> PageApiBinding | None:
    matches = [
        item
        for item in PAGE_API_BINDINGS
        if item.method == method.upper() and item.route_path == route_path
    ]
    # A duplicate is a broken security contract, not first-match-wins.
    return (
        matches[0]
        if len(matches) == 1 and not _api_binding_errors(matches[0])
        else None
    )


def page_api_catalog_issues(
    module_code: str, *, catalog: ApiRouteCatalog | None = None
) -> IntegrationGaps:
    gaps = IntegrationGaps()
    for page in PAGES_BY_MODULE.get(module_code, ()):
        label = f"{page.page_name}（{page.page_key}；{page.route_path}）"
        for error in page_lifecycle_errors(page):
            gaps.add("页面", page.page_key, label, error)
        bindings = [
            item
            for item in PAGE_API_BINDINGS
            if page.page_key in item.page_keys and item.permission != "access"
        ]
        if not bindings:
            gaps.add("页面", page.page_key, label, "页面尚未完成接口权限登记")
        elif any(not item.scope_adapter for item in bindings):
            gaps.add("页面", page.page_key, label, "页面尚未完成数据范围适配")
    actual_routes = (catalog or load_api_route_catalog()).for_module(module_code)
    if actual_routes is None:
        gaps.add("检查目录", "api", "实际业务接口目录", "目录尚未加载，无法完成检查")
    else:
        signature_routes = (
            SAFETY_SIGNATURE_ROUTES if module_code == "safety" else frozenset()
        )
        compatibility_routes = (
            EQUIPMENT_DEPRECATED_ADMIN_ROUTES
            if module_code == "equipment"
            else frozenset()
        )
        for (method, path), count in sorted(Counter(actual_routes).items()):
            target = f"{method} {path}"
            if (
                (method, path) not in signature_routes
                and (method, path) not in compatibility_routes
                and api_binding_for_route(method, path) is None
            ):
                gaps.add("接口", target, target, "业务接口未完成有效的页面权限登记")
            if count > 1:
                gaps.add(
                    "接口", target, target, "存在重复业务接口，无法确定唯一处理入口"
                )
        actual_route_set = set(actual_routes)
        for method, path in sorted(signature_routes - actual_route_set):
            target = f"{method} {path}"
            gaps.add("接口", target, target, "签名策略对应的接口已不存在")
        for method, path in sorted(compatibility_routes - actual_route_set):
            target = f"{method} {path}"
            gaps.add("接口", target, target, "管理员兼容策略对应的接口已不存在")
        for binding in api_bindings_for_module(module_code):
            if (binding.method, binding.route_path) not in actual_route_set:
                target = f"{binding.method} {binding.route_path}"
                gaps.add("接口", target, target, "接口策略对应的业务接口已不存在")
    for binding in api_bindings_for_module(module_code):
        target = f"{binding.method} {binding.route_path}"
        for error in _api_binding_errors(binding):
            gaps.add("接口", target, target, f"接口策略无效：{error}")
    return gaps


def page_api_catalog_gaps(module_code: str) -> list[str]:
    return page_api_catalog_issues(module_code).messages()


_ACTION_DEFINITIONS = {
    "approve": SensitiveActionDefinition(
        "approve", "批准业务申请", "decision", "执行批准、放行等人工责任判断"
    ),
    "reject": SensitiveActionDefinition(
        "reject", "驳回业务申请", "decision", "执行驳回、退回等人工责任判断"
    ),
    "delete": SensitiveActionDefinition(
        "delete", "删除或作废记录", "destructive", "删除、作废或撤销业务记录"
    ),
    "bulk_import": SensitiveActionDefinition(
        "bulk_import", "批量导入或覆盖", "bulk_change", "批量导入、覆盖或清空数据"
    ),
    "schedule-archive": SensitiveActionDefinition(
        "schedule-archive",
        "排产历史修正",
        "bulk_change",
        "以新排产文件修正今天之前的历史列，必须填写修正原因并记录审计",
    ),
    "sensitive_export": SensitiveActionDefinition(
        "sensitive_export", "导出敏感数据", "sensitive_export", "下载或批量导出业务数据"
    ),
    "sync_config": SensitiveActionDefinition(
        "sync_config",
        "同步或修改配置",
        "integration_admin",
        "同步外部数据或修改业务配置",
    ),
    "publish": SensitiveActionDefinition(
        "publish", "发布", "decision", "发布内容并使其正式生效"
    ),
    "permission_admin": SensitiveActionDefinition(
        "permission_admin",
        "管理用户权限",
        "permission_admin",
        "调整角色、用户权限或数据范围",
    ),
}


def normalize_permissions(values: Sequence[str]) -> tuple[str, ...]:
    selected = set(values)
    unknown = selected - PAGE_PERMISSION_SET
    if unknown:
        raise ValueError(f"未知页面权限: {', '.join(sorted(unknown))}")
    if "operate" in selected:
        selected.update({"query", "access"})
    elif "query" in selected:
        selected.add("access")
    return tuple(item for item in PAGE_PERMISSION_ORDER if item in selected)


_PAGE_OPERATION_ACTIONS = {
    "environment:monitoring": ("sync_config", "补录污染源监测数据"),
    "safety:ops-safety:work-permits": ("sync_config", "同步作业票台账"),
    "safety:emergency-accident:fire-equipment-inspection": (
        "sync_config",
        "同步消防器材或初始化回写表",
    ),
    "safety:governance:target-performance": (
        "bulk_import",
        "导入目标责任书或履职考核记录",
    ),
    "safety:ops-safety:work-certificates": ("bulk_import", "批量导入特种作业证件"),
    "safety:ops-safety:guardian-roster": ("bulk_import", "批量导入监护人名单"),
    "safety:emergency-accident:emergency-mgmt": ("bulk_import", "导入应急预案内容"),
    "safety:safety-commitment": ("publish", "发布安全承诺"),
    "warehouse:ai-analysis": ("publish", "创建分析配置并发布首版或发布新版提示词"),
}


def _sensitive_actions(
    page_key: str, route_path: str, page_name: str
) -> tuple[SensitiveActionDefinition, ...]:
    if page_key == "energy:ledger-overview":
        return ()
    text = f"{page_key} {route_path}".lower()
    keys: list[str] = []
    if page_key in QUALITY_SHARED_LEDGER_PAGES:
        keys.extend(["delete", "sync_config"])
    if page_key in WAREHOUSE_MATERIAL_PAGE_ALIASES:
        keys.extend(["delete", "sync_config"])
    if page_key == "hr:employee-management:profile":
        keys.append("sync_config")
    if "approval" in text or ":approval" in page_key:
        keys.extend(["approve", "reject"])
    if any(
        token in text
        for token in (
            "ledger",
            "record",
            "employee",
            "contract",
            "request",
            "document",
            "order",
        )
    ):
        keys.extend(["delete", "sensitive_export"])
    if any(
        token in text
        for token in ("import", "ledger", "employee", "training", "request")
    ):
        keys.append("bulk_import")
    if any(token in text for token in ("settings", "config", "feishu")):
        keys.append("sync_config")
    if any(
        token in text
        for token in (
            "system:roles",
            "system:user-roles",
            "system:dept-roles",
            "system:menus",
        )
    ):
        keys.append("permission_admin")
    if route_path == "/purchasing/invoice-recognition":
        keys.append("delete")
    if route_path == "/purchasing/supplier":
        keys.append("sensitive_export")
    # These pages expose migrated business workflows whose high-risk actions
    # cannot be inferred from the short menu label alone. Keep the reviewed
    # action set explicit so a new API binding cannot silently widen a page.
    explicit_actions = {
        "energy:reports": ("bulk_import", "sensitive_export"),
        # 应急处置卡：删除/撤销已发布的处置卡属于破坏性动作
        "safety:emergency-accident:emergency-card": ("delete",),
        # 安全承诺：删除滚动信息卡（承诺信息/重大危险源信息）属于破坏性动作
        "safety:safety-commitment": ("delete",),
        # 目标责任与绩效：删除年度目标/进度记录属于破坏性动作
        "safety:governance:target-performance": ("delete",),
        # 安全设施台账：删除设施台账属于破坏性动作
        "safety:site-mgmt:safety-facilities": ("delete",),
        # 危化品与 MSDS：删除化学品档案/存量记录属于破坏性动作
        "safety:site-mgmt:hazchem-msds": ("delete",),
        # 应急管理：删除预案/演练/物资属于破坏性动作
        "safety:emergency-accident:emergency-mgmt": ("delete",),
        # 职业健康：检测报告 PDF 批量导入、删除监测/体检/报告记录
        "safety:occupational-health-group:oh-monitor": (
            "bulk_import",
            "delete",
        ),
        # 安全操规台账：批量导入操规文档、删除台账/修订记录、导出标准化 PDF
        "safety:risk-hazard:regulation:regulation-list": (
            "bulk_import",
            "delete",
            "sensitive_export",
        ),
        # 标准化生成编辑器页共用操规 PDF 导出端点
        "safety:risk-hazard:regulation:regulation-generator": ("sensitive_export",),
        "safety:risk-hazard:hazard-inspection:hazard-inspection-ledger": (
            "approve",
            "reject",
        ),
        "safety:risk-hazard:hazard-inspection:hazard-reporting": ("sync_config",),
        # 8 大特殊作业票已迁飞书妙搭：平台只读台账，无写动作
        # 特种作业证件：删除证件及附件属于破坏性动作
        "safety:ops-safety:work-certificates": ("delete",),
        # 监护人名单：删除名单人员属于破坏性动作
        "safety:ops-safety:guardian-roster": ("delete",),
        "safety:ops-safety:daily-risk-report": ("approve", "reject", "delete"),
        "safety:ops-safety:special-ops-mgmt": (
            "approve",
            "reject",
            "delete",
            "sensitive_export",
        ),
        "safety:risk-hazard:risk-grading:hazard-identification": (
            "approve",
            "reject",
            "delete",
        ),
        "safety:emergency-accident:accident-ledger": ("approve",),
        "safety:training-check:safety-check": ("approve", "reject", "delete"),
        "safety:training-check:safety-training": ("delete",),
        "safety:training-check:contractor": ("approve", "reject"),
        "safety:system-config:ai-workflow": ("delete",),
        "safety:system-config:scheduled-tasks": ("delete",),
        "quality:documents": ("bulk_import",),
        # 安全知识库：飞书法规库全量同步入口（写入镜像数据）
        "safety:regulation-info:knowledge-base": ("sync_config", "delete"),
        "quality:inspection:inspection-instruments:inspection-instruments-equipment": (
            "bulk_import",
        ),
        (
            "quality:inspection:inspection-instruments:"
            "inspection-instruments-maintenance"
        ): ("sensitive_export",),
        "warehouse:warehouse-settings": ("delete",),
        "hr:departments": ("delete", "sync_config"),
        "hr:recruitment": ("delete", "sensitive_export", "sync_config"),
        "hr:onboarding": ("delete", "sensitive_export", "sync_config"),
        "hr:offboarding": ("delete", "sensitive_export", "sync_config"),
        "hr:position-transfer": (
            "approve",
            "reject",
            "delete",
            "sensitive_export",
            "sync_config",
        ),
        "hr:contracts:contracts-ledger": ("sync_config",),
        "hr:training:training-ledger": ("delete", "sync_config"),
        "hr:training:annual-plan": ("delete", "sensitive_export"),
        "hr:training:sign-in-sheet": ("delete", "sensitive_export", "sync_config"),
        "hr:training:trainer": ("delete", "sensitive_export", "sync_config"),
        "hr:training:position-training": (
            "delete",
            "bulk_import",
            "sensitive_export",
        ),
        "hr:training:plan-tracking": ("delete", "sensitive_export"),
        "hr:hr-settings:hr-settings-reminder": ("delete",),
        "hr:hr-settings:hr-settings-approval": ("delete",),
        "hr:hr-settings:hr-settings-dept-mapping": ("delete",),
        "hr:hr-settings:hr-settings-dept-scopes": ("delete",),
        "registration:authorization-letter": ("delete", "sensitive_export"),
        "registration:dossier-writer": ("delete", "sensitive_export", "sync_config"),
        "registration:fees:inspection-contacts": ("delete",),
        "registration:knowledge": ("delete", "sensitive_export"),
        "registration:regulation": ("sync_config",),
        "registration:registration-settings": ("delete",),
        # 行政管理：飞书设置页停用数据入口属于破坏性动作
        "admin:feishu-settings": ("delete",),
        # 印章/废旧物资/宿舍管理镜像台账导出属于敏感导出
        "admin:seals": ("sensitive_export",),
        "admin:scrap-materials": ("sensitive_export",),
        "admin:dormitory": ("sensitive_export",),
        # 公告通知：删除台账记录属于破坏性动作；公告内容/原文经专用
        # 端点绑定 operate 下发，普通查看权限拿不到内容
        "admin:notice": ("delete",),
        "production:overview": ("delete", "sync_config", "sensitive_export"),
        "production:insights": ("approve", "sensitive_export", "delete"),
        "production:anomalies": ("sensitive_export",),
        "production:plan:sales-plan": ("delete", "sync_config"),
        "production:plan:scheduling": (
            "delete",
            "bulk_import",
            "schedule-archive",
            "sensitive_export",
            "sync_config",
        ),
        "production:plan:auto-scheduling": ("sensitive_export", "delete"),
        "production:shift-log:shift-log-deviation": ("delete",),
        "production:shift-log:shift-log-quality": ("sync_config",),
        "production:shift-log:shift-log-summary": ("delete",),
        "production:shift-log:shift-log-handover": ("approve", "delete"),
        "production:label-verification": ("delete",),
        "production:pressure": (
            "approve",
            "reject",
            "delete",
            "bulk_import",
            "sensitive_export",
        ),
        "equipment:inspection": ("sync_config",),
        "equipment:maintenance": ("sensitive_export", "sync_config"),
        "equipment:summary": ("delete", "sensitive_export", "sync_config"),
        "equipment:assets": ("delete", "bulk_import", "sensitive_export"),
        "rd:ich-analysis": ("delete",),
        "rd:pilot-workflow": ("approve", "delete"),
        "rd:process-optimization": ("delete",),
        "rd:projects": ("delete",),
        "rd:route-development": ("delete",),
    }
    keys.extend(explicit_actions.get(page_key, ()))
    operation = _PAGE_OPERATION_ACTIONS.get(page_key)
    if operation:
        keys.append(operation[0])
    if page_key.startswith("quality:"):
        # Quality ledgers are backed by reviewed shared Feishu/local resource
        # routes. The concrete API matrix below still decides which action is
        # usable from each page; declaring these two actions here makes those
        # independently grantable instead of folding them into operate.
        keys.extend(("delete", "sync_config"))
        if page_key in {
            "quality:deviations:deviation-history",
            "quality:anomaly-report:anomaly-report-ledger",
            "quality:oos-oot:oot-limits",
        }:
            keys.append("bulk_import")
        if page_key in {
            "quality:anomaly-report:anomaly-report-ledger",
            "quality:oos-oot:oot-limits",
            "quality:validation:validation-ai-review",
        }:
            keys.append("sensitive_export")
        if page_key == "quality:capas:capa-ledger" or page_key in QUALITY_PRODUCT_PAGES:
            keys.append("approve")
    if page_key.startswith("registration:project:declaration-progress:"):
        keys.extend(["delete", "sensitive_export", "bulk_import"])
    if page_key.startswith("registration:certificate-management:"):
        keys.extend(["delete", "sensitive_export", "bulk_import"])
    if page_key.startswith("production:batches:"):
        # Workshop pages expose record deletion and the reviewed Feishu sync
        # settings button.  Internal stage routes resolve to the workshop
        # leaf, so both actions belong to that stable page identity.
        keys.extend(["delete", "sensitive_export", "sync_config"])
        if page_key == "production:batches:workshop-201-3":
            keys.extend(["approve", "reject", "bulk_import"])
    action_verbs = {
        "approve": "批准",
        "reject": "驳回",
        "delete": "删除或作废",
        "bulk_import": "批量导入或覆盖",
        "sensitive_export": "导出",
        "sync_config": "同步或配置",
        "permission_admin": "管理权限：",
    }
    employee_action_names = {
        "delete": "删除员工档案",
        "bulk_import": "批量导入员工档案",
        "sensitive_export": "导出员工敏感档案",
        "sync_config": "同步员工档案至飞书",
    }
    deviation_action_names = {
        "delete": "删除偏差记录",
        "bulk_import": "批量导入偏差记录",
        "sensitive_export": "导出偏差台账",
    }
    # 概览页的 delete 动作只对应批次产量记录删除与检修标注解除，
    # 用具体文案替代通用"删除或作废{页面名}"，避免误读为删除整个页面
    overview_action_names = {
        "delete": "删除产量记录 / 解除检修标注",
        "sync_config": "FL 批次同步设置（飞书月表）",
        "sensitive_export": "导出排产异常记录",
    }
    equipment_action_names = {
        "equipment:inspection": {"sync_config": "同步与配置巡检数据"},
        "equipment:maintenance": {
            "sensitive_export": "导出检修记录",
            "sync_config": "同步与配置检修数据",
        },
        "equipment:summary": {
            "delete": "恢复检修汇总默认设置",
            "sensitive_export": "导出检修汇总记录",
            "sync_config": "保存检修汇总默认设置",
        },
        "equipment:assets": {
            "delete": "删除设备或台账上传存档",
            "bulk_import": "批量导入设备台账",
            "sensitive_export": "导出设备码或下载台账存档",
        },
    }
    research_action_names = {
        "rd:ich-analysis": {"delete": "删除杂质识别记录"},
        "rd:pilot-workflow": {
            "approve": "确认中试工作流步骤",
            "delete": "删除中试工作流",
        },
        "rd:process-optimization": {"delete": "删除工艺优化记录"},
        "rd:projects": {"delete": "删除研发项目"},
        "rd:route-development": {"delete": "删除路线或实验记录"},
    }

    def _action_name(action_key: str) -> str:
        if (
            page_key.startswith("purchasing:contract-generation:")
            and action_key == "delete"
        ):
            return "撤回合同号群最近一条流水消息"
        if (
            page_key == "quality:deviations:deviation-workbench"
            and action_key == "sync_config"
        ):
            return "修改偏差调查报告提示词"
        if operation and action_key == operation[0]:
            return operation[1]
        if action_key == "schedule-archive":
            return _ACTION_DEFINITIONS[action_key].name
        if page_key == "hr:employee-management:profile":
            return employee_action_names[action_key]
        if page_key == "quality:deviations:deviation-ledger":
            return deviation_action_names.get(
                action_key, f"{action_verbs[action_key]}{page_name}"
            )
        if page_key == "production:overview":
            return overview_action_names.get(
                action_key, f"{action_verbs[action_key]}{page_name}"
            )
        if page_key == "production:insights" and action_key == "delete":
            return "删除自己的问数对话"
        if page_key == "production:insights" and action_key == "approve":
            return "复核生产经验入库"
        if page_key == "energy:settings" and action_key == "sync_config":
            return "管理飞书配置和消息发送"
        if page_key == "energy:reports" and action_key == "bulk_import":
            return "导入能源 Excel"
        if page_key in equipment_action_names:
            return equipment_action_names[page_key][action_key]
        if page_key in research_action_names:
            return research_action_names[page_key][action_key]
        return f"{action_verbs[action_key]}{page_name}"

    # Legacy name-based candidates must never reactivate a retired permission.
    # Missing entries still reach the independent lifecycle validation and fail.
    history = load_ledger()["pages"].get(page_key, {}).get("actions", {})
    return tuple(
        SensitiveActionDefinition(
            key=key,
            name=_action_name(key),
            category=_ACTION_DEFINITIONS[key].category,
            description=_ACTION_DEFINITIONS[key].description,
        )
        for key in dict.fromkeys(keys)
        if history.get(key, {}).get("status") != "retired"
    )


def _walk_pages(
    nodes: list[dict[str, object]],
    parent_key: str | None = None,
    ancestor_disabled: bool = False,
) -> list[PageDefinition]:
    definitions: list[PageDefinition] = []
    for node in nodes:
        raw_key = str(node["key"])
        page_key = f"{parent_key}:{raw_key}" if parent_key else raw_key
        route_path = str(node.get("path") or "")
        disabled = ancestor_disabled or bool(node.get("disabled"))
        menu_module = page_key.split(":", 1)[0]
        module_code = MENU_MODULE_TO_BUSINESS_MODULE.get(menu_module, menu_module)
        if route_path and not disabled and not node.get("children"):
            scopes: tuple[str, ...]
            if module_code in FIRST_BATCH_MODULES:
                scopes = ("department_tree", "departments", "all")
            elif module_code in PENDING_SCOPE_MODULES:
                scopes = ("not_applicable",)
            else:
                scopes = ("all",)
            if page_key in {
                "energy:ledger-overview",
                "energy:reports",
            }:
                # Energy is plant-wide data; department attribution is disabled.
                scopes = ("not_applicable",)
            if page_key == "energy:settings":
                scopes = ("not_applicable",)
            if page_key in {
                "environment:home",
                "environment:monitoring",
                "environment:hazards",
                "environment:inspections",
                "environment:settings",
            }:
                scopes = ("all",)
            if page_key in LEGACY_DEPARTMENT_SCOPE_PAGES or (
                page_key.startswith("equipment:workshop-")
                and raw_key.startswith(("maintenance-", "inspection-"))
            ):
                scopes = ("not_applicable", "department_tree", "departments", "all")
            if page_key == "production:overview":
                # The overview exposes fermentation and extraction data, not
                # department-owned rows.
                scopes = ("production_fermentation", "production_extraction", "all")
            if (
                page_key in QUALITY_SHARED_LEDGER_PAGES
                or page_key in GLOBAL_RESOURCE_PAGES
                or page_key == "quality:quality-settings"
            ):
                # These pages have no consistent department owner across their
                # bound APIs. Product and resource identities remain enforced.
                scopes = ("all",)
            if (
                module_code == "procurement"
                and route_path != "/purchasing/order"
                and not any(
                    route_path.startswith(prefix)
                    for prefix in ("/purchasing/request/", "/purchasing/approval/")
                )
            ):
                scopes = ("all",)
            if (
                page_key in WAREHOUSE_MATERIAL_PAGE_ALIASES
                and WAREHOUSE_MATERIAL_PAGE_ALIASES[page_key]
                not in WAREHOUSE_DEPARTMENT_DATA_PAGES
            ):
                scopes = ("all",)
            definitions.append(
                PageDefinition(
                    page_key=page_key,
                    module_code=module_code,
                    page_name=str(node["name"]),
                    route_path=route_path,
                    supported_scope_types=scopes,
                    sensitive_actions=_sensitive_actions(
                        page_key, route_path, str(node["name"])
                    ),
                )
            )
        children = node.get("children")
        if isinstance(children, list):
            definitions.extend(_walk_pages(children, page_key, disabled))
    return definitions


PAGE_DEFINITIONS = tuple(_walk_pages(SEED_MENUS))
PAGES_BY_KEY = {item.page_key: item for item in PAGE_DEFINITIONS}
PAGES_BY_MODULE: dict[str, tuple[PageDefinition, ...]] = {
    module_code: tuple(
        item for item in PAGE_DEFINITIONS if item.module_code == module_code
    )
    for module_code in {item.module_code for item in PAGE_DEFINITIONS}
}

# Existing warehouse menu rows created before the qualified child-key fix use
# ``warehouse:hardware:hardware-<suffix>``.  Keep the current qualified keys
# as the permission identity and accept only this reviewed, exact alias set;
# do not infer permission identities from arbitrary URL segments.
PAGE_KEY_ALIASES = {
    **{
        page_key.replace(
            "warehouse:hardware:hardware-hardware-",
            "warehouse:hardware:hardware-",
            1,
        ): page_key
        for page_key in WAREHOUSE_MATERIAL_PAGE_ALIASES
        if page_key.startswith("warehouse:hardware:hardware-hardware-")
    },
    **{
        page_key.replace(
            "warehouse:product-inventory:",
            "warehouse:product:",
            1,
        ): page_key
        for page_key in WAREHOUSE_MATERIAL_PAGE_ALIASES
        if page_key.startswith("warehouse:product-inventory:")
    },
}


def canonical_page_key(page_key: str) -> str:
    return PAGE_KEY_ALIASES.get(page_key, page_key)


# Explicit compatibility routes for module landing pages and migrated pages
# that are not leaf entries in the permission menu. These are reviewed
# aliases, not URL-segment inference; child leaf routes still resolve through
# the normal longest-route match below.
PAGE_ROUTE_ALIASES = {
    "/hr/employee-management": "hr:employee-management:profile",
    "/hr/contracts": "hr:contracts:contracts-ledger",
    "/hr/training": "hr:training:annual-plan",
    "/hr/settings/feishu": "hr:hr-settings:hr-settings-feishu",
    "/hr/new/profile": "hr:employee-management:profile",
    "/hr/new/onboarding": "hr:onboarding",
    "/hr/new/offboarding": "hr:offboarding",
    "/hr/new/departure": "hr:offboarding",
    "/hr/new/departments": "hr:departments",
    "/quality/deviations": "quality:deviations:deviation-ledger",
    "/quality/capas": "quality:capas:capa-ledger",
    "/quality/complaints": "quality:complaints:complaint-ledger",
    "/quality/inspection": (
        "quality:inspection:inspection-finished:inspection-finished-mpa"
    ),
    "/quality/inspection/items": (
        "quality:inspection:inspection-items:inspection-items-inventory"
    ),
    "/quality/inspection/instruments": (
        "quality:inspection:inspection-instruments:inspection-instruments-equipment"
    ),
    "/quality/inspection/finished": (
        "quality:inspection:inspection-finished:inspection-finished-mpa"
    ),
    "/quality/oos-oot": "quality:oos-oot:oos-ledger",
    "/quality/product-quality": "quality:product-quality:product-quality-mfn",
    "/quality/anomaly-report": "quality:anomaly-report:anomaly-report-ledger",
    "/quality/return-recalls": "quality:return-recalls:return-application",
    "/quality/suppliers": "quality:suppliers:supplier-qualification",
    "/quality/change": "quality:change:change-ledger",
    "/quality/validation": "quality:validation:validation-plans",
    "/warehouse/materials/dashboard": "warehouse:materials:raw-summary",
    "/warehouse/hardware/dashboard": "warehouse:hardware:hardware-hardware-summary",
    "/warehouse/product/dashboard": "warehouse:product-inventory:product-summary",
    "/registration/project": (
        "registration:project:project-ledger:international-associated-review"
    ),
    "/registration/project-ledger": (
        "registration:project:project-ledger:international-associated-review"
    ),
    "/registration/declaration-progress": (
        "registration:project:declaration-progress:international-planned-in-progress"
    ),
    "/registration/certificate-management": (
        "registration:certificate-management:international-registration"
    ),
    "/registration/fees": "registration:fees:fee-ledger",
}
REVIEWED_ROUTE_ALIASES = load_reviewed_route_aliases()


def _page_template_pattern(route: str) -> re.Pattern[str]:
    parts: list[str] = []
    for segment in route.strip("/").split("/"):
        if segment.startswith("[[...") and segment.endswith("]]"):
            parts.append("(?:/.*)?")
        elif segment.startswith("[...") and segment.endswith("]"):
            parts.append("/.+")
        elif segment.startswith("[") and segment.endswith("]"):
            parts.append("/[^/]+")
        else:
            parts.append("/" + re.escape(segment))
    return re.compile("".join(parts))


_REVIEWED_DYNAMIC_ROUTE_ALIASES = tuple(
    (_page_template_pattern(route), key)
    for route, key in REVIEWED_ROUTE_ALIASES.items()
    if "[" in route
)


# Discovery metadata for existing concrete-page renderers. This does not grant
# access. A new dynamic template must be reviewed even if its pattern happens
# to match an existing menu URL; broad catch-all pages must not pass by inference.
FRONTEND_CONCRETE_PAGE_TEMPLATES = frozenset(
    {
        "/purchasing/approval/[category]/[step]",
        "/purchasing/contract-generation/[category]",
        "/purchasing/request/[category]",
        "/quality/capas/[id]",
        "/quality/change/[id]",
        "/quality/deviations/[id]",
        "/quality/product-quality/[productCode]",
        "/registration/certificate-management/[sheetKey]",
        "/registration/declaration-progress/[sheetKey]",
        "/registration/project-ledger/[sheetKey]",
        "/registration/review/[sheetKey]",
        "/warehouse/hardware/[slug]",
    }
)


# These disabled screens contain only development placeholders. If enabled in
# the menu seed, each requires its own reviewed page and API policy.
_FRONTEND_RESEARCH_PLACEHOLDERS = frozenset(
    {
        "/rd/experiments",
        "/rd/process-validation",
        "/rd/project-initiation",
        "/rd/registration-filing",
        "/rd/reports",
    }
)


def frontend_page_catalog_issues(
    module_code: str, routes: Sequence[str]
) -> IntegrationGaps:
    """Audit exact pages, never certify a new child via parent URL inheritance."""
    gaps = IntegrationGaps()
    root = BUSINESS_MODULE_TO_MENU_MODULE.get(module_code, module_code)
    prefixes = {f"/{root}", f"/{module_code}"}
    pages = PAGES_BY_MODULE.get(module_code, ())
    page_keys = {page.page_key for page in pages}
    exact_routes = {page.route_path for page in pages}
    # Module home pages may only assemble navigation. Leaf permission pages and
    # reviewed compatibility routes still retain their independent identities.
    navigation_roots = {
        str(node.get("path")) for node in SEED_MENUS if node.get("children")
    }
    research_placeholders = {
        str(child.get("path"))
        for node in SEED_MENUS
        if node["key"] == "rd"
        for child in node.get("children") or ()
        if child.get("disabled")
        and child.get("path") in _FRONTEND_RESEARCH_PLACEHOLDERS
    }
    reviewed_static_routes = exact_routes | navigation_roots | research_placeholders
    for route in sorted(set(routes)):
        if not any(
            route == prefix or route.startswith(prefix + "/") for prefix in prefixes
        ):
            continue
        alias_key = REVIEWED_ROUTE_ALIASES.get(route) or PAGE_ROUTE_ALIASES.get(route)
        if route in reviewed_static_routes:
            continue
        if alias_key in page_keys:
            continue
        # A dynamic Next.js route can implement multiple explicitly registered
        # concrete pages (for example purchasing request categories).
        if route in FRONTEND_CONCRETE_PAGE_TEMPLATES:
            pattern = _page_template_pattern(route)
            if any(pattern.fullmatch(path) for path in exact_routes) or any(
                key in page_keys and pattern.fullmatch(path)
                for path, key in REVIEWED_ROUTE_ALIASES.items()
                if "[" not in path
            ):
                continue
        gaps.add("页面", f"route:{route}", route, "前端页面尚未完成精确权限路由登记")
    return gaps


def _purchase_request_bindings() -> tuple[PageApiBinding, ...]:
    request_pages = tuple(
        page.page_key
        for page in PAGES_BY_MODULE["procurement"]
        if page.route_path.startswith("/purchasing/request/")
    )
    approval_pages = tuple(
        page.page_key
        for page in PAGES_BY_MODULE["procurement"]
        if page.route_path.startswith("/purchasing/approval/")
    )
    base = "/api/v1/procurement/purchase-requests"
    return tuple(
        PageApiBinding(
            route_path=base + suffix,
            method=method,
            page_keys=pages,
            permission=permission,
            sensitive_action=action,
            scope_adapter="procurement.purchase_request_department",
        )
        for method, suffix, pages, permission, action in (
            ("GET", "", request_pages + approval_pages, "query", None),
            ("GET", "/{request_id}", request_pages + approval_pages, "query", None),
            ("POST", "", request_pages, "operate", None),
            ("PUT", "/{request_id}", request_pages, "operate", None),
            ("DELETE", "/{request_id}", request_pages, "operate", "delete"),
            ("POST", "/import", request_pages, "operate", "bulk_import"),
            ("POST", "/{request_id}/submit", request_pages, "operate", None),
            ("POST", "/{request_id}/approve", approval_pages, "operate", "approve"),
            ("POST", "/{request_id}/reject", approval_pages, "operate", "reject"),
        )
    )


PAGE_API_BINDINGS = _purchase_request_bindings() + tuple(
    PageApiBinding(
        route_path="/api/v1/procurement/purchase-orders" + suffix,
        method="GET",
        page_keys=("purchasing:order",),
        permission=permission,
        sensitive_action=action,
        scope_adapter="procurement.purchase_request_department",
    )
    for suffix, permission, action in (
        ("", "query", None),
        ("/export", "operate", "sensitive_export"),
    )
    if "purchasing:order" in PAGES_BY_KEY
)

PAGE_API_BINDINGS += tuple(
    PageApiBinding(
        route_path="/api/v1/warehouse/material-pages/{page_key}" + suffix,
        method=method,
        page_keys=tuple(WAREHOUSE_MATERIAL_PAGE_ALIASES),
        permission=permission,
        sensitive_action=action,
        scope_adapter="warehouse.material_page_department",
    )
    for method, suffix, permission, action in (
        ("GET", "", "query", None),
        ("GET", "/records/{record_id}", "query", None),
        ("GET", "/form-links", "query", None),
        ("PUT", "/records/{record_id}", "operate", None),
        ("DELETE", "/records/{record_id}", "operate", "delete"),
    )
)

# 仓储首页快捷表单卡：读取已配置表单链接的页面映射。
# 首页自身不是注册业务页（Referer 派生不出页面 key），由前端显式携带
# inbound-ledger 的页面上下文（快捷卡全部是这些台账的入口）。
PAGE_API_BINDINGS += (
    PageApiBinding(
        route_path="/api/v1/warehouse/home-quick-form-links",
        method="GET",
        page_keys=(
            "warehouse:materials:inbound-ledger",
            "warehouse:materials:raw-ledger",
            "warehouse:materials:packaging-ledger",
            "warehouse:materials:liquid-raw-inbound",
            "warehouse:materials:liquid-sugar-inbound",
            "warehouse:product-inventory:product-inbound-ledger",
            "warehouse:product-inventory:product-outbound-ledger",
        ),
        permission="query",
        sensitive_action=None,
        scope_adapter="warehouse.material_page_department",
    ),
)

PAGE_API_BINDINGS += tuple(
    PageApiBinding(
        route_path="/api/v1/hr/employees" + suffix,
        method=method,
        page_keys=("hr:employee-management:profile",)
        + (("hr:training:sign-in-sheet",) if method == "GET" else ())
        + (("hr:offboarding",) if method == "GET" and not suffix else ()),
        permission=permission,
        sensitive_action=action,
        scope_adapter="hr.employee_department",
    )
    for method, suffix, permission, action in (
        ("GET", "", "query", None),
        ("GET", "/stats", "query", None),
        ("GET", "/by-number/{employee_number}", "query", None),
        ("GET", "/{employee_id}", "query", None),
        ("POST", "", "operate", None),
        ("PUT", "/{employee_id}", "operate", None),
        ("DELETE", "/{employee_id}", "operate", "delete"),
        ("POST", "/{employee_id}/sync-to-feishu", "operate", "sync_config"),
    )
)


def _procurement_resource_bindings() -> tuple[PageApiBinding, ...]:
    requests = tuple(
        page.page_key
        for page in PAGES_BY_MODULE["procurement"]
        if page.route_path.startswith("/purchasing/request/")
    )
    contracts = tuple(
        page.page_key
        for page in PAGES_BY_MODULE["procurement"]
        if page.route_path.startswith("/purchasing/contract-generation/")
    )
    supplier = ("purchasing:supplier",)
    invoice = ("purchasing:invoice-recognition",)
    settings = ("purchasing:settings",)
    summary = ("purchasing:contract-summary",)
    rules = (
        (
            "GET",
            "/",
            tuple(page.page_key for page in PAGES_BY_MODULE["procurement"]),
            "access",
            None,
        ),
        ("GET", "/material-source-config", settings, "query", None),
        ("PUT", "/material-source-config", settings, "operate", "sync_config"),
        ("POST", "/material-source-config/test", settings, "operate", "sync_config"),
        ("POST", "/material-source-config/sync", settings, "operate", "sync_config"),
        ("GET", "/contract-ledger-config", settings, "query", None),
        ("PUT", "/contract-ledger-config", settings, "operate", "sync_config"),
        (
            "POST",
            "/contract-ledger-config/test",
            settings,
            "operate",
            "sync_config",
        ),
        (
            "POST",
            "/contract-ledger-config/sync",
            settings,
            "operate",
            "sync_config",
        ),
        ("GET", "/contract-ledger", summary, "query", None),
        ("POST", "/contract-ledger", summary, "operate", None),
        ("DELETE", "/contract-ledger/{row_id}", summary, "operate", "delete"),
        (
            "POST",
            "/material-prices/history-import/preview",
            settings,
            "operate",
            None,
        ),
        (
            "POST",
            "/material-prices/history-import",
            settings,
            "operate",
            "sync_config",
        ),
        (
            "POST",
            "/material-prices/plan-review/preview",
            ("purchasing:material-price",),
            "operate",
            None,
        ),
        (
            "POST",
            "/material-prices/plan-review/download",
            ("purchasing:material-price",),
            "operate",
            None,
        ),
        ("GET", "/material-catalog", ("purchasing:material-library",), "query", None),
        (
            "GET",
            "/material-prices",
            ("purchasing:material-price",),
            "query",
            None,
        ),
        (
            "GET",
            "/material-prices/{material_code}",
            ("purchasing:material-price",),
            "query",
            None,
        ),
        (
            "POST",
            "/material-prices/fill/preview",
            ("purchasing:material-price",),
            "operate",
            None,
        ),
        (
            "POST",
            "/material-prices/fill",
            ("purchasing:material-price",),
            "operate",
            None,
        ),
        (
            "POST",
            "/material-prices/fill-review",
            ("purchasing:material-price",),
            "operate",
            None,
        ),
        (
            "POST",
            "/hardware-plan/check",
            ("purchasing:material-price",),
            "query",
            None,
        ),
        (
            "POST",
            "/hardware-plan/result",
            ("purchasing:material-price",),
            "query",
            None,
        ),
        ("GET", "/material-options", requests, "query", None),
        ("GET", "/suppliers", supplier + contracts, "query", None),
        ("POST", "/suppliers/import", settings, "operate", "sync_config"),
        ("PUT", "/suppliers/{supplier_id}", supplier, "operate", None),
        ("POST", "/invoices/recognize", invoice, "operate", None),
        ("GET", "/invoices/recognition-records", invoice, "query", None),
        (
            "DELETE",
            "/invoices/recognition-records/{record_id}",
            invoice,
            "operate",
            "delete",
        ),
        (
            "POST",
            "/invoices/recognition-records/batch-delete",
            invoice,
            "operate",
            "delete",
        ),
        ("GET", "/contracts", contracts + summary, "query", None),
        ("GET", "/contracts/templates/{category}", contracts, "query", None),
        ("GET", "/contract-templates", settings, "query", None),
        ("POST", "/contract-templates/{category}", settings, "operate", "sync_config"),
        (
            "GET",
            "/contract-templates/{category}/layout",
            settings + contracts,
            "query",
            None,
        ),
        (
            "GET",
            "/contract-templates/{category}/file",
            settings + contracts,
            "query",
            None,
        ),
        ("POST", "/contracts/extract", contracts, "operate", None),
        ("POST", "/contracts/generate", contracts, "operate", None),
        ("POST", "/contracts/group-message/recall", contracts, "operate", "delete"),
        ("GET", "/contracts/{contract_id}", contracts + summary, "query", None),
        (
            "GET",
            "/contracts/{contract_id}/file",
            contracts + summary,
            "operate",
            "sensitive_export",
        ),
    )
    return tuple(
        PageApiBinding(
            route_path="/api/v1/procurement" + path,
            method=method,
            page_keys=pages,
            permission=permission,
            sensitive_action=action,
            scope_adapter="procurement.contract_category"
            if path == "/contracts" or path.startswith("/contracts/")
            else "not_applicable",
        )
        for method, path, pages, permission, action in rules
    )


PAGE_API_BINDINGS += _procurement_resource_bindings()

PAGE_API_BINDINGS += tuple(
    PageApiBinding(
        route_path="/api/v1/quality" + suffix,
        method=method,
        page_keys=("quality:documents",),
        permission=permission,
        sensitive_action=action,
        scope_adapter="quality.document_department",
    )
    for method, suffix, permission, action in (
        ("GET", "/document-departments", "query", None),
        ("POST", "/document-departments", "operate", None),
        ("PUT", "/document-departments/{department_id}", "operate", None),
        ("DELETE", "/document-departments/{department_id}", "operate", "delete"),
        ("GET", "/document-entries/lookup-latest", "query", None),
        ("POST", "/document-entries/resolve-content", "query", None),
        ("GET", "/document-entries", "query", None),
        ("POST", "/document-entries", "operate", None),
        ("PUT", "/document-entries/{entry_id}", "operate", None),
        ("DELETE", "/document-entries/{entry_id}", "operate", "delete"),
        ("POST", "/document-catalog/import", "operate", "bulk_import"),
        ("GET", "/document-catalog/export", "operate", "sensitive_export"),
        ("POST", "/document-catalog/attachments/import", "operate", "bulk_import"),
        ("POST", "/document-entries/attachments/auto-bind", "operate", None),
        ("POST", "/document-entries/{entry_id}/attachments", "operate", None),
        (
            "DELETE",
            "/document-entries/{entry_id}/attachments/{storage_key:path}",
            "operate",
            "delete",
        ),
        (
            "GET",
            "/document-entries/{entry_id}/attachments/{storage_key:path}/content",
            "query",
            None,
        ),
    )
)


PAGE_API_BINDINGS += tuple(
    PageApiBinding(
        route_path="/api/v1/quality/deviations" + suffix,
        method=method,
        page_keys=("quality:deviations:deviation-ledger",),
        permission=permission,
        sensitive_action=action,
        scope_adapter="quality.deviation_department",
    )
    for method, suffix, permission, action in (
        ("GET", "", "query", None),
        ("GET", "/{deviation_id}", "query", None),
        ("GET", "/{deviation_id}/related-capas", "query", None),
        ("GET", "/export", "operate", "sensitive_export"),
        ("POST", "", "operate", None),
        ("PUT", "/{deviation_id}", "operate", None),
        ("DELETE", "/{deviation_id}", "operate", "delete"),
        ("POST", "/batch-delete", "operate", "delete"),
        ("GET", "/reporter-options", "query", None),
    )
)


def _module_api_bindings(
    module_code: str,
    rules: Sequence[tuple[str, str, tuple[str, ...], str, str | None, str]],
) -> tuple[PageApiBinding, ...]:
    """Build bindings from an explicitly reviewed method/path matrix.

    The route path and page set are intentionally supplied together by each
    module below. This helper only applies the common API prefix; it does not
    infer page ownership from a URL segment or an HTTP verb.
    """

    return tuple(
        PageApiBinding(
            route_path=f"/api/v1/{module_code}{path}",
            method=method,
            page_keys=page_keys,
            permission=permission,
            sensitive_action=sensitive_action,
            scope_adapter=scope_adapter,
        )
        for (
            method,
            path,
            page_keys,
            permission,
            sensitive_action,
            scope_adapter,
        ) in rules
    )


def _quality_shared_ledger_bindings() -> tuple[PageApiBinding, ...]:
    rules = [
        (
            method,
            path,
            QUALITY_PRODUCT_PAGES,
            permission,
            action,
            "quality.product_code",
        )
        for method, path, permission, action in (
            ("GET", "/product-quality-standards", "query", None),
            ("GET", "/product-quality-standards/{product_code}", "query", None),
            (
                "GET",
                "/product-quality-standards/{product_code}/{record_id}",
                "query",
                None,
            ),
            ("POST", "/product-quality-standards/{product_code}", "operate", None),
            (
                "PUT",
                "/product-quality-standards/{product_code}/{record_id}",
                "operate",
                None,
            ),
            (
                "DELETE",
                "/product-quality-standards/{product_code}/{record_id}",
                "operate",
                "delete",
            ),
            (
                "POST",
                "/product-quality-standards/{product_code}/pull",
                "operate",
                "sync_config",
            ),
        )
    ]
    rules.extend(
        (method, path, (QUALITY_SUPPLIER_PAGE,), permission, action, "not_applicable")
        for method, path, permission, action in (
            ("GET", "/supplier-qualification", "query", None),
            ("POST", "/supplier-qualification", "operate", None),
            ("PUT", "/supplier-qualification/{record_id}", "operate", None),
            ("DELETE", "/supplier-qualification/{record_id}", "operate", "delete"),
            ("POST", "/supplier-qualification/pull", "operate", "sync_config"),
            ("GET", "/statistics/suppliers", "query", None),
            ("GET", "/suppliers", "query", None),
            ("POST", "/suppliers", "operate", None),
            ("GET", "/suppliers/{supplier_id}", "query", None),
            ("PUT", "/suppliers/{supplier_id}", "operate", None),
            ("DELETE", "/suppliers/{supplier_id}", "operate", "delete"),
            (
                "POST",
                "/suppliers/{supplier_id}/sync-to-feishu",
                "operate",
                "sync_config",
            ),
            ("GET", "/suppliers/{supplier_id}/qualifications", "query", None),
            ("POST", "/suppliers/{supplier_id}/qualifications", "operate", None),
            ("PUT", "/supplier-qualifications/{qualification_id}", "operate", None),
            (
                "DELETE",
                "/supplier-qualifications/{qualification_id}",
                "operate",
                "delete",
            ),
            (
                "POST",
                "/supplier-qualifications/{qualification_id}/sync-to-feishu",
                "operate",
                "sync_config",
            ),
        )
    )
    return _module_api_bindings("quality", rules)


# ── 安全模块：飞书设置与知识库同步 ──
# 设置页持有应用凭证与多维绑定，写入/连接测试要求 operate + sync_config
# （对齐质量模块 feishu-settings 的页面级敏感动作）；同步入口挂在知识库页。
# 附件 content/preview 由浏览器直接打开（无页面上下文头），保持模块级校验不绑定。
PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        (
            "GET",
            "/feishu-settings/app",
            ("safety:system-config:safety-feishu-settings",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/feishu-settings/app",
            ("safety:system-config:safety-feishu-settings",),
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "POST",
            "/feishu-settings/app/test",
            ("safety:system-config:safety-feishu-settings",),
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "POST",
            "/feishu-settings/hazard-due-notify/test",
            ("safety:system-config:safety-feishu-settings",),
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "POST",
            "/feishu-settings/fire-expiry-notify/test",
            ("safety:system-config:safety-feishu-settings",),
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "POST",
            "/knowledge-articles/feishu/sync",
            ("safety:regulation-info:knowledge-base",),
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "POST",
            "/knowledge-articles/radar/run",
            ("safety:regulation-info:knowledge-base",),
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "POST",
            "/knowledge-articles/radar/notify/test",
            ("safety:system-config:safety-feishu-settings",),
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "GET",
            "/knowledge-articles/radar/runs",
            ("safety:regulation-info:knowledge-base",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/knowledge-articles/radar/runs/{run_id}",
            ("safety:regulation-info:knowledge-base",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/knowledge-articles/{article_id}/attachments",
            ("safety:regulation-info:knowledge-base",),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/knowledge-articles/{article_id}/attachments/{token}",
            ("safety:regulation-info:knowledge-base",),
            "operate",
            "delete",
            "not_applicable",
        ),
    ],
)


# 作业安全镜像页：页面 ↔ 飞书多维表格（与 app/modules/safety/page_tables.py
# 注册表一致）。数据接口按请求的页面上下文放行，绑定维护归「安全飞书设置」页。
SAFETY_PAGE_TABLE_PAGES = (
    "safety:ops-safety:daily-risk-report",
    "safety:ops-safety:special-danger-work",
    "safety:ops-safety:risk-work-registration",
    "safety:ops-safety:feeding-inspection",
    "safety:ops-safety:hazchem-unloading-inspection",
    "safety:site-mgmt:hazchem-msds",
    "safety:ops-safety:centrifuge-discharge-inspection",
    "safety:risk-hazard:hazard-inspection:hazard-duty",
    "safety:risk-hazard:hazard-inspection:hazard-quick-report",
    "safety:emergency-accident:fire-equipment-inspection",
    "safety:risk-hazard:ehs-change:ehs-change-review",
    "safety:risk-hazard:ehs-change:ehs-change-acceptance",
)

PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        # 页面 ↔ 飞书多维表格绑定：归「安全飞书设置」页维护（路径里的
        # {page_key} 指被配置的镜像页，不是调用者所在页面）。
        (
            "GET",
            "/page-feishu-configs",
            ("safety:system-config:safety-feishu-settings",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/page-feishu-configs/{page_key}",
            ("safety:system-config:safety-feishu-settings",),
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "POST",
            "/page-feishu-configs/{page_key}/test",
            ("safety:system-config:safety-feishu-settings",),
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "POST",
            "/page-feishu-configs/{page_key}/sync",
            ("safety:system-config:safety-feishu-settings",),
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "POST",
            "/page-feishu-configs/resolve",
            ("safety:system-config:safety-feishu-settings",),
            "operate",
            "sync_config",
            "not_applicable",
        ),
        # 镜像页数据：读记录/统计/子表页签，可改记录、可上传附件（回写飞书）。
        (
            "GET",
            "/page-tables/{page_key}/tabs",
            SAFETY_PAGE_TABLE_PAGES,
            "query",
            None,
            "not_applicable",
        ),
        # 安全总览驾驶舱：未关闭隐患明细（数据源为 24小时值班隐患 /
        # 隐患台账两张镜像表，请求携带对应页面键）
        (
            "GET",
            "/open-hazard-details",
            (
                "safety:risk-hazard:hazard-inspection:hazard-duty",
                "safety:risk-hazard:hazard-inspection:hazard-quick-report",
            ),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/page-tables/{page_key}/records",
            SAFETY_PAGE_TABLE_PAGES,
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/page-tables/{page_key}/stats",
            SAFETY_PAGE_TABLE_PAGES,
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/page-tables/{page_key}/values",
            SAFETY_PAGE_TABLE_PAGES,
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/page-tables/{page_key}/records",
            SAFETY_PAGE_TABLE_PAGES,
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/page-tables/{page_key}/records/{record_id}",
            SAFETY_PAGE_TABLE_PAGES,
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/page-tables/{page_key}/records/{record_id}/attachments/{field_name}",
            SAFETY_PAGE_TABLE_PAGES,
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/page-tables/{page_key}/records/{record_id}/attachments/{field_name}/{file_token}/content",
            SAFETY_PAGE_TABLE_PAGES,
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/page-tables/{page_key}/records/{record_id}/attachments/{field_name}/{file_token}/thumbnail",
            SAFETY_PAGE_TABLE_PAGES,
            "query",
            None,
            "not_applicable",
        ),
    ],
)

# 灭火器/消防栓点检页：台账/统计/检查卡/详情/记录读，提交点检与立即同步
# 归操作权限（页面键不含敏感动作关键词，绑定动作必须为空集）。
PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        (
            "GET",
            "/fire-equipment",
            ("safety:emergency-accident:fire-equipment-inspection",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/fire-equipment/stats",
            ("safety:emergency-accident:fire-equipment-inspection",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/fire-equipment/dashboard",
            ("safety:emergency-accident:fire-equipment-inspection",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/fire-equipment/checklist",
            ("safety:emergency-accident:fire-equipment-inspection",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/fire-equipment/{equipment_id}",
            ("safety:emergency-accident:fire-equipment-inspection",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/fire-inspection-records",
            ("safety:emergency-accident:fire-equipment-inspection",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/fire-equipment/{equipment_id}/inspections",
            ("safety:emergency-accident:fire-equipment-inspection",),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/fire-equipment/writeback-table/init",
            ("safety:emergency-accident:fire-equipment-inspection",),
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "POST",
            "/fire-equipment/sync",
            ("safety:emergency-accident:fire-equipment-inspection",),
            "operate",
            "sync_config",
            "not_applicable",
        ),
    ],
)

# 应急处置卡页：车间/岗位事故现场处置卡的检索与维护（种子数据来自各车间
# 应急资料）。读接口随页面查询权限放行，新增/编辑归操作权限，删除是
# 已登记的独立破坏性动作。
PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        (
            "GET",
            "/emergency-cards",
            ("safety:emergency-accident:emergency-card",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-cards/stats",
            ("safety:emergency-accident:emergency-card",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-cards/{card_id}",
            ("safety:emergency-accident:emergency-card",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/emergency-cards",
            ("safety:emergency-accident:emergency-card",),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/emergency-cards/{card_id}",
            ("safety:emergency-accident:emergency-card",),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/emergency-cards/{card_id}",
            ("safety:emergency-accident:emergency-card",),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "POST",
            "/emergency-cards/{card_id}/ai-review",
            ("safety:emergency-accident:emergency-card",),
            "operate",
            None,
            "not_applicable",
        ),
    ],
)

# 安全总览页（/safety 首页驾驶舱）：厂区平面图当日风险落点、超储物料与
# 近 7 日统计的只读聚合。
_SAFETY_OVERVIEW_PAGE = "safety:overview"
PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        (
            "GET",
            "/dashboard/overview",
            (_SAFETY_OVERVIEW_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
    ],
)

# 目标责任与绩效页：年度安全目标台账与考核期进度记录。读接口随页面查询
# 权限放行，新增/编辑/进度录入归操作权限，删除目标或进度记录是已登记的
# 独立破坏性动作。
_TARGET_PERFORMANCE_PAGE = "safety:governance:target-performance"
PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        (
            "GET",
            "/safety-targets",
            (_TARGET_PERFORMANCE_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-targets/stats",
            (_TARGET_PERFORMANCE_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-targets/{target_id}",
            (_TARGET_PERFORMANCE_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/safety-targets",
            (_TARGET_PERFORMANCE_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/safety-targets/{target_id}",
            (_TARGET_PERFORMANCE_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/safety-targets/{target_id}",
            (_TARGET_PERFORMANCE_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "PUT",
            "/safety-targets/{target_id}/records/{period}",
            (_TARGET_PERFORMANCE_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/safety-targets/{target_id}/records/{period}",
            (_TARGET_PERFORMANCE_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        # 责任书签订台账：读接口随页面查询权限放行，维护与签订登记归
        # 操作权限，删除责任书记录是已登记的独立破坏性动作。
        (
            "GET",
            "/safety-target-agreements",
            (_TARGET_PERFORMANCE_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-target-agreements/stats",
            (_TARGET_PERFORMANCE_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/safety-target-agreements",
            (_TARGET_PERFORMANCE_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/safety-target-agreements/{agreement_id}",
            (_TARGET_PERFORMANCE_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/safety-target-agreements/{agreement_id}",
            (_TARGET_PERFORMANCE_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        # 责任书签订登记批量导入：模板下载随查询权限放行，导入落库归操作权限。
        (
            "GET",
            "/safety-target-agreements/import-template",
            (_TARGET_PERFORMANCE_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/safety-target-agreements/import",
            (_TARGET_PERFORMANCE_PAGE,),
            "operate",
            "bulk_import",
            "not_applicable",
        ),
        # 责任制季度考核：模板匹配为只读种子查询；评分明细随考核记录
        # 维护归操作权限，删除考核记录是已登记的独立破坏性动作。
        (
            "GET",
            "/safety-duty-assessments/template",
            (_TARGET_PERFORMANCE_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-duty-assessments",
            (_TARGET_PERFORMANCE_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-duty-assessments/stats",
            (_TARGET_PERFORMANCE_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/safety-duty-assessments",
            (_TARGET_PERFORMANCE_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        # 季度考核批量导入：模板下载随查询权限放行，导入落库归操作权限。
        (
            "GET",
            "/safety-duty-assessments/import-template",
            (_TARGET_PERFORMANCE_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/safety-duty-assessments/import",
            (_TARGET_PERFORMANCE_PAGE,),
            "operate",
            "bulk_import",
            "not_applicable",
        ),
        (
            "GET",
            "/safety-duty-assessments/{assessment_id}",
            (_TARGET_PERFORMANCE_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/safety-duty-assessments/{assessment_id}",
            (_TARGET_PERFORMANCE_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/safety-duty-assessments/{assessment_id}",
            (_TARGET_PERFORMANCE_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
    ],
)

# 安全设施台账页：洗眼器/气体检测仪/防护设施等台账与点检。读接口随页面
# 查询权限放行，维护与点检提交归操作权限，删除设施是已登记的破坏性动作。
_SAFETY_FACILITIES_PAGE = "safety:site-mgmt:safety-facilities"
PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        (
            "GET",
            "/safety-facilities",
            (_SAFETY_FACILITIES_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-facilities/stats",
            (_SAFETY_FACILITIES_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-facilities/checklist",
            (_SAFETY_FACILITIES_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-facilities/{facility_id}",
            (_SAFETY_FACILITIES_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-facilities/{facility_id}/inspections",
            (_SAFETY_FACILITIES_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-facility-inspections",
            (_SAFETY_FACILITIES_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/safety-facilities",
            (_SAFETY_FACILITIES_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/safety-facilities/{facility_id}",
            (_SAFETY_FACILITIES_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/safety-facilities/{facility_id}",
            (_SAFETY_FACILITIES_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "POST",
            "/safety-facilities/{facility_id}/inspections",
            (_SAFETY_FACILITIES_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
    ],
)

# 危化品与 MSDS 页：化学品档案（含 MSDS 上传/下载）与车间存量（超储预警）。
# 读接口随页面查询权限放行，维护归操作权限，删除档案/存量是已登记的
# 破坏性动作。
_HAZCHEM_PAGE = "safety:site-mgmt:hazchem-msds"
PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        (
            "GET",
            "/hazardous-chemicals",
            (_HAZCHEM_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/hazardous-chemicals/stats",
            (_HAZCHEM_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/hazardous-chemicals/over-limit",
            (_HAZCHEM_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/hazardous-chemicals/{chemical_id}",
            (_HAZCHEM_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/chemical-inventories",
            # 安全总览驾驶舱的“危化品每日统计”卡片只读消费该列表
            (_HAZCHEM_PAGE, "safety:overview"),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/hazardous-chemicals",
            (_HAZCHEM_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/hazardous-chemicals/{chemical_id}",
            (_HAZCHEM_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/hazardous-chemicals/{chemical_id}",
            (_HAZCHEM_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "POST",
            "/chemical-inventories",
            (_HAZCHEM_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/chemical-inventories/{inventory_id}",
            (_HAZCHEM_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/chemical-inventories/{inventory_id}",
            (_HAZCHEM_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
    ],
)

# 应急管理页：应急预案（含附件）、演练计划/记录与应急物资。读接口随页面
# 查询权限放行，维护归操作权限，删除预案/演练/物资是已登记的破坏性动作。
_EMERGENCY_MGMT_PAGE = "safety:emergency-accident:emergency-mgmt"
PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        (
            "GET",
            "/emergency-plans",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-plans/{plan_id}",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-plans/{plan_id}/file",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/emergency-plans",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/emergency-plans/{plan_id}",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/emergency-plans/{plan_id}",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "POST",
            "/emergency-plans/{plan_id}/file",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        # ---- 应急预案 AI 工作台 ----
        (
            "GET",
            "/emergency-plans/ai/options",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/emergency-plans/{plan_id}/ai/generate",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/emergency-plans/{plan_id}/ai/review",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/emergency-plans/{plan_id}/ai/import",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            "bulk_import",
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-plans/{plan_id}/ai/job",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/emergency-plans/{plan_id}/ai/chat",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-plans/{plan_id}/ai/messages",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-plans/{plan_id}/content",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/emergency-plans/{plan_id}/content",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-plans/{plan_id}/content/checks",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/emergency-plans/{plan_id}/finalize",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-plans/{plan_id}/revisions",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-plans/{plan_id}/revisions/{revision_no}",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/emergency-plans/{plan_id}/revisions/{revision_no}/restore",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-plans/{plan_id}/export-docx",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-drills",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-drills/{drill_id}",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/emergency-drills",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/emergency-drills/{drill_id}",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/emergency-drills/{drill_id}",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-supplies",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-supplies/{supply_id}",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/emergency-supplies",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/emergency-supplies/{supply_id}",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/emergency-supplies/{supply_id}",
            (_EMERGENCY_MGMT_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "GET",
            "/emergency-mgmt/stats",
            (_EMERGENCY_MGMT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
    ],
)

# 安全操规页：台账/修订/标准化生成的读写，以及批量导入与 AI 法规合规审核。
# 台账页与标准化生成编辑器页共用内容读取/编辑/导出接口；批量导入是已登记
# 的批量导入动作，删除是独立破坏性动作，PDF 导出按敏感导出登记。
_REGULATION_LIST_PAGE = "safety:risk-hazard:regulation:regulation-list"
_REGULATION_PAGES = (
    "safety:risk-hazard:regulation:regulation-list",
    "safety:risk-hazard:regulation:regulation-generator",
)
PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        (
            "GET",
            "/regulations",
            (_REGULATION_LIST_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/regulations/{regulation_id}",
            _REGULATION_PAGES,
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/regulations",
            (_REGULATION_LIST_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/regulations/{regulation_id}",
            (_REGULATION_LIST_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/regulations/{regulation_id}",
            (_REGULATION_LIST_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "POST",
            "/regulations/{regulation_id}/upload",
            (_REGULATION_LIST_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/regulations/batch-upload",
            (_REGULATION_LIST_PAGE,),
            "operate",
            "bulk_import",
            "not_applicable",
        ),
        (
            "POST",
            "/regulations/generate",
            _REGULATION_PAGES,
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/regulations/{regulation_id}/content",
            _REGULATION_PAGES,
            "query",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/regulations/{regulation_id}/content",
            _REGULATION_PAGES,
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/regulations/{regulation_id}/export",
            _REGULATION_PAGES,
            "operate",
            "sensitive_export",
            "not_applicable",
        ),
        (
            "POST",
            "/regulations/{regulation_id}/compliance-review",
            (_REGULATION_LIST_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/regulations/{regulation_id}/reviews",
            (_REGULATION_LIST_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/regulations/{regulation_id}/document-content",
            (_REGULATION_LIST_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/regulations/{regulation_id}/document",
            (_REGULATION_LIST_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/regulation-reviews/latest",
            (_REGULATION_LIST_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/revisions",
            (_REGULATION_LIST_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/revisions/{revision_id}",
            (_REGULATION_LIST_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/revisions",
            (_REGULATION_LIST_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/revisions/{revision_id}",
            (_REGULATION_LIST_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/revisions/{revision_id}",
            (_REGULATION_LIST_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "POST",
            "/revisions/{revision_id}/manual-complete",
            (_REGULATION_LIST_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/revisions/{revision_id}/ai-generate",
            (_REGULATION_LIST_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/revisions/{revision_id}/ai-confirm",
            (_REGULATION_LIST_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/revisions/{revision_id}/identify-scope",
            (_REGULATION_LIST_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
    ],
)


# 职业健康页：危害因素监测、职业健康体检（既有流程）与检测报告导入
# （第三方检测报告 PDF 解析入库）。读接口随页面查询权限放行，维护归
# 操作权限；删除监测/体检/报告记录是破坏性动作，检测报告 PDF 导入
# 按批量导入动作登记。
_OH_MONITOR_PAGE = "safety:occupational-health-group:oh-monitor"
PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        (
            "GET",
            "/oh-hazard-monitors",
            (_OH_MONITOR_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/oh-hazard-monitors",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/oh-hazard-monitors/{monitor_id}",
            (_OH_MONITOR_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/oh-hazard-monitors/{monitor_id}",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/oh-hazard-monitors/{monitor_id}",
            (_OH_MONITOR_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "POST",
            "/oh-hazard-monitors/{monitor_id}/start",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/oh-hazard-monitors/{monitor_id}/complete",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/oh-hazard-monitors/{monitor_id}/verify",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/oh-hazard-monitors/{monitor_id}/detection-results",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/oh-hazard-monitors/{monitor_id}/detection-results/{index}",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/oh-hazard-monitors/{monitor_id}/detection-results/{index}",
            (_OH_MONITOR_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "POST",
            "/oh-hazard-monitors/{monitor_id}/abnormality-records",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/oh-hazard-monitors/{monitor_id}/abnormality-records/{index}",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/oh-health-exams",
            (_OH_MONITOR_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/oh-health-exams",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/oh-health-exams/{exam_id}",
            (_OH_MONITOR_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/oh-health-exams/{exam_id}",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/oh-health-exams/{exam_id}",
            (_OH_MONITOR_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "POST",
            "/oh-health-exams/{exam_id}/start",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/oh-health-exams/{exam_id}/complete",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/oh-health-exams/{exam_id}/archive",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/oh-health-exams/{exam_id}/exam-items",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/oh-health-exams/{exam_id}/exam-items/{index}",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/oh-health-exams/{exam_id}/exam-items/{index}",
            (_OH_MONITOR_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "PUT",
            "/oh-health-exams/{exam_id}/conclusion",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/oh-health-exams/{exam_id}/abnormality-records",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/oh-health-exams/{exam_id}/abnormality-records/{index}",
            (_OH_MONITOR_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/oh-detection-reports",
            (_OH_MONITOR_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/oh-detection-reports/{report_id}",
            (_OH_MONITOR_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/oh-detection-reports/{report_id}/results",
            (_OH_MONITOR_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/oh-detection-reports/{report_id}/file",
            (_OH_MONITOR_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/oh-detection-reports/parse",
            (_OH_MONITOR_PAGE,),
            "operate",
            "bulk_import",
            "not_applicable",
        ),
        (
            "POST",
            "/oh-detection-reports/import",
            (_OH_MONITOR_PAGE,),
            "operate",
            "bulk_import",
            "not_applicable",
        ),
        (
            "DELETE",
            "/oh-detection-reports/{report_id}",
            (_OH_MONITOR_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
    ],
)


PAGE_API_BINDINGS += _quality_shared_ledger_bindings()


# The app-settings read backs the Feishu push entry points rendered on the
# deviation/OOS-OOT ledger pages; the response carries a masked secret only.
# Writes and connection tests stay on the settings page.
PAGE_API_BINDINGS += _module_api_bindings(
    "quality",
    [
        (
            "GET",
            "/feishu-settings/app",
            (
                "quality:quality-settings",
                "quality:deviations:deviation-records",
                "quality:deviations:deviation-investigations",
                "quality:oos-oot:oos-oot-report-records",
                "quality:oos-oot:oos-oot-investigation-push",
            ),
            "query",
            None,
            "not_applicable",
        ),
    ],
)

PAGE_API_BINDINGS += _module_api_bindings(
    "quality",
    [
        # 通用拉取接口：各台账页的「从飞书拉取」按钮都会调用（entity_code 区分实体）。
        (
            "POST",
            "/feishu-sync/pull",
            (
                "quality:quality-settings",
                "quality:deviations:deviation-records",
                "quality:deviations:deviation-investigations",
            ),
            "operate",
            "sync_config",
            "not_applicable",
        ),
    ]
    + [
        (
            method,
            path,
            ("quality:quality-settings",),
            permission,
            action,
            "not_applicable",
        )
        for method, path, permission, action in (
            ("PUT", "/feishu-settings/app", "operate", "sync_config"),
            ("POST", "/feishu-settings/app/test", "operate", "sync_config"),
            ("GET", "/feishu-settings/entities", "query", None),
            (
                "PUT",
                "/feishu-settings/entities/{entity_code}",
                "operate",
                "sync_config",
            ),
            (
                "POST",
                "/feishu-settings/entities/{entity_code}/test",
                "operate",
                "sync_config",
            ),
            ("GET", "/feishu-settings/entities/{entity_code}/tables", "query", None),
            (
                "GET",
                "/feishu-settings/entities/{entity_code}/field-mapping",
                "query",
                None,
            ),
            ("POST", "/items/dashboard/push-low-stock/test", "operate", "sync_config"),
            ("GET", "/person-options/qa", "query", None),
            ("GET", "/notification-settings", "query", None),
            (
                "PUT",
                "/notification-settings/{notification_type}",
                "operate",
                "sync_config",
            ),
            ("GET", "/feishu-sync/conflicts", "query", None),
        )
    ],
)


def _quality_remaining_api_bindings() -> tuple[PageApiBinding, ...]:
    """Bind the reviewed quality routes to their owning menu leaves.

    A few quality resources are intentionally shared by several leaf pages.
    The current page header selects one of these reviewed owners; resource
    parameters and row scope remain enforced by the quality services.
    """

    deviation_records = ("quality:deviations:deviation-records",)
    deviation_investigations = ("quality:deviations:deviation-investigations",)
    deviation_ledger = ("quality:deviations:deviation-ledger",)
    deviation_history = ("quality:deviations:deviation-history",)
    deviation_workbench = ("quality:deviations:deviation-workbench",)
    capa_ledger = ("quality:capas:capa-ledger",)
    capa_plans = ("quality:capas:capa-plans",)
    complaint_ledger = ("quality:complaints:complaint-ledger",)
    item_inventory = ("quality:inspection:inspection-items:inspection-items-inventory",)
    item_inbound = ("quality:inspection:inspection-items:inspection-items-inbound",)
    item_outbound = ("quality:inspection:inspection-items:inspection-items-outbound",)
    # The item dashboard is part of the inventory page, not a separate menu leaf.
    item_dashboard = item_inventory
    item_pages = item_inventory + item_inbound + item_outbound
    instrument_by_name = {
        "equipment": "inspection-instruments-equipment",
        "maintenance": "inspection-instruments-maintenance",
        "repair": "inspection-instruments-repair",
        "contracts": "inspection-instruments-contracts",
        "plans": "inspection-instruments-plans",
        "calibration": "inspection-instruments-calibration",
        "cal-plan": "inspection-instruments-cal-plan",
        "cal-external": "inspection-instruments-cal-external",
    }
    instrument_pages = tuple(
        f"quality:inspection:inspection-instruments:{key}"
        for key in instrument_by_name.values()
    )
    finished_pages = tuple(
        page.page_key
        for page in PAGES_BY_MODULE["quality"]
        if page.page_key.startswith("quality:inspection:inspection-finished:")
    )
    inspection_solid = ("quality:inspection:inspection-solid",)
    inspection_liquid = ("quality:inspection:inspection-liquid",)
    inspection_pages = (
        item_pages
        + instrument_pages
        + finished_pages
        + inspection_solid
        + inspection_liquid
    )
    oos_report = ("quality:oos-oot:oos-oot-report-records",)
    oos_push = ("quality:oos-oot:oos-oot-investigation-push",)
    oos_ledger = ("quality:oos-oot:oos-ledger",)
    oot_ledger = ("quality:oos-oot:oot-ledger",)
    oot_limits = ("quality:oos-oot:oot-limits",)
    product_departments = ("quality:oos-oot:product-departments",)
    anomaly = ("quality:anomaly-report:anomaly-report-ledger",)
    return_application = ("quality:return-recalls:return-application",)
    return_ledger = ("quality:return-recalls:return-ledger",)
    change_ledgers = (
        "quality:change:change-ledger",
        "quality:change:file-change-ledger",
    )
    change_plans = ("quality:change:change-action-plans",)
    validation_plans = ("quality:validation:validation-plans",)
    validation_execution_pages = (
        "quality:validation:equipment-qualification",
        "quality:validation:process-validation",
        "quality:validation:cleaning-validation",
        "quality:validation:other-validations",
    )
    validation_qc = ("quality:validation:qc-validation",)
    validation_review = ("quality:validation:validation-ai-review",)
    settings = ("quality:quality-settings",)

    def pages_for(method: str, path: str) -> tuple[str, ...]:
        suffix = path.removeprefix("/api/v1/quality/")
        # Read-only resources also consumed by sibling leaf pages (cross-page
        # dropdown options and child-ledger reads). Writes keep the owning
        # page mapping below; each reviewed route still declares one binding.
        shared_read_pages = {
            "capas": capa_ledger + capa_plans,
            "change-action-plans/due-status": change_plans + change_ledgers,
            "deviation-report-records": deviation_records
            + deviation_investigations
            + deviation_workbench,
            "feishu/validations": validation_plans + validation_execution_pages,
        }
        shared = shared_read_pages.get(suffix) if method == "GET" else None
        if shared is not None:
            return shared
        parts = suffix.split("/")
        first = parts[0]
        second = parts[1] if len(parts) > 1 else ""
        if method == "GET" and first == "deviation-report-records":
            # 详情/附件按 record_id 细分路径，无法命中上面的精确键共享表；
            # 偏差工作台从报告记录带入详情，读取与列表共用同一组跨页白名单。
            # 新增/编辑/删除等写操作仍按 direct 限定报告记录页。
            return shared_read_pages["deviation-report-records"]
        if first == "changes" and parts[-1] == "action-plans":
            return change_plans
        direct = {
            "attachment-reviews": validation_review,
            "capa-plan-tracks": capa_plans,
            "capas": capa_ledger,
            "change-action-plans": change_plans,
            "changes": change_ledgers,
            "complaint-ledger": complaint_ledger,
            "complaints": complaint_ledger,
            "deviation-investigation-push-records": deviation_investigations,
            "deviation-report-records": deviation_records,
            "deviation-workbench": deviation_workbench,
            "deviations": deviation_ledger,
            "document-entries": ("quality:documents",),
            "finished-product-anomaly": anomaly,
            "finished-product-inspections": finished_pages,
            "historical-deviations": deviation_history,
            "inspection-dashboard": finished_pages,
            "inspection-finished": finished_pages,
            "inspection-liquid": inspection_liquid,
            "inspection-solid": inspection_solid,
            "inspection-trends": finished_pages,
            "inspections": finished_pages,
            "lab-instruments": instrument_pages,
            "lab-items": item_inventory,
            "liquid-material-inspections": inspection_liquid,
            "page-data": settings,
            "person-options": tuple(
                page.page_key for page in PAGES_BY_MODULE["quality"]
            ),
            "product-quality": QUALITY_PRODUCT_PAGES,
            "product-quality-standard-items": QUALITY_PRODUCT_PAGES,
            "return-application": return_application,
            "return-ledger": return_ledger,
            "return-recalls": return_application + return_ledger,
            "solid-material-inspections": inspection_solid,
            "validation-executions": validation_execution_pages,
            "validation-qc": validation_qc,
            "validation-reviews": validation_review,
            "validations": validation_plans + validation_execution_pages,
        }
        if first == "ai":
            return {
                "capas": capa_ledger,
                "changes": change_ledgers,
                "deviations": deviation_ledger,
                "logs": deviation_ledger + capa_ledger + change_ledgers,
            }[second]
        if first == "feishu-read":
            return settings
        if first == "feishu-sync":
            return {
                "capa-plan-tracks": capa_plans,
                "capas": capa_ledger,
                "deviation-investigation-push-records": deviation_investigations,
                "deviations": deviation_ledger,
                "validations": validation_plans,
            }[second]
        if first == "feishu":
            return {
                "capa-plan-tracks": capa_plans,
                "capas": capa_ledger,
                "statistics": validation_plans,
                "validations": validation_plans,
            }[second]
        if first == "inspection":
            return inspection_pages
        if first == "inspection-resources":
            return inspection_pages
        if first == "instruments":
            if second == "dashboard":
                return instrument_pages
            key = instrument_by_name[second]
            return (f"quality:inspection:inspection-instruments:{key}",)
        if first == "items":
            return {
                "dashboard": item_dashboard,
                "inbound": item_inbound,
                "inventory": item_inventory,
                "outbound": item_outbound,
            }[second]
        if first == "oos-oot":
            # 台账 GET 允许调查推送页跨页读取（联动下拉）；导出与写操作仍限台账页
            # （调查推送页未登记 delete/sensitive_export，并入会未过高风险动作校验）。
            if (
                method == "GET"
                and second in ("oos-ledger", "oot-ledger")
                and not suffix.endswith("/export")
            ):
                return (
                    oos_ledger + oos_push
                    if second == "oos-ledger"
                    else oot_ledger + oos_push
                )
            return {
                "investigation-push-records": oos_push,
                "oos-ledger": oos_ledger,
                "oot-ledger": oot_ledger,
                "oot-limit-items": oot_limits,
                "oot-limit-products": oot_limits,
                "oot-limits": oot_limits,
                "product-departments": product_departments,
                "records": oos_ledger,
                "report-records": oos_report,
            }.get(second, oos_ledger)
        if first == "statistics":
            return {
                "capas": capa_ledger,
                "changes": change_ledgers,
                "deviations": deviation_ledger,
                "validations": validation_plans,
            }[second]
        return direct[first]

    def action_for(method: str, path: str) -> str | None:
        if method == "PUT" and path == "/api/v1/quality/deviation-workbench/settings":
            return "sync_config"
        if (
            method == "DELETE"
            or path.endswith("/batch-delete")
            or "delete-execution-track" in path
        ):
            return "delete"
        if "/approve" in path:
            return "approve"
        if "import" in path:
            return "bulk_import"
        if "export" in path:
            return "sensitive_export"
        if method in {"POST", "PUT", "PATCH", "DELETE"} and "/feishu-sync/" in path:
            return "sync_config"
        sync_tokens = (
            "/pull",
            "/sync",
            "sync-to-feishu",
            "push-low-stock",
            "notification-settings",
        )
        if any(token in path for token in sync_tokens):
            return "sync_config"
        return None

    bindings = []
    for method, path in QUALITY_REVIEWED_API_ROUTES:
        action = action_for(method, path)
        bindings.append(
            PageApiBinding(
                route_path=path,
                method=method,
                page_keys=pages_for(method, path),
                permission="query" if method == "GET" and action is None else "operate",
                sensitive_action=action,
                scope_adapter="quality.reviewed_resource",
            )
        )
    return tuple(bindings)


PAGE_API_BINDINGS += _quality_remaining_api_bindings()


def _production_api_bindings() -> tuple[PageApiBinding, ...]:
    """Register the reviewed production page-to-API contract.

    Production has several workshop-specific sub-systems behind one module
    prefix.  The page sets below are intentionally explicit: a route may be
    reused by a few reviewed pages, but ownership is never inferred from a
    resource name or from the HTTP verb.
    """

    all_pages = tuple(page.page_key for page in PAGES_BY_MODULE["production"])
    overview = ("production:overview",)
    workshop_pages = tuple(
        page.page_key
        for page in PAGES_BY_MODULE["production"]
        if page.page_key.startswith("production:batches:workshop-")
    )
    batch_context = workshop_pages + overview
    records_context = batch_context
    balance_context = batch_context
    process_context = overview
    sales_plan_page = ("production:plan:sales-plan",)
    scheduling_page = ("production:plan:scheduling",)
    anomalies_page = ("production:anomalies",)
    insights_page = ("production:insights",)
    auto_scheduling_page = ("production:plan:auto-scheduling",)
    deviation_page = ("production:shift-log:shift-log-deviation",)
    ipc_quality_page = (IPC_PHOTO_PAGE_KEY,)
    summary_page = ("production:shift-log:shift-log-summary",)
    handover_page = ("production:shift-log:shift-log-handover",)
    label_page = ("production:label-verification",)
    pressure_page = ("production:pressure",)
    mc_page = ("production:batches:workshop-201-2",)
    dr_page = ("production:batches:workshop-201-3",)
    fa_page = ("production:batches:workshop-203",)
    # 概览页承载 FL 氟苯尼考看板的同步设置入口（无独立车间页）
    sync_config_pages = workshop_pages + sales_plan_page + scheduling_page + overview

    rules: list[tuple[str, str, tuple[str, ...], str, str | None, str]] = []

    def add(
        method: str,
        path: str,
        pages: tuple[str, ...],
        permission: str = "query",
        sensitive_action: str | None = None,
        scope_adapter: str = "production.module",
    ) -> None:
        rules.append((method, path, pages, permission, sensitive_action, scope_adapter))

    def add_many(
        method: str,
        paths: Sequence[str],
        pages: tuple[str, ...],
        permission: str = "query",
        sensitive_action: str | None = None,
        scope_adapter: str = "production.module",
    ) -> None:
        for path in paths:
            add(
                method,
                path,
                pages,
                permission,
                sensitive_action,
                scope_adapter,
            )

    add("GET", "/", all_pages)

    # Shared batch and dashboard APIs.
    add_many(
        "GET",
        ("/batch-profile/{batch_no}",),
        batch_context,
        scope_adapter="production.batch",
    )
    add("GET", "/batch-progress", overview, scope_adapter="production.dashboard")
    add_many(
        "GET",
        ("/batches", "/batches/{batch_id}"),
        batch_context,
        scope_adapter="production.batch",
    )
    add("POST", "/batches", batch_context, "operate", scope_adapter="production.batch")
    add(
        "PUT",
        "/batches/{batch_id}",
        batch_context,
        "operate",
        scope_adapter="production.batch",
    )
    add(
        "DELETE",
        "/batches/{batch_id}",
        batch_context,
        "operate",
        "delete",
        "production.batch",
    )
    add_many(
        "GET",
        ("/batches/{batch_id}/balance",),
        balance_context,
        scope_adapter="production.balance",
    )
    add(
        "POST",
        "/batches/{batch_id}/balance/calculate",
        balance_context,
        "operate",
        scope_adapter="production.balance",
    )
    add(
        "PUT",
        "/batches/{batch_id}/balance",
        balance_context,
        "operate",
        scope_adapter="production.balance",
    )
    add(
        "DELETE",
        "/batches/{batch_id}/balance",
        balance_context,
        "operate",
        "delete",
        "production.balance",
    )
    add_many(
        "GET",
        ("/batches/{batch_id}/materials", "/seed-cultures/{record_id}"),
        batch_context,
        scope_adapter="production.batch",
    )
    add(
        "POST",
        "/batches/{batch_id}/materials",
        batch_context,
        "operate",
        scope_adapter="production.batch",
    )
    add(
        "PUT",
        "/batches/{batch_id}/status",
        batch_context,
        "operate",
        scope_adapter="production.batch",
    )
    add(
        "PUT",
        "/materials/{material_id}",
        batch_context,
        "operate",
        scope_adapter="production.batch",
    )
    add(
        "DELETE",
        "/materials/{material_id}",
        batch_context,
        "operate",
        "delete",
        "production.batch",
    )
    add(
        "GET",
        "/batches/{batch_id}/records",
        records_context,
        scope_adapter="production.records",
    )
    add(
        "POST",
        "/records",
        records_context,
        "operate",
        scope_adapter="production.records",
    )
    add(
        "PUT",
        "/records/{record_id}",
        records_context,
        "operate",
        scope_adapter="production.records",
    )
    add(
        "DELETE",
        "/records/{record_id}",
        records_context,
        "operate",
        "delete",
        "production.records",
    )

    # Production plan, process specifications, records and Excel archives.
    # 计划列表 GET：概览页（production:overview）提炼计划产量卡按自然月
    # 读取产销计划，与排产计划页共用同一接口；写操作仅限排产计划页
    add("GET", "/plans", sales_plan_page + overview, scope_adapter="production.plan")
    add(
        "GET",
        "/plans/{plan_id}",
        sales_plan_page,
        scope_adapter="production.plan",
    )
    # 销售计划明细 GET：概览页（production:overview）产销计划卡按概览月份
    # 读取销售计划执行表，与产销计划页共用同一接口；写操作仍仅限产销计划页
    add(
        "GET",
        "/sales-plan-details",
        sales_plan_page + overview,
        scope_adapter="production.plan",
    )
    # 停产状态：GET 供概览/排产页导航块与看板渲染（读）；POST 设置/解除停产
    # 仅概览页操作权限（前端切换时二次确认 + 5 秒倒计时）
    # 异常记录页的产线导航块同样读取停产状态（只读）
    add("GET", "/production-line-status", overview + scheduling_page + anomalies_page)
    # 停产/复产事件时间线（只读）：概览停产确认弹窗与停产历史查看
    add(
        "GET",
        "/production-line-status/events",
        overview + scheduling_page + anomalies_page,
    )
    add("POST", "/production-line-status", overview, "operate")
    # 生产汇总：五产线发酵/提炼关键指标聚合（只读），由生产概览页调用；
    # 当前月汇总服务端隐藏停产产线（历史月份照常显示）
    add(
        "GET",
        "/production-summary",
        overview,
        scope_adapter="production.dashboard",
    )
    add(
        "GET",
        "/plans/monthly-summary",
        sales_plan_page,
        scope_adapter="production.plan",
    )
    add("POST", "/plans", sales_plan_page, "operate", scope_adapter="production.plan")
    add(
        "PUT",
        "/plans/{plan_id}",
        sales_plan_page,
        "operate",
        scope_adapter="production.plan",
    )
    add(
        "DELETE",
        "/plans/{plan_id}",
        sales_plan_page,
        "operate",
        "delete",
        "production.plan",
    )
    add(
        "POST",
        "/sales-plan-details",
        sales_plan_page,
        "operate",
        scope_adapter="production.plan",
    )
    add(
        "PUT",
        "/sales-plan-details/{detail_id}",
        sales_plan_page,
        "operate",
        scope_adapter="production.plan",
    )
    add(
        "DELETE",
        "/sales-plan-details/{detail_id}",
        sales_plan_page,
        "operate",
        "delete",
        "production.plan",
    )
    add_many(
        "GET",
        ("/schedule-excel", "/schedule-excel/{archive_id}"),
        scheduling_page,
        scope_adapter="production.plan",
    )
    add(
        "POST",
        "/schedule-excel",
        scheduling_page,
        "operate",
        "bulk_import",
        "production.plan",
    )
    add(
        "POST",
        "/schedule-excel/batch-number-check",
        scheduling_page,
        scope_adapter="production.plan",
    )
    add(
        "DELETE",
        "/schedule-excel/{archive_id}",
        scheduling_page,
        "operate",
        "delete",
        "production.plan",
    )
    add(
        "GET",
        "/schedule-excel/{archive_id}/file",
        scheduling_page,
        "operate",
        "sensitive_export",
        "production.plan",
    )
    add(
        "GET",
        "/schedule-excel/{archive_id}/validation",
        scheduling_page,
        scope_adapter="production.plan",
    )
    # 排产异常记录：人工登记计划外变化（延后/减批/补种/染菌等），
    # 独立台账页与概览页产线展开卡都可读写；产品可见范围与排产页一致
    add(
        "GET",
        "/schedule-anomalies",
        anomalies_page + overview,
        scope_adapter="production.plan",
    )
    add(
        "GET",
        "/schedule-anomalies/export",
        anomalies_page + overview,
        "operate",
        "sensitive_export",
        scope_adapter="production.plan",
    )
    add("GET", "/daily-reports", anomalies_page, scope_adapter="production.plan")
    add("GET", "/batch-archives", anomalies_page, scope_adapter="production.plan")
    add(
        "POST",
        "/batch-archives",
        anomalies_page,
        "operate",
        scope_adapter="production.plan",
    )
    add(
        "GET",
        "/batch-archives/export",
        anomalies_page,
        "operate",
        "sensitive_export",
        scope_adapter="production.plan",
    )
    add(
        "POST",
        "/daily-reports/archive",
        anomalies_page,
        "operate",
        scope_adapter="production.plan",
    )
    add(
        "GET",
        "/daily-reports/export",
        anomalies_page,
        "operate",
        "sensitive_export",
        scope_adapter="production.plan",
    )
    # 按日期汇总（当天的安排 / 换表变动 / 异常登记）：只读，与列表同权限口径
    add(
        "GET",
        "/schedule-anomalies/daily",
        anomalies_page + overview,
        scope_adapter="production.plan",
    )
    # 按日期汇总导出与记录导出同口径：导出是单独授权的敏感操作
    add(
        "GET",
        "/schedule-anomalies/daily/export",
        anomalies_page + overview,
        "operate",
        "sensitive_export",
        scope_adapter="production.plan",
    )
    # 登记/修改/作废都要求 operate；作废保留记录与原因，不做物理删除
    add(
        "POST",
        "/schedule-anomalies",
        anomalies_page + overview,
        "operate",
        scope_adapter="production.plan",
    )
    add(
        "PATCH",
        "/schedule-anomalies/{anomaly_id}",
        anomalies_page + overview,
        "operate",
        scope_adapter="production.plan",
    )
    add(
        "POST",
        "/schedule-anomalies/{anomaly_id}/void",
        anomalies_page + overview,
        "operate",
        scope_adapter="production.plan",
    )
    # 排产待处理事项（待确认的减批备注 / 待补录原因的变动 / 待补录的进罐）：
    # 与异常记录同权限口径，看板播报里的提示也走这里
    add(
        "GET",
        "/schedule-todos",
        anomalies_page + overview,
        scope_adapter="production.plan",
    )
    add_many(
        "POST",
        (
            "/schedule-todos/notes/dismiss",
            "/schedule-todos/notes/{note_key}/restore",
            "/schedule-todos/changes/{change_id}/dismiss",
            "/schedule-todos/changes/{change_id}/restore",
        ),
        anomalies_page + overview,
        "operate",
        scope_adapter="production.plan",
    )
    add(
        "GET",
        "/schedule-constraints",
        scheduling_page,
        scope_adapter="production.plan",
    )
    add(
        "POST",
        "/schedule-constraints",
        scheduling_page,
        "operate",
        "sync_config",
        "production.plan",
    )
    add(
        "POST",
        "/schedule-drafts/generate",
        auto_scheduling_page,
        "operate",
        scope_adapter="production.plan",
    )
    add(
        "POST",
        "/schedule-drafts/export",
        auto_scheduling_page,
        "operate",
        "sensitive_export",
        "production.plan",
    )
    add_many(
        "GET",
        (
            "/schedule-drafts/records",
            "/schedule-drafts/records/{record_id}",
        ),
        auto_scheduling_page,
        scope_adapter="production.plan",
    )
    add(
        "GET",
        "/schedule-drafts/records/{record_id}/file",
        auto_scheduling_page,
        "operate",
        "sensitive_export",
        "production.plan",
    )
    add(
        "DELETE",
        "/schedule-drafts/records/{record_id}",
        auto_scheduling_page,
        "operate",
        "delete",
        "production.plan",
    )
    add_many(
        "GET",
        (
            "/process-specs",
            "/process-specs/{spec_id}",
            "/process-specs/{spec_id}/steps",
        ),
        process_context,
        scope_adapter="production.process",
    )
    add(
        "POST",
        "/process-specs",
        process_context,
        "operate",
        scope_adapter="production.process",
    )
    add(
        "PUT",
        "/process-specs/{spec_id}",
        process_context,
        "operate",
        scope_adapter="production.process",
    )
    add(
        "DELETE",
        "/process-specs/{spec_id}",
        process_context,
        "operate",
        "delete",
        "production.process",
    )
    add(
        "POST", "/steps", process_context, "operate", scope_adapter="production.process"
    )
    add(
        "PUT",
        "/steps/{step_id}",
        process_context,
        "operate",
        scope_adapter="production.process",
    )
    add(
        "DELETE",
        "/steps/{step_id}",
        process_context,
        "operate",
        "delete",
        "production.process",
    )
    add(
        "GET",
        "/steps/{step_id}/parameters",
        process_context,
        scope_adapter="production.process",
    )
    add(
        "POST",
        "/parameters",
        process_context,
        "operate",
        scope_adapter="production.process",
    )
    add(
        "PUT",
        "/parameters/{param_id}",
        process_context,
        "operate",
        scope_adapter="production.process",
    )
    add(
        "DELETE",
        "/parameters/{param_id}",
        process_context,
        "operate",
        "delete",
        "production.process",
    )

    # Shared workshop process records.  The endpoint set is common to the
    # workshop leaves because the old standalone production pages resolve to
    # the reviewed overview/batch context.
    simple_bases = (
        "/broth-receives",
        "/centrifuge1",
        "/centrifuge2",
        "/ceramic-equipment-logs",
        "/ceramic-feeds",
        "/ceramic-material-separations",
        "/ceramic-membrane-cleans",
        "/ceramic-membrane-ops",
        "/conc1",
        "/conc2",
        "/decolor1",
        "/dry",
        "/filter1",
        "/filter2",
        "/fermentation",
        "/pack",
        "/pretreatments",
        "/recrystallize",
        "/seed-cultures",
    )
    simple_ids = (
        "/broth-receives/{record_id}",
        "/centrifuge1/{rid}",
        "/centrifuge2/{rid}",
        "/ceramic-equipment-logs/{rid}",
        "/ceramic-feeds/{rid}",
        "/ceramic-material-separations/{rid}",
        "/ceramic-membrane-cleans/{rid}",
        "/ceramic-membrane-ops/{rid}",
        "/conc1/{rid}",
        "/conc2/{rid}",
        "/decolor1/{rid}",
        "/dry/{rid}",
        "/filter1/{rid}",
        "/filter2/{rid}",
        "/fermentation/{record_id}",
        "/pack/{rid}",
        "/pretreatments/{record_id}",
        "/recrystallize/{rid}",
        "/seed-cultures/{record_id}",
    )
    add_many("GET", simple_bases, batch_context, scope_adapter="production.workshop")
    add(
        "GET",
        "/seed-cultures/material-trace",
        ("production:batches:workshop-101-1",),
        scope_adapter="production.workshop",
    )
    # 人员月度工作统计（绩效依据）：只读，挂在菌种/车间与概览页 query 口径
    add(
        "GET",
        "/seed-cultures/person-monthly",
        batch_context,
        scope_adapter="production.workshop",
    )
    # 菌种排产：清单读取 query；生成与打勾为 operate（车间页口径）
    add(
        "GET",
        "/seed-culture-schedule",
        batch_context,
        scope_adapter="production.workshop",
    )
    add(
        "POST",
        "/seed-culture-schedule/generate",
        batch_context,
        "operate",
        scope_adapter="production.workshop",
    )
    add_many(
        "POST",
        simple_bases,
        batch_context,
        "operate",
        scope_adapter="production.workshop",
    )
    add_many(
        "PUT",
        simple_ids,
        batch_context,
        "operate",
        scope_adapter="production.workshop",
    )
    add_many(
        "DELETE",
        simple_ids,
        batch_context,
        "operate",
        "delete",
        "production.workshop",
    )
    add(
        "GET",
        "/fermentation/{record_id}",
        batch_context,
        scope_adapter="production.workshop",
    )
    add(
        "GET",
        "/fermentation/{record_id}/related-events",
        batch_context,
        scope_adapter="production.workshop",
    )
    add(
        "PUT",
        "/fermentation/{record_id}/status",
        batch_context,
        "operate",
        scope_adapter="production.workshop",
    )
    add_many(
        "GET",
        ("/fermentation-board", "/fl-board"),
        overview,
        scope_adapter="production.dashboard",
    )
    # 看板个人偏好（平均单产口径与标签后缀）：仅当前账户自己的数据，
    # 读写都挂在概览页 query 口径——看板可见即可自定义，不需操作权限
    add_many(
        "GET",
        ("/board-preferences",),
        overview,
        scope_adapter="production.dashboard",
    )
    add_many(
        "POST",
        ("/board-preferences",),
        overview,
        scope_adapter="production.dashboard",
    )
    # 图表警戒线配置：读取挂在概览页 query（看板可见即可读）；
    # 更新要求管理员（API 内已校验），登记到概览页 operate 口径
    add_many(
        "GET",
        ("/chart-thresholds",),
        overview,
        scope_adapter="production.dashboard",
    )
    add_many(
        "PUT",
        ("/chart-thresholds",),
        overview,
        permission="operate",
        scope_adapter="production.dashboard",
    )
    add(
        "GET",
        "/fa/450-fermentation/actuals",
        ("production:batches:workshop-103:ws103-phenylalanine",),
        scope_adapter="production.workshop",
    )
    add_many(
        "GET",
        ("/mv/fermentation/details", "/lv/fermentation/details"),
        overview,
        scope_adapter="production.dashboard",
    )
    mv_source = "/mv/fermentation/source"
    add("GET", mv_source, overview, scope_adapter="production.dashboard")
    add("PUT", mv_source, overview, "operate", "sync_config", "production.dashboard")
    add(
        "POST",
        f"{mv_source}/sync",
        overview,
        "operate",
        "sync_config",
        "production.dashboard",
    )
    lv_source = "/lv/fermentation/source"
    add("GET", lv_source, overview, scope_adapter="production.dashboard")
    add(
        "POST",
        f"{lv_source}/sync",
        overview,
        "operate",
        "sync_config",
        "production.dashboard",
    )
    fa450_page = ("production:batches:workshop-103:ws103-phenylalanine",)
    insights = "/insights/{workshop}/{product}"
    add("GET", insights, insights_page)
    dialogues = f"{insights}/dialogues"
    thread = dialogues + "/{thread_id}"
    add("GET", dialogues, insights_page)
    add("GET", thread, insights_page)
    add("POST", f"{dialogues}/ask", insights_page, "operate")
    add("PATCH", thread, insights_page, "operate")
    add("DELETE", thread, insights_page, "operate", "delete")
    add("POST", f"{thread}/review", insights_page, "operate")
    add("GET", f"{thread}/export", insights_page, "operate", "sensitive_export")
    add("POST", f"{insights}/analyze", insights_page, "operate")
    add("POST", f"{insights}/review", insights_page, "operate")
    add("POST", f"{insights}/approve", insights_page, "operate", "approve")
    add("GET", f"{insights}/export", insights_page, "operate", "sensitive_export")
    add(
        "GET",
        "/feishu/sync-overview",
        overview
        + sales_plan_page
        + scheduling_page
        + ipc_quality_page
        + mc_page
        + dr_page
        + fa_page
        + fa450_page
        + ("production:batches:workshop-101-1",),
    )
    policy_pages = (
        overview
        + sales_plan_page
        + ipc_quality_page
        + mc_page
        + dr_page
        + fa_page
        + fa450_page
        + ("production:batches:workshop-101-1",)
    )
    add(
        "PUT",
        "/feishu/sync-overview/{code}/policy",
        policy_pages,
        "operate",
        "sync_config",
        "production.feishu",
    )
    add(
        "POST",
        "/feishu/sync-overview/{code}/run",
        policy_pages,
        "operate",
        "sync_config",
        "production.feishu",
    )
    add(
        "PUT",
        "/feishu/schedule/{code}/policy",
        scheduling_page,
        "operate",
        "sync_config",
        scope_adapter="production.feishu",
    )
    add(
        "POST",
        "/feishu/schedule/{code}/run",
        scheduling_page,
        scope_adapter="production.feishu",
    )
    fa450_source = "/fa/450-fermentation/source"
    add("GET", fa450_source, fa450_page, scope_adapter="production.workshop")
    add(
        "PUT", fa450_source, fa450_page, "operate", "sync_config", "production.workshop"
    )
    for action in ("test", "sync"):
        add(
            "POST",
            f"{fa450_source}/{action}",
            fa450_page,
            "operate",
            "sync_config",
            "production.workshop",
        )
    add(
        "PUT",
        f"{fa450_source}/batch-link",
        fa450_page,
        "operate",
        scope_adapter="production.workshop",
    )
    # Daily reports use the overview page grant and extraction stage scope.
    add(
        "GET",
        "/extraction-daily-reports",
        overview,
        scope_adapter="production.dashboard",
    )
    add(
        "POST",
        "/extraction-daily-reports",
        overview,
        "operate",
        scope_adapter="production.dashboard",
    )
    add(
        "POST",
        "/fermentation-month-capacity",
        overview,
        "operate",
        scope_adapter="production.dashboard",
    )
    add_many(
        "GET",
        ("/fermentation-batch-actuals", "/tank-maintenance"),
        overview,
        scope_adapter="production.dashboard",
    )
    add_many(
        "POST",
        ("/fermentation-batch-actuals", "/tank-maintenance"),
        overview,
        "operate",
        scope_adapter="production.dashboard",
    )
    add(
        "DELETE",
        "/fermentation-batch-actuals/{item_id}",
        overview,
        "operate",
        "delete",
        "production.dashboard",
    )
    add(
        "DELETE",
        "/tank-maintenance/{item_id}",
        overview,
        "operate",
        "delete",
        "production.dashboard",
    )

    # Shift logs and handover workflows.
    for method in ("GET", "PUT"):
        add(
            method,
            "/ipc-photo-batches/settings/feishu",
            ipc_quality_page,
            "operate",
            "sync_config",
            scope_adapter="production.shift_log",
        )
    add_many(
        "GET",
        (
            "/ipc-photo-batches",
            "/ipc-photo-batches/{batch_id}",
            "/ipc-photo-batches/{batch_id}/sheets/{sheet_number}/versions",
            "/ipc-photo-batches/{batch_id}/photos/{photo_id}/image",
        ),
        ipc_quality_page,
        scope_adapter="production.shift_log",
    )
    add_many(
        "POST",
        (
            "/ipc-photo-batches",
            "/ipc-photo-batches/{batch_id}/photos",
            "/ipc-photo-batches/{batch_id}/archive",
        ),
        ipc_quality_page,
        "operate",
        scope_adapter="production.shift_log",
    )
    add_many(
        "GET",
        (
            "/non-conforming-events",
            "/non-conforming-events/{event_id}/affected-batches",
        ),
        deviation_page,
        scope_adapter="production.shift_log",
    )
    add(
        "POST",
        "/non-conforming-events",
        deviation_page,
        "operate",
        scope_adapter="production.shift_log",
    )
    add(
        "PUT",
        "/non-conforming-events/{record_id}",
        deviation_page,
        "operate",
        scope_adapter="production.shift_log",
    )
    add(
        "DELETE",
        "/non-conforming-events/{record_id}",
        deviation_page,
        "operate",
        "delete",
        "production.shift_log",
    )
    add_many(
        "GET",
        ("/shift-logs", "/shift-logs/{record_id}"),
        summary_page,
        scope_adapter="production.shift_log",
    )
    add(
        "POST",
        "/shift-logs",
        summary_page,
        "operate",
        scope_adapter="production.shift_log",
    )
    add(
        "PUT",
        "/shift-logs/{record_id}",
        summary_page,
        "operate",
        scope_adapter="production.shift_log",
    )
    add(
        "DELETE",
        "/shift-logs/{record_id}",
        summary_page,
        "operate",
        "delete",
        "production.shift_log",
    )
    add_many(
        "GET",
        (
            "/shift-handovers",
            "/shift-handovers/positions",
            "/shift-handovers/search-users",
            "/shift-handovers/{record_id}",
        ),
        handover_page,
        scope_adapter="production.handover",
    )
    add(
        "POST",
        "/shift-handovers",
        handover_page,
        "operate",
        scope_adapter="production.handover",
    )
    add(
        "PUT",
        "/shift-handovers/{record_id}",
        handover_page,
        "operate",
        scope_adapter="production.handover",
    )
    add(
        "DELETE",
        "/shift-handovers/{record_id}",
        handover_page,
        "operate",
        "delete",
        "production.handover",
    )
    add(
        "POST",
        "/shift-handovers/{record_id}/confirm",
        handover_page,
        "operate",
        "approve",
        "production.handover",
    )

    for method, suffix in (
        ("GET", ""),
        ("PUT", ""),
        ("GET", "/records"),
        ("POST", "/command"),
    ):
        add(
            method,
            "/feishu/schedule/yield-group/{product}" + suffix,
            scheduling_page,
            "operate",
            "sync_config",
            "production.feishu",
        )

    # 排产页可见用户可同步可见产品，由排产接口校验配置所属产品。
    add_many(
        "POST",
        (
            "/feishu/schedule/config",
            "/feishu/schedule/config/test",
            "/feishu/schedule/{table_id}/sync",
        ),
        scheduling_page,
        scope_adapter="production.feishu",
    )

    # Production's Feishu configuration and table-sync controls are exposed
    # only from reviewed workshop/plan pages.
    add_many(
        "GET",
        (
            "/feishu-configs",
            "/feishu/tables",
            "/feishu/tables/{table_id}/data",
            "/feishu/tables/{table_id}/fields",
            "/feishu/ws/status",
        ),
        sync_config_pages,
        scope_adapter="production.feishu",
    )
    add_many(
        "PUT",
        ("/feishu-configs",),
        sync_config_pages,
        "operate",
        "sync_config",
        "production.feishu",
    )
    add_many(
        "POST",
        (
            "/feishu-configs/test",
            "/feishu/tables/refresh",
            "/feishu/tables/{table_id}/sync",
            "/feishu/ws/restart",
        ),
        sync_config_pages,
        "operate",
        "sync_config",
        "production.feishu",
    )
    add(
        "PATCH",
        "/feishu/tables/{table_id}/enabled",
        sync_config_pages,
        "operate",
        "sync_config",
        "production.feishu",
    )

    # 201-2 MC production chain.
    add_many(
        "GET",
        (
            "/mc/anomaly/status",
            "/mc/ba-records",
            "/mc/blending-records/full-list",
            "/mc/blending-records/{batch_no}/inputs",
            "/mc/chat/history",
            "/mc/crude-extract/full-list",
            "/mc/dashboard/summary",
            "/mc/extraction-records/full-list",
            "/mc/extraction-records/{batch_no}/inputs",
            "/mc/qc-inputs/{qc_batch}",
            "/mc/qc-inspections/full-list",
            "/mc/qc-inspections/{qc_id}/items",
            "/mc/refinement-records/full-list",
            "/mc/refinement-records/{batch_no}/inputs",
            "/mc/lineage/ai-analysis",
            "/mc/lineage/ai-analysis-stream",
            "/mc/lineage/ai-history",
            "/mc/lineage/coverage",
            "/mc/lineage/material-reuse",
            "/mc/lineage/trace",
            "/mc/lineage/yield-distribution",
            "/mc/sync/status",
        ),
        mc_page,
        scope_adapter="production.mc",
    )
    add_many(
        "GET",
        (
            "/mc/blending-records",
            "/mc/crude-extract/fermentation-liquids",
            "/mc/extraction-records",
            "/mc/qc-inspections",
            "/mc/refinement-records",
        ),
        mc_page,
        scope_adapter="production.mc",
    )
    add_many(
        "POST",
        (
            "/mc/anomaly/run",
            "/mc/blending-inputs",
            "/mc/blending-records",
            "/mc/chat/send",
            "/mc/crude-extract/acid-steps",
            "/mc/crude-extract/fermentation-liquids",
            "/mc/crude-extract/refining-batches",
            "/mc/crude-extract/sodium-steps",
            "/mc/extraction-inputs",
            "/mc/extraction-records",
            "/mc/qc-inputs",
            "/mc/qc-inspection-items",
            "/mc/qc-inspections",
            "/mc/refinement-inputs",
            "/mc/refinement-records",
        ),
        mc_page,
        "operate",
        scope_adapter="production.mc",
    )
    add(
        "POST",
        "/mc/blending-records/{batch_no}/calculate",
        mc_page,
        "operate",
        scope_adapter="production.mc",
    )
    add_many(
        "PUT",
        (
            "/mc/blending-records/{record_id}",
            "/mc/crude-extract/acid-steps/{record_id}",
            "/mc/crude-extract/sodium-steps/{record_id}",
            "/mc/crude-extract/sub-tank-records/{record_id}",
            "/mc/extraction-inputs/{record_id}",
            "/mc/extraction-records/{record_id}",
            "/mc/qc-inputs/{record_id}",
            "/mc/qc-inspections/{record_id}",
            "/mc/refinement-inputs/{record_id}",
            "/mc/refinement-records/{record_id}",
        ),
        mc_page,
        "operate",
        scope_adapter="production.mc",
    )
    add_many(
        "DELETE",
        (
            "/mc/blending-inputs/{record_id}",
            "/mc/blending-records/{record_id}",
            "/mc/crude-extract/refining-batches/{record_id}",
            "/mc/extraction-inputs/{record_id}",
            "/mc/extraction-records/{record_id}",
            "/mc/qc-inputs/{record_id}",
            "/mc/refinement-inputs/{record_id}",
            "/mc/refinement-records/{record_id}",
        ),
        mc_page,
        "operate",
        "delete",
        "production.mc",
    )
    add(
        "POST",
        "/mc/sync/trigger",
        mc_page,
        "operate",
        "sync_config",
        "production.mc",
    )

    # 201-3 DR production chain and its responsible decisions.
    add_many(
        "GET",
        (
            "/dr/dashboard/summary",
            "/dr/extraction/full",
            "/dr/extraction/years",
            "/dr/extractions/{extraction_id}/filtrates",
            "/dr/fermentation-batches",
            "/dr/fermentation-batches/{batch_id}/tanks",
            "/dr/lineage/coverage",
            "/dr/lineage/loss-funnel",
            "/dr/lineage/loss-stats",
            "/dr/lineage/material-reuse",
            "/dr/lineage/trace",
            "/dr/lineage/yield-distribution",
            "/dr/records",
            "/dr/records/years",
            "/dr/schedule/dump-plans",
            "/dr/schedule/tasks",
            "/dr/tanks/{tank_id}/extractions",
        ),
        dr_page,
        scope_adapter="production.dr",
    )
    add_many(
        "POST",
        (
            "/dr/extractions",
            "/dr/fermentation-batches",
            "/dr/fermentation-tanks",
            "/dr/filtrates",
        ),
        dr_page,
        "operate",
        scope_adapter="production.dr",
    )
    add_many(
        "PUT",
        (
            "/dr/extractions/{record_id}",
            "/dr/fermentation-batches/{record_id}",
            "/dr/fermentation-tanks/{record_id}",
            "/dr/filtrates/{record_id}",
        ),
        dr_page,
        "operate",
        scope_adapter="production.dr",
    )
    add_many(
        "DELETE",
        (
            "/dr/extractions/{record_id}",
            "/dr/fermentation-batches/{record_id}",
            "/dr/fermentation-tanks/{record_id}",
            "/dr/filtrates/{record_id}",
        ),
        dr_page,
        "operate",
        "delete",
        "production.dr",
    )
    add_many(
        "POST",
        (
            "/dr/schedule/tasks/{batch_no}/approve",
            "/dr/schedule/tasks/{batch_no}/confirm",
        ),
        dr_page,
        "operate",
        "approve",
        "production.dr",
    )
    add(
        "POST",
        "/dr/schedule/tasks/{batch_no}/delay",
        dr_page,
        "operate",
        "reject",
        "production.dr",
    )
    add(
        "POST",
        "/dr/schedule/upload",
        dr_page,
        "operate",
        "bulk_import",
        "production.dr",
    )

    # 203 FA production chain.
    add_many(
        "GET",
        (
            "/fa/acidification/flat-list",
            "/fa/chat/history",
            "/fa/dashboard/batch-params",
            "/fa/dashboard/golden-batches",
            "/fa/dashboard/summary",
            "/fa/dashboard/yield-chain",
            "/fa/decolor-centrifuge/list",
            "/fa/decolor1/list",
            "/fa/fermentation/batches",
            "/fa/fermentation/batches/{tank_no}",
            "/fa/fermentation/flat-list",
            "/fa/intermediate/list",
            "/fa/lineage/ai-analysis",
            "/fa/lineage/ai-analysis-stream",
            "/fa/lineage/trace",
            "/fa/monthly-averages",
            "/fa/mother-liquor/list",
            "/fa/mvr/list",
            "/fa/plate-recovery/list",
        ),
        fa_page,
        scope_adapter="production.fa",
    )
    add_many(
        "POST",
        ("/fa/chat/send",),
        fa_page,
        "operate",
        scope_adapter="production.fa",
    )
    add(
        "PUT",
        "/fa/fermentation/sub-batches/{sub_id}",
        fa_page,
        "operate",
        scope_adapter="production.fa",
    )
    add(
        "POST",
        "/fa/sync/trigger",
        fa_page,
        "operate",
        "sync_config",
        "production.fa",
    )

    # Pressure records have explicit audit, import, export and deletion
    # actions; they must not collapse into the generic workshop contract.
    add_many(
        "GET",
        (
            "/pressure/audit/stats",
            "/pressure/dashboard",
            "/pressure/data-master",
            "/pressure/notifications",
            "/pressure/ocr-tasks",
            "/pressure/ocr-tasks/{task_id}",
            "/pressure/point-mappings",
            "/pressure/point-mappings/check-unique",
            "/pressure/point-mappings/{mapping_id}",
            "/pressure/data-master/{item_id}",
            "/pressure/records",
            "/pressure/records/{record_id}",
            "/pressure/records/merged",
        ),
        pressure_page,
        scope_adapter="production.pressure",
    )
    add(
        "GET",
        "/pressure/records/export/by-area",
        pressure_page,
        "operate",
        "sensitive_export",
        "production.pressure",
    )
    add_many(
        "POST",
        ("/pressure/data-master", "/pressure/ocr-tasks", "/pressure/point-mappings"),
        pressure_page,
        "operate",
        scope_adapter="production.pressure",
    )
    add(
        "POST",
        "/pressure/data-master/batch",
        pressure_page,
        "operate",
        "bulk_import",
        "production.pressure",
    )
    add(
        "POST",
        "/pressure/data-master/batch-delete",
        pressure_page,
        "operate",
        "delete",
        "production.pressure",
    )
    add_many(
        "PUT",
        ("/pressure/data-master/{item_id}", "/pressure/point-mappings/{mapping_id}"),
        pressure_page,
        "operate",
        scope_adapter="production.pressure",
    )
    add_many(
        "DELETE",
        ("/pressure/data-master/{item_id}", "/pressure/point-mappings/{mapping_id}"),
        pressure_page,
        "operate",
        "delete",
        "production.pressure",
    )
    add_many(
        "PATCH",
        (
            "/pressure/notifications/read-all",
            "/pressure/notifications/{notification_id}/read",
        ),
        pressure_page,
        "operate",
        scope_adapter="production.pressure",
    )
    add(
        "POST",
        "/pressure/ocr-tasks/{task_id}/submit",
        pressure_page,
        "operate",
        "bulk_import",
        "production.pressure",
    )
    add(
        "PATCH",
        "/pressure/records/batch-audit",
        pressure_page,
        "operate",
        "approve",
        "production.pressure",
    )
    add(
        "POST",
        "/pressure/records/batch-delete",
        pressure_page,
        "operate",
        "delete",
        "production.pressure",
    )
    add(
        "POST",
        "/pressure/records/manual",
        pressure_page,
        "operate",
        scope_adapter="production.pressure",
    )
    add(
        "POST",
        "/pressure/records/manual/batch",
        pressure_page,
        "operate",
        "bulk_import",
        "production.pressure",
    )
    add(
        "POST",
        "/pressure/records/merged/batch-delete",
        pressure_page,
        "operate",
        "delete",
        "production.pressure",
    )
    add(
        "POST",
        "/pressure/records/merged/delete",
        pressure_page,
        "operate",
        "delete",
        "production.pressure",
    )
    add(
        "POST",
        "/pressure/records/merged/update",
        pressure_page,
        "operate",
        scope_adapter="production.pressure",
    )
    add(
        "POST",
        "/pressure/records/ocr",
        pressure_page,
        "operate",
        "bulk_import",
        "production.pressure",
    )
    add(
        "DELETE",
        "/pressure/records/{record_id}",
        pressure_page,
        "operate",
        "delete",
        "production.pressure",
    )
    add(
        "PATCH",
        "/pressure/records/{record_id}/audit",
        pressure_page,
        "operate",
        "approve",
        "production.pressure",
    )

    # Label verification is a production workflow.  The route is mounted
    # under /production so the page grant and the endpoint module stay aligned.
    add_many(
        "GET",
        (
            "/label-verifications",
            "/label-verifications/statistics",
            "/label-verifications/batch/{batch_number}",
            "/label-verifications/{verification_id}",
        ),
        label_page,
        scope_adapter="production.label_verification",
    )
    add(
        "POST",
        "/label-verifications",
        label_page,
        "operate",
        scope_adapter="production.label_verification",
    )
    add(
        "PUT",
        "/label-verifications/{verification_id}",
        label_page,
        "operate",
        scope_adapter="production.label_verification",
    )
    add(
        "DELETE",
        "/label-verifications/{verification_id}",
        label_page,
        "operate",
        "delete",
        "production.label_verification",
    )
    add_many(
        "POST",
        (
            "/label-verifications/upload-video",
            "/label-verifications/analyze-video",
            "/label-verifications/auto-compare",
        ),
        label_page,
        "operate",
        scope_adapter="production.label_verification",
    )

    return _module_api_bindings("production", rules)


PAGE_API_BINDINGS += tuple(
    replace(
        binding,
        sensitive_action=None,
        action_selector=BooleanActionSelector("approve", "approve", "reject"),
    )
    if binding.method == "POST"
    and binding.route_path == "/api/v1/production/dr/schedule/tasks/{batch_no}/approve"
    else replace(
        binding,
        sensitive_action=None,
        action_selector=EnumActionSelector(
            "status",
            (("approved", "approve"), ("rejected", "reject")),
        ),
    )
    if binding.method == "PATCH"
    and binding.route_path
    in {
        "/api/v1/production/pressure/records/{record_id}/audit",
        "/api/v1/production/pressure/records/batch-audit",
    }
    else binding
    for binding in _production_api_bindings()
)


def _warehouse_api_bindings() -> tuple[PageApiBinding, ...]:
    all_pages = tuple(page.page_key for page in PAGES_BY_MODULE["warehouse"])
    material_pages = tuple(WAREHOUSE_MATERIAL_PAGE_ALIASES)
    summary_pages = (
        "warehouse:materials:raw-summary",
        "warehouse:hardware:hardware-hardware-summary",
        "warehouse:product-inventory:product-summary",
    )
    raw_summary = ("warehouse:materials:raw-summary",)
    packaging_summary = ("warehouse:materials:packaging-summary",)
    product_summary = ("warehouse:product-inventory:product-summary",)
    ai_page = ("warehouse:ai-analysis",)
    settings_page = ("warehouse:warehouse-settings",)
    page_data_read_pages = material_pages + settings_page
    rules: list[tuple[str, str, tuple[str, ...], str, str | None, str]] = [
        ("GET", "/", all_pages, "query", None, "warehouse.module"),
        ("GET", "/dashboard", summary_pages, "query", None, "warehouse.dashboard"),
        (
            "GET",
            "/inspection-progress/overview",
            summary_pages,
            "query",
            None,
            "warehouse.inspection_progress",
        ),
        (
            "GET",
            "/inspection-progress/ai-analysis",
            summary_pages,
            "query",
            None,
            "warehouse.inspection_progress",
        ),
        ("GET", "/raw-materials", raw_summary, "query", None, "warehouse.material"),
        (
            "GET",
            "/packaging-materials",
            packaging_summary,
            "query",
            None,
            "warehouse.material",
        ),
        ("GET", "/products", product_summary, "query", None, "warehouse.product"),
        (
            "GET",
            "/person-avatar-map",
            material_pages,
            "query",
            None,
            "warehouse.person_directory",
        ),
        ("GET", "/ai/anomalies", ai_page, "query", None, "warehouse.ai"),
        (
            "GET",
            "/ai/hardware-cost-anomalies",
            ai_page,
            "query",
            None,
            "warehouse.ai",
        ),
        (
            "GET",
            "/ai/hardware-cost-summary",
            ai_page,
            "query",
            None,
            "warehouse.ai",
        ),
        ("GET", "/ai/report", ai_page, "query", None, "warehouse.ai"),
        ("GET", "/ai/summary", ai_page, "query", None, "warehouse.ai"),
        (
            "GET",
            "/ai/trend-anomalies",
            ai_page,
            "query",
            None,
            "warehouse.ai",
        ),
        (
            "GET",
            "/ai/trend-product-lines",
            ai_page,
            "query",
            None,
            "warehouse.ai",
        ),
        ("GET", "/ai/trend-summary", ai_page, "query", None, "warehouse.ai"),
        (
            "GET",
            "/analysis/profiles/{profile_id}",
            ai_page,
            "query",
            None,
            "warehouse.ai",
        ),
        (
            "GET",
            "/analysis/profiles/{profile_id}/prompts",
            ai_page,
            "query",
            None,
            "warehouse.ai",
        ),
        (
            "GET",
            "/analysis/runs/{run_id}",
            ai_page,
            "query",
            None,
            "warehouse.ai",
        ),
        ("POST", "/ai/chat", ai_page, "operate", None, "warehouse.ai"),
        ("POST", "/analytics/query", ai_page, "operate", None, "warehouse.ai"),
        # Creating a profile publishes its initial prompt in the same transaction.
        ("POST", "/analysis/profiles", ai_page, "operate", "publish", "warehouse.ai"),
        (
            "POST",
            "/analysis/profiles/{profile_id}/prompts",
            ai_page,
            "operate",
            None,
            "warehouse.ai",
        ),
        (
            "POST",
            "/analysis/profiles/{profile_id}/prompts/{prompt_id}/publish",
            ai_page,
            "operate",
            "publish",
            "warehouse.ai",
        ),
        (
            "POST",
            "/analysis/profiles/{profile_id}/run",
            ai_page,
            "operate",
            None,
            "warehouse.ai",
        ),
        ("GET", "/feishu-config", settings_page, "query", None, "warehouse.settings"),
        (
            "PUT",
            "/feishu-config",
            settings_page,
            "operate",
            "sync_config",
            "warehouse.settings",
        ),
        (
            "POST",
            "/feishu-config/test",
            settings_page,
            "operate",
            "sync_config",
            "warehouse.settings",
        ),
        ("GET", "/feishu/roots", settings_page, "query", None, "warehouse.settings"),
        (
            "POST",
            "/feishu/roots",
            settings_page,
            "operate",
            "sync_config",
            "warehouse.settings",
        ),
        (
            "DELETE",
            "/feishu/roots/{root_id}",
            settings_page,
            "operate",
            "delete",
            "warehouse.settings",
        ),
        (
            "POST",
            "/feishu/roots/{root_id}/discover",
            settings_page,
            "operate",
            "sync_config",
            "warehouse.settings",
        ),
        ("GET", "/feishu/tables", settings_page, "query", None, "warehouse.settings"),
        (
            "GET",
            "/feishu/tables/{table_id}/records",
            settings_page,
            "query",
            None,
            "warehouse.settings",
        ),
        (
            "POST",
            "/feishu/tables/{table_id}/sync",
            settings_page,
            "operate",
            "sync_config",
            "warehouse.settings",
        ),
        (
            "GET",
            "/feishu/ws/status",
            settings_page,
            "query",
            None,
            "warehouse.settings",
        ),
        (
            "POST",
            "/feishu/ws/restart",
            settings_page,
            "operate",
            "sync_config",
            "warehouse.settings",
        ),
        (
            "GET",
            "/page-data/{page_key}",
            page_data_read_pages,
            "query",
            None,
            "warehouse.page_mapping",
        ),
        (
            "PUT",
            "/page-data/{page_key}",
            settings_page,
            "operate",
            "sync_config",
            "warehouse.page_mapping",
        ),
        (
            "GET",
            "/page-data/{page_key}/{binding_id}/field-values/{field_id}",
            material_pages,
            "query",
            None,
            "warehouse.material_page_department",
        ),
        (
            "GET",
            "/page-data/{page_key}/{binding_id}/record/{record_id}",
            material_pages,
            "query",
            None,
            "warehouse.material_page_department",
        ),
        (
            "GET",
            "/page-data/{page_key}/{binding_id}/record/{record_id}/attachments/{field_id}/{file_token}",
            material_pages,
            "query",
            None,
            "warehouse.material_page_department",
        ),
        (
            "GET",
            "/page-data/{page_key}/{binding_id}/record/{record_id}"
            "/attachments/{field_id}/{file_token}/thumb",
            material_pages,
            "query",
            None,
            "warehouse.material_page_department",
        ),
        (
            "GET",
            "/page-data/{page_key}/{binding_id}/records",
            material_pages,
            "query",
            None,
            "warehouse.material_page_department",
        ),
        (
            "GET",
            "/page-feishu-configs",
            settings_page,
            "query",
            None,
            "warehouse.page_mapping",
        ),
        (
            "GET",
            "/page-feishu-configs/tables",
            settings_page,
            "query",
            None,
            "warehouse.page_mapping",
        ),
        (
            "PUT",
            "/page-feishu-configs/{page_key}",
            settings_page,
            "operate",
            "sync_config",
            "warehouse.page_mapping",
        ),
        (
            "GET",
            "/liquid-weigh-notify-settings",
            settings_page,
            "query",
            None,
            "warehouse.settings",
        ),
        (
            "PUT",
            "/liquid-weigh-notify-settings",
            settings_page,
            "operate",
            "sync_config",
            "warehouse.settings",
        ),
        (
            "GET",
            "/liquid-weigh-notify-contacts",
            settings_page,
            "query",
            None,
            "warehouse.settings",
        ),
    ]
    return _module_api_bindings("warehouse", rules)


def _registration_api_bindings() -> tuple[PageApiBinding, ...]:
    all_pages = tuple(page.page_key for page in PAGES_BY_MODULE["registration"])
    project_pages = tuple(
        page.page_key
        for page in PAGES_BY_MODULE["registration"]
        if ":project:project-ledger:" in page.page_key
    )
    declaration_pages = tuple(
        page.page_key
        for page in PAGES_BY_MODULE["registration"]
        if ":project:declaration-progress:" in page.page_key
    )
    project_ledger_pages = tuple(
        page.page_key
        for page in PAGES_BY_MODULE["registration"]
        if ":project:project-ledger:" in page.page_key
    )
    authorization_page = ("registration:authorization-letter",)
    certificate_pages = tuple(
        page.page_key
        for page in PAGES_BY_MODULE["registration"]
        if page.page_key.startswith("registration:certificate-management:")
    )
    fee_ledger_page = ("registration:fees:fee-ledger",)
    inspection_contacts_page = ("registration:fees:inspection-contacts",)
    knowledge_page = ("registration:knowledge",)
    settings_page = ("registration:registration-settings",)
    rules: list[tuple[str, str, tuple[str, ...], str, str | None, str]] = [
        ("GET", "/", all_pages, "query", None, "registration.module"),
        (
            "GET",
            "/project/overview",
            project_pages,
            "query",
            None,
            "registration.project",
        ),
        (
            "GET",
            "/project-ledger/entries/{record_id}/history",
            project_pages,
            "query",
            None,
            "registration.project",
        ),
        (
            "GET",
            "/project-ledger/overview",
            project_pages,
            "query",
            None,
            "registration.project",
        ),
        (
            "GET",
            "/project-ledger/sheets/{sheet_key}",
            project_pages,
            "query",
            None,
            "registration.project",
        ),
        (
            "GET",
            "/project-ledger/workbook",
            project_pages,
            "query",
            None,
            "registration.project",
        ),
        (
            "GET",
            "/project-ledger/workbook/export",
            project_pages,
            "operate",
            "sensitive_export",
            "registration.project",
        ),
        (
            "POST",
            "/project-ledger/entries",
            project_pages,
            "operate",
            None,
            "registration.project",
        ),
        (
            "POST",
            "/project-ledger/entries/{record_id}/sub-records",
            project_pages,
            "operate",
            None,
            "registration.project",
        ),
        (
            "POST",
            "/project-ledger/workbook/import",
            project_pages,
            "operate",
            "bulk_import",
            "registration.project",
        ),
        (
            "PUT",
            "/project-ledger/entries/{record_id}",
            project_pages,
            "operate",
            None,
            "registration.project",
        ),
        (
            "DELETE",
            "/project-ledger/entries/{record_id}",
            project_pages,
            "operate",
            "delete",
            "registration.project",
        ),
        (
            "GET",
            "/declaration-progress/entries/{record_id}/history",
            declaration_pages,
            "query",
            None,
            "registration.declaration",
        ),
        (
            "GET",
            "/declaration-progress/overview",
            declaration_pages + project_ledger_pages,
            "query",
            None,
            "registration.declaration",
        ),
        (
            "GET",
            "/declaration-progress/sheets/{sheet_key}",
            declaration_pages,
            "query",
            None,
            "registration.declaration",
        ),
        (
            "GET",
            "/declaration-progress/workbook",
            declaration_pages,
            "query",
            None,
            "registration.declaration",
        ),
        (
            "GET",
            "/declaration-progress/workbook/export",
            declaration_pages,
            "operate",
            "sensitive_export",
            "registration.declaration",
        ),
        (
            "POST",
            "/declaration-progress/entries",
            declaration_pages,
            "operate",
            None,
            "registration.declaration",
        ),
        (
            "POST",
            "/declaration-progress/entries/{record_id}/sub-records",
            declaration_pages,
            "operate",
            None,
            "registration.declaration",
        ),
        (
            "POST",
            "/declaration-progress/workbook/import",
            declaration_pages,
            "operate",
            "bulk_import",
            "registration.declaration",
        ),
        (
            "PUT",
            "/declaration-progress/entries/{record_id}",
            declaration_pages,
            "operate",
            None,
            "registration.declaration",
        ),
        (
            "DELETE",
            "/declaration-progress/entries/{record_id}",
            declaration_pages,
            "operate",
            "delete",
            "registration.declaration",
        ),
        (
            "GET",
            "/drugs/",
            declaration_pages,
            "query",
            None,
            "registration.declaration",
        ),
        (
            "GET",
            "/drugs/nodes",
            declaration_pages,
            "query",
            None,
            "registration.declaration",
        ),
        (
            "GET",
            "/drugs/{drug_id}",
            declaration_pages,
            "query",
            None,
            "registration.declaration",
        ),
        (
            "POST",
            "/drugs/",
            declaration_pages,
            "operate",
            None,
            "registration.declaration",
        ),
        (
            "PUT",
            "/drugs/{drug_id}",
            declaration_pages,
            "operate",
            None,
            "registration.declaration",
        ),
        (
            "DELETE",
            "/drugs/{drug_id}",
            declaration_pages,
            "operate",
            "delete",
            "registration.declaration",
        ),
        (
            "GET",
            "/authorization-letters",
            authorization_page,
            "query",
            None,
            "registration.authorization",
        ),
        (
            "GET",
            "/authorization-letters/fda",
            authorization_page,
            "query",
            None,
            "registration.authorization",
        ),
        (
            "GET",
            "/authorization-letters/fda/export",
            authorization_page,
            "operate",
            "sensitive_export",
            "registration.authorization",
        ),
        (
            "GET",
            "/authorization-letters/ledger",
            authorization_page,
            "query",
            None,
            "registration.authorization",
        ),
        (
            "GET",
            "/authorization-letters/ledger/export",
            authorization_page,
            "operate",
            "sensitive_export",
            "registration.authorization",
        ),
        (
            "GET",
            "/authorization-letters/materials",
            authorization_page,
            "query",
            None,
            "registration.authorization",
        ),
        (
            "GET",
            "/authorization-letters/materials/download",
            authorization_page,
            "operate",
            "sensitive_export",
            "registration.authorization",
        ),
        (
            "GET",
            "/authorization-letters/overview",
            authorization_page,
            "query",
            None,
            "registration.authorization",
        ),
        (
            "GET",
            "/authorization-letters/products",
            authorization_page,
            "query",
            None,
            "registration.authorization",
        ),
        (
            "GET",
            "/authorization-letters/products/{product_name}",
            authorization_page,
            "query",
            None,
            "registration.authorization",
        ),
        (
            "GET",
            "/authorization-letters/{letter_id}",
            authorization_page,
            "query",
            None,
            "registration.authorization",
        ),
        (
            "GET",
            "/authorization-letters/{letter_id}/download",
            authorization_page,
            "operate",
            "sensitive_export",
            "registration.authorization",
        ),
        (
            "POST",
            "/authorization-letters/fda",
            authorization_page,
            "operate",
            None,
            "registration.authorization",
        ),
        (
            "POST",
            "/authorization-letters/generate",
            authorization_page,
            "operate",
            None,
            "registration.authorization",
        ),
        (
            "POST",
            "/authorization-letters/ledger/mains",
            authorization_page,
            "operate",
            None,
            "registration.authorization",
        ),
        (
            "POST",
            "/authorization-letters/ledger/mains/{main_id}/updates",
            authorization_page,
            "operate",
            None,
            "registration.authorization",
        ),
        (
            "PATCH",
            "/authorization-letters/ledger/mains/{main_id}",
            authorization_page,
            "operate",
            None,
            "registration.authorization",
        ),
        (
            "PATCH",
            "/authorization-letters/ledger/updates/{update_id}",
            authorization_page,
            "operate",
            None,
            "registration.authorization",
        ),
        (
            "PUT",
            "/authorization-letters/fda/{entry_id}",
            authorization_page,
            "operate",
            None,
            "registration.authorization",
        ),
        (
            "DELETE",
            "/authorization-letters/fda/{entry_id}",
            authorization_page,
            "operate",
            "delete",
            "registration.authorization",
        ),
        (
            "DELETE",
            "/authorization-letters/ledger/mains/{main_id}",
            authorization_page,
            "operate",
            "delete",
            "registration.authorization",
        ),
        (
            "DELETE",
            "/authorization-letters/ledger/updates/{update_id}",
            authorization_page,
            "operate",
            "delete",
            "registration.authorization",
        ),
        (
            "DELETE",
            "/authorization-letters/{letter_id}",
            authorization_page,
            "operate",
            "delete",
            "registration.authorization",
        ),
        (
            "GET",
            "/certificate-management/overview",
            certificate_pages,
            "query",
            None,
            "registration.certificate",
        ),
        (
            "GET",
            "/certificate-management/sheets/{sheet_key}",
            certificate_pages,
            "query",
            None,
            "registration.certificate",
        ),
        (
            "GET",
            "/certificate-management/workbook",
            certificate_pages,
            "query",
            None,
            "registration.certificate",
        ),
        (
            "GET",
            "/certificate-management/workbook/export",
            certificate_pages,
            "operate",
            "sensitive_export",
            "registration.certificate",
        ),
        (
            "POST",
            "/certificate-management/entries",
            certificate_pages,
            "operate",
            None,
            "registration.certificate",
        ),
        (
            "POST",
            "/certificate-management/workbook/import",
            certificate_pages,
            "operate",
            "bulk_import",
            "registration.certificate",
        ),
        (
            "PUT",
            "/certificate-management/entries/{entry_id}",
            certificate_pages,
            "operate",
            None,
            "registration.certificate",
        ),
        (
            "DELETE",
            "/certificate-management/entries/{entry_id}",
            certificate_pages,
            "operate",
            "delete",
            "registration.certificate",
        ),
        (
            "GET",
            "/certificate-management/reminder-recipients",
            settings_page,
            "query",
            None,
            "registration.settings",
        ),
        (
            "GET",
            "/certificate-management/reminder-settings",
            settings_page + certificate_pages,
            "query",
            None,
            "registration.settings",
        ),
        (
            "PUT",
            "/certificate-management/reminder-settings",
            settings_page,
            "operate",
            "sync_config",
            "registration.settings",
        ),
        (
            "POST",
            "/certificate-management/reminder-settings/test",
            settings_page,
            "operate",
            "sync_config",
            "registration.settings",
        ),
        (
            "GET",
            "/certificate-management/reminder-dispatches",
            settings_page,
            "query",
            None,
            "registration.settings",
        ),
        (
            "POST",
            "/certificate-management/reminder-dispatches/{dispatch_id}/review",
            settings_page,
            "operate",
            "sync_config",
            "registration.settings",
        ),
        (
            "GET",
            "/regulatory-notification-dispatches",
            settings_page,
            "query",
            None,
            "registration.settings",
        ),
        (
            "POST",
            "/regulatory-notification-dispatches/{dispatch_id}/review",
            settings_page,
            "operate",
            "sync_config",
            "registration.settings",
        ),
        (
            "GET",
            "/fees/dashboard",
            fee_ledger_page,
            "query",
            None,
            "registration.fees",
        ),
        ("GET", "/fees/entries", fee_ledger_page, "query", None, "registration.fees"),
        (
            "GET",
            "/fees/entries/{entry_id}",
            fee_ledger_page,
            "query",
            None,
            "registration.fees",
        ),
        ("GET", "/fees/overview", fee_ledger_page, "query", None, "registration.fees"),
        (
            "POST",
            "/fees/entries",
            fee_ledger_page,
            "operate",
            None,
            "registration.fees",
        ),
        (
            "PUT",
            "/fees/entries/{entry_id}",
            fee_ledger_page,
            "operate",
            None,
            "registration.fees",
        ),
        (
            "DELETE",
            "/fees/entries/{entry_id}",
            fee_ledger_page,
            "operate",
            "delete",
            "registration.fees",
        ),
        (
            "GET",
            "/fees/inspection-contacts",
            inspection_contacts_page,
            "query",
            None,
            "registration.fees",
        ),
        (
            "GET",
            "/fees/inspection-contacts/{contact_id}",
            inspection_contacts_page,
            "query",
            None,
            "registration.fees",
        ),
        (
            "POST",
            "/fees/inspection-contacts",
            inspection_contacts_page,
            "operate",
            None,
            "registration.fees",
        ),
        (
            "PUT",
            "/fees/inspection-contacts/{contact_id}",
            inspection_contacts_page,
            "operate",
            None,
            "registration.fees",
        ),
        (
            "DELETE",
            "/fees/inspection-contacts/{contact_id}",
            inspection_contacts_page,
            "operate",
            "delete",
            "registration.fees",
        ),
        (
            "GET",
            "/knowledge/articles",
            knowledge_page,
            "query",
            None,
            "registration.knowledge",
        ),
        (
            "GET",
            "/knowledge/articles/{article_id}",
            knowledge_page,
            "query",
            None,
            "registration.knowledge",
        ),
        (
            "GET",
            "/knowledge/articles/{article_id}/attachments",
            knowledge_page,
            "query",
            None,
            "registration.knowledge",
        ),
        (
            "GET",
            "/knowledge/articles/{article_id}/comments",
            knowledge_page,
            "query",
            None,
            "registration.knowledge",
        ),
        (
            "GET",
            "/knowledge/attachments/{attachment_id}",
            knowledge_page,
            "query",
            None,
            "registration.knowledge",
        ),
        (
            "GET",
            "/knowledge/attachments/{attachment_id}/preview",
            knowledge_page,
            "operate",
            "sensitive_export",
            "registration.knowledge",
        ),
        (
            "GET",
            "/knowledge/categories",
            knowledge_page,
            "query",
            None,
            "registration.knowledge",
        ),
        (
            "GET",
            "/knowledge/overview",
            knowledge_page,
            "query",
            None,
            "registration.knowledge",
        ),
        (
            "GET",
            "/knowledge/tasks/{task_id}",
            knowledge_page,
            "query",
            None,
            "registration.knowledge",
        ),
        (
            "POST",
            "/knowledge/articles",
            knowledge_page,
            "operate",
            None,
            "registration.knowledge",
        ),
        (
            "POST",
            "/knowledge/articles/extract",
            knowledge_page,
            "operate",
            None,
            "registration.knowledge",
        ),
        (
            "POST",
            "/knowledge/articles/{article_id}/attachments",
            knowledge_page,
            "operate",
            None,
            "registration.knowledge",
        ),
        (
            "POST",
            "/knowledge/articles/{article_id}/comments",
            knowledge_page,
            "operate",
            None,
            "registration.knowledge",
        ),
        (
            "POST",
            "/knowledge/attachments/{attachment_id}/summarize",
            knowledge_page,
            "operate",
            None,
            "registration.knowledge",
        ),
        (
            "POST",
            "/knowledge/categories",
            knowledge_page,
            "operate",
            None,
            "registration.knowledge",
        ),
        (
            "PUT",
            "/knowledge/articles/{article_id}",
            knowledge_page,
            "operate",
            None,
            "registration.knowledge",
        ),
        (
            "PUT",
            "/knowledge/categories/{category_id}",
            knowledge_page,
            "operate",
            None,
            "registration.knowledge",
        ),
        (
            "PUT",
            "/knowledge/comments/{comment_id}",
            knowledge_page,
            "operate",
            None,
            "registration.knowledge",
        ),
        (
            "DELETE",
            "/knowledge/articles/{article_id}",
            knowledge_page,
            "operate",
            "delete",
            "registration.knowledge",
        ),
        (
            "DELETE",
            "/knowledge/attachments/{attachment_id}",
            knowledge_page,
            "operate",
            "delete",
            "registration.knowledge",
        ),
        (
            "DELETE",
            "/knowledge/categories/{category_id}",
            knowledge_page,
            "operate",
            "delete",
            "registration.knowledge",
        ),
        (
            "DELETE",
            "/knowledge/comments/{comment_id}",
            knowledge_page,
            "operate",
            "delete",
            "registration.knowledge",
        ),
        ("GET", "/holidays/", settings_page, "query", None, "registration.settings"),
        (
            "POST",
            "/holidays/",
            settings_page,
            "operate",
            "sync_config",
            "registration.settings",
        ),
        (
            "PUT",
            "/holidays/{holiday_id}",
            settings_page,
            "operate",
            "sync_config",
            "registration.settings",
        ),
        (
            "DELETE",
            "/holidays/{holiday_id}",
            settings_page,
            "operate",
            "delete",
            "registration.settings",
        ),
        (
            "GET",
            "/reference-standards",
            declaration_pages,
            "query",
            None,
            "registration.declaration",
        ),
        (
            "GET",
            "/reference-standards/{record_id}",
            declaration_pages,
            "query",
            None,
            "registration.declaration",
        ),
        (
            "GET",
            "/reference-standards/{record_id}/download",
            declaration_pages,
            "operate",
            "sensitive_export",
            "registration.declaration",
        ),
        (
            "POST",
            "/reference-standards/generate",
            declaration_pages,
            "operate",
            None,
            "registration.declaration",
        ),
        (
            "POST",
            "/reference-standards/parse-coa",
            declaration_pages,
            "operate",
            None,
            "registration.declaration",
        ),
        (
            "DELETE",
            "/reference-standards/{record_id}",
            declaration_pages,
            "operate",
            "delete",
            "registration.declaration",
        ),
        (
            "GET",
            "/reference-substances/",
            declaration_pages,
            "query",
            None,
            "registration.declaration",
        ),
        (
            "GET",
            "/reference-substances/{substance_id}",
            declaration_pages,
            "query",
            None,
            "registration.declaration",
        ),
        (
            "POST",
            "/reference-substances/",
            declaration_pages,
            "operate",
            None,
            "registration.declaration",
        ),
        (
            "PUT",
            "/reference-substances/{substance_id}",
            declaration_pages,
            "operate",
            None,
            "registration.declaration",
        ),
        (
            "DELETE",
            "/reference-substances/{substance_id}",
            declaration_pages,
            "operate",
            "delete",
            "registration.declaration",
        ),
        (
            "GET",
            "/supplementary-replies",
            declaration_pages,
            "query",
            None,
            "registration.declaration",
        ),
        (
            "GET",
            "/supplementary-replies/{reply_id}",
            declaration_pages,
            "query",
            None,
            "registration.declaration",
        ),
        (
            "GET",
            "/supplementary-replies/{reply_id}/download",
            declaration_pages,
            "operate",
            "sensitive_export",
            "registration.declaration",
        ),
        (
            "POST",
            "/supplementary-replies/generate",
            declaration_pages,
            "operate",
            None,
            "registration.declaration",
        ),
        (
            "DELETE",
            "/supplementary-replies/{reply_id}",
            declaration_pages,
            "operate",
            "delete",
            "registration.declaration",
        ),
        (
            "GET",
            "/validation-audit/tasks",
            declaration_pages,
            "query",
            None,
            "registration.validation_audit",
        ),
        (
            "GET",
            "/validation-audit/tasks/{task_id}",
            declaration_pages,
            "query",
            None,
            "registration.validation_audit",
        ),
        (
            "GET",
            "/validation-audit/tasks/{task_id}/detail",
            declaration_pages,
            "query",
            None,
            "registration.validation_audit",
        ),
        (
            "GET",
            "/validation-audit/tasks/{task_id}/files",
            declaration_pages,
            "query",
            None,
            "registration.validation_audit",
        ),
        (
            "GET",
            "/validation-audit/tasks/{task_id}/issues",
            declaration_pages,
            "query",
            None,
            "registration.validation_audit",
        ),
        (
            "GET",
            "/validation-audit/tasks/{task_id}/report",
            declaration_pages,
            "query",
            None,
            "registration.validation_audit",
        ),
        (
            "POST",
            "/validation-audit/tasks",
            declaration_pages,
            "operate",
            None,
            "registration.validation_audit",
        ),
        (
            "POST",
            "/validation-audit/tasks/{task_id}/audit",
            declaration_pages,
            "operate",
            None,
            "registration.validation_audit",
        ),
        (
            "POST",
            "/validation-audit/tasks/{task_id}/export",
            declaration_pages,
            "operate",
            "sensitive_export",
            "registration.validation_audit",
        ),
        (
            "POST",
            "/validation-audit/tasks/{task_id}/files",
            declaration_pages,
            "operate",
            None,
            "registration.validation_audit",
        ),
        (
            "POST",
            "/validation-audit/tasks/{task_id}/parse",
            declaration_pages,
            "operate",
            None,
            "registration.validation_audit",
        ),
        (
            "PUT",
            "/validation-audit/tasks/{task_id}",
            declaration_pages,
            "operate",
            None,
            "registration.validation_audit",
        ),
        (
            "DELETE",
            "/validation-audit/tasks/{task_id}",
            declaration_pages,
            "operate",
            "delete",
            "registration.validation_audit",
        ),
    ]
    return _module_api_bindings("registration", rules)


PAGE_API_BINDINGS += _warehouse_api_bindings()
PAGE_API_BINDINGS += _registration_api_bindings()


def _regulatory_tracker_api_bindings() -> tuple[PageApiBinding, ...]:
    ledger_page = ("registration:regulation",)
    settings_page = ("registration:registration-settings",)
    rules = (
        ("GET", "/regulatory-tracker/summary", ledger_page, "query", None),
        ("GET", "/regulatory-documents", ledger_page, "query", None),
        ("GET", "/regulatory-documents/{doc_id}", ledger_page, "query", None),
        ("GET", "/sync-jobs", ledger_page, "query", None),
        ("GET", "/regulatory-documents/sync/status", ledger_page, "query", None),
        (
            "GET",
            "/regulatory-documents/notification-status",
            ledger_page,
            "query",
            None,
        ),
        ("PATCH", "/regulatory-documents/{doc_id}/read", ledger_page, "operate", None),
        (
            "POST",
            "/regulatory-documents/{doc_id}/analyze",
            ledger_page,
            "operate",
            None,
        ),
        (
            "GET",
            "/regulatory-documents/{doc_id}/analysis-jobs/{job_id}",
            ledger_page,
            "operate",
            None,
        ),
        ("POST", "/regulatory-documents/sync", ledger_page, "operate", "sync_config"),
        (
            "POST",
            "/regulatory-documents/analyze",
            ledger_page,
            "operate",
            "sync_config",
        ),
        (
            "GET",
            "/regulatory-documents/analysis-jobs/{job_id}",
            ledger_page,
            "operate",
            "sync_config",
        ),
        (
            "POST",
            "/regulatory-documents/backfill-summaries",
            ledger_page,
            "operate",
            "sync_config",
        ),
        (
            "GET",
            "/regulatory-documents/backfill-summaries/{job_id}",
            ledger_page,
            "operate",
            "sync_config",
        ),
        (
            "GET",
            "/regulatory-documents/notification-settings",
            settings_page,
            "query",
            None,
        ),
        (
            "GET",
            "/regulatory-documents/notification-recipients",
            settings_page,
            "query",
            None,
        ),
        (
            "PUT",
            "/regulatory-documents/notification-settings",
            settings_page,
            "operate",
            "sync_config",
        ),
        (
            "POST",
            "/regulatory-documents/notification-settings/test",
            settings_page,
            "operate",
            "sync_config",
        ),
    )
    return tuple(
        PageApiBinding(
            route_path=f"/api/v1{path}",
            method=method,
            page_keys=pages,
            permission=permission,
            sensitive_action=action,
            scope_adapter="regulatory_tracker.global",
        )
        for method, path, pages, permission, action in rules
    )


PAGE_API_BINDINGS += _regulatory_tracker_api_bindings()


def _dossier_writer_api_bindings() -> tuple[PageApiBinding, ...]:
    page = ("registration:dossier-writer",)
    # Dossiers are plant-wide resources with an independent page grant.
    routes = (
        ("GET", "/products", "query", None),
        ("GET", "/products/{dossier_id}", "query", None),
        ("GET", "/products/{dossier_id}/chapters", "query", None),
        ("GET", "/chapters/{chapter_id}", "query", None),
        ("GET", "/chapters/{chapter_id}/assets", "query", None),
        ("GET", "/chapters/{chapter_id}/preview", "query", None),
        ("GET", "/chapters/{chapter_id}/docx-file", "query", None),
        ("GET", "/chapters/{chapter_id}/fill-results", "query", None),
        ("GET", "/chapters/{chapter_code}/field-mappings", "query", None),
        ("GET", "/chapters/{chapter_code}/asset-categories", "query", None),
        ("GET", "/chapters/{chapter_code}/appendix-slots", "query", None),
        ("GET", "/products/{dossier_id}/download", "operate", "sensitive_export"),
        ("POST", "/products", "operate", None),
        ("PUT", "/products/{dossier_id}", "operate", None),
        ("DELETE", "/products/{dossier_id}", "operate", "delete"),
        ("POST", "/products/{dossier_id}/templates", "operate", None),
        ("POST", "/products/{dossier_id}/parse", "operate", None),
        ("POST", "/products/{dossier_id}/export", "operate", "sensitive_export"),
        ("POST", "/products/{dossier_id}/match-assets", "operate", None),
        ("POST", "/chapters/{chapter_id}/assets", "operate", None),
        ("DELETE", "/assets/{asset_id}", "operate", "delete"),
        ("PATCH", "/assets/{asset_id}", "operate", None),
        ("POST", "/chapters/{chapter_id}/fill-fields", "operate", None),
        ("POST", "/field-mappings/init-s6", "operate", "sync_config"),
        ("POST", "/chapters/{chapter_id}/ai-preview", "operate", None),
        ("POST", "/chapters/{chapter_id}/ai-confirm", "operate", None),
        ("POST", "/assets/{asset_id}/split-preview", "operate", None),
        ("POST", "/chapters/{chapter_id}/split-confirm", "operate", None),
    )
    return _module_api_bindings(
        "dossier-writer",
        [
            (method, path, page, permission, action, "dossier_writer.global")
            for method, path, permission, action in routes
        ],
    )


PAGE_API_BINDINGS += _dossier_writer_api_bindings()


def _hr_api_bindings() -> tuple[PageApiBinding, ...]:
    all_pages = tuple(page.page_key for page in PAGES_BY_MODULE["hr"])
    departments = ("hr:departments",)
    profile = ("hr:employee-management:profile",)
    recruitment = ("hr:recruitment",)
    onboarding = ("hr:onboarding",)
    offboarding = ("hr:offboarding",)
    position_transfer = ("hr:position-transfer",)
    contracts = ("hr:contracts:contracts-ledger",)
    contract_approval = ("hr:contracts:contract-approval-results",)
    annual_plan = ("hr:training:annual-plan",)
    sign_in = ("hr:training:sign-in-sheet",)
    new_employee_training = ("hr:training:new-employee-training",)
    training_ledger = ("hr:training:training-ledger",)
    training_ledger_pages = training_ledger + sign_in
    employee_training = ("hr:training:employee-training-list",)
    trainer = ("hr:training:trainer",)
    position_training = ("hr:training:position-training",)
    plan_tracking = ("hr:training:plan-tracking",)
    settings_feishu = ("hr:hr-settings:hr-settings-feishu",)
    settings_reminder = ("hr:hr-settings:hr-settings-reminder",)
    settings_approval = ("hr:hr-settings:hr-settings-approval",)
    settings_mapping = ("hr:hr-settings:hr-settings-dept-mapping",)
    settings_scopes = ("hr:hr-settings:hr-settings-dept-scopes",)
    # 培训各页共用的部门目录只读接口（列表/自定义/映射）允许的页面集合；
    # 浏览器经代理会带上来源页路径，缺登记会导致培训页 403。
    training_departments_pages = (
        annual_plan
        + sign_in
        + new_employee_training
        + training_ledger
        + employee_training
        + trainer
        + position_training
        + plan_tracking
        + settings_mapping
        + settings_scopes
        + settings_reminder
    )
    rules: list[tuple[str, str, tuple[str, ...], str, str | None, str]] = []

    def add(
        method: str,
        path: str,
        pages: tuple[str, ...],
        permission: str = "query",
        sensitive_action: str | None = None,
        scope_adapter: str = "hr.not_applicable",
    ) -> None:
        rules.append((method, path, pages, permission, sensitive_action, scope_adapter))

    def add_many(
        method: str,
        paths: tuple[str, ...],
        pages: tuple[str, ...],
        permission: str = "query",
        sensitive_action: str | None = None,
        scope_adapter: str = "hr.not_applicable",
    ) -> None:
        for path in paths:
            add(method, path, pages, permission, sensitive_action, scope_adapter)

    add("GET", "/", all_pages, scope_adapter="hr.module")

    add_many(
        "GET",
        (
            "/departments/org-tree",
            "/departments/sync-status",
            "/departments/{department_id}",
            "/new/departments",
            "/teams",
            "/teams/{team_id}",
        ),
        departments + onboarding + contract_approval,
        scope_adapter="hr.department_tree",
    )
    add(
        "GET",
        "/departments",
        departments + onboarding + contract_approval + profile,
        scope_adapter="hr.department_tree",
    )
    add(
        "GET",
        "/departments/tree",
        departments + onboarding + contract_approval + settings_reminder,
        scope_adapter="hr.department_tree",
    )
    add_many(
        "POST",
        ("/departments", "/teams"),
        departments,
        permission="operate",
        scope_adapter="hr.department_tree",
    )
    add(
        "POST",
        "/departments/sync-from-feishu",
        departments,
        "operate",
        "sync_config",
        "hr.department_tree",
    )
    add_many(
        "PUT",
        ("/departments/{department_id}", "/teams/{team_id}"),
        departments,
        permission="operate",
        scope_adapter="hr.department_tree",
    )
    add_many(
        "DELETE",
        ("/departments/{department_id}", "/teams/{team_id}"),
        departments,
        permission="operate",
        sensitive_action="delete",
        scope_adapter="hr.department_tree",
    )

    add_many(
        "GET",
        (
            "/employees/contract-expiring",
            "/employees/contract-expiring/push-status",
            "/employees/filter-options",
            "/employees/max-seq",
            "/employees/sync-status",
            "/new/employees",
        ),
        profile,
        scope_adapter="hr.employee_department",
    )
    # 培训资料页「拉取新员工」按入职日期取新员工名单，与员工档案页共用
    add(
        "GET",
        "/employees/new-hires",
        profile + sign_in,
        scope_adapter="hr.employee_department",
    )
    add(
        "GET",
        "/employees/contract-expiring/export",
        profile,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.employee_department",
    )
    add_many(
        "POST",
        (
            "/employees/contract-expiring/push-notify",
            "/employees/contract-expiring/template",
            "/employees/public-create",
        ),
        profile,
        permission="operate",
        scope_adapter="hr.employee_department",
    )
    add(
        "POST",
        "/employees/sync-from-feishu",
        profile,
        "operate",
        "sync_config",
        "hr.employee_department",
    )

    add_many(
        "GET",
        ("/candidates", "/candidates/{record_id}", "/jobs", "/jobs/{record_id}"),
        recruitment + onboarding,
        scope_adapter="hr.recruitment_record",
    )
    add(
        "GET",
        "/candidates/sync-from-feishu",
        recruitment,
        "operate",
        "sync_config",
        "hr.recruitment_record",
    )
    add(
        "GET",
        "/candidates/{record_id}/resume-file",
        recruitment,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.recruitment_record",
    )
    add_many(
        "GET",
        ("/email/config", "/email/offer-template"),
        recruitment + settings_feishu,
        scope_adapter="hr.recruitment_record",
    )
    add_many(
        "POST",
        (
            "/candidates/ai-analyze-batch",
            "/candidates/{candidate_id}/send-notice",
            "/jobs",
            "/email/fetch-now",
            "/email/send-offer",
        ),
        recruitment,
        permission="operate",
        scope_adapter="hr.recruitment_record",
    )
    add_many(
        "POST",
        ("/email/config/test", "/email/upload-offer-template"),
        recruitment + settings_feishu,
        permission="operate",
        scope_adapter="hr.recruitment_record",
    )
    add(
        "PUT",
        "/candidates/{record_id}",
        recruitment,
        "operate",
        scope_adapter="hr.recruitment_record",
    )
    add(
        "PUT",
        "/jobs/{record_id}",
        recruitment,
        "operate",
        scope_adapter="hr.recruitment_record",
    )
    add(
        "PUT",
        "/email/config",
        recruitment + settings_feishu,
        "operate",
        "sync_config",
        "hr.recruitment_record",
    )
    add(
        "DELETE",
        "/candidates/{record_id}",
        recruitment,
        "operate",
        "delete",
        "hr.recruitment_record",
    )

    add_many(
        "GET",
        (
            "/onboarding",
            "/onboarding-records",
            "/onboarding-records/form-url",
            "/onboarding-records/sync-status",
            "/onboarding-records/{record_id}",
            "/onboarding/{record_id}",
            "/new/onboarding-records",
        ),
        onboarding,
        scope_adapter="hr.employee_department",
    )
    add(
        "GET",
        "/onboarding/names",
        onboarding + profile,
        scope_adapter="hr.employee_department",
    )
    add(
        "GET",
        "/employees/{employee_id}/onboarding-evaluation",
        profile,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.employee_department",
    )
    add(
        "GET",
        "/onboarding/{record_id}/attachments/{file_token}/content",
        onboarding,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.employee_department",
    )
    add_many(
        "POST",
        (
            "/onboarding/attachments",
            "/onboarding-evaluation",
        ),
        onboarding,
        permission="operate",
        scope_adapter="hr.employee_department",
    )
    add(
        "POST",
        "/onboarding/from-interview",
        onboarding + recruitment,
        permission="operate",
        scope_adapter="hr.employee_department",
    )
    add(
        "POST",
        "/onboarding-records/sync-from-feishu",
        onboarding,
        "operate",
        "sync_config",
        "hr.employee_department",
    )
    add(
        "POST",
        "/onboarding/{record_id}/sync-to-employee",
        onboarding,
        "operate",
        "sync_config",
        "hr.employee_department",
    )
    add(
        "PUT",
        "/onboarding/{record_id}",
        onboarding,
        "operate",
        scope_adapter="hr.employee_department",
    )
    add(
        "DELETE",
        "/onboarding/{record_id}",
        onboarding,
        "operate",
        "delete",
        "hr.employee_department",
    )

    add_many(
        "GET",
        (
            "/departure-records",
            "/departure-records/sync-status",
            "/departure-records/{record_id}",
            "/offboarding-records",
            "/offboarding-records/{record_id}",
            "/new/departure-records",
            "/new/offboarding-records",
            "/turnover-analysis",
        ),
        offboarding,
        scope_adapter="hr.employee_department",
    )
    add_many(
        "POST",
        ("/departure-records", "/offboarding-records"),
        offboarding,
        permission="operate",
        scope_adapter="hr.employee_department",
    )
    add_many(
        "POST",
        (
            "/departure-records/sync-from-feishu",
            "/offboarding-records/sync-from-feishu",
        ),
        offboarding,
        permission="operate",
        sensitive_action="sync_config",
        scope_adapter="hr.employee_department",
    )
    add(
        "POST",
        "/offboarding-records/{record_id}/feishu-write-review",
        offboarding,
        permission="operate",
        sensitive_action="sync_config",
        scope_adapter="hr.employee_department",
    )
    add(
        "POST",
        "/offboarding-records/{record_id}/certificate",
        offboarding,
        permission="operate",
        scope_adapter="hr.employee_department",
    )
    add_many(
        "PUT",
        ("/departure-records/{record_id}", "/offboarding-records/{record_id}"),
        offboarding,
        permission="operate",
        scope_adapter="hr.employee_department",
    )
    add_many(
        "DELETE",
        ("/departure-records/{record_id}", "/offboarding-records/{record_id}"),
        offboarding,
        permission="operate",
        sensitive_action="delete",
        scope_adapter="hr.employee_department",
    )

    add_many(
        "GET",
        (
            "/position-transfers",
            "/position-transfers/approvals",
            "/position-transfers/{record_id}",
        ),
        position_transfer,
        scope_adapter="hr.employee_department",
    )
    add(
        "GET",
        "/position-transfers/{record_id}/export",
        position_transfer,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.employee_department",
    )
    add_many(
        "POST",
        ("/position-transfers", "/position-transfers/{record_id}/submit"),
        position_transfer,
        permission="operate",
        scope_adapter="hr.employee_department",
    )
    add(
        "POST",
        "/position-transfers/sync-from-feishu",
        position_transfer,
        "operate",
        "sync_config",
        "hr.employee_department",
    )
    add(
        "POST",
        "/position-transfers/{record_id}/approve-node",
        position_transfer,
        "operate",
        "approve",
        "hr.employee_department",
    )
    add(
        "POST",
        "/position-transfers/{record_id}/reject-node",
        position_transfer,
        "operate",
        "reject",
        "hr.employee_department",
    )
    add(
        "PUT",
        "/position-transfers/{record_id}",
        position_transfer,
        "operate",
        scope_adapter="hr.employee_department",
    )
    add(
        "DELETE",
        "/position-transfers/{record_id}",
        position_transfer,
        "operate",
        "delete",
        "hr.employee_department",
    )

    add_many(
        "GET",
        ("/contracts", "/contracts/{record_id}"),
        contracts,
        scope_adapter="hr.employee_department",
    )
    add(
        "GET",
        "/contracts/approval-results",
        contract_approval,
        scope_adapter="hr.contract_approval",
    )
    add(
        "GET",
        "/contracts/approval-results/export",
        contract_approval,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.contract_approval",
    )
    add_many(
        "POST",
        ("/contracts", "/contracts/{record_id}/renew"),
        contracts,
        permission="operate",
        scope_adapter="hr.employee_department",
    )
    add_many(
        "POST",
        ("/contracts/sync-from-feishu", "/contracts/sync-from-onboarding"),
        contracts,
        permission="operate",
        sensitive_action="sync_config",
        scope_adapter="hr.employee_department",
    )
    add_many(
        "PUT",
        ("/contracts/{record_id}", "/contracts/{record_id}/sign-status"),
        contracts,
        permission="operate",
        scope_adapter="hr.employee_department",
    )
    add(
        "DELETE",
        "/contracts/{record_id}",
        contracts,
        "operate",
        "delete",
        "hr.employee_department",
    )

    add_many(
        "GET",
        (
            "/annual-training-plans",
            "/annual-training-plans/{plan_id}",
            "/annual-training-plans/{plan_id}/attachment-sections",
            "/annual-training-plans/{plan_id}/attachments",
            "/annual-training-plans/{plan_id}/items",
        ),
        # 培训资料页按级别/年度加载计划与附件章节作为培训内容来源
        annual_plan + sign_in,
        scope_adapter="hr.training_department",
    )
    add_many(
        "GET",
        (
            "/annual-training-plans/{plan_id}/export",
            "/annual-training-plan-attachments/{attachment_id}/download",
            "/annual-training-plan-attachments/{attachment_id}/preview",
        ),
        annual_plan,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.training_department",
    )
    # 附件条目预览：培训资料页（签到表）"选择培训附件内容"弹窗按条目解析附件清单，
    # 与年度计划页共用同一端点，需同时登记两个页面上下文，否则培训资料页调用 403
    add(
        "GET",
        "/plan-attachment-sections/{section_id}/preview",
        annual_plan + sign_in,
        "operate",
        "sensitive_export",
        "hr.training_department",
    )
    add_many(
        "POST",
        ("/annual-training-plans", "/annual-training-plans/{plan_id}/attachments"),
        annual_plan,
        permission="operate",
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/annual-training-plans/import",
        annual_plan,
        "operate",
        "bulk_import",
        "hr.training_department",
    )
    add(
        "POST",
        "/annual-training-plan-attachments/mark-ledger-imported",
        annual_plan,
        "operate",
        "bulk_import",
        "hr.training_department",
    )
    add_many(
        "PUT",
        (
            "/annual-training-plans/{plan_id}",
            "/annual-training-plans/{plan_id}/items/batch",
        ),
        annual_plan,
        permission="operate",
        scope_adapter="hr.training_department",
    )
    add_many(
        "DELETE",
        (
            "/annual-training-plans/{plan_id}",
            "/annual-training-plan-attachments/{attachment_id}",
        ),
        annual_plan,
        permission="operate",
        sensitive_action="delete",
        scope_adapter="hr.training_department",
    )

    add_many(
        "GET",
        (
            "/new-employee-training/available-trainees",
            "/new-employee-training/plans",
            "/new-employee-training/plans/{plan_id}",
            "/new-employee-training/stats",
        ),
        new_employee_training,
        scope_adapter="hr.training_department",
    )
    add(
        "GET",
        "/new-employee-training/employee-candidates",
        new_employee_training,
        permission="operate",
        scope_adapter="hr.training_department",
    )
    add(
        "GET",
        "/new-employee-training/plans/{plan_id}/export-confirmation",
        new_employee_training,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.training_department",
    )
    add_many(
        "POST",
        (
            "/new-employee-training/plans/generate",
            "/new-employee-training/plans/manual-add",
            "/new-employee-training/plans/{plan_id}/items",
            "/new-employee-training/plans/{plan_id}/start-training",
        ),
        new_employee_training,
        permission="operate",
        scope_adapter="hr.training_department",
    )
    add(
        "PUT",
        "/new-employee-training/plans/{plan_id}",
        new_employee_training,
        "operate",
        scope_adapter="hr.training_department",
    )
    add(
        "DELETE",
        "/new-employee-training/plans/{plan_id}",
        new_employee_training,
        "operate",
        "delete",
        "hr.training_department",
    )

    add_many(
        "GET",
        (
            "/esg-training-records",
            "/esg-training-records/filter-options",
            "/esg-training-records/{record_id}",
        ),
        training_ledger,
        scope_adapter="hr.training_department",
    )
    add(
        "GET",
        "/esg-training-records/export",
        training_ledger,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/esg-training-records",
        training_ledger,
        "operate",
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/esg-training-records/batch-delete",
        training_ledger,
        "operate",
        "delete",
        "hr.training_department",
    )
    add(
        "POST",
        "/esg-training-records/import",
        training_ledger,
        "operate",
        "bulk_import",
        "hr.training_department",
    )
    add(
        "POST",
        "/esg-training-records/sync-from-ledger",
        training_ledger,
        "operate",
        "sync_config",
        "hr.training_department",
    )
    add(
        "PUT",
        "/esg-training-records/{record_id}",
        training_ledger,
        "operate",
        scope_adapter="hr.training_department",
    )
    add(
        "DELETE",
        "/esg-training-records/{record_id}",
        training_ledger,
        "operate",
        "delete",
        "hr.training_department",
    )

    add_many(
        "GET",
        (
            "/training-ledgers",
            "/training-ledgers/pages",
            "/training-ledgers/{record_id}",
        ),
        training_ledger_pages,
        scope_adapter="hr.training_department",
    )
    add_many(
        "GET",
        ("/training-ledgers/export", "/training-ledgers/export-by-dept"),
        training_ledger,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/training-ledgers",
        training_ledger_pages,
        permission="operate",
        scope_adapter="hr.training_department",
    )
    add_many(
        "POST",
        (
            "/training-ledgers/confirm-exam-scores",
            "/training-ledgers/pages",
        ),
        training_ledger,
        permission="operate",
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/training-ledgers/check-conflict",
        training_ledger_pages,
        permission="operate",
        scope_adapter="hr.training_department",
    )
    add(
        "GET",
        "/training-sign-in/employees",
        sign_in,
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/training-ledgers/batch-delete",
        training_ledger,
        "operate",
        "delete",
        "hr.training_department",
    )
    add_many(
        "POST",
        (
            "/training-ledgers/import-by-dept",
            "/training-ledgers/import-confirm",
            "/training-ledgers/import-exam-scores",
            "/training-ledgers/import-preview",
        ),
        training_ledger,
        permission="operate",
        sensitive_action="bulk_import",
        scope_adapter="hr.training_department",
    )
    add(
        "PUT",
        "/training-ledgers/{record_id}",
        training_ledger_pages,
        "operate",
        scope_adapter="hr.training_department",
    )
    add_many(
        "DELETE",
        ("/training-ledgers/by-dept", "/training-ledgers/{record_id}"),
        training_ledger,
        permission="operate",
        sensitive_action="delete",
        scope_adapter="hr.training_department",
    )

    add_many(
        "GET",
        (
            "/ai/exam/generate-written/{job_id}",
            "/training-content-used",
            "/training-documents/{doc_id}",
            "/training-evaluations",
            "/training-evaluations/{evaluation_id}",
            "/training-sessions/drafts",
        ),
        sign_in,
        scope_adapter="hr.training_department",
    )
    add(
        "GET",
        "/training-sessions/{session_id}",
        training_ledger_pages,
        scope_adapter="hr.training_department",
    )
    add(
        "GET",
        "/training-sessions/{session_id}/documents",
        training_ledger_pages,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.training_department",
    )
    add(
        "GET",
        "/training-evaluations/export/{evaluation_id}",
        sign_in,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.training_department",
    )
    add_many(
        "POST",
        (
            "/ai/chat/stream",
            "/ai/exam/extract-text",
            "/ai/exam/generate",
            "/ai/exam/generate-oral",
            "/ai/exam/generate-written",
            "/training-attachment",
            "/training-content-used",
            "/training-documents/upsert",
            "/training-evaluation",
            "/training-evaluations",
            "/training-notification",
            "/training-notifications/send",
            "/training-sessions/upsert",
            "/training-sign-in-sheet",
            "/training-sign-in/import-roster",
        ),
        sign_in,
        permission="operate",
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/training-sessions/from-ledger",
        training_ledger_pages,
        permission="operate",
        scope_adapter="hr.training_department",
    )
    add_many(
        "POST",
        ("/ai/exam/export", "/ai/exam/export-written"),
        sign_in,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.training_department",
    )
    add_many(
        "POST",
        ("/training-oral-exam/export", "/training-practical-exam/export"),
        training_ledger_pages,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/training-practical-exam/import",
        sign_in,
        "operate",
        "bulk_import",
        "hr.training_department",
    )
    add_many(
        "PUT",
        ("/training-evaluations/{evaluation_id}",),
        sign_in,
        permission="operate",
        scope_adapter="hr.training_department",
    )
    add(
        "DELETE",
        "/training-evaluations/{evaluation_id}",
        sign_in,
        "operate",
        "delete",
        "hr.training_department",
    )

    add_many(
        "GET",
        (
            "/training/employee-training-list/members",
            "/training/employee-training-list/records",
            "/training/employee-training-lists",
        ),
        employee_training,
        scope_adapter="hr.training_department",
    )
    add(
        "GET",
        "/training/employee-training-list/export",
        employee_training,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/training/employee-training-list/members",
        employee_training,
        "operate",
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/training/employee-training-list/members/import-feishu",
        employee_training,
        "operate",
        "bulk_import",
        "hr.training_department",
    )
    add(
        "PUT",
        "/training/employee-training-list/members/{member_id}",
        employee_training,
        "operate",
        scope_adapter="hr.training_department",
    )
    add(
        "DELETE",
        "/training/employee-training-list/members/{member_id}",
        employee_training,
        "operate",
        "delete",
        "hr.training_department",
    )

    add_many(
        "GET",
        ("/trainers", "/trainers/{trainer_id}"),
        trainer + sign_in,
        scope_adapter="hr.training_department",
    )
    add(
        "GET",
        "/trainers/export",
        trainer,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/trainers",
        trainer,
        "operate",
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/trainers/import",
        trainer,
        "operate",
        "bulk_import",
        "hr.training_department",
    )
    add(
        "PUT",
        "/trainers/{trainer_id}",
        trainer,
        "operate",
        scope_adapter="hr.training_department",
    )
    add(
        "DELETE",
        "/trainers/{trainer_id}",
        trainer,
        "operate",
        "delete",
        "hr.training_department",
    )
    # 培训资料页「配置公司级/部门级培训人员」弹窗读写班组配置；培训师页
    # 前端未调用这组接口，实际调用方只有培训资料页
    add(
        "GET",
        "/training-personnel-configs",
        trainer + sign_in,
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/training-personnel-configs",
        trainer + sign_in,
        "operate",
        "sync_config",
        "hr.training_department",
    )
    add(
        "DELETE",
        "/training-personnel-configs/{config_id}",
        trainer + sign_in,
        "operate",
        "delete",
        "hr.training_department",
    )

    add_many(
        "GET",
        (
            "/position-training-lists",
            "/position-training-lists/departments",
            "/position-training-lists/{list_id}",
            "/position-training-mappings",
        ),
        position_training,
        scope_adapter="hr.training_department",
    )
    add(
        "GET",
        "/position-training-lists/departments/{department}/positions",
        position_training + new_employee_training,
        scope_adapter="hr.training_department",
    )
    add(
        "GET",
        "/position-training-lists/{list_id}/export",
        position_training,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/position-training-lists",
        position_training,
        permission="operate",
        scope_adapter="hr.training_department",
    )
    # 新员工培训页为未生成计划的员工保存初始岗位映射后再生成计划
    add(
        "POST",
        "/position-training-mappings",
        position_training + new_employee_training,
        permission="operate",
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/position-training-lists/import",
        position_training,
        "operate",
        "bulk_import",
        "hr.training_department",
    )
    add(
        "PUT",
        "/position-training-lists/{list_id}",
        position_training,
        "operate",
        scope_adapter="hr.training_department",
    )
    add(
        "PUT",
        "/position-training-lists/{list_id}/items/batch",
        position_training,
        "operate",
        "bulk_import",
        "hr.training_department",
    )
    add(
        "PUT",
        "/training/dept-mappings/{mapping_id}",
        settings_mapping,
        "operate",
        "sync_config",
        "hr.settings",
    )
    add(
        "DELETE",
        "/position-training-lists/by-dept/clear",
        position_training,
        "operate",
        "delete",
        "hr.training_department",
    )
    add_many(
        "DELETE",
        (
            "/position-training-lists/{list_id}",
            "/position-training-mappings/{mapping_id}",
        ),
        position_training,
        permission="operate",
        sensitive_action="delete",
        scope_adapter="hr.training_department",
    )

    add(
        "GET",
        "/plan-tracking",
        plan_tracking,
        scope_adapter="hr.training_department",
    )
    add(
        "GET",
        "/plan-tracking/export",
        plan_tracking,
        permission="operate",
        sensitive_action="sensitive_export",
        scope_adapter="hr.training_department",
    )
    add_many(
        "GET",
        ("/plan-tracking/period", "/plan-tracking/{record_id}"),
        plan_tracking,
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/plan-tracking",
        plan_tracking,
        "operate",
        scope_adapter="hr.training_department",
    )
    add(
        "PUT",
        "/plan-tracking/{record_id}",
        plan_tracking,
        "operate",
        scope_adapter="hr.training_department",
    )
    add(
        "DELETE",
        "/plan-tracking/{record_id}",
        plan_tracking,
        "operate",
        "delete",
        "hr.training_department",
    )

    add_many(
        "GET",
        (
            "/feishu-settings/app",
            "/feishu-settings/apps",
            "/feishu-settings/entities",
            "/feishu-settings/entities/{entity_code}/field-mapping",
            "/feishu-settings/entities/{entity_code}/tables",
            "/hr-settings/feishu-members/departments",
            "/hr-settings/hr-members/sync-status",
        ),
        settings_feishu
        + (
            "hr:employee-management:feishu-contacts",
            "hr:hr-settings:hr-settings-dept-mapping",
        ),
        scope_adapter="hr.settings",
    )
    add(
        "GET",
        "/hr-settings/hr-members",
        settings_feishu
        + ("hr:employee-management:feishu-contacts",)
        + settings_mapping
        + settings_reminder,
        scope_adapter="hr.settings",
    )
    # 人员选择器与联系人页共用按授权部门过滤的查询。
    add(
        "GET",
        "/hr-settings/feishu-members",
        settings_feishu
        + (
            "hr:employee-management:feishu-contacts",
            "hr:hr-settings:hr-settings-dept-mapping",
        )
        + sign_in
        + position_transfer
        + settings_approval
        + settings_scopes,
        scope_adapter="hr.settings",
    )
    add_many(
        "POST",
        (
            "/feishu-settings/app/test",
            "/feishu-settings/entities/{entity_code}/test",
        ),
        settings_feishu,
        permission="operate",
        sensitive_action="sync_config",
        scope_adapter="hr.settings",
    )
    # 联系人页顶部的「从飞书同步」是该同步端点的唯一前端入口（与上面的
    # GET 组同源），只登记设置页会让携带联系人页 page key 的调用被页面
    # 上下文校验拒绝，超管同样被拦。
    add(
        "POST",
        "/hr-settings/hr-members/sync",
        settings_feishu + ("hr:employee-management:feishu-contacts",),
        permission="operate",
        sensitive_action="sync_config",
        scope_adapter="hr.settings",
    )
    add_many(
        "PUT",
        ("/feishu-settings/app", "/feishu-settings/entities/{entity_code}"),
        settings_feishu,
        permission="operate",
        sensitive_action="sync_config",
        scope_adapter="hr.settings",
    )

    add_many(
        "GET",
        (
            "/hr-settings/reminders",
            "/hr-settings/reminders/{config_id}/dept-recipients",
            "/hr-settings/offboarding-template",
        ),
        settings_reminder,
        scope_adapter="hr.settings",
    )
    add(
        "PUT",
        "/hr-settings/reminders/{config_id}",
        settings_reminder,
        "operate",
        "sync_config",
        "hr.settings",
    )
    add(
        "PUT",
        "/hr-settings/reminders/{config_id}/dept-recipients",
        settings_reminder,
        "operate",
        "sync_config",
        "hr.settings",
    )
    add_many(
        "POST",
        ("/hr-settings/offboarding-template",),
        settings_reminder,
        permission="operate",
        sensitive_action="sync_config",
        scope_adapter="hr.settings",
    )
    add_many(
        "DELETE",
        (
            "/hr-settings/reminders-by-entity",
            "/hr-settings/dept-recipients/{dept_recipient_id}",
        ),
        settings_reminder,
        permission="operate",
        sensitive_action="delete",
        scope_adapter="hr.settings",
    )

    add(
        "GET",
        "/hr-settings/approvals",
        settings_approval,
        scope_adapter="hr.settings",
    )
    add(
        "PUT",
        "/hr-settings/approvals/{config_id}",
        settings_approval,
        "operate",
        "sync_config",
        "hr.settings",
    )
    add(
        "DELETE",
        "/hr-settings/approvals-by-entity",
        settings_approval,
        "operate",
        "delete",
        "hr.settings",
    )

    add(
        "GET",
        "/dept-approval-configs",
        settings_approval,
        scope_adapter="hr.settings",
    )
    add(
        "GET",
        "/dept-approval-configs/names",
        settings_approval + settings_reminder,
        scope_adapter="hr.settings",
    )
    add(
        "POST",
        "/dept-approval-configs",
        settings_approval,
        "operate",
        "sync_config",
        "hr.settings",
    )
    add(
        "POST",
        "/dept-approval-configs/init-from-departments",
        settings_approval,
        "operate",
        "sync_config",
        "hr.settings",
    )
    add(
        "PUT",
        "/dept-approval-configs/{config_id}",
        settings_approval,
        "operate",
        "sync_config",
        "hr.settings",
    )
    add(
        "DELETE",
        "/dept-approval-configs/{config_id}",
        settings_approval,
        "operate",
        "delete",
        "hr.settings",
    )

    add_many(
        "GET",
        ("/dept-scopes", "/dept-scopes/{user_id}"),
        settings_scopes,
        scope_adapter="hr.settings",
    )
    add(
        "PUT",
        "/dept-scopes/{user_id}",
        settings_scopes,
        "operate",
        "sync_config",
        "hr.settings",
    )
    add(
        "DELETE",
        "/dept-scopes/{user_id}",
        settings_scopes,
        "operate",
        "delete",
        "hr.settings",
    )

    add_many(
        "GET",
        (
            "/training/departments",
            "/training/departments/custom",
        ),
        training_departments_pages,
        scope_adapter="hr.training_department",
    )
    add(
        "GET",
        "/training/dept-mappings",
        training_departments_pages,
        scope_adapter="hr.training_department",
    )
    add(
        "POST",
        "/training/departments",
        settings_mapping + training_ledger,
        "operate",
        "sync_config",
        "hr.settings",
    )
    add(
        "POST",
        "/training/dept-mappings",
        settings_mapping,
        "operate",
        "sync_config",
        "hr.settings",
    )
    add(
        "DELETE",
        "/training/departments/{name}",
        settings_mapping + training_ledger,
        "operate",
        "delete",
        "hr.settings",
    )
    add(
        "DELETE",
        "/training/dept-mappings/{mapping_id}",
        settings_mapping,
        "operate",
        "delete",
        "hr.settings",
    )

    add(
        "POST",
        "/webhook/feishu-approval",
        settings_approval,
        "operate",
        "sync_config",
        "hr.settings",
    )
    # Both card navigation and the JSON callback perform the same signed decision.
    return _module_api_bindings("hr", rules) + tuple(
        PageApiBinding(
            route_path="/api/v1/hr/contracts/approval-callback",
            method=method,
            page_keys=contract_approval,
            permission="operate",
            scope_adapter="hr.contract_approval",
            action_selector=EnumActionSelector(
                "action",
                (("approve", "approve"), ("reject", "reject")),
                from_query=method == "GET",
            ),
        )
        for method in ("GET", "POST")
    )


PAGE_API_BINDINGS += _hr_api_bindings()


def _research_api_bindings() -> tuple[PageApiBinding, ...]:
    projects = ("rd:projects",)
    routes = ("rd:route-development",)
    optimization = ("rd:process-optimization",)
    pilot = ("rd:pilot-workflow",)
    ich = ("rd:ich-analysis",)
    return _module_api_bindings(
        "research",
        [
            (method, path, pages, permission, action, "not_applicable")
            for method, path, pages, permission, action in (
                (
                    "GET",
                    "/",
                    projects + routes + optimization + pilot + ich,
                    "query",
                    None,
                ),
                ("GET", "/projects", projects, "query", None),
                ("GET", "/projects/{project_id}", projects, "query", None),
                ("POST", "/projects", projects, "operate", None),
                ("PUT", "/projects/{project_id}", projects, "operate", None),
                ("DELETE", "/projects/{project_id}", projects, "operate", "delete"),
                # The optimization form selects a route as its source.
                ("GET", "/routes", routes + optimization, "query", None),
                ("GET", "/routes/{route_id}", routes, "query", None),
                ("POST", "/routes", routes, "operate", None),
                ("PUT", "/routes/{route_id}", routes, "operate", None),
                ("DELETE", "/routes/{route_id}", routes, "operate", "delete"),
                ("POST", "/routes/{route_id}/experiments", routes, "operate", None),
                ("PUT", "/experiments/{exp_id}", routes, "operate", None),
                ("DELETE", "/experiments/{exp_id}", routes, "operate", "delete"),
                ("POST", "/literature/analyze", routes, "operate", None),
                ("GET", "/optimizations", optimization, "query", None),
                (
                    "GET",
                    "/optimizations/{optimization_id}",
                    optimization,
                    "query",
                    None,
                ),
                ("POST", "/optimizations", optimization, "operate", None),
                (
                    "PUT",
                    "/optimizations/{optimization_id}",
                    optimization,
                    "operate",
                    None,
                ),
                (
                    "DELETE",
                    "/optimizations/{optimization_id}",
                    optimization,
                    "operate",
                    "delete",
                ),
                ("GET", "/pilot/workflow", pilot, "query", None),
                ("GET", "/pilot/workflow/{workflow_id}", pilot, "query", None),
                (
                    "GET",
                    "/pilot/workflow/{workflow_id}/steps/{step_id}",
                    pilot,
                    "query",
                    None,
                ),
                ("POST", "/pilot/workflow", pilot, "operate", None),
                ("POST", "/pilot/workflow/{workflow_id}/start", pilot, "operate", None),
                (
                    "POST",
                    "/pilot/workflow/{workflow_id}/upload",
                    pilot,
                    "operate",
                    None,
                ),
                (
                    "POST",
                    "/pilot/workflow/{workflow_id}/approve",
                    pilot,
                    "operate",
                    "approve",
                ),
                ("DELETE", "/pilot/workflow/{workflow_id}", pilot, "operate", "delete"),
                ("GET", "/ich/records", ich, "query", None),
                ("GET", "/ich/records/{record_id}", ich, "query", None),
                ("POST", "/ich/analyze", ich, "operate", None),
                ("POST", "/ich/q3c/analyze", ich, "operate", None),
                ("DELETE", "/ich/records/{record_id}", ich, "operate", "delete"),
            )
        ],
    )


PAGE_API_BINDINGS += _research_api_bindings()


def _equipment_workbench_bindings() -> tuple[PageApiBinding, ...]:
    summary = ("equipment:summary",)
    inspection = ("equipment:inspection",)
    maintenance = ("equipment:maintenance",)
    assets = ("equipment:assets",)
    workbench_pages = (
        (
            inspection,
            (
                "/inspection/feishu/records",
                "/inspection/feishu/devices",
                "/inspection/feishu/today-summary",
                "/inspection/feishu/today-summaries",
                "/inspection/feishu/sync-status",
                "/inspection/feishu/sync-overview",
            ),
            (
                ("POST", "/inspection/feishu/sync", "sync_config"),
                ("GET", "/inspection/feishu/config", "sync_config"),
                ("PUT", "/inspection/feishu/config", "sync_config"),
                ("PUT", "/inspection/feishu/sync-policy/{code}", "sync_config"),
                ("POST", "/inspection/feishu/config/test", "sync_config"),
            ),
        ),
        (
            inspection + maintenance,
            (),
            (("GET", "/inspection/feishu/apps", "sync_config"),),
        ),
        (
            summary,
            (
                "/repair/summary",
                "/repair/summary/settings",
                "/repair/downtime",
                "/repair/downtime/{event_id}/candidates",
                "/repair/downtime/equipment",
            ),
            (
                ("PUT", "/repair/summary/settings", "sync_config"),
                ("DELETE", "/repair/summary/settings", "delete"),
                ("POST", "/repair/downtime", None),
                ("PUT", "/repair/downtime/{event_id}", None),
                ("PUT", "/repair/downtime/{event_id}/impact", None),
            ),
        ),
        (
            summary + maintenance,
            ("/repair/records", "/repair/results", "/repair/filter-options"),
            (("GET", "/repair/export", "sensitive_export"),),
        ),
        (
            maintenance,
            (
                "/repair/frequency",
                "/repair/sync-status",
                "/repair/sync-overview",
            ),
            (
                ("POST", "/repair/sync", "sync_config"),
                ("GET", "/repair/config", "sync_config"),
                ("PUT", "/repair/config", "sync_config"),
                ("PUT", "/repair/sync-policy/{code}", "sync_config"),
                ("POST", "/repair/config/test", "sync_config"),
            ),
        ),
        (
            assets,
            (
                "/categories",
                "/locations",
                "/departments",
                "/equipments",
                "/equipments/statistics",
                "/equipments/{equipment_id}",
                "/equipments/import-archives",
                "/equipments/import-archives/{archive_id}",
                "/equipments/import-template",
            ),
            (
                ("POST", "/equipments", None),
                ("PUT", "/equipments/{equipment_id}", None),
                ("DELETE", "/equipments/{equipment_id}", "delete"),
                ("POST", "/equipments/import", "bulk_import"),
                ("DELETE", "/equipments/import-archives/{archive_id}", "delete"),
                (
                    "GET",
                    "/equipments/import-archives/{archive_id}/file",
                    "sensitive_export",
                ),
                ("GET", "/equipments/qrcode-pdf", "sensitive_export"),
                ("GET", "/maintenance/failure-codes/symptoms", None),
                ("GET", "/maintenance/staff/all-users", None),
                ("GET", "/repair-knowledge/search", None),
                ("POST", "/maintenance/work-orders/", None),
                ("POST", "/maintenance/work-orders", None),
                ("POST", "/maintenance/work-orders/{work_order_id}/images", None),
            ),
        ),
    )
    rules: list[tuple[str, str, tuple[str, ...], str, str | None, str]] = [
        (
            "GET",
            "/",
            summary + inspection + maintenance + assets,
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/workshops",
            summary + inspection + maintenance + assets,
            "query",
            None,
            "equipment.workshop_registry",
        ),
    ]
    # These shared reference reads contain no workshop-owned business records.
    references = {
        "/categories",
        "/locations",
        "/departments",
        "/equipments/import-template",
        "/maintenance/failure-codes/symptoms",
        "/maintenance/staff/all-users",
    }
    # Shared configuration changes can repoint mirror records to another
    # workshop's source. Knowledge suggestions also search across workshops.
    full_workshop_only = {
        ("PUT", "/inspection/feishu/sync-policy/{code}"),
        ("PUT", "/repair/sync-policy/{code}"),
        ("PUT", "/repair/summary/settings"),
        ("DELETE", "/repair/summary/settings"),
        ("GET", "/inspection/feishu/apps"),
        ("GET", "/inspection/feishu/config"),
        ("PUT", "/inspection/feishu/config"),
        ("POST", "/inspection/feishu/config/test"),
        ("GET", "/repair/config"),
        ("PUT", "/repair/config"),
        ("POST", "/repair/config/test"),
        ("GET", "/repair-knowledge/search"),
    }
    for pages, reads, operations in workbench_pages:
        rules.extend(
            (
                "GET",
                path,
                pages,
                "query",
                None,
                "equipment.reference" if path in references else "equipment.workshop",
            )
            for path in reads
        )
        for method, path, action in operations:
            adapter = "equipment.workshop"
            if (method, path) in full_workshop_only:
                adapter = "equipment.workbench"
            elif path in references:
                adapter = "equipment.reference"
            rules.append((method, path, pages, "operate", action, adapter))
    return _module_api_bindings("equipment", rules)


PAGE_API_BINDINGS += _equipment_workbench_bindings()


def get_page_definition(page_key: str) -> PageDefinition | None:
    page = PAGES_BY_KEY.get(canonical_page_key(page_key))
    return page if page is not None and not page_lifecycle_errors(page) else None


def module_for_page(page_key: str) -> str | None:
    definition = get_page_definition(page_key)
    return definition.module_code if definition else None


def page_key_for_route(route_path: str) -> str | None:
    normalized = route_path.rstrip("/") or "/"
    if any(
        normalized == path or normalized.startswith(path + "/")
        for path in (
            "/production/process",
            "/production/records",
            "/production/balance",
        )
    ):
        return None
    # Auxiliary forms belong to the ledger, never to its directory or siblings.
    if re.fullmatch(
        r"/quality/deviations/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        normalized,
    ):
        return "quality:deviations:deviation-ledger"
    alias = REVIEWED_ROUTE_ALIASES.get(normalized) or PAGE_ROUTE_ALIASES.get(normalized)
    if alias is not None:
        return alias
    for pattern, page_key in _REVIEWED_DYNAMIC_ROUTE_ALIASES:
        if pattern.fullmatch(normalized):
            return page_key
    candidates = [
        item
        for item in PAGE_DEFINITIONS
        if normalized == item.route_path.rstrip("/")
        or normalized.startswith(item.route_path.rstrip("/") + "/")
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda item: len(item.route_path)).page_key


def sensitive_action_for_request(method: str, api_path: str) -> str | None:
    """Map server-observed business requests to high-risk categories."""
    method = method.upper()
    path = api_path.lower()
    if method == "DELETE" or any(token in path for token in ("/void", "/cancel")):
        return "delete"
    if method not in {"GET", "HEAD"}:
        if any(token in path for token in ("/approve", "/approval", "/release")):
            return "approve"
        if any(token in path for token in ("/reject", "/return")):
            return "reject"
        if any(token in path for token in ("/import", "/bulk", "/overwrite")):
            return "bulk_import"
        if any(token in path for token in ("/sync", "/config", "/settings")):
            return "sync_config"
    if any(token in path for token in ("/export", "/download-report")):
        return "sensitive_export"
    return None


def _energy_ledger_bindings() -> tuple[PageApiBinding, ...]:
    reports = ("energy:reports",)
    viewing = ("energy:ledger-overview",) + reports
    settings = ("energy:settings",)
    reads = viewing + settings
    rules = [
        ("GET", "/", reads, "query", None, "not_applicable"),
        ("GET", "/ledger-options", reads, "query", None, "energy.ledger"),
        ("GET", "/input-fields", reports, "query", None, "not_applicable"),
        ("GET", "/entry-card-receipts", reports, "query", None, "not_applicable"),
        (
            "POST",
            "/entry-card-receipts/{record_id}/retry",
            reports + settings,
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/input-readings",
            reports,
            "query",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/input-readings",
            reports,
            "operate",
            None,
            "not_applicable",
        ),
        ("GET", "/input-number", reports, "query", None, "not_applicable"),
        ("PUT", "/input-number", reports, "operate", None, "not_applicable"),
        (
            "POST",
            "/imports/preview",
            reports,
            "operate",
            "bulk_import",
            "not_applicable",
        ),
        (
            "POST",
            "/imports/{batch_id}/confirm",
            reports,
            "operate",
            "bulk_import",
            "not_applicable",
        ),
        (
            "GET",
            "/reporting/datasets",
            reads,
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/reporting/workbook",
            viewing + settings,
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/reporting/datasets",
            ("energy:reports",),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/reporting/workbook",
            ("energy:reports",),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/reporting/workbook/export",
            ("energy:reports",),
            "operate",
            "sensitive_export",
            "not_applicable",
        ),
        (
            "GET",
            "/reporting/workbook/history",
            reports,
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/ledger-history/reading/{entity_id}",
            reports,
            "query",
            None,
            "not_applicable",
        ),
    ]
    rules.extend(
        (method, path, settings, permission, action, "not_applicable")
        for method, path, permission, action in (
            ("GET", "/bot-config", "query", None),
            ("PUT", "/bot-config", "operate", "sync_config"),
            ("GET", "/entry-card-settings", "query", None),
            ("GET", "/entry-card-calendar", "query", None),
            ("PUT", "/entry-card-settings", "operate", "sync_config"),
            ("POST", "/entry-card-sends", "operate", "sync_config"),
            ("GET", "/notification-runs", "query", None),
            ("POST", "/notification-runs/{record_id}/retry", "operate", "sync_config"),
        )
    )
    return _module_api_bindings("energy", rules)


PAGE_API_BINDINGS += _energy_ledger_bindings()


def _environment_monitoring_bindings() -> tuple[PageApiBinding, ...]:
    home = ("environment:home",)
    monitoring = ("environment:monitoring",)
    hazards = ("environment:hazards",)
    inspections = ("environment:inspections",)
    settings = ("environment:settings",)
    return _module_api_bindings(
        "environment",
        [
            ("GET", "/", home, "query", None, "not_applicable"),
            ("GET", "/overview", home, "query", None, "not_applicable"),
            (
                "GET",
                "/monitoring/stations",
                monitoring,
                "query",
                None,
                "not_applicable",
            ),
            (
                "GET",
                "/monitoring/readings",
                monitoring,
                "query",
                None,
                "not_applicable",
            ),
            (
                "GET",
                "/monitoring/notifications",
                monitoring,
                "query",
                None,
                "not_applicable",
            ),
            (
                "GET",
                "/monitoring/trend",
                monitoring,
                "query",
                None,
                "not_applicable",
            ),
            (
                "POST",
                "/monitoring/backfill",
                monitoring,
                "operate",
                "sync_config",
                "not_applicable",
            ),
            ("GET", "/settings", settings, "query", None, "not_applicable"),
            ("PUT", "/settings", settings, "operate", "sync_config", "not_applicable"),
            (
                "POST",
                "/settings/test",
                settings,
                "operate",
                "sync_config",
                "not_applicable",
            ),
            (
                "POST",
                "/settings/pull",
                settings,
                "operate",
                "sync_config",
                "not_applicable",
            ),
            ("GET", "/settings/pull", settings, "query", None, "not_applicable"),
            ("GET", "/settings/users", settings, "query", None, "not_applicable"),
            ("GET", "/hazards/config", settings, "query", None, "not_applicable"),
            (
                "PUT",
                "/hazards/config",
                settings,
                "operate",
                "sync_config",
                "not_applicable",
            ),
            (
                "POST",
                "/hazards/resolve",
                settings,
                "operate",
                "sync_config",
                "not_applicable",
            ),
            (
                "POST",
                "/hazards/test",
                settings,
                "operate",
                "sync_config",
                "not_applicable",
            ),
            (
                "POST",
                "/hazards/sync",
                settings,
                "operate",
                "sync_config",
                "not_applicable",
            ),
            ("GET", "/hazards/tabs", hazards, "query", None, "not_applicable"),
            ("GET", "/hazards/records", hazards, "query", None, "not_applicable"),
            ("GET", "/hazards/fields", hazards, "query", None, "not_applicable"),
            ("GET", "/hazards/people", hazards, "query", None, "not_applicable"),
            ("POST", "/hazards/records", hazards, "operate", None, "not_applicable"),
            (
                "GET",
                "/hazards/records/{record_id}/attachments/content",
                hazards,
                "query",
                None,
                "not_applicable",
            ),
            (
                "GET",
                "/hazards/records/{record_id}/attachments/thumbnail",
                hazards,
                "query",
                None,
                "not_applicable",
            ),
            ("GET", "/inspections/config", settings, "query", None, "not_applicable"),
            (
                "PUT",
                "/inspections/config",
                settings,
                "operate",
                "sync_config",
                "not_applicable",
            ),
            (
                "POST",
                "/inspections/resolve",
                settings,
                "operate",
                "sync_config",
                "not_applicable",
            ),
            (
                "POST",
                "/inspections/test",
                settings,
                "operate",
                "sync_config",
                "not_applicable",
            ),
            (
                "POST",
                "/inspections/sync",
                settings,
                "operate",
                "sync_config",
                "not_applicable",
            ),
            ("GET", "/inspections/tabs", inspections, "query", None, "not_applicable"),
            (
                "GET",
                "/inspections/records",
                inspections,
                "query",
                None,
                "not_applicable",
            ),
            (
                "GET",
                "/inspections/series",
                inspections,
                "query",
                None,
                "not_applicable",
            ),
            (
                "GET",
                "/inspections/analysis",
                inspections,
                "query",
                None,
                "not_applicable",
            ),
            (
                "GET",
                "/inspections/notifications",
                inspections,
                "query",
                None,
                "not_applicable",
            ),
        ],
    )


PAGE_API_BINDINGS += _environment_monitoring_bindings()


# ── 8 大特殊作业票（新版作业票）+ 特种作业证件 ──
# 列表/详情/统计/元数据/附件读取随页面查询权限放行；建票、提交、签批、
# 验票、验收、气体分析、关联与附件上传归操作权限；同意/驳回是已登记的
# decision 动作，删除票草稿/证件是已登记的破坏性动作。
_WORK_PERMITS_PAGE = "safety:ops-safety:work-permits"
_WORK_CERTIFICATES_PAGE = "safety:ops-safety:work-certificates"
PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        # 妙搭作业票只读台账：列表/统计/详情/PDF 代理走查询权限，
        # 手动同步属于操作+同步配置
        (
            "GET",
            "/work-permits",
            (_WORK_PERMITS_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/work-permits/stats",
            (_WORK_PERMITS_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/work-permits/{permit_id}",
            (_WORK_PERMITS_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/work-permits/{permit_id}/pdf",
            (_WORK_PERMITS_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/work-permits/mirror-sync",
            (_WORK_PERMITS_PAGE,),
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "GET",
            "/work-certificates/categories",
            (_WORK_CERTIFICATES_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/work-certificates/export",
            (_WORK_CERTIFICATES_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/work-certificates/expiry-summary",
            (_WORK_CERTIFICATES_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/work-certificates",
            (_WORK_CERTIFICATES_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/work-certificates",
            (_WORK_CERTIFICATES_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/work-certificates/import/parse",
            (_WORK_CERTIFICATES_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/work-certificates/import",
            (_WORK_CERTIFICATES_PAGE,),
            "operate",
            "bulk_import",
            "not_applicable",
        ),
        (
            "PUT",
            "/work-certificates/{certificate_id}",
            (_WORK_CERTIFICATES_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/work-certificates/{certificate_id}",
            (_WORK_CERTIFICATES_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "POST",
            "/work-certificates/{certificate_id}/files",
            (_WORK_CERTIFICATES_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/work-certificates/{certificate_id}/files/{file_id}/extract",
            (_WORK_CERTIFICATES_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/work-certificates/{certificate_id}/files/{file_id}/content",
            (_WORK_CERTIFICATES_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/work-certificates/{certificate_id}/files/{file_id}/preview",
            (_WORK_CERTIFICATES_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/work-certificates/{certificate_id}/files/{file_id}",
            (_WORK_CERTIFICATES_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
    ],
)

# ── 作业安全监护人名单 ──
# 列表/导出/导入解析随页面查询权限放行；新建、编辑、执行导入归操作
# 权限，删除是已登记的破坏性动作。
_GUARDIAN_ROSTER_PAGE = "safety:ops-safety:guardian-roster"
PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        (
            "GET",
            "/guardian-roster",
            (_GUARDIAN_ROSTER_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/guardian-roster/export",
            (_GUARDIAN_ROSTER_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/guardian-roster/import/parse",
            (_GUARDIAN_ROSTER_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/guardian-roster",
            (_GUARDIAN_ROSTER_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/guardian-roster/import",
            (_GUARDIAN_ROSTER_PAGE,),
            "operate",
            "bulk_import",
            "not_applicable",
        ),
        (
            "PUT",
            "/guardian-roster/{guardian_id}",
            (_GUARDIAN_ROSTER_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/guardian-roster/{guardian_id}",
            (_GUARDIAN_ROSTER_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
    ],
)

PAGE_API_BINDINGS += _module_api_bindings("safety", tuple(safety_route_rules()))
PAGE_API_BINDINGS += tuple(
    PageApiBinding(
        route_path=f"/api/v1/safety{path}",
        method="POST",
        page_keys=(page,),
        permission="operate",
        scope_adapter=adapter,
        action_selector=EnumActionSelector(field, actions, from_query=from_query),
    )
    for path, page, adapter, field, actions, from_query in SAFETY_DECISION_ROUTES
)


# ── 安全承诺（应急〔2018〕74号 承诺公告制度）──
# 日报读取/历史查看与信息卡列表随页面查询权限放行；编辑企业状态、
# 发布承诺公告、AI 研判与信息卡增改归操作权限，删除信息卡是已登记的
# 破坏性动作。
_SAFETY_COMMITMENT_PAGE = "safety:safety-commitment"
PAGE_API_BINDINGS += _module_api_bindings(
    "safety",
    [
        (
            "GET",
            "/safety-commitments/today",
            (_SAFETY_COMMITMENT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-commitments/list",
            (_SAFETY_COMMITMENT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-commitments/by-date/{report_date}",
            (_SAFETY_COMMITMENT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/safety-commitments/{report_id}",
            (_SAFETY_COMMITMENT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/safety-commitments/{report_id}/publish",
            (_SAFETY_COMMITMENT_PAGE,),
            "operate",
            "publish",
            "not_applicable",
        ),
        (
            "POST",
            "/safety-commitments/{report_id}/risk-assessment",
            (_SAFETY_COMMITMENT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-commitments/signature-image",
            (_SAFETY_COMMITMENT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-commitments/signature-status",
            (_SAFETY_COMMITMENT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-commitments/{report_id}/download",
            (_SAFETY_COMMITMENT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-commitment-workshops",
            (_SAFETY_COMMITMENT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/safety-commitment-workshops",
            (_SAFETY_COMMITMENT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-commitment-workshops/fills",
            (_SAFETY_COMMITMENT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-commitment-workshops/person-options",
            (
                _SAFETY_COMMITMENT_PAGE,
                # 飞书设置页（安全部人员/签署人选人）与安全承诺页共用该端点，
                # 浏览器经代理会带上来源页路径，缺登记会导致设置页调用 403。
                "safety:system-config:safety-feishu-settings",
            ),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/safety-commitment-cards",
            (_SAFETY_COMMITMENT_PAGE,),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/safety-commitment-cards",
            (_SAFETY_COMMITMENT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/safety-commitment-cards/{card_id}",
            (_SAFETY_COMMITMENT_PAGE,),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/safety-commitment-cards/{card_id}",
            (_SAFETY_COMMITMENT_PAGE,),
            "operate",
            "delete",
            "not_applicable",
        ),
    ],
)


# ── 行政管理：烟酒礼品管理（飞书只读镜像 + 仪表台） ──
# 镜像页读取端点按「物品清单/领用记录」两个页面放行（controller 另校验 URL
# 中的 page_key 必须是这两个已登记页面之一）；仪表台统计归仪表台页；凭证、
# 数据入口、同步与页面绑定维护归「飞书设置」页，写操作挂 sync_config，
# 停用数据入口挂 delete。
_ADMIN_TOBACCO_GIFT_DASHBOARD = "admin:tobacco-gift:dashboard"
_ADMIN_TOBACCO_GIFT_TABLE_PAGES = (
    "admin:tobacco-gift:items",
    "admin:tobacco-gift:records",
)
# 印章管理（单表）、废旧物资（放置/领用两表按页签绑定）与宿舍管理（宿舍清单/
# 员工住宿退宿清单/住宿标准三表按页签绑定）同属只读镜像页。
_ADMIN_MIRROR_TABLE_PAGES = (
    "admin:seals",
    "admin:scrap-materials",
    "admin:dormitory",
)
_ADMIN_FEISHU_SETTINGS = ("admin:feishu-settings",)
_ADMIN_ALL_PAGES = (
    _ADMIN_TOBACCO_GIFT_DASHBOARD,
    *_ADMIN_TOBACCO_GIFT_TABLE_PAGES,
    *_ADMIN_MIRROR_TABLE_PAGES,
    *_ADMIN_FEISHU_SETTINGS,
)
PAGE_API_BINDINGS += _module_api_bindings(
    "administration",
    [
        ("GET", "/", _ADMIN_ALL_PAGES, "query", None, "not_applicable"),
        (
            "GET",
            "/feishu-config",
            _ADMIN_FEISHU_SETTINGS,
            "query",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/feishu-config",
            _ADMIN_FEISHU_SETTINGS,
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "POST",
            "/feishu-config/test",
            _ADMIN_FEISHU_SETTINGS,
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "GET",
            "/feishu-read/roots",
            _ADMIN_FEISHU_SETTINGS,
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/feishu-read/roots",
            _ADMIN_FEISHU_SETTINGS,
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "DELETE",
            "/feishu-read/roots/{root_id}",
            _ADMIN_FEISHU_SETTINGS,
            "operate",
            "delete",
            "not_applicable",
        ),
        (
            "POST",
            "/feishu-read/roots/{root_id}/discover",
            _ADMIN_FEISHU_SETTINGS,
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "GET",
            "/feishu-read/resources",
            _ADMIN_FEISHU_SETTINGS,
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/feishu-read/resources/{resource_id}/sync",
            _ADMIN_FEISHU_SETTINGS,
            "operate",
            "sync_config",
            "not_applicable",
        ),
        (
            "PUT",
            "/feishu-read/page-bindings/{page_key:path}",
            _ADMIN_FEISHU_SETTINGS,
            "operate",
            "sync_config",
            "not_applicable",
        ),
        # 镜像页人员头像解析（复用 hr 通讯录公开能力），供各镜像页渲染人员字段
        (
            "GET",
            "/feishu-read/person-avatars",
            (*_ADMIN_TOBACCO_GIFT_TABLE_PAGES, *_ADMIN_MIRROR_TABLE_PAGES),
            "query",
            None,
            "not_applicable",
        ),
        # 镜像台账导出（Excel/PDF）：数据离开系统，登记敏感导出动作
        # （敏感动作绑定必须要求 operate 权限，见 _api_binding_errors）
        (
            "GET",
            "/page-data/{page_key}/{binding_id}/export",
            _ADMIN_MIRROR_TABLE_PAGES,
            "operate",
            "sensitive_export",
            "not_applicable",
        ),
        # 绑定配置回显：设置页维护「页面数据表映射」时要读取镜像页的绑定
        # （仓储同款：material_pages + settings_page）；仅此路由包含设置页。
        (
            "GET",
            "/page-data/{page_key}",
            (
                *_ADMIN_TOBACCO_GIFT_TABLE_PAGES,
                *_ADMIN_MIRROR_TABLE_PAGES,
                *_ADMIN_FEISHU_SETTINGS,
            ),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/page-data/{page_key}/{binding_id}/records",
            (*_ADMIN_TOBACCO_GIFT_TABLE_PAGES, *_ADMIN_MIRROR_TABLE_PAGES),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/page-data/{page_key}/{binding_id}/record/{record_id}"
            "/attachments/{field_id}/{file_token}",
            (*_ADMIN_TOBACCO_GIFT_TABLE_PAGES, *_ADMIN_MIRROR_TABLE_PAGES),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/page-data/{page_key}/{binding_id}/record/{record_id}"
            "/attachments/{field_id}/{file_token}/thumb",
            (*_ADMIN_TOBACCO_GIFT_TABLE_PAGES, *_ADMIN_MIRROR_TABLE_PAGES),
            "query",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/tobacco-gift/dashboard-stats",
            (_ADMIN_TOBACCO_GIFT_DASHBOARD,),
            "query",
            None,
            "not_applicable",
        ),
        # AI 分析：LLM 辅助结论只作参考，按钮触发生成（不自动推送）
        (
            "POST",
            "/tobacco-gift/ai-analysis",
            (_ADMIN_TOBACCO_GIFT_DASHBOARD,),
            "operate",
            None,
            "not_applicable",
        ),
        # 宿舍管理：入住率仪表盘与 AI 推荐入住（LLM 只在确定性候选内排序，
        # 人工确认后由 checkin 回写飞书员工住宿退宿清单）
        (
            "GET",
            "/dormitory/dashboard-stats",
            ("admin:dormitory",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/dormitory/checkin-recommend",
            ("admin:dormitory",),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/dormitory/checkin",
            ("admin:dormitory",),
            "operate",
            None,
            "not_applicable",
        ),
        # 公告通知（平台原生台账）：元数据列表/详情随 query 放行且响应
        # 永不含内容字段；识别/导入/编辑与公告内容、原文下载归 operate
        # （行政管理员经页面授权获得）；删除挂已登记的 delete 动作。
        ("GET", "/notices", ("admin:notice",), "query", None, "not_applicable"),
        (
            "GET",
            "/notices/{notice_id}",
            ("admin:notice",),
            "query",
            None,
            "not_applicable",
        ),
        (
            "POST",
            "/notices/parse",
            ("admin:notice",),
            "operate",
            None,
            "not_applicable",
        ),
        ("POST", "/notices", ("admin:notice",), "operate", None, "not_applicable"),
        (
            "GET",
            "/notices/{notice_id}/content",
            ("admin:notice",),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "GET",
            "/notices/{notice_id}/file",
            ("admin:notice",),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "PUT",
            "/notices/{notice_id}",
            ("admin:notice",),
            "operate",
            None,
            "not_applicable",
        ),
        (
            "DELETE",
            "/notices/{notice_id}",
            ("admin:notice",),
            "operate",
            "delete",
            "not_applicable",
        ),
    ],
)
