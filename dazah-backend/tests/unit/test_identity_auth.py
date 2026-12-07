from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as _SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.requests import Request

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.main import app
from app.platform.identity import deps
from app.platform.identity.models import FeishuUserToken, User
from app.platform.identity.service import (
    _matches_admin_whitelist,
    generate_state_token,
)

SimpleNamespace: Any = _SimpleNamespace


@pytest.fixture(autouse=True)
def isolate_login_rate_limit(monkeypatch: Any) -> None:
    # Authentication unit tests must not share the development Redis IP counter.
    monkeypatch.setattr(
        "app.platform.identity.permission_middleware._check_login_rate_limit",
        AsyncMock(return_value=True),
    )
    monkeypatch.setattr(
        "app.platform.identity.permission_middleware.check_local_account_rate_limit",
        AsyncMock(return_value=True),
    )

    @asynccontextmanager
    async def admitted(*args: Any, **kwargs: Any) -> AsyncIterator[None]:
        yield

    # Test real auth routes without the development Redis maintenance state.
    monkeypatch.setattr("app.core.maintenance_middleware.business_activity", admitted)


def make_request(authorization: str | None = None) -> Request:
    headers: list[Any] = []
    if authorization:
        headers.append((b"authorization", authorization.encode("utf-8")))
    return Request({"type": "http", "headers": headers})


def make_settings() -> SimpleNamespace:
    return SimpleNamespace(
        SECRET_KEY="test-secret",
        FEISHU_APP_ID="cli_test",
        FEISHU_APP_SECRET="secret",
        FEISHU_REDIRECT_URI="http://localhost:3000/api/v1/identity/auth/callback",
        FEISHU_SCOPES="contact:user.base:readonly",
        FRONTEND_URL="http://localhost:3000",
        JWT_EXPIRE_SECONDS=86400,
        is_production=False,
        effective_local_login_mode="enabled",
    )


async def fake_get_db() -> Any:
    yield object()


def test_local_login_mode_defaults_are_environment_safe() -> None:
    development = Settings.model_construct(
        APP_ENV="development",
        LOCAL_LOGIN_MODE=None,
    )
    production = Settings.model_construct(
        APP_ENV="production",
        LOCAL_LOGIN_MODE=None,
    )

    assert development.effective_local_login_mode == "enabled"
    assert production.effective_local_login_mode == "disabled"


def test_browser_origins_allow_only_configured_frontend() -> None:
    production = Settings.model_construct(
        APP_ENV="production", FRONTEND_URL="https://factory.example.com/app"
    )
    development = Settings.model_construct(
        APP_ENV="development", FRONTEND_URL="http://localhost:3000"
    )

    assert production.browser_origins == ["https://factory.example.com"]
    assert development.browser_origins == [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]


@pytest.mark.anyio
async def test_bootstrap_does_not_restore_existing_account(monkeypatch: Any) -> None:
    from app.platform.identity import service

    existing = SimpleNamespace(
        password_hash="existing-hash",
        name="Existing name",
        email="existing@example.com",
        role="user",
        status="disabled",
        auth_source="local",
        is_deleted=True,
    )
    snapshot = vars(existing).copy()
    fake_repo = SimpleNamespace(
        get_by_username_including_deleted=AsyncMock(return_value=existing),
        create=AsyncMock(),
    )

    class FakeSession:
        def __init__(self: Any) -> None:
            self.commit = AsyncMock()

        async def __aenter__(self: Any) -> Any:
            return self

        async def __aexit__(self: Any, *_args: Any) -> None:
            return None

    session = FakeSession()
    settings = SimpleNamespace(
        BOOTSTRAP_ADMIN_USERNAME="admin",
        BOOTSTRAP_ADMIN_PASSWORD="bootstrap-password",
        BOOTSTRAP_ADMIN_NAME="Bootstrap admin",
        BOOTSTRAP_ADMIN_EMAIL="admin@example.com",
        BOOTSTRAP_USER_USERNAME="",
        BOOTSTRAP_USER_PASSWORD="",
        BOOTSTRAP_USER_NAME="",
        BOOTSTRAP_USER_EMAIL="",
    )
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    monkeypatch.setattr(service, "_repo", fake_repo)
    monkeypatch.setattr(service, "async_session_factory", lambda: session)
    default_admin = AsyncMock()
    monkeypatch.setattr(service, "get_or_create_system_admin", default_admin)

    await service.bootstrap_local_users()

    assert vars(existing) == snapshot
    fake_repo.create.assert_not_awaited()
    default_admin.assert_awaited_once_with(session)
    session.commit.assert_awaited_once()


