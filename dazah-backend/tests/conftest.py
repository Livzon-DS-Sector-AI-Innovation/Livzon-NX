import tempfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.database import get_db
from app.main import app  # noqa: A001
from app.platform.audit import middleware as audit_middleware
from app.platform.identity import permission_middleware
from app.platform.identity.models import User  # noqa: F401
from app.platform.identity.page_policy import api_binding_for_route
from app.shared import sync_control
from tests.db_safety import get_pytest_database_url

settings = get_settings()

# Test engine uses NullPool so each test gets a fresh connection on its own event loop.
_test_engine = create_async_engine(
    get_pytest_database_url(settings),
    poolclass=pool.NullPool,
)
_test_session_factory = async_sessionmaker(
    _test_engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


def pytest_configure(config: pytest.Config) -> None:
    backend_root = Path(__file__).resolve().parents[1]
    if Path(tempfile.gettempdir()).resolve().is_relative_to(backend_root.parent):
        # tempfile falls back to the working directory if OS temp is unwritable.
        temp_root = backend_root / ".pytest_cache" / "tmp"
        temp_root.mkdir(parents=True, exist_ok=True)
        patch = pytest.MonkeyPatch()
        patch.setattr(tempfile, "tempdir", str(temp_root))
        config.add_cleanup(patch.undo)


@pytest.fixture(autouse=True)
def _isolate_request_audit_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """Independent request audit sessions must use the dedicated test database."""
    monkeypatch.setattr(sync_control, "async_session_factory", _test_session_factory)
    monkeypatch.setattr(
        audit_middleware, "async_session_factory", _test_session_factory
    )
    monkeypatch.setattr(
        permission_middleware, "async_session_factory", _test_session_factory
    )


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
async def _dispose_app_engine_pools() -> AsyncIterator[None]:
    """每个测试结束后释放 app 全局 engine 的池连接。

    app 的全局 engine 使用 QueuePool（pool_size=10 + max_overflow=20），集成测试
    通过 ASGITransport 触发其连接；pytest 的每个测试运行在独立事件循环上，绑定
    到已关闭循环的池连接不会被复用。Linux CI 上这些孤儿连接依赖 GC 回收，累积
    后会打满 PostgreSQL 的 max_connections（TooManyConnectionsError）。测试结束
    时显式 dispose，保证池连接不跨测试累积。
    """
    yield
    # Background jobs must release their sockets in the event loop that created
    # them before the next test reuses the application Redis client.
    import asyncio

    from app.core.jobs import _running_tasks

    tasks = list(_running_tasks)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    try:
        from app.core.database import engine

        await engine.dispose()
    except Exception:  # noqa: BLE001 —— 清理失败不应影响测试结果
        pass
    # Request admission uses Redis directly and must not reuse sockets owned
    # by a previous pytest event loop. This closes connections, not Redis data.
    # 关闭挂在已结束事件循环上的 transport（Windows proactor）会抛
    # RuntimeError；与 engine.dispose 同样按清理失败吞掉，不阻塞测试结果。
    from app.core.redis import redis_client

    try:
        await redis_client.aclose()
    except RuntimeError:  # noqa: BLE001 —— 清理失败不应影响测试结果
        pass


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """Provide an AsyncSession that rolls back after each test."""
    async with _test_session_factory() as session:
        yield session
        await session.rollback()


@pytest.fixture
def mirror_session_factory():
    """测试库的 session factory，用于覆盖模块内 async_session_factory 的独立会话。

    产品代码为隔离请求事务，镜像同步用独立会话（async_session_factory 连主库）；
    测试需把它指向测试库，否则独立会话写进主库、断言读测试库会落空。
    """
    return _test_session_factory


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """Provide an AsyncClient with get_db overridden to use a rolled-back session."""
    async with _test_session_factory() as session:

        async def _override_get_db() -> AsyncIterator[AsyncSession]:
            try:
                yield session
            finally:
                pass  # session lifecycle is managed by the outer fixture

        app.dependency_overrides[get_db] = _override_get_db
        transport = ASGITransport(app=app)

        async def _attach_registered_page_context(request) -> None:  # noqa: ANN001
            if (
                "X-Dazah-Page-Key" in request.headers
                or "X-Dazah-Page-Path" in request.headers
            ):
                return
            for route in app.routes:
                methods = getattr(route, "methods", None)
                path_regex = getattr(route, "path_regex", None)
                if (
                    methods
                    and request.method in methods
                    and path_regex is not None
                    and path_regex.fullmatch(request.url.path)
                ):
                    binding = api_binding_for_route(request.method, route.path)
                    if binding is not None and binding.page_keys:
                        request.headers["X-Dazah-Page-Key"] = binding.page_keys[0]
                    return

        async with AsyncClient(
            transport=transport,
            base_url="http://test",
            event_hooks={"request": [_attach_registered_page_context]},
        ) as ac:
            yield ac
        app.dependency_overrides.clear()
        await session.rollback()
