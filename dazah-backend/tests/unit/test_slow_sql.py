from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core import request_timing as timing
from app.core.config import get_settings
from tests.db_safety import get_pytest_database_url


async def test_slow_sql_errors_background_and_redaction(monkeypatch, caplog):
    monkeypatch.setattr(timing, "SLOW_SQL_SECONDS", 0)
    engine = create_async_engine(get_pytest_database_url(get_settings()))
    timing.install_sql_timing(engine.sync_engine)
    try:
        async with engine.connect() as conn:
            stmt = text("SELECT CAST(:data AS TEXT) /* sensitive */")
            with timing.measure_request({"route": SimpleNamespace(path="/x/{id}")}):
                await conn.execute(stmt, {"data": "private-value"})
            await conn.execute(stmt, {"data": "different-value"})
            with pytest.raises(DBAPIError):
                await conn.execute(text("SELECT 1/0"))
    finally:
        await engine.dispose()
    logs = [r.getMessage() for r in caplog.records if "slow_sql " in r.getMessage()]
    assert len(logs) == 3
    assert "route=/x/{id}" in logs[0]
    assert "route=<background>" in logs[1]
    assert logs[0].split()[3] == logs[1].split()[3]
    assert "failed=True" in logs[2]
    for word in ("sensitive", "private-value", "different-value", "CAST", "1/0"):
        assert word not in "".join(logs)