@pytest.mark.anyio
async def test_system_admin_bootstrap_preserves_disabled_account(
    monkeypatch: Any,
) -> None:
    from app.platform.identity import service

    existing = SimpleNamespace(
        role="user", status="disabled", is_deleted=True, password_hash="existing-hash"
    )
    snapshot = vars(existing).copy()
    fake_repo = SimpleNamespace(
        get_by_username_including_deleted=AsyncMock(return_value=existing),
        create=AsyncMock(),
    )
    monkeypatch.setattr(service, "_repo", fake_repo)

    result = await service.get_or_create_system_admin(object())  # type: ignore[arg-type]

    assert result is existing
    assert vars(existing) == snapshot
    fake_repo.create.assert_not_awaited()


@pytest.mark.anyio
async def test_cors_preflight_accepts_only_frontend_origin() -> None:
    allowed_origin = get_settings().browser_origins[0]
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        allowed = await client.options(
            "/api/v1/identity/auth/local/login",
            headers={
                "origin": allowed_origin,
                "access-control-request-method": "POST",
            },
        )
        rejected = await client.options(
            "/api/v1/identity/auth/local/login",
            headers={
                "origin": "https://untrusted.example.com",
                "access-control-request-method": "POST",
            },
        )

    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == allowed_origin
    assert allowed.headers["access-control-allow-credentials"] == "true"
    assert rejected.status_code == 400
    assert "access-control-allow-origin" not in rejected.headers


@pytest.mark.anyio
async def test_cookie_authenticated_write_requires_trusted_origin() -> None:
    allowed_origin = get_settings().browser_origins[0]
    app.dependency_overrides[get_db] = fake_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            blocked = await client.post(
                "/api/v1/identity/auth/local/login",
                cookies={"auth_token": "dummy"},
                headers={"origin": "https://untrusted.example.com"},
                json={"username": "unknown", "password": "invalid"},
            )
            blocked_login_csrf = await client.post(
                "/api/v1/identity/auth/local/login",
                headers={"origin": "https://untrusted.example.com"},
                json={"username": "unknown", "password": "invalid"},
            )
            blocked_fetch_metadata = await client.post(
                "/api/v1/identity/auth/local/login",
                headers={"sec-fetch-site": "cross-site"},
                json={"username": "unknown", "password": "invalid"},
            )
            missing = await client.post(
                "/api/v1/identity/auth/local/login",
                cookies={"auth_token": "dummy"},
                json={"username": "unknown", "password": "invalid"},
            )
            allowed = await client.post(
                "/api/v1/identity/auth/local/login",
                cookies={"auth_token": "dummy"},
                headers={"origin": allowed_origin},
                json={"username": "unknown"},
            )
            referer = await client.post(
                "/api/v1/identity/auth/local/login",
                cookies={"auth_token": "dummy"},
                headers={"referer": f"{allowed_origin}/login"},
                json={"username": "unknown"},
            )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert blocked.status_code == 403
    assert blocked.json()["message"] == "请求来源未经授权"
    assert blocked_login_csrf.status_code == 403
    assert blocked_fetch_metadata.status_code == 403
    assert missing.status_code == 403
    assert allowed.status_code == 422
    assert referer.status_code == 422


def test_production_requires_an_accessible_administrator_path() -> None:
    settings = Settings.model_construct(
        APP_ENV="production",
        LOCAL_LOGIN_MODE=None,
        SECRET_KEY="synthetic-session-signing-key-for-tests",
        ENCRYPTION_KEY="encryption-key",
        LLM_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
        FRONTEND_URL="https://factory.example.com",
        SSO_ADMIN_IDENTIFIERS="",
        BOOTSTRAP_ADMIN_USERNAME="",
        BOOTSTRAP_ADMIN_PASSWORD="",
    )

    with pytest.raises(RuntimeError, match="SSO_ADMIN_IDENTIFIERS"):
        settings.check()


