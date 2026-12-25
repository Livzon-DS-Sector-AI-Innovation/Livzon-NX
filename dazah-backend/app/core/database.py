from collections.abc import AsyncGenerator
from contextlib import AbstractAsyncContextManager
from types import TracebackType

from sqlalchemy import pool
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.maintenance import admit_activity, admitted_activity
from app.core.request_timing import TimedQueuePool, install_sql_timing
from app.shared.module_registry import BUSINESS_SCHEMAS

settings = get_settings()

_search_path = "public,identity,core," + ",".join(BUSINESS_SCHEMAS)


# 测试环境（APP_ENV=test）使用 NullPool：pytest 每个测试运行在独立事件循环上，
# QueuePool 的长连接会绑定到已关闭的循环，Linux 上孤儿连接不被及时回收，
# 累积后打满 PostgreSQL max_connections；NullPool 让连接在当前循环用完即关。
def _build_engine_kwargs(app_env: str) -> dict[str, object]:
    kwargs: dict[str, object] = {
        "echo": settings.DEBUG,
        "poolclass": TimedQueuePool,
        "pool_pre_ping": True,
        "pool_size": settings.DATABASE_POOL_SIZE,
        "max_overflow": settings.DATABASE_MAX_OVERFLOW,
        "pool_timeout": settings.DATABASE_POOL_TIMEOUT,
        "connect_args": {"server_settings": {"search_path": _search_path}},
    }
    if app_env == "test":
        kwargs["poolclass"] = pool.NullPool
        kwargs.pop("pool_size", None)
        kwargs.pop("max_overflow", None)
        kwargs.pop("pool_pre_ping", None)
        kwargs.pop("pool_timeout", None)
    return kwargs


engine = create_async_engine(
    settings.DATABASE_URL,
    **_build_engine_kwargs(settings.APP_ENV),
)
install_sql_timing(engine.sync_engine)


class MaintenanceSession(AsyncSession):
    """Include legacy DB-backed background work in the release barrier."""

    async def __aenter__(self) -> "MaintenanceSession":
        self._maintenance_context: AbstractAsyncContextManager[None] = (
            admitted_activity(
                await admit_activity("database-task"), preserve_on_error=True
            )
        )
        await self._maintenance_context.__aenter__()
        try:
            await super().__aenter__()
        except BaseException as exc:
            await self._maintenance_context.__aexit__(type(exc), exc, exc.__traceback__)
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        # Session exit closes/rolls back outstanding transactions before the
        # drain barrier can declare the work finished.
        try:
            await super().__aexit__(exc_type, exc_value, traceback)
        except BaseException as exc:
            await self._maintenance_context.__aexit__(type(exc), exc, exc.__traceback__)
            raise
        else:
            # This entry tracks the DB resource, not the business outcome. A
            # successful close has rolled back outstanding transactions even
            # when the body was cancelled. The parent's cancelled business
            # activity remains registered separately until reconciled.
            await self._maintenance_context.__aexit__(None, None, None)


async_session_factory = async_sessionmaker(
    engine,
    class_=MaintenanceSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession]:
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
