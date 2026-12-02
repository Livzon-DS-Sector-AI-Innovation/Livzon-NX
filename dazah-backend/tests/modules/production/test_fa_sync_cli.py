import runpy
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core import database, schema_guard
from app.modules.production import (
    fa_acid_sync,
    fa_feishu_scheduler,
    fa_feishu_sync,
    feishu_sheet_source,
)


@pytest.mark.parametrize("module", [fa_acid_sync, fa_feishu_sync])
@pytest.mark.parametrize("failure", [None, "schema", "read"])
def test_cli_uses_shared_database_and_closes_it_on_failure(
    module: ModuleType,
    failure: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert module.__file__ is not None
    trace: list[str] = []
    session = AsyncMock()
    stage = "acidification" if module is fa_acid_sync else "fermentation"

    def lock_destination(statement: object) -> None:
        trace.append("lock")

    session.execute.side_effect = lock_destination

    @asynccontextmanager
    async def session_factory() -> AsyncIterator[AsyncMock]:
        trace.append("open")
        try:
            yield session
        finally:
            trace.append("close")

    def check_schema(current_session: AsyncMock) -> None:
        assert current_session is session
        trace.append("schema")
        if failure == "schema":
            raise RuntimeError("schema is behind")

    def load_config(current_session: AsyncMock) -> dict[str, str]:
        assert current_session is session
        trace.append("config")
        return {
            "spreadsheet_token": "selected-workbook",
            "app_id": "test-app",
            "app_secret": "test-secret",
        }

    def read_sheet(**kwargs: str) -> list[list[str]]:
        trace.append("read")
        assert kwargs["spreadsheet_token"] == "selected-workbook"
        if failure == "read":
            raise RuntimeError("sheet request failed")
        return []

    monkeypatch.setattr(database, "async_session_factory", session_factory)
    monkeypatch.setattr(
        database,
        "engine",
        SimpleNamespace(dispose=AsyncMock(side_effect=lambda: trace.append("dispose"))),
    )
    monkeypatch.setattr(
        schema_guard,
        "assert_database_schema_current",
        AsyncMock(side_effect=check_schema),
    )
    monkeypatch.setattr(
        fa_feishu_scheduler,
        "_get_fa_spreadsheet_config",
        AsyncMock(side_effect=load_config),
    )
    monkeypatch.setattr(
        feishu_sheet_source, "read_text_sheet", AsyncMock(side_effect=read_sheet)
    )

    if failure is None:
        runpy.run_path(module.__file__, run_name="__main__")
        assert "[DONE]" in capsys.readouterr().out
    else:
        expected = "schema is behind" if failure == "schema" else "sheet request failed"
        with pytest.raises(RuntimeError, match=expected):
            runpy.run_path(module.__file__, run_name="__main__")
        assert "[DONE]" not in capsys.readouterr().out

    expected_trace = ["open", "schema"]
    if failure != "schema":
        expected_trace.extend(["lock", "config", "read"])
    assert trace == [*expected_trace, "close", "dispose"]
    if failure == "schema":
        session.execute.assert_not_awaited()
    else:
        session.execute.assert_awaited_once()
        lock = session.execute.await_args.args[0]
        assert f"production.feishu_sheet:fa:{stage}" in lock.compile().params.values()
    if failure is None:
        session.commit.assert_awaited_once()
        session.rollback.assert_not_awaited()
    else:
        session.commit.assert_not_awaited()
        assert session.rollback.await_count == (1 if failure == "read" else 0)