def test_production_accepts_a_configured_sso_administrator() -> None:
    settings = Settings.model_construct(
        APP_ENV="production",
        LOCAL_LOGIN_MODE=None,
        SECRET_KEY="synthetic-session-signing-key-for-tests",
        ENCRYPTION_KEY="encryption-key",
        LLM_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
        FRONTEND_URL="https://factory.example.com",
        SSO_ADMIN_IDENTIFIERS="admin@example.com",
        BOOTSTRAP_ADMIN_USERNAME="",
        BOOTSTRAP_ADMIN_PASSWORD="",
    )

    settings.check()


def test_module_access_mode_defaults_to_explicit_grants() -> None:
    development = Settings.model_construct(
        APP_ENV="development",
        MODULE_ACCESS_MODE=None,
    )
    production = Settings.model_construct(
        APP_ENV="production",
        MODULE_ACCESS_MODE=None,
    )
    test = Settings.model_construct(
        APP_ENV="test",
        MODULE_ACCESS_MODE=None,
    )

    assert development.effective_module_access_mode == "roles"
    assert production.effective_module_access_mode == "roles"
    assert test.effective_module_access_mode == "roles"


def test_module_access_mode_keeps_legacy_override_out_of_production() -> None:
    development = Settings.model_construct(
        APP_ENV="development",
        MODULE_ACCESS_MODE="all",
    )
    production = Settings.model_construct(
        APP_ENV="production",
        MODULE_ACCESS_MODE="all",
    )

    assert development.effective_module_access_mode == "all"
    assert production.effective_module_access_mode == "roles"


def test_sso_admin_whitelist_matches_feishu_union_id_and_delimiters() -> None:
    user = User(feishu_union_id="On_Admin")

    assert _matches_admin_whitelist(user, "other; on_admin\nsecond") is True
    assert _matches_admin_whitelist(user, "other") is False


@pytest.mark.anyio
async def test_current_user_is_none_without_token() -> None:
    user = await deps.get_current_user(
        make_request(),
        db=object(),  # type: ignore[arg-type]
        settings=make_settings(),
        auth_token=None,
    )

    assert user is None


@pytest.mark.anyio
async def test_current_user_is_none_for_invalid_token() -> None:
    user = await deps.get_current_user(
        make_request("Bearer not-a-valid-jwt"),
        db=object(),  # type: ignore[arg-type]
        settings=make_settings(),
        auth_token=None,
    )

    assert user is None


@pytest.mark.anyio
async def test_me_endpoint_requires_login() -> None:
    app.dependency_overrides[get_db] = fake_get_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/identity/me")
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 401
    assert response.json()["message"] == "未登录或登录已过期"


@pytest.mark.anyio
async def test_feishu_login_redirects_and_sets_state_cookie() -> None:
    app.dependency_overrides[get_settings] = make_settings
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/v1/identity/auth/login?next=/quality",
                follow_redirects=False,
            )
    finally:
        app.dependency_overrides.pop(get_settings, None)

    assert response.status_code == 302
    assert response.headers["location"].startswith(
        "https://accounts.feishu.cn/open-apis/authen/v1/authorize?"
    )
    assert "client_id=cli_test" in response.headers["location"]
    assert "feishu_oauth_state=" in response.headers["set-cookie"]
    assert "HttpOnly" in response.headers["set-cookie"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("/.//reports", "/production"),
        ("/%61pi/v1", "/production"),
        ("/login/complete?next=%2Flogin", "/login/complete?next=%2Fproduction"),
        ("/energy/reports?task=sample#details", "/energy/reports?task=sample#details"),
    ],
)
async def test_feishu_login_signs_only_validated_targets(
    monkeypatch: pytest.MonkeyPatch, target: str, expected: str,
) -> None:
    from app.platform.identity import service

    monkeypatch.setattr(service, "get_settings", make_settings)
    monkeypatch.setitem(app.dependency_overrides, get_settings, make_settings)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
    ) as client:
        response = await client.get(
            "/api/v1/identity/auth/login",
            params={"next": target}, follow_redirects=False,
        )
    assert response.status_code == 302
    state = parse_qs(urlsplit(response.headers["location"]).query)["state"][0]
    payload = service.validate_state_token(
        state, response.cookies["feishu_oauth_state"],
    )
    assert payload is not None
    assert payload["next"] == expected


