"""Complete Feishu reads and source-scoped reconciliation against PostgreSQL."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.production import feishu_snapshot_sync, pack_sync
from app.modules.production.production_feishu_client import (
    ProductionFeishuClient,
    read_record_snapshot,
)
from app.modules.production.production_feishu_models import ProductionFeishuConfig


def _config(table_id: str = "demo-table") -> ProductionFeishuConfig:
    return ProductionFeishuConfig(
        app_id="demo-app",
        encrypted_app_secret="demo-encrypted",
        bitable_app_token="demo-base",
        table_id=table_id,
    )


@pytest.fixture
async def pack_table(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> str:
    table = f"pack_snapshot_test_{uuid4().hex}"
    await db_session.execute(
        text(f"""
        CREATE TABLE production.{table} (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            feishu_record_id text,
            feishu_source_key text,
            batch_no text NOT NULL,
            is_deleted boolean NOT NULL DEFAULT false
        )
        """)
    )
    await db_session.execute(
        text(f"""
        CREATE UNIQUE INDEX ON production.{table} (feishu_source_key, feishu_record_id)
        NULLS NOT DISTINCT WHERE feishu_record_id IS NOT NULL
        """)
    )
    monkeypatch.setattr(pack_sync, "TABLE", table)
    monkeypatch.setattr(feishu_snapshot_sync, "decrypt_secret", lambda _: "demo-secret")
    return table


def _page(
    record_id: str,
    *,
    more: bool = False,
    cursor: str | None = None,
    total: int | None = None,
) -> dict[str, Any]:
    return {
        "items": [{"record_id": record_id}],
        "has_more": more,
        "page_token": cursor,
        "total": total,
    }


@pytest.mark.parametrize(
    ("pages", "message"),
    [
        ([_page("one", more=True)], "游标无效"),
        (
            [_page("one", more=True, cursor="p"), _page("two", more=True, cursor="p")],
            "游标无效",
        ),
        ([_page("one", total=2)], "数量与记录总数不一致"),
        (
            [_page("one", more=True, cursor="p", total=2), _page("two", total=3)],
            "总数在分页期间变化",
        ),
        ([_page("one", more=True, cursor="p"), _page("one")], "标识缺失或重复"),
        ([_page("")], "标识缺失或重复"),
    ],
)
async def test_snapshot_rejects_incomplete_or_inconsistent_pagination(
    monkeypatch: pytest.MonkeyPatch, pages: list[dict[str, Any]], message: str
) -> None:
    fetch_page = AsyncMock(side_effect=pages)
    monkeypatch.setattr(ProductionFeishuClient, "list_records", fetch_page)
    client = ProductionFeishuClient("demo-app", "demo-secret", "demo-base")

    with pytest.raises(RuntimeError, match=message):
        await read_record_snapshot(client, "demo-table")

    assert fetch_page.await_count == len(pages)


async def test_snapshot_aborts_when_waiting_run_refreshes_a_changed_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    config = _config("original-table")
    session = AsyncMock()

    async def refresh(current: ProductionFeishuConfig, **kwargs: Any) -> None:
        assert kwargs == {"with_for_update": {"key_share": True}}
        current.table_id = "different-table"

    session.refresh.side_effect = refresh
    fetch = AsyncMock()
    monkeypatch.setattr(
        feishu_snapshot_sync,
        "inspect",
        lambda *_a, **_k: SimpleNamespace(persistent=True),
    )
    monkeypatch.setattr(feishu_snapshot_sync, "read_record_snapshot", fetch)
    with pytest.raises(RuntimeError, match="来源已变更"):
        await pack_sync.sync_pack(config, session)

    fetch.assert_not_called()
    session.execute.assert_awaited_once()
    assert "pg_advisory_xact_lock" in str(session.execute.await_args.args[0])


async def test_pack_snapshot_reconciles_only_owned_rows(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, pack_table: str
) -> None:
    config = _config()
    source_key = feishu_snapshot_sync.snapshot_source_key(config)
    config.legacy_snapshot_source_key = source_key
    await db_session.execute(
        text(f"""
        INSERT INTO production.{pack_table}
            (feishu_record_id, batch_no, is_deleted, feishu_source_key)
        VALUES ('first', 'legacy-match', false, NULL),
               ('second', 'before-second', false, :owner),
               ('archived', 'before-archive', true, :owner),
               ('missing', 'before-missing', false, :owner),
               ('legacy-absent', 'legacy-absent', false, NULL),
               ('sibling', 'other-source', false, 'sibling-owner'),
               ('first', 'other-source-same-id', false, 'sibling-owner'),
               (NULL, 'local-record', false, NULL)
        """),
        {"owner": source_key},
    )
    key = next(
        source for source, col in pack_sync.FIELD_MAPPING.items() if col == "batch_no"
    )
    fetch_page = AsyncMock(
        side_effect=[
            {
                "items": [{"record_id": "first", "fields": {key: "after-first"}}],
                "has_more": True,
                "page_token": "next",
                "total": 3,
            },
            {
                "items": [
                    {"record_id": "second", "fields": {key: "after-second"}},
                    {"record_id": "archived", "fields": {key: "ignored-change"}},
                ],
                "has_more": False,
                "total": 3,
            },
        ]
    )
    monkeypatch.setattr(ProductionFeishuClient, "list_records", fetch_page)

    stats = await pack_sync.sync_pack(config, db_session)

    assert (stats["created"], stats["updated"], stats["deleted"]) == (0, 2, 1)
    rows = await db_session.execute(
        text(
            f"SELECT feishu_record_id, feishu_source_key, batch_no, is_deleted "
            f"FROM production.{pack_table}"
        )
    )
    assert {(rid, owner): (value, deleted) for rid, owner, value, deleted in rows} == {
        ("first", source_key): ("after-first", False),
        ("second", source_key): ("after-second", False),
        ("archived", source_key): ("before-archive", True),
        ("missing", source_key): ("before-missing", True),
        ("legacy-absent", None): ("legacy-absent", False),
        ("sibling", "sibling-owner"): ("other-source", False),
        ("first", "sibling-owner"): ("other-source-same-id", False),
        (None, None): ("local-record", False),
    }


async def test_source_change_skips_unassigned_history_and_allows_cross_source_id_reuse(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, pack_table: str
) -> None:
    previous = _config("previous-table")
    current = _config("current-table")
    previous_key = feishu_snapshot_sync.snapshot_source_key(previous)
    current.legacy_snapshot_source_key = previous_key
    await db_session.execute(
        text(f"""
        INSERT INTO production.{pack_table}
            (feishu_record_id, batch_no, feishu_source_key)
        VALUES ('legacy', 'unassigned-history', NULL), ('shared', 'other-value', :owner)
        """),
        {"owner": previous_key},
    )
    key = next(
        source for source, col in pack_sync.FIELD_MAPPING.items() if col == "batch_no"
    )
    monkeypatch.setattr(
        ProductionFeishuClient,
        "list_records",
        AsyncMock(
            return_value={
                "items": [
                    {"record_id": "legacy", "fields": {key: "ambiguous-value"}},
                    {"record_id": "shared", "fields": {key: "current-value"}},
                ],
                "total": 2,
            }
        ),
    )

    first = await pack_sync.sync_pack(current, db_session)
    second = await pack_sync.sync_pack(current, db_session)

    assert (first["created"], first["legacy_unassigned"]) == (1, 1)
    assert (second["updated"], second["legacy_unassigned"]) == (1, 1)
    rows = await db_session.execute(
        text(
            f"SELECT feishu_record_id, feishu_source_key, batch_no, is_deleted "
            f"FROM production.{pack_table}"
        )
    )
    assert {(rid, owner): (value, deleted) for rid, owner, value, deleted in rows} == {
        ("legacy", None): ("unassigned-history", False),
        ("shared", previous_key): ("other-value", False),
        ("shared", feishu_snapshot_sync.snapshot_source_key(current)): (
            "current-value",
            False,
        ),
    }


async def test_overlapping_runs_wait_for_destination_lock_before_fetching(
    mirror_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = f"snapshot_lock_test_{uuid4().hex}"
    first_fetch, second_fetch, release_fetch = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )

    async def fetch(
        _client: ProductionFeishuClient, table_id: str, **kwargs: Any
    ) -> Any:
        if table_id == "first-remote-table":
            first_fetch.set()
            await release_fetch.wait()
        else:
            second_fetch.set()
        return {"items": [], "has_more": False, "total": 0}

    monkeypatch.setattr(pack_sync, "TABLE", table)
    monkeypatch.setattr(feishu_snapshot_sync, "decrypt_secret", lambda _: "demo-secret")
    monkeypatch.setattr(ProductionFeishuClient, "list_records", fetch)

    async def run(table_id: str) -> None:
        async with mirror_session_factory() as session:
            await pack_sync.sync_pack(_config(table_id), session)
            await session.commit()

    first = asyncio.create_task(run("first-remote-table"))
    second = None
    try:
        await asyncio.wait_for(first_fetch.wait(), timeout=5)
        second = asyncio.create_task(run("second-remote-table"))
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(second_fetch.wait(), timeout=0.15)
        release_fetch.set()
        await asyncio.wait_for(asyncio.gather(first, second), timeout=5)
        assert second_fetch.is_set()
    finally:
        release_fetch.set()
        tasks = [first, second] if second is not None else [first]
        await asyncio.gather(*tasks, return_exceptions=True)
