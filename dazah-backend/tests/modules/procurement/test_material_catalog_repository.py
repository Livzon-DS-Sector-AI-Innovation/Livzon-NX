"""MaterialCatalogRepository 批量写入路径的数据库集成测试。"""

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import delete, event, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.procurement import material_source
from app.modules.procurement.models import (
    MaterialCatalogRecord,
    MaterialCatalogSnapshotStage,
    MaterialSourceConfig,
)
from app.modules.procurement.repository import (
    MaterialCatalogRepository,
    MaterialSourceConfigRepository,
)
from app.platform.identity.models import User


async def _create_config(db: AsyncSession) -> MaterialSourceConfig:
    config = MaterialSourceConfig(
        config_key=f"catalog-test-{uuid4()}",
        source_url="https://feishu.cn/base/appToken123456?table=tbl123456",
        app_token="appToken123456",
        table_id="tbl123456",
        material_code_field="物料编码",
        material_description_field="物料说明",
        rule_model_field="规格型号",
    )
    db.add(config)
    await db.flush()
    return config


def _row(config: MaterialSourceConfig, record_id: str, code: str) -> dict[str, Any]:
    return {
        "source_config_id": config.id,
        "feishu_record_id": record_id,
        "material_code": code,
        "material_description": f"物料{code}",
        "rule_model": "A",
        "feishu_created_time": None,
        "feishu_last_modified_time": None,
        "last_synced_at": datetime.now(UTC),
        "is_deleted": False,
        "created_by": None,
        "updated_by": None,
    }


async def _catalog_records(
    db: AsyncSession,
    config: MaterialSourceConfig,
) -> list[MaterialCatalogRecord]:
    # Core 批量 upsert 不更新 ORM 身份映射，用 populate_existing 刷新已加载对象
    result = await db.execute(
        select(MaterialCatalogRecord)
        .where(MaterialCatalogRecord.source_config_id == config.id)
        .execution_options(populate_existing=True)
    )
    return list(result.scalars().all())


@pytest.mark.anyio
async def test_list_option_records_filters_orders_and_limits_without_count(
    db_session: AsyncSession,
) -> None:
    config = await _create_config(db_session)
    repository = MaterialCatalogRepository(db_session)
    await db_session.execute(
        insert(MaterialCatalogRecord.__table__),
        [
            _row(config, "rec-contains", "X-MAT-003"),
            _row(config, "rec-prefix-2", "MAT-002"),
            _row(config, "rec-exact", "MAT"),
            _row(config, "rec-prefix-1", "MAT-001"),
            _row(config, "rec-deleted", "MAT-000"),
        ]
    )
    await db_session.flush()
    await db_session.execute(
        MaterialCatalogRecord.__table__.update()  # type: ignore[attr-defined]
        .where(MaterialCatalogRecord.feishu_record_id == "rec-deleted")
        .values(is_deleted=True)
    )

    records = await repository.list_option_records(
        source_config_id=config.id,
        keyword="mat",
        limit=3,
    )

    assert [record.feishu_record_id for record in records] == [
        "rec-exact",
        "rec-prefix-1",
        "rec-prefix-2",
    ]


@pytest.mark.anyio
async def test_publish_staged_rows_keeps_ids_and_soft_deactivates_missing_records(
    db_session: AsyncSession,
) -> None:
    config = await _create_config(db_session)
    actor = User(name="物料目录测试")
    db_session.add(actor)
    await db_session.flush()
    repository = MaterialCatalogRepository(db_session)
    await db_session.execute(insert(MaterialCatalogRecord.__table__), [
        _row(config, "rec-1", "OLD-1"), _row(config, "missing", "OLD-2"),
    ])
    await db_session.execute(update(MaterialCatalogRecord).where(
        MaterialCatalogRecord.source_config_id == config.id,
        MaterialCatalogRecord.feishu_record_id == "rec-1",
    ).values(is_deleted=True))
    original = {
        rec.feishu_record_id: rec.id
        for rec in await _catalog_records(db_session, config)
    }
    run_id = uuid4()
    fields = {
        "material_code": "MAT-001",
        "material_description": "新物料",
        "rule_model": "新规格",
        "material_unit": "袋",
        "material_template": "模板",
        "material_category": "大类",
        "material_subcategory": "小类",
        "material_cost_category": "成本",
        "feishu_created_time": 1_780_000_000_000,
        "feishu_last_modified_time": 1_780_000_000_001,
    }
    rows = [("rec-1", fields), ("rec-2", {"material_code": "MAT-002"})]
    assert await repository.stage_snapshot_page(run_id, rows) == 2
    assert await repository.stage_snapshot_page(run_id, rows) == 0
    synced_at = datetime.now(UTC)
    count = await repository.publish_snapshot(
        run_id=run_id,
        source_config_id=config.id,
        synced_at=synced_at,
        user_id=actor.id,
    )
    assert count == 1
    records = {
        record.feishu_record_id: record
        for record in await _catalog_records(db_session, config)
    }
    assert records["rec-1"].id == original["rec-1"]
    assert records["rec-1"].is_deleted is False
    for field, value in fields.items():
        assert getattr(records["rec-1"], field) == value
    assert records["rec-1"].updated_by == actor.id
    assert records["rec-1"].created_by is None
    assert records["rec-1"].last_synced_at == synced_at
    assert records["rec-2"].created_by == actor.id
    assert records["rec-2"].material_code == "MAT-002"
    assert records["missing"].is_deleted
    staged_count = await db_session.scalar(
        select(func.count()).select_from(MaterialCatalogSnapshotStage)
        .where(MaterialCatalogSnapshotStage.run_id == run_id)
    )
    assert staged_count == 0

    count = await repository.publish_snapshot(
        run_id=uuid4(),
        source_config_id=config.id,
        synced_at=datetime.now(UTC),
        user_id=actor.id,
    )
    assert count == 2
    assert all(row.is_deleted for row in await _catalog_records(db_session, config))


