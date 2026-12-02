from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, insert, inspect, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.procurement.models import MaterialCatalogRecord, MaterialSourceConfig


@pytest.mark.asyncio
async def test_material_run_migration_preserves_legacy_state_and_guards_new_runs(
    db_session: AsyncSession,
) -> None:
    config = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    revision = ScriptDirectory.from_config(config).get_revision("d6a538279c40")
    assert revision is not None
    source = MaterialSourceConfig.__table__
    fixture_id = uuid4()

    def exercise(connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(connection)):
            revision.module.downgrade()
            connection.execute(insert(source).values(
                id=fixture_id,
                config_key=f"migration-{fixture_id}",
                source_url="https://feishu.cn/base/appFixture?table=tblFixture",
                app_token="appFixture",
                table_id="tblFixture",
                material_code_field="物料编码",
                material_description_field="物料说明",
                rule_model_field="规格型号",
                sync_status="syncing",
                last_sync_record_count=17,
            ))
            revision.module.upgrade()
            row = connection.execute(
                select(
                    source.c.sync_run_id,
                    source.c.sync_status,
                    source.c.last_sync_record_count,
                ).where(source.c.id == fixture_id)
            ).one()
            assert row == (None, "syncing", 17)

            run_id = uuid4()
            claim = (
                update(source)
                .where(source.c.id == fixture_id)
                .values(sync_run_id=run_id)
            )
            with pytest.raises(IntegrityError), connection.begin_nested():
                connection.execute(claim)
            connection.execute(claim.values(sync_heartbeat_at=datetime.now(UTC)))
            with pytest.raises(IntegrityError), connection.begin_nested():
                connection.execute(claim.values(sync_status="success"))

    connection = await db_session.connection()
    savepoint = await connection.begin_nested()
    try:
        await connection.run_sync(exercise)
    finally:
        await savepoint.rollback()


@pytest.mark.asyncio
async def test_material_snapshot_migration_preserves_records_and_widens_timestamps(
    db_session: AsyncSession,
) -> None:
    config = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    revision = ScriptDirectory.from_config(config).get_revision("b5f7042b96fa")
    assert revision is not None
    source = MaterialSourceConfig.__table__
    catalog = MaterialCatalogRecord.__table__
    source_id, record_id = uuid4(), uuid4()

    def exercise(connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(connection)):
            revision.module.downgrade()
            assert not inspect(connection).has_table(
                "material_catalog_snapshot_stage", schema="procurement"
            )
            connection.execute(insert(source).values(
                id=source_id,
                config_key=f"snapshot-migration-{source_id}",
                source_url="https://feishu.cn/base/appFixture?table=tblFixture",
                app_token="appFixture", table_id="tblFixture",
                material_code_field="物料编码", material_description_field="物料说明",
                rule_model_field="规格型号",
            ))
            connection.execute(insert(catalog).values(
                id=record_id,
                source_config_id=source_id,
                feishu_record_id="fixture-record",
                material_code="MAT-001", feishu_last_modified_time=123,
            ))
            revision.module.upgrade()
            assert inspect(connection).has_table(
                "material_catalog_snapshot_stage", schema="procurement"
            )
            timestamp = select(catalog.c.feishu_last_modified_time).where(
                catalog.c.id == record_id
            )
            assert connection.scalar(timestamp) == 123
            milliseconds = 1_780_000_000_000
            connection.execute(
                update(catalog).where(catalog.c.id == record_id)
                .values(feishu_last_modified_time=milliseconds)
            )
            with pytest.raises(DBAPIError) as refused, connection.begin_nested():
                revision.module.downgrade()
            assert getattr(refused.value.orig, "sqlstate", None) == "22003"
            assert connection.scalar(timestamp) == milliseconds

    connection = await db_session.connection()
    savepoint = await connection.begin_nested()
    try:
        await connection.run_sync(exercise)
    finally:
        await savepoint.rollback()
