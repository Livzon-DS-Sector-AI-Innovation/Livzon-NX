"""core.database 引擎连接池按环境选择的回归测试。

测试环境（APP_ENV=test）必须使用 NullPool：pytest 每个测试运行在独立事件
循环上，QueuePool 的长连接绑定到已关闭的循环后无法在 Linux 上及时回收，
累积会打满 PostgreSQL max_connections（CI TooManyConnectionsError 根因）。
"""

from __future__ import annotations

import pytest
from sqlalchemy import pool

from app.core.config import Settings
from app.core.database import _build_engine_kwargs
from app.core.request_timing import TimedQueuePool


@pytest.fixture
def pool_settings(monkeypatch):
    for name in (
        "DATABASE_POOL_SIZE",
        "DATABASE_MAX_OVERFLOW",
        "DATABASE_POOL_TIMEOUT",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("app.core.database.settings", Settings(_env_file=None))


@pytest.mark.usefixtures("pool_settings")
class TestBuildEngineKwargs:
    def test_test_env_uses_null_pool(self) -> None:
        kwargs = _build_engine_kwargs("test")
        assert kwargs["poolclass"] is pool.NullPool
        # NullPool 不接受池容量参数
        assert "pool_size" not in kwargs
        assert "max_overflow" not in kwargs
        assert "pool_pre_ping" not in kwargs
        assert "pool_timeout" not in kwargs

    def test_development_env_keeps_queue_pool(self) -> None:
        kwargs = _build_engine_kwargs("development")
        assert kwargs["poolclass"] is TimedQueuePool
        assert issubclass(TimedQueuePool, pool.AsyncAdaptedQueuePool)
        assert kwargs["pool_size"] == 10
        assert kwargs["max_overflow"] == 2
        assert kwargs["pool_timeout"] == 5
        assert kwargs["pool_pre_ping"] is True

    def test_production_env_keeps_queue_pool(self) -> None:
        kwargs = _build_engine_kwargs("production")
        assert kwargs["poolclass"] is TimedQueuePool
        assert issubclass(TimedQueuePool, pool.AsyncAdaptedQueuePool)
        assert kwargs["pool_size"] == 10
        assert kwargs["max_overflow"] == 2

    def test_search_path_always_set(self) -> None:
        for env in ("test", "development", "production"):
            kwargs = _build_engine_kwargs(env)
            connect_args = kwargs["connect_args"]
            assert isinstance(connect_args, dict)
            server_settings = connect_args["server_settings"]
            assert "search_path" in server_settings


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"DATABASE_POOL_SIZE": "3"}, (3, 5)),
        ({"DATABASE_MAX_OVERFLOW": "0"}, (5, 0)),
        ({"DATABASE_POOL_SIZE": "5", "DATABASE_MAX_OVERFLOW": "5"}, (5, 5)),
        ({"DATABASE_POOL_SIZE": "2", "DATABASE_MAX_OVERFLOW": "0"}, (2, 0)),
    ],
)
def test_existing_pool_budgets(monkeypatch, pool_settings, overrides, expected):
    for name, value in overrides.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr("app.core.database.settings", Settings(_env_file=None))
    kwargs = _build_engine_kwargs("production")
    assert (kwargs["pool_size"], kwargs["max_overflow"]) == expected
