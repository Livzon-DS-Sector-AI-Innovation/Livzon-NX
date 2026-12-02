from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from docx import Document
from fastapi import Request
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import Select, delete, event, func, select, update
from sqlalchemy.engine import AdaptedConnection, Connection, ExecutionContext
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import get_db
from app.main import app
from app.modules.registration.models import (
    AuthorizationLedgerMain,
    AuthorizationLedgerUpdate,
)
from app.modules.registration.repository.authorization import (
    AuthorizationLedgerRepository,
)
from app.modules.registration.service import authorization_export, authorization_sources

LEDGER = "/api/v1/registration/authorization-letters/ledger"


@pytest.fixture
async def ledger_requests(
    mirror_session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[tuple[AsyncClient, UUID, UUID, dict[str, int]]]:
    request_pids: dict[str, int] = {}

    async def session_per_request(request: Request) -> AsyncIterator[AsyncSession]:
        async with mirror_session_factory() as session:
            if name := request.headers.get("X-Test-Transaction"):
                pid = await session.scalar(select(func.pg_backend_pid()))
                assert isinstance(pid, int)
                request_pids[name] = pid
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, session_per_request)
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": "registration:authorization-letter"},
    ) as client:
        result = await client.post(
            f"{LEDGER}/mains",
            json={
                "product_name": f"market-ledger-race-{uuid4().hex}",
                "market_name": "欧盟",
                "authorization_file_name": "race-fixture.docx",
                "initial_update": {"remarks": "initial"},
            },
        )
        assert result.status_code == 201, result.text
        data = result.json()["data"]
        main_id = UUID(data["id"])
        initial_id = UUID(data["updates"][0]["id"])
        try:
            yield client, main_id, initial_id, request_pids
        finally:
            await db_session.execute(
                delete(AuthorizationLedgerUpdate).where(
                    AuthorizationLedgerUpdate.ledger_main_id == main_id
                )
            )
            await db_session.execute(
                delete(AuthorizationLedgerMain).where(
                    AuthorizationLedgerMain.id == main_id
                )
            )
            await db_session.commit()


async def _race_requests(
    monkeypatch: pytest.MonkeyPatch,
    observer: AsyncSession,
    request_pids: dict[str, int],
    mutation: str,
    first: Callable[[], Awaitable[Response]],
    second: Callable[[], Awaitable[Response]],
) -> tuple[Response, Response]:
    mutate = getattr(AuthorizationLedgerRepository, mutation)
    reached_mutation = asyncio.Event()
    release_first = asyncio.Event()

    async def pause_first(repository: AuthorizationLedgerRepository, entry):
        if not reached_mutation.is_set():
            reached_mutation.set()
            await release_first.wait()
        return await mutate(repository, entry)

    monkeypatch.setattr(AuthorizationLedgerRepository, mutation, pause_first)

    async def send(request: Callable[[], Awaitable[Response]]) -> Response:
        return await request()

    async with asyncio.timeout(10), asyncio.TaskGroup() as requests:
        first_request = requests.create_task(send(first))
        try:
            await reached_mutation.wait()
            second_request = requests.create_task(send(second))
            while not second_request.done():
                if second_pid := request_pids.get("second"):
                    blockers = await observer.scalar(
                        select(func.pg_blocking_pids(second_pid))
                    )
                    if request_pids["first"] in blockers:
                        break
                await asyncio.sleep(0.01)
        finally:
            release_first.set()

    return first_request.result(), second_request.result()


async def _active_sequences(session: AsyncSession, main_id: UUID) -> list[int]:
    result = await session.scalars(
        select(AuthorizationLedgerUpdate.sort_order)
        .where(
            AuthorizationLedgerUpdate.ledger_main_id == main_id,
            AuthorizationLedgerUpdate.is_deleted.is_(False),
        )
        .order_by(AuthorizationLedgerUpdate.sort_order)
    )
    return list(result)


@pytest.mark.asyncio
async def test_ledger_append_keeps_deleted_sequence_reserved(
    ledger_requests, db_session: AsyncSession
) -> None:
    client, main_id, _, _ = ledger_requests
    path = f"{LEDGER}/mains/{main_id}/updates"
    created = await client.post(path, json={"remarks": "will be removed"})
    assert created.status_code == 201
    deleted = await client.delete(f"{LEDGER}/updates/{created.json()['data']['id']}")
    assert deleted.status_code == 200

    appended = await client.post(path, json={"remarks": "replacement"})

    assert appended.status_code == 201
    assert appended.json()["data"]["sort_order"] == 3
    assert await _active_sequences(db_session, main_id) == [1, 3]


