"""全局权限中间件：负责请求级职责，权限准入判定统一收敛到 check_access。

- 请求级职责：JWT 解析、登录频率限制、自动续签、401/403 响应构造
- 权限准入判定（公开路径、通配、identity 子路径、常规模块、写操作细分放行）
  委托 app.platform.identity.access_check.check_access，与接口权限模拟器共用同一套逻辑
- 公开路径豁免与 DEV_BYPASS_AUTH 在 JWT 解析之前提前放行
- JWT 自动续签：剩余有效期 < 1h 时续签并 Set-Cookie
- 登录频率限制：认证入口按 IP 限流，密码登录再按账号限流
"""

import asyncio
import hashlib
import hmac
import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from fastapi import HTTPException
from fastapi.routing import APIRoute
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Match

from app.core.config import get_settings
from app.core.database import async_session_factory
from app.core.response import error_response
from app.platform.identity.access_check import check_access
from app.platform.identity.deps import get_current_user
from app.platform.identity.equipment_api_contract import (
    EQUIPMENT_RETIRED_LITERAL_ROUTES,
)
from app.platform.identity.impersonation import COOKIE as IMPERSONATION_COOKIE
from app.platform.identity.impersonation import (
    authentication_token,
    decode_login,
    is_impersonating_request,
    resolve_impersonation,
)
from app.platform.identity.rbac import (
    is_public_path,
    match_module,
    resolve_user_permissions,
)

logger = logging.getLogger(__name__)

JWT_RENEW_THRESHOLD_SECONDS = 3600  # JWT 剩余 < 1h 自动续签

# 登录频率限制：/api/v1/identity/auth/* 按 IP 限流
AUTH_PATH_PREFIX = "/api/v1/identity/auth/"
RATE_LIMITED_AUTH_PATHS = {
    f"{AUTH_PATH_PREFIX}login",
    f"{AUTH_PATH_PREFIX}callback",
    f"{AUTH_PATH_PREFIX}local/login",
}
LOGIN_RATE_LIMIT = 60  # 代理共享 IP 时保留足够的正常登录容量
LOGIN_RATE_WINDOW_SECONDS = 60
ACCOUNT_LOGIN_RATE_LIMIT = 10
ACCOUNT_LOGIN_RATE_WINDOW_SECONDS = 15 * 60
ROUTE_AUTH_PATH_PREFIXES: tuple[str, ...] = ()
ROUTE_AUTH_EXACT_PATHS: tuple[str, ...] = ()


def _matches_registered_route(request: Request) -> bool:
    """Let FastAPI own 404/405 responses for paths absent from the router."""
    scope = request.scope
    path = scope["path"]
    simple_path = not scope.get("root_path")
    partial = False
    for route in request.app.router.routes:
        # Only prefilter standard API routes. Mounts, custom matchers and
        # root_path deployments must always use their native scope handling.
        if simple_path and type(route) is APIRoute and not route.path_regex.match(path):
            continue
        match, _ = route.matches(scope)
        if match is Match.FULL:
            scope["dazah.permission_route"] = route
            return True
        if match is Match.PARTIAL:
            partial = True
    scope["dazah.permission_route"] = None
    return partial


def _has_module_access_dependency(request: Any, module_code: str | None) -> bool:
    """Detect the route-level module guard before middleware dispatch continues.

    Business routers mounted by ``include_business_router`` perform the exact
    page/API authorization in ``require_module_view``.  A separately mounted
    legacy route may not have that dependency; retain the middleware RBAC
    fallback for those routes so omitting the new guard cannot open access.
    """
    if not module_code:
        return False
    if "dazah.permission_route" not in request.scope:
        _matches_registered_route(request)
    route = request.scope.get("dazah.permission_route")
    dependant = getattr(route, "dependant", None)
    for dependency in getattr(dependant, "dependencies", ()):
        call = getattr(dependency, "call", None)
        if getattr(call, "_dazah_module_code", None) == module_code:
            return True
    return False


