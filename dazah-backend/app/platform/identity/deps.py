from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Request, status
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.platform.identity.data_scope import (
    current_page_actor,
    current_page_data_scope,
    current_page_key,
    current_page_visible_sections,
)
from app.platform.identity.equipment_api_contract import (
    EQUIPMENT_DEPRECATED_ADMIN_ROUTES,
)
from app.platform.identity.impersonation import (
    authentication_token,
    decode_login,
    is_impersonating_request,
    resolve_impersonation,
)
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_policy import (
    EnumActionSelector,
    api_binding_for_route,
    api_bindings_for_module,
    api_route_catalog,
    canonical_page_key,
    get_page_definition,
    page_key_for_route,
)
from app.platform.identity.repository import UserRepository


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
    auth_token: str | None = Cookie(default=None),
) -> User | None:
    """Resolve the current user from either:
    1. Authorization: Bearer <jwt> header (API clients)
    2. auth_token cookie (browser SSO flow)
    """
    token = authentication_token(request, auth_token)
    if is_impersonating_request(request, token):
        return await resolve_impersonation(request, db, settings, token or "")

    if not token:
        return None

    payload = decode_login(token, settings)
    if payload is None:
        return None

    repo = UserRepository()
    user: User | None = None

    subject: str | None = payload.get("sub")
    if subject:
        user = await repo.get_by_id(db, subject)

    if user is None:
        open_id: str | None = payload.get("open_id")
        if open_id:
            user = await repo.get_by_feishu_open_id(db, open_id)

    if (
        user is None
        or user.status != "active"
        or payload.get("session_version") != user.session_version
    ):
        return None

    request.state.audit_user_id = user.id
    return user


CurrentUser = Annotated[User | None, Depends(get_current_user)]


async def require_current_user(current_user: CurrentUser) -> User:
    if current_user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Login required")
    return current_user


async def require_admin(current_user: CurrentUser) -> User:
    user = await require_current_user(current_user)
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin required")
    return user