@pytest.mark.anyio
async def test_production_http_login_keeps_oauth_state_cookie_usable() -> None:
    settings = make_settings()
    settings.is_production = True
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/v1/identity/auth/login?next=/quality",
                headers={"x-forwarded-proto": "http"},
                follow_redirects=False,
            )
    finally:
        app.dependency_overrides.pop(get_settings, None)

    assert response.status_code == 302
    assert "feishu_oauth_state=" in response.headers["set-cookie"]
    assert "Secure" not in response.headers["set-cookie"]


@pytest.mark.anyio
async def test_feishu_callback_rejects_invalid_state() -> None:
    app.dependency_overrides[get_settings] = make_settings
    app.dependency_overrides[get_db] = fake_get_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                "/api/v1/identity/auth/callback?code=abc&state=bad",
                cookies={"feishu_oauth_state": "other"},
                follow_redirects=False,
            )
    finally:
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 302
    assert (
        response.headers["location"]
        == "http://localhost:3000/login?error=invalid_state"
    )


@pytest.mark.anyio
async def test_feishu_callback_rejects_missing_state_cookie() -> None:
    state = generate_state_token("/quality")
    app.dependency_overrides[get_settings] = make_settings
    app.dependency_overrides[get_db] = fake_get_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                f"/api/v1/identity/auth/callback?code=abc&state={state}",
                follow_redirects=False,
            )
    finally:
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 302
    assert (
        response.headers["location"]
        == "http://localhost:3000/login?error=invalid_state"
    )


@pytest.mark.anyio
async def test_feishu_callback_success_redirects_token(monkeypatch: Any) -> None:
    async def fake_handle_oauth_callback(db: Any, code: Any) -> Any:
        user: Any = SimpleNamespace(id=uuid4(), name="飞书用户")
        return user, "jwt-token"

    from app.platform.identity import service

    monkeypatch.setattr(service, "handle_oauth_callback", fake_handle_oauth_callback)

    state = generate_state_token("/warehouse")
    app.dependency_overrides[get_settings] = make_settings
    app.dependency_overrides[get_db] = fake_get_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get(
                f"/api/v1/identity/auth/callback?code=abc&state={state}",
                cookies={"feishu_oauth_state": state},
                follow_redirects=False,
            )
    finally:
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 302
    assert response.headers["location"] == "http://localhost:3000/warehouse"
    assert "auth_token=jwt-token" in response.headers["set-cookie"]
    assert "token=" not in response.headers["location"]


@pytest.mark.anyio
@pytest.mark.parametrize("oauth_error", [None, "access_denied"])
async def test_feishu_callback_revalidates_old_state_targets(
    monkeypatch: pytest.MonkeyPatch, oauth_error: str | None,
) -> None:
    from fastapi import FastAPI

    from app.platform.identity import api, service

    monkeypatch.setattr(service, "validate_state_token", lambda *_args: {
        "next": "/login/complete?next=%2Flogin",
    })
    callback = AsyncMock(return_value=(SimpleNamespace(id=uuid4()), "fixture-token"))
    monkeypatch.setattr(service, "handle_oauth_callback", callback)
    oauth_app = FastAPI()
    oauth_app.include_router(api.auth_router, prefix="/api/v1/identity")
    oauth_app.dependency_overrides[get_settings] = make_settings
    oauth_app.dependency_overrides[get_db] = fake_get_db
    params = {"code": "fixture", "state": "old-fixture"}
    if oauth_error:
        params["error"] = oauth_error
    async with AsyncClient(
        transport=ASGITransport(app=oauth_app), base_url="http://test",
    ) as client:
        response = await client.get(
            "/api/v1/identity/auth/callback", params=params, follow_redirects=False,
        )
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    query = parse_qs(location.query)
    assert query["next"] == ["/production"]
    if oauth_error:
        assert location.path == "/login"
        assert query["error"] == [oauth_error]
        assert not response.cookies.get("auth_token")
        callback.assert_not_awaited()
    else:
        assert location.path == "/login/complete"
        assert response.cookies.get("auth_token") == "fixture-token"
        callback.assert_awaited_once()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "failure", ["access_denied", "callback_failed", "missing_code"]
)
async def test_feishu_callback_retry_preserves_validated_energy_task(
    monkeypatch: Any,
    failure: str,
) -> None:
    from unittest.mock import AsyncMock
    from urllib.parse import parse_qs, urlsplit

    from fastapi import FastAPI

    from app.platform.identity import api, service

    target = (
        "/login/complete?next=%2Fenergy%2Freports"
        "%3Fyear%3D2026%26month%3D7%26reading_date%3D2026-07-02"
    )
    state = generate_state_token(target)
    monkeypatch.setattr(
        service,
        "handle_oauth_callback",
        AsyncMock(side_effect=RuntimeError("synthetic OAuth failure")),
    )
    auth_app = FastAPI()
    auth_app.include_router(api.auth_router, prefix="/api/v1/identity")
    auth_app.dependency_overrides[get_settings] = make_settings
    auth_app.dependency_overrides[get_db] = fake_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=auth_app), base_url="http://test"
        ) as client:
            response = await client.get(
                "/api/v1/identity/auth/callback",
                params={
                    "state": state,
                    **(
                        {"error": "access_denied"}
                        if failure == "access_denied"
                        else {"code": "test-code"}
                        if failure == "callback_failed"
                        else {}
                    ),
                },
                cookies={"feishu_oauth_state": state},
                follow_redirects=False,
            )
    finally:
        auth_app.dependency_overrides.clear()
    assert response.status_code == 302
    query = parse_qs(urlsplit(response.headers["location"]).query)
    assert query["error"] == [failure]
    assert query["next"] == [
        "/energy/reports?year=2026&month=7&reading_date=2026-07-02"
    ]