def _trusted_browser_write_origin(request: Request, allowed_origins: list[str]) -> bool:
    """Reject cross-site browser writes and require a source for cookie writes."""
    if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return True
    if not request.url.path.startswith("/api/v1/"):
        return True
    origin = request.headers.get("origin")
    if origin:
        return origin in allowed_origins
    if request.headers.get("sec-fetch-site") == "cross-site":
        return False
    if not {"auth_token", IMPERSONATION_COOKIE}.intersection(request.cookies):
        return True
    referer = request.headers.get("referer", "")
    parsed = urlsplit(referer)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}" in allowed_origins
    return False


async def _check_login_rate_limit(request: Any) -> bool | None:
    """认证端点按 IP 限流，返回 True 表示放行。

    Redis 不可用时返回 None，认证入口必须拒绝尝试。
    """
    try:
        from app.core.redis import redis_client

        client_ip = request.client.host if request.client else "unknown"
        key = f"identity:login-rate:{client_ip}"
        async with asyncio.timeout(0.5):
            count = await redis_client.incr(key)
            if count == 1:
                await redis_client.expire(key, LOGIN_RATE_WINDOW_SECONDS)
        if count > LOGIN_RATE_LIMIT:
            logger.warning("Login rate limit exceeded for ip=%s", client_ip)
            return False
    except Exception as exc:
        logger.warning("Login rate limit unavailable: %s", type(exc).__name__)
        return None
    return True


async def check_local_account_rate_limit(username: str) -> bool | None:
    """Bound distributed password guesses regardless of proxy IP aggregation."""
    from app.core.redis import redis_client

    normalized = username.strip().casefold().encode("utf-8")
    secret = get_settings().SECRET_KEY.encode("utf-8")
    identifier = hmac.new(secret, normalized, hashlib.sha256).hexdigest()
    key = f"identity:local-login-account:{identifier}"
    try:
        async with asyncio.timeout(0.5):
            count = await redis_client.incr(key)
            if count == 1:
                await redis_client.expire(key, ACCOUNT_LOGIN_RATE_WINDOW_SECONDS)
        return bool(count <= ACCOUNT_LOGIN_RATE_LIMIT)
    except Exception as exc:
        logger.warning("Account login rate limit unavailable: %s", type(exc).__name__)
        return None