async def require_system_admin(
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> User:
    from app.platform.identity.rbac import is_ordinary_admin

    user = await require_admin(current_user)
    if await is_ordinary_admin(db, user.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "普通管理员不能访问系统设置")
    return user


def require_module_view(module_code: str) -> Callable[..., Awaitable[User]]:
    """Create a dependency enforcing the configured module access policy.

    Module entries follow effective page access, including exact user overrides. This
    dependency is applied when each business router is mounted so it also
    protects routes that predate the identity subsystem and did not previously
    declare a user dependency.
    """

    async def _require_module_view(
        request: Request,
        current_user: CurrentUser,
        db: AsyncSession = Depends(get_db),
        settings: Settings = Depends(get_settings),
    ) -> User:
        user = await require_current_user(current_user)
        current_page_data_scope.set(None)
        current_page_actor.set(None)
        current_page_key.set(None)
        current_page_visible_sections.set(None)
        route_path = getattr(request.scope.get("route"), "path", "")
        route_key = (request.method.upper(), route_path)
        if (
            module_code == "equipment"
            and route_key in EQUIPMENT_DEPRECATED_ADMIN_ROUTES
        ):
            admin = await require_admin(user)
            current_page_actor.set(admin)
            return admin
        if getattr(user, "role", None) == "admin":
            current_page_actor.set(user)
            # Full authority does not remove the business page context: reviewed
            # handlers still need it for workflow/state and responsibility checks.
            binding = api_binding_for_route(request.method, route_path)
            if binding is not None:
                if (binding.scope_adapter or "").startswith("equipment."):
                    # These existing handlers do not consume page context.
                    # Admin calls also originate from cross-module detail views.
                    return user
                key = request.headers.get("X-Dazah-Page-Key")
                path = request.headers.get("X-Dazah-Page-Path")
                if not key and path:
                    key = page_key_for_route(path)
                if not key and len(binding.page_keys) == 1:
                    key = binding.page_keys[0]
                if not key:
                    raise HTTPException(400, "共享业务接口需要明确的页面上下文")
                key = canonical_page_key(key)
                if key not in binding.page_keys:
                    raise HTTPException(403, "当前页面不能调用此业务接口")
                if key in binding.page_keys:
                    current_page_key.set(key)
                    current_page_actor.set(user)
                    current_page_data_scope.set(
                        {"scope_type": "all", "department_ids": []}
                    )
            return user
        grants = await PagePermissionService().effective_grants(db, user=user)
        if not any(
            grant.module_code == module_code and "access" in grant.permissions
            for grant in grants
        ):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"未获授权访问模块：{module_code}",
            )
        page_key = request.headers.get("X-Dazah-Page-Key")
        page_path = request.headers.get("X-Dazah-Page-Path")
        if not page_key and page_path:
            page_key = page_key_for_route(page_path)
        if page_key:
            page_key = canonical_page_key(page_key)
        route_has_page_contract = any(
            (item.method, item.route_path) == route_key
            for item in api_bindings_for_module(module_code)
        )
        if module_code == "equipment" and not route_has_page_contract:
            raise HTTPException(403, "当前接口尚未完成页面权限和数据范围登记")
        if (
            settings.effective_module_access_mode == "all"
            and not page_key
            and not route_has_page_contract
        ):
            # Keep the development compatibility mode usable for legacy
            # module entries that have not yet moved to the page contract.
            # Reviewed routes, and requests that explicitly provide page
            # context, continue through the exact page/API authorization below.
            return user
        if not page_key:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "业务模块请求必须提供明确的页面上下文",
            )
        definition = get_page_definition(page_key)
        if definition is None or definition.module_code != module_code:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "页面上下文与目标业务模块不匹配",
            )
        binding = api_binding_for_route(request.method, route_path)
        if binding is None or not binding.scope_adapter:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "当前接口尚未完成页面权限和数据范围登记",
            )
        actual_routes = api_route_catalog(module_code)
        if (
            actual_routes is not None
            and actual_routes.count((request.method.upper(), route_path)) > 1
        ):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "当前业务接口存在重复路由，暂不能执行",
            )
        if page_key not in binding.page_keys:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "当前页面不允许调用此业务接口",
            )
        grant = next((item for item in grants if item.page_key == page_key), None)
        required_permission = binding.permission
        if grant is None or required_permission not in grant.permissions:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"未获授权在页面“{definition.page_name}”执行当前业务请求",
            )
        if binding.scope_adapter.startswith("equipment.") and (
            (
                binding.scope_adapter != "equipment.workshop_registry"
                and grant.data_scope.scope_type not in {"all", "not_applicable"}
            )
            or (
                binding.scope_adapter == "equipment.workbench"
                and grant.visible_sections is not None
            )
        ):
            raise HTTPException(403, "当前设备接口不支持此授权的数据范围")
        if page_key == "production:overview" and grant.visible_sections is not None:
            # Shared production routes can accept a product even when their
            # original page binding predates overview section permissions.
            product = request.query_params.get("product") or request.query_params.get(
                "product_code"
            )
            if product in {"MC", "LN", "DR", "FA", "LV", "MV", "TY", "FL"}:
                if product not in grant.visible_sections:
                    raise HTTPException(403, "未获授权查看生产管理概览中的该产品")
        sensitive_action = binding.sensitive_action
        if binding.action_selector is not None:
            selector = binding.action_selector
            try:
                if isinstance(selector, EnumActionSelector) and selector.from_query:
                    values = request.query_params.getlist(selector.field)
                    if len(values) != 1:
                        raise ValueError("Expected a single decision parameter")
                    body = {selector.field: values[0]}
                else:
                    body = await request.json()
                    if not isinstance(body, dict):
                        raise ValueError("Expected an object")
                if isinstance(selector, EnumActionSelector):
                    value = body.get(selector.field)
                    choices = dict(selector.actions)
                    if not isinstance(value, str) or value not in choices:
                        raise ValueError("Unknown decision")
                    sensitive_action = choices[value]
                else:
                    decision = TypeAdapter(bool).validate_python(
                        body.get(selector.field, selector.default)
                    )
                    sensitive_action = (
                        selector.when_true if decision else selector.when_false
                    )
            except (ValueError, ValidationError) as exc:
                raise HTTPException(422, "责任动作参数无效") from exc
        if sensitive_action is not None:
            declared_actions = {action.key for action in definition.sensitive_actions}
            if sensitive_action not in declared_actions:
                raise HTTPException(
                    status.HTTP_403_FORBIDDEN,
                    "当前页面不能发起该高风险业务动作",
                )
            if sensitive_action not in grant.sensitive_actions:
                raise HTTPException(
                    status.HTTP_403_FORBIDDEN,
                    "未获得当前高风险业务动作授权",
                )
        request.state.page_permission = grant
        current_page_data_scope.set(grant.data_scope.model_dump())
        current_page_actor.set(user)
        current_page_key.set(page_key)
        current_page_visible_sections.set(grant.visible_sections)
        return user

    setattr(_require_module_view, "_dazah_module_code", module_code)
    return _require_module_view


RequiredUser = Annotated[User, Depends(require_current_user)]
# Backwards-compatible name used by the migrated warehouse endpoints.
RequireUser = RequiredUser
AdminUser = Annotated[User, Depends(require_admin)]
SystemAdminUser = Annotated[User, Depends(require_system_admin)]