@pytest.mark.asyncio
async def test_ledger_concurrent_appends_get_distinct_history_sequences(
    ledger_requests,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, main_id, _, request_pids = ledger_requests
    path = f"{LEDGER}/mains/{main_id}/updates"

    first, second = await _race_requests(
        monkeypatch,
        db_session,
        request_pids,
        "create_update_entry",
        lambda: client.post(
            path, json={"remarks": "first"}, headers={"X-Test-Transaction": "first"}
        ),
        lambda: client.post(
            path, json={"remarks": "second"}, headers={"X-Test-Transaction": "second"}
        ),
    )

    assert [first.status_code, second.status_code] == [201, 201]
    assert [response.json()["data"]["sort_order"] for response in (first, second)] == [
        2,
        3,
    ]
    assert await _active_sequences(db_session, main_id) == [1, 2, 3]


@pytest.mark.asyncio
@pytest.mark.parametrize("second_action", ["delete-other", "edit-same"])
async def test_ledger_child_mutations_recheck_active_state(
    ledger_requests,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    second_action: str,
) -> None:
    client, main_id, initial_id, request_pids = ledger_requests
    created = await client.post(
        f"{LEDGER}/mains/{main_id}/updates", json={"remarks": "extra"}
    )
    assert created.status_code == 201
    other_id = created.json()["data"]["id"]
    first_path = f"{LEDGER}/updates/{initial_id}"

    async def second_mutation() -> Response:
        headers = {"X-Test-Transaction": "second"}
        if second_action == "delete-other":
            return await client.delete(f"{LEDGER}/updates/{other_id}", headers=headers)
        return await client.patch(
            first_path, json={"remarks": "stale edit"}, headers=headers
        )

    first, second = await _race_requests(
        monkeypatch,
        db_session,
        request_pids,
        "soft_delete_update_entry",
        lambda: client.delete(first_path, headers={"X-Test-Transaction": "first"}),
        second_mutation,
    )

    assert first.status_code == 200
    assert second.status_code == (400 if second_action == "delete-other" else 404)
    assert second.json()["code"] == second.status_code
    assert await _active_sequences(db_session, main_id) == [2]
    deleted_row = await db_session.get(AuthorizationLedgerUpdate, initial_id)
    assert deleted_row is not None and deleted_row.remarks == "initial"


@pytest.mark.asyncio
@pytest.mark.parametrize("delete_first", [True, False])
async def test_ledger_parent_delete_cannot_leave_active_child(
    ledger_requests,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    delete_first: bool,
) -> None:
    client, main_id, _, request_pids = ledger_requests
    main_path = f"{LEDGER}/mains/{main_id}"

    def remove(transaction: str):
        return client.delete(main_path, headers={"X-Test-Transaction": transaction})

    def append(transaction: str):
        return client.post(
            f"{main_path}/updates",
            json={"remarks": "racing append"},
            headers={"X-Test-Transaction": transaction},
        )

    first, second = await _race_requests(
        monkeypatch,
        db_session,
        request_pids,
        "soft_delete_main_entry" if delete_first else "create_update_entry",
        lambda: remove("first") if delete_first else append("first"),
        lambda: append("second") if delete_first else remove("second"),
    )

    assert [first.status_code, second.status_code] == (
        [200, 404] if delete_first else [201, 200]
    )
    assert await _active_sequences(db_session, main_id) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("export", [False, True], ids=["list", "word"])
async def test_market_authorization_read_keeps_the_child_that_matched_the_search(
    ledger_requests,
    mirror_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    export: bool,
) -> None:
    client, main_id, initial_id, _ = ledger_requests
    matching_remark = "SKU_1"
    changed = await client.patch(
        f"{LEDGER}/updates/{initial_id}", json={"remarks": matching_remark}
    )
    assert changed.status_code == 200
    appended = await client.post(
        f"{LEDGER}/mains/{main_id}/updates", json={"remarks": "SKUx1"}
    )
    assert appended.status_code == 201
    main = await client.patch(f"{LEDGER}/mains/{main_id}", json={"status": "已递交"})
    assert main.status_code == 200
    product = main.json()["data"]["product_name"]
    params = {
        "product_name": product,
        "market_name": "欧盟",
        "status": "已递交",
        "keyword": matching_remark,
    }

    if export:
        template = tmp_path / "授权书台帐-测试产品-欧盟.docx"
        document = Document()
        table = document.add_table(rows=3, cols=9)
        table.cell(0, 8).text = "备注"
        table.cell(1, 1).text = "授权文件模板"
        document.save(template)
        source = authorization_sources.inspect_authorization_source_file(
            template, tmp_path
        )
        assert source is not None
        monkeypatch.setattr(
            authorization_export, "resolve_market_template", lambda *_: source
        )
        monkeypatch.setattr(authorization_export, "_get_upload_dir", lambda: tmp_path)

    parent_read = asyncio.Event()
    delete_committed = asyncio.Event()

    def pause_after_main_select(
        connection: Connection,
        _cursor: object,
        _sql: str,
        _parameters: object,
        context: ExecutionContext,
        _executemany: bool,
    ) -> None:
        statement = context.compiled.statement if context.compiled else None
        if parent_read.is_set() or not isinstance(statement, Select):
            return
        if any(
            col["expr"] is AuthorizationLedgerMain
            for col in statement.column_descriptions
        ):
            adapter = connection.connection.dbapi_connection
            assert isinstance(adapter, AdaptedConnection)
            parent_read.set()
            adapter.run_async(lambda _connection: delete_committed.wait())

    async def session_with_read_boundary(
        request: Request,
    ) -> AsyncIterator[AsyncSession]:
        async with mirror_session_factory() as session:
            if request.headers.get("X-Test-Pause-Ledger-Read"):
                connection = await session.connection()
                event.listen(
                    connection.sync_connection,
                    "after_cursor_execute",
                    pause_after_main_select,
                )
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, session_with_read_boundary)
    path = f"{LEDGER}/export" if export else LEDGER
    async with asyncio.timeout(10), asyncio.TaskGroup() as requests:
        reading = requests.create_task(
            client.get(path, params=params, headers={"X-Test-Pause-Ledger-Read": "1"})
        )
        try:
            await parent_read.wait()
            deleted = await client.delete(f"{LEDGER}/updates/{initial_id}")
            assert deleted.status_code == 200
        finally:
            delete_committed.set()

    snapshot = reading.result()
    assert snapshot.status_code == 200, snapshot.text
    if export:
        word = Document(BytesIO(snapshot.content))
        assert [row.cells[8].text for row in word.tables[0].rows[1:]] == [
            matching_remark,
            "SKUx1",
        ]
    else:
        body = snapshot.json()
        assert body["meta"]["summary"] == {
            "total_main_records": 1,
            "total_update_records": 2,
            "total_products": 1,
            "total_markets": 1,
            "submitted_main_records": 1,
            "pending_main_records": 0,
        }
        assert [row["remarks"] for row in body["data"][0]["updates"]] == [
            matching_remark,
            "SKUx1",
        ]

    latest = await client.get(path, params=params)
    if export:
        assert latest.status_code == 400
        assert latest.json()["message"] == "当前筛选结果为空，无法导出"
    else:
        assert latest.status_code == 200
        assert latest.json()["data"] == []
        assert latest.json()["meta"]["summary"] == dict.fromkeys(
            body["meta"]["summary"], 0,
        )


@pytest.mark.asyncio
async def test_ledger_read_keeps_historical_main_without_active_updates(
    ledger_requests,
    db_session: AsyncSession,
) -> None:
    client, main_id, initial_id, _ = ledger_requests
    product = await db_session.scalar(
        select(AuthorizationLedgerMain.product_name).where(
            AuthorizationLedgerMain.id == main_id
        )
    )
    assert product is not None
    # Historical data can predate the guard against deleting the final child.
    await db_session.execute(
        update(AuthorizationLedgerUpdate)
        .where(AuthorizationLedgerUpdate.id == initial_id)
        .values(is_deleted=True)
    )
    await db_session.commit()

    response = await client.get(LEDGER, params={"product_name": product})

    assert response.status_code == 200
    body = response.json()
    assert [record["id"] for record in body["data"]] == [str(main_id)]
    assert body["data"][0]["updates"] == []
    assert body["meta"]["summary"]["total_update_records"] == 0