class PermissionMiddleware(BaseHTTPMiddleware):
    """全局权限强制中间件。"""

    async def dispatch(self, request: Any, call_next: Any) -> Any:
        settings = get_settings()
        path = request.url.path

        if (request.method, path) in EQUIPMENT_RETIRED_LITERAL_ROUTES:
            return error_response(message="Not Found", status_code=404)

        if not _trusted_browser_write_origin(request, settings.browser_origins):
            return error_response(
                message="请求来源未经授权",
                status_code=403,
            )

        # 认证入口按 IP 限流；本地密码登录在路由层再按账号限流。
        if path in RATE_LIMITED_AUTH_PATHS and not settings.DEV_BYPASS_AUTH:
            allowed = await _check_login_rate_limit(request)
            if allowed is None:
                return error_response(
                    message="登录服务暂时不可用，请稍后重试",
                    status_code=503,
                )
            if not allowed:
                return error_response(
                    message="登录尝试过于频繁，请稍后再试",
                    status_code=429,
                )

        # 公开路径直接放行
        if is_public_path(path):
            return await call_next(request)

        # 开发绕过：全部放行
        token = authentication_token(request, request.cookies.get("auth_token"))
        impersonating = is_impersonating_request(request, token)
        if settings.DEV_BYPASS_AUTH and not impersonating:
            return await call_next(request)

        # Internal Agent routes authenticate with their own service token at
        # the endpoint boundary rather than with an end-user JWT.
        if path in ROUTE_AUTH_EXACT_PATHS or path.startswith(ROUTE_AUTH_PATH_PREFIXES):
            return await call_next(request)

        # Authentication middleware must not turn an absent route into 401.
        # Preserve FastAPI's native 404/405 semantics for removed endpoints.
        if not _matches_registered_route(request):
            return await call_next(request)

        # FastAPI dependency overrides are only installed by the test suite.
        # Honor them here so route tests can inject a user without manufacturing
        # a JWT; production requests never have this override map populated.
        if getattr(request.app, "dependency_overrides", {}).get(get_current_user):
            return await call_next(request)

        if not token and not impersonating:
            return self._unauthorized()

        payload = {} if impersonating else decode_login(token or "", settings)
        if payload is None:
            return self._unauthorized()

        # 解析用户权限（缓存优先）
        async with async_session_factory() as db:
            from app.platform.identity.permission_cache import (
                get_cached_permissions,
                set_cached_permissions,
            )
            from app.platform.identity.repository import UserRepository

            if impersonating:
                try:
                    user = await resolve_impersonation(
                        request, db, settings, token or ""
                    )
                except HTTPException as exc:
                    return error_response(
                        message=str(exc.detail), status_code=exc.status_code
                    )
            else:
                subject = payload.get("sub")
                if not isinstance(subject, str) or not subject:
                    return self._unauthorized()
                login_user = await UserRepository().get_by_id(db, subject)
                if (
                    login_user is None
                    or login_user.status != "active"
                    or payload.get("session_version") != login_user.session_version
                ):
                    return self._unauthorized()
                user = login_user
            user_id = str(user.id)
            request.state.audit_user_id = user.id
            # The unified identity is authoritative even if a pre-merge cache
            # still lacks the wildcard. Never trust a cached wildcard on demotion.
            permissions = (
                ["*"] if user.role == "admin" else await get_cached_permissions(user_id)
            )
            if user.role != "admin" and permissions and "*" in permissions:
                permissions = None
            if permissions is None:
                permissions = await resolve_user_permissions(db, user_id)
                await set_cached_permissions(user_id, permissions)
            module_code = match_module(path)

        # Saved module and page grants are authoritative immediately. The
        # mounted module dependency checks both the module grant and exact
        # page/API contract, independently of the verification-console status.
        if module_code and module_code != "identity" and _has_module_access_dependency(
            request, module_code
        ):
            return await self._maybe_renew(request, call_next, payload, user_id)

        # Preserve the current deployment's explicit "all authenticated
        # users" mode. RBAC enforcement is enabled when MODULE_ACCESS_MODE is
        # switched to roles; the route-level module wrapper still requires a
        # logged-in user in both modes.
        if settings.effective_module_access_mode == "all":
            return await self._maybe_renew(request, call_next, payload, user_id)

        # 准入判定统一收敛到 check_access（与接口权限模拟器共用同一套逻辑）。
        # 未命中模块、通配、identity 子路径、常规模块、写操作细分放行均由其判定，
        # 判定顺序与原中间件逻辑完全一致。
        decision = check_access(path, request.method, permissions)
        if not decision.allowed:
            return self._forbidden(decision.required or decision.reason)

        return await self._maybe_renew(request, call_next, payload, user_id)

    async def _maybe_renew(
        self, request: Any, call_next: Any, payload: dict[str, Any], user_id: str
    ) -> Any:
        """JWT 剩余 < 1h 时续签并 Set-Cookie。续签失败不阻断请求。"""
        response = await call_next(request)
        if getattr(request.state, "impersonation", None) is not None:
            return response
        try:
            exp = payload.get("exp")
            if not exp:
                return response
            remaining = float(exp) - datetime.now(UTC).timestamp()
            if remaining > JWT_RENEW_THRESHOLD_SECONDS:
                return response

            from app.platform.identity.repository import UserRepository
            from app.platform.identity.service import generate_jwt

            async with async_session_factory() as db:
                repo = UserRepository()
                user = await repo.get_by_id(db, user_id)
                if (
                    user is None
                    or user.session_version != payload.get("session_version")
                ):
                    return response
                new_token = generate_jwt(user)

            response.set_cookie(
                key="auth_token",
                value=new_token,
                max_age=60 * 60 * 24 * 7,
                path="/",
                httponly=True,
                samesite="lax",
                secure=str(request.url).startswith("https:"),
            )
            logger.info("JWT renewed for user_id=%s", user_id)
        except Exception:
            logger.exception("JWT renew failed (non-blocking)")
        return response

    @staticmethod
    def _unauthorized() -> JSONResponse:
        return error_response(
            message="未登录或登录已过期",
            status_code=401,
        )

    @staticmethod
    def _forbidden(permission_code: str) -> JSONResponse:
        return error_response(
            message=f"无权限执行操作 {permission_code}",
            status_code=403,
        )