@pytest.mark.anyio
async def test_publish_snapshot_has_constant_statement_count_for_multi_page_stage(
    db_session: AsyncSession,
) -> None:
    config = await _create_config(db_session)
    actor = User(name="批量目录发布测试")
    db_session.add(actor)
    await db_session.flush()
    repository = MaterialCatalogRepository(db_session)
    run_id = uuid4()
    size = 2_010
    for start in range(0, size, 500):
        rows = [
            (f"rec-{index}", {"material_code": f"MAT-{index:04d}"})
            for index in range(start, min(start + 500, size))
        ]
        assert await repository.stage_snapshot_page(run_id, rows) == len(rows)

    connection = await db_session.connection()
    statements: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(connection.sync_connection, "before_cursor_execute", capture)
    try:
        assert await repository.publish_snapshot(
            run_id=run_id,
            source_config_id=config.id,
            synced_at=datetime.now(UTC),
            user_id=actor.id,
        ) == 0
    finally:
        event.remove(connection.sync_connection, "before_cursor_execute", capture)

    assert len(statements) == 3
    assert statements[0].lstrip().upper().startswith("INSERT")
    total = await db_session.scalar(
        select(func.count(MaterialCatalogRecord.id)).where(
            MaterialCatalogRecord.source_config_id == config.id,
        )
    )
    assert total == size


@pytest.mark.asyncio
async def test_catalog_and_autocomplete_see_complete_snapshots_during_publish(
    mirror_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old_version = datetime(2026, 8, 1, tzinfo=UTC)
    new_version = datetime(2026, 8, 2, tzinfo=UTC)
    run_id = uuid4()
    async with mirror_session_factory() as seed:
        config = await _create_config(seed)
        config.last_synced_at = old_version
        config.last_sync_record_count = 1
        actor = User(name="并发目录读取测试")
        seed.add(actor)
        await seed.execute(insert(MaterialCatalogRecord.__table__), [
            _row(config, "rec-1", "MAT-OLD"),
        ])
        await MaterialCatalogRepository(seed).stage_snapshot_page(run_id, [
            ("rec-1", {"material_code": "MAT-NEW-1"}),
            ("rec-2", {"material_code": "MAT-NEW-2"}),
        ])
        await seed.commit()

    monkeypatch.setattr(MaterialSourceConfigRepository, "CONFIG_KEY", config.config_key)
    try:
        async with (
            mirror_session_factory() as writer,
            mirror_session_factory() as reader,
            mirror_session_factory() as observer,
        ):
            locked = await MaterialSourceConfigRepository(writer).get(for_update=True)
            assert locked is not None
            writer_pid = await writer.scalar(select(func.pg_backend_pid()))
            reader_pid = await reader.scalar(select(func.pg_backend_pid()))
            await MaterialCatalogRepository(writer).publish_snapshot(
                run_id=run_id,
                source_config_id=config.id,
                synced_at=new_version,
                user_id=actor.id,
            )
            locked.last_synced_at = new_version
            locked.last_sync_record_count = 2

            catalog_request = asyncio.create_task(
                material_source.list_material_catalog(reader)
            )
            try:
                async with asyncio.timeout(5):
                    while writer_pid not in await observer.scalar(
                        select(func.pg_blocking_pids(reader_pid))
                    ):
                        assert not catalog_request.done()
                        await asyncio.sleep(0.01)
                    suggestions = await material_source.list_material_options(
                        observer, keyword="MAT"
                    )
                    assert [row["material_code"] for row in suggestions] == ["MAT-OLD"]
            finally:
                await writer.commit()
                rows, total, metadata = await asyncio.wait_for(catalog_request, 5)

            assert total == metadata.last_sync_record_count == 2
            assert metadata.last_synced_at == new_version
            assert [row.material_code for row in rows] == ["MAT-NEW-1", "MAT-NEW-2"]
            await observer.rollback()
            suggestions = await material_source.list_material_options(
                observer, keyword="MAT"
            )
            assert [row["material_code"] for row in suggestions] == [
                "MAT-NEW-1", "MAT-NEW-2",
            ]
    finally:
        async with mirror_session_factory() as cleanup:
            await MaterialCatalogRepository(cleanup).discard_snapshot(run_id)
            await cleanup.execute(
                delete(MaterialCatalogRecord)
                .where(MaterialCatalogRecord.source_config_id == config.id)
            )
            await cleanup.execute(
                delete(MaterialSourceConfig).where(MaterialSourceConfig.id == config.id)
            )
            await cleanup.execute(delete(User).where(User.id == actor.id))
            await cleanup.commit()