@pytest.mark.anyio
async def test_local_login_still_returns_token(monkeypatch: Any) -> None:
    async def fake_authenticate_local_user(
        db: Any, *, username: Any, password: Any
    ) -> Any:
        user: Any = SimpleNamespace(
            id=uuid4(),
            name="本地管理员",
            username=username,
            role="admin",
            status="active",
            auth_source="local",
            en_name=None,
            email=None,
            enterprise_email=None,
            mobile=None,
            avatar_url=None,
            avatar_thumb=None,
            avatar_middle=None,
            avatar_big=None,
            employee_no=None,
            department=None,
            position=None,
            feishu_user_id=None,
            feishu_open_id=None,
            feishu_union_id=None,
            tenant_key=None,
        )
        return user, "local-token"

    from app.platform.identity import service

    monkeypatch.setattr(
        service,
        "authenticate_local_user",
        fake_authenticate_local_user,
    )

    app.dependency_overrides[get_db] = fake_get_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/v1/identity/auth/local/login",
                json={"username": "admin", "password": "secret"},
            )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 200
    assert "auth_token=local-token" in response.headers["set-cookie"]
    assert "HttpOnly" in response.headers["set-cookie"]
    payload = response.json()
    assert payload["data"]["access_token"] == "local-token"
    assert payload["data"]["user"]["username"] == "admin"


@pytest.mark.anyio
async def test_local_login_rejects_account_rate_limit(monkeypatch: Any) -> None:
    from app.platform.identity import permission_middleware

    monkeypatch.setattr(
        permission_middleware,
        "check_local_account_rate_limit",
        AsyncMock(return_value=False),
    )
    app.dependency_overrides[get_db] = fake_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.post(
                "/api/v1/identity/auth/local/login",
                json={"username": "unknown", "password": "incorrect"},
            )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 429
    assert "登录尝试过于频繁" in response.text


@pytest.mark.anyio
async def test_login_fails_closed_when_ip_limit_is_unavailable(
    monkeypatch: Any,
) -> None:
    from app.platform.identity import permission_middleware

    monkeypatch.setattr(
        permission_middleware,
        "_check_login_rate_limit",
        AsyncMock(return_value=None),
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/identity/auth/local/login",
            json={"username": "unknown", "password": "incorrect"},
        )

    assert response.status_code == 503
    assert "登录服务暂时不可用" in response.text


@pytest.mark.anyio
async def test_local_login_is_rejected_when_disabled(monkeypatch: Any) -> None:
    async def unexpected_authenticate(*args: Any, **kwargs: Any) -> Any:
        pytest.fail("disabled local login must not verify credentials")

    from app.platform.identity import service

    monkeypatch.setattr(
        service,
        "authenticate_local_user",
        unexpected_authenticate,
    )

    settings = make_settings()
    settings.effective_local_login_mode = "disabled"
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = fake_get_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/v1/identity/auth/local/login",
                json={"username": "admin", "password": "secret"},
            )
    finally:
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 403
    assert "本地账号登录已禁用" in response.text


