from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import event, select, text
from sqlalchemy.engine import Connection, ExecutionContext
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.core.database import get_db
from app.main import app
from app.modules.registration.models import (
    AuthorizationLedgerEntry,
    AuthorizationLedgerMain,
    AuthorizationLedgerUpdate,
)

LEDGER = "/api/v1/registration/authorization-letters/ledger"


@pytest.fixture
async def isolated_ledger(
    db_session: AsyncSession, client: AsyncClient, monkeypatch: pytest.MonkeyPatch,
) -> AsyncConnection:
    connection = await db_session.connection()
    for model in (
        AuthorizationLedgerEntry, AuthorizationLedgerMain, AuthorizationLedgerUpdate,
    ):
        table = model.__tablename__
        await connection.execute(text(
            f"CREATE TEMP TABLE {table} "
            f"(LIKE registration.{table} INCLUDING ALL) ON COMMIT DROP"
        ))
    connection = await connection.execution_options(
        schema_translate_map={"registration": "pg_temp"},
    )

    def assert_current_tables(
        _connection: Connection,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: ExecutionContext,
        _executemany: bool,
    ) -> None:
        assert AuthorizationLedgerEntry.__tablename__ not in statement

    async def request_session() -> AsyncIterator[AsyncSession]:
        event.listen(
            connection.sync_connection, "before_cursor_execute", assert_current_tables,
        )
        try:
            async with AsyncSession(
                bind=connection,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            ) as session:
                yield session
        finally:
            event.remove(
                connection.sync_connection,
                "before_cursor_execute",
                assert_current_tables,
            )

    monkeypatch.setitem(app.dependency_overrides, get_db, request_session)
    return connection


@pytest.mark.asyncio
async def test_grouped_ledger_uses_its_own_records_with_flat_history_present(
    client: AsyncClient, isolated_ledger: AsyncConnection,
) -> None:
    product = f"测试产品-{uuid4().hex}"
    market = "欧盟"
    params = {"product_name": product, "market_name": market}
    legacy = [
        AuthorizationLedgerEntry(
            **params, authorization_file_name=name, remarks=remarks, is_deleted=deleted,
        )
        for name, remarks, deleted in (
            ("归档原记录.docx", "  归档内容  ", False),
            ("归档已删记录.docx", "已删除的归档内容", True),
        )
    ]
    async with AsyncSession(
        bind=isolated_ledger,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    ) as session:
        session.add_all(legacy)
        await session.commit()
    expected_legacy = {row.id: (row.remarks, row.is_deleted) for row in legacy}

    before = await client.get(LEDGER, params=params)
    assert before.status_code == 200
    assert before.json()["data"] == []

    created = await client.post(
        f"{LEDGER}/mains",
        json={
            **params,
            "authorization_file_name": "现行授权书.docx",
            "initial_update": {"remarks": "现行更新"},
        },
    )
    assert created.status_code == 201
    current = created.json()["data"]
    result = await client.get(LEDGER, params=params)
    assert result.status_code == 200
    (row,) = result.json()["data"]
    assert row["id"] == current["id"]
    assert [update["remarks"] for update in row["updates"]] == ["现行更新"]

    removed = await client.delete(f"{LEDGER}/mains/{current['id']}")
    assert removed.status_code == 200
    after = await client.get(LEDGER, params=params)
    assert after.status_code == 200
    assert after.json()["data"] == []
    download = await client.get(f"{LEDGER}/export", params=params)
    assert download.status_code == 400
    assert download.json()["message"] == "当前筛选结果为空，无法导出"

    persisted_legacy = await isolated_ledger.execute(select(
        AuthorizationLedgerEntry.id, AuthorizationLedgerEntry.remarks,
        AuthorizationLedgerEntry.is_deleted,
    ))
    assert {
        row.id: (row.remarks, row.is_deleted) for row in persisted_legacy
    } == expected_legacy
    persisted_group = await isolated_ledger.execute(select(
        AuthorizationLedgerMain.id, AuthorizationLedgerMain.is_deleted,
    ))
    assert persisted_group.one() == (UUID(current["id"]), True)
    persisted_update = await isolated_ledger.execute(select(
        AuthorizationLedgerUpdate.id, AuthorizationLedgerUpdate.is_deleted,
    ))
    assert persisted_update.one() == (UUID(current["updates"][0]["id"]), True)