@pytest.mark.anyio
async def test_admin_only_local_login_rejects_regular_user(monkeypatch: Any) -> None:
    async def fake_authenticate_local_user(
        db: Any, *, username: Any, password: Any
    ) -> Any:
        return SimpleNamespace(role="user"), "local-token"

    from app.platform.identity import service

    monkeypatch.setattr(
        service,
        "authenticate_local_user",
        fake_authenticate_local_user,
    )

    settings = make_settings()
    settings.effective_local_login_mode = "admin_only"
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = fake_get_db
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/v1/identity/auth/local/login",
                json={"username": "user", "password": "secret"},
            )
    finally:
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 403
    assert "应急登录仅允许管理员账号" in response.text


@pytest.mark.anyio
async def test_oauth_callback_saves_encrypted_feishu_user_tokens(
    monkeypatch: Any,
) -> None:
    user_id = uuid4()

    class FakeDb:
        def __init__(self: Any) -> None:
            self.commits = 0
            self.flushes = 0

        async def flush(self: Any) -> None:
            self.flushes += 1

        async def commit(self: Any) -> None:
            self.commits += 1

    class FakeUserRepo:
        def __init__(self: Any) -> None:
            self.created_kwargs: dict[Any, Any] | None = None

        async def get_by_feishu_open_id(self: Any, db: Any, open_id: Any) -> Any:
            return None

        async def get_by_feishu_user_id(self: Any, db: Any, user_id: Any) -> Any:
            return None

        async def create(self: Any, db: Any, **kwargs: Any) -> Any:
            self.created_kwargs = kwargs
            return SimpleNamespace(
                id=user_id,
                session_version=0,
                name=kwargs["name"],
                role=kwargs["role"],
                status=kwargs["status"],
                auth_source=kwargs["auth_source"],
                feishu_open_id=kwargs["feishu_open_id"],
                feishu_user_id=kwargs["feishu_user_id"],
                feishu_union_id=kwargs["feishu_union_id"],
                tenant_key=kwargs["tenant_key"],
            )

    class FakeTokenRepo:
        def __init__(self: Any) -> None:
            self.saved: FeishuUserToken | None = None

        async def get_by_user_and_app(
            self: Any, db: Any, *, local_user_id: Any, app_id: Any
        ) -> Any:
            return None

        async def save(self: Any, db: Any, token: Any) -> Any:
            self.saved = token
            return token

    class FakeOAuth:
        app_id = "cli_test"

        async def exchange_code(self: Any, code: Any) -> Any:
            return {
                "access_token": "user-token",
                "refresh_token": "refresh-token",
                "expires_in": 7200,
                "refresh_token_expires_in": 86400,
                "scope": "contact:user.base:readonly",
                "token_type": "Bearer",
            }

        async def get_user_info(self: Any, user_access_token: Any) -> Any:
            return {
                "name": "飞书用户",
                "open_id": "ou_test",
                "user_id": "u_test",
                "union_id": "on_test",
                "tenant_key": "tenant_test",
            }

    fake_user_repo: Any = FakeUserRepo()
    fake_token_repo: Any = FakeTokenRepo()
    from app.platform.identity import service

    monkeypatch.setattr(service, "_repo", fake_user_repo)
    monkeypatch.setattr(service, "_feishu_user_token_repo", fake_token_repo)
    monkeypatch.setattr(service.FeishuOAuthClient, "from_settings", lambda: FakeOAuth())  # type: ignore[attr-defined]

    async def fake_directory_profile(*args: Any, **kwargs: Any) -> Any:
        return {
            "name": "飞书用户",
            "employee_no": "E001",
            "department_ids": ["od_quality"],
            "department_path": [
                {
                    "department_id": "od_quality",
                    "department_name": "质量管理部",
                }
            ],
            "job_title": "质量工程师",
        }

    monkeypatch.setattr(
        service,
        "_get_oauth_directory_profile",
        fake_directory_profile,
    )
    monkeypatch.setattr(service, "encrypt_secret", lambda value: f"enc:{value}")
    monkeypatch.setattr(
        service,
        "get_settings",
        lambda: SimpleNamespace(
            SECRET_KEY="test-secret",
            JWT_EXPIRE_SECONDS=86400,
            SSO_ADMIN_IDENTIFIERS="on_test",
        ),
    )

    db: Any = cast(Any, FakeDb)()
    user, jwt_token = await service.handle_oauth_callback(db, "auth-code")

    assert user.id == user_id
    assert jwt_token
    assert db.commits == 1
    assert user.role == "admin"
    assert fake_user_repo.created_kwargs is not None
    assert fake_user_repo.created_kwargs["department"] == "质量管理部"
    assert fake_user_repo.created_kwargs["position"] == "质量工程师"
    assert fake_user_repo.created_kwargs["employee_no"] == "E001"
    assert fake_user_repo.created_kwargs["feishu_department_ids"] == '["od_quality"]'
    assert fake_token_repo.saved is not None
    assert fake_token_repo.saved.local_user_id == user_id
    assert fake_token_repo.saved.app_id == "cli_test"
    assert fake_token_repo.saved.encrypted_user_access_token == "enc:user-token"
    assert fake_token_repo.saved.encrypted_refresh_token == "enc:refresh-token"
    assert fake_token_repo.saved.access_token_expires_at is not None
    assert fake_token_repo.saved.refresh_token_expires_at is not None


@pytest.mark.anyio
async def test_get_valid_feishu_user_access_token_refreshes_and_replaces_tokens(
    monkeypatch: Any,
) -> None:
    user_id = uuid4()
    now = datetime.now(UTC)
    stored = FeishuUserToken(
        local_user_id=user_id,
        app_id="cli_test",
        encrypted_user_access_token="enc:old-token",
        encrypted_refresh_token="enc:old-refresh",
        access_token_expires_at=now - timedelta(minutes=1),
        status="active",
    )

    class FakeDb:
        def __init__(self: Any) -> None:
            self.flushes = 0

        async def flush(self: Any) -> None:
            self.flushes += 1

    class FakeUserRepo:
        async def get_by_id(self: Any, db: Any, user_id: Any) -> Any:
            return SimpleNamespace(
                id=user_id,
                name="飞书用户",
                status="active",
                feishu_open_id="ou_test",
                feishu_user_id="u_test",
                feishu_union_id="on_test",
                tenant_key="tenant_test",
            )

    class FakeTokenRepo:
        async def get_by_user_and_app(
            self: Any, db: Any, *, local_user_id: Any, app_id: Any
        ) -> Any:
            return stored

    class FakeOAuth:
        async def refresh_access_token(self: Any, refresh_token: Any) -> Any:
            assert refresh_token == "old-refresh"
            return {
                "access_token": "new-token",
                "refresh_token": "new-refresh",
                "expires_in": 7200,
                "refresh_token_expires_in": 86400,
            }

    from app.platform.identity import service

    monkeypatch.setattr(service, "_repo", FakeUserRepo())
    monkeypatch.setattr(service, "_feishu_user_token_repo", FakeTokenRepo())
    monkeypatch.setattr(service.FeishuOAuthClient, "from_settings", lambda: FakeOAuth())  # type: ignore[attr-defined]
    monkeypatch.setattr(
        service,
        "get_settings",
        lambda: SimpleNamespace(FEISHU_APP_ID="cli_test"),
    )
    monkeypatch.setattr(
        service,
        "decrypt_secret",
        lambda value: value.removeprefix("enc:"),
    )
    monkeypatch.setattr(service, "encrypt_secret", lambda value: f"enc:{value}")

    token = await service.get_valid_feishu_user_access_token(
        cast(Any, FakeDb)(), user_id=user_id
    )

    assert token == "new-token"
    assert stored.encrypted_user_access_token == "enc:new-token"
    assert stored.encrypted_refresh_token == "enc:new-refresh"
    assert stored.status == "active"
    assert stored.last_error is None
    assert stored.last_refreshed_at is not None


def test_browser_origins_includes_configured_extra_origins() -> None:
    """BROWSER_EXTRA_ORIGINS：局域网来源显式加入写请求白名单。"""
    from app.core.config import get_settings

    settings = get_settings()
    original = settings.BROWSER_EXTRA_ORIGINS
    try:
        settings.BROWSER_EXTRA_ORIGINS = (
            "http://192.168.40.125:3000, http://172.22.112.1:3000,,bad-value,http://localhost:3000"
        )
        origins = settings.browser_origins
        assert "http://192.168.40.125:3000" in origins
        assert "http://172.22.112.1:3000" in origins
        assert "bad-value" not in origins
        # FRONTEND_URL 与 localhost 互备不重复
        assert origins.count("http://localhost:3000") == 1
    finally:
        settings.BROWSER_EXTRA_ORIGINS = original
