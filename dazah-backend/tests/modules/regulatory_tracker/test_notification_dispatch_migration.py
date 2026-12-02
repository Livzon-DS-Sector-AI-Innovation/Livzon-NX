from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_migration_preserves_legacy_receipts_and_guards_pending_downgrade(
    db_session: AsyncSession,
) -> None:
    alembic_ini = Path(__file__).resolve().parents[3] / "alembic.ini"
    scripts = ScriptDirectory.from_config(Config(str(alembic_ini)))
    migration = scripts.get_revision("e353e6d6aee9").module
    review_migration = scripts.get_revision("f2b4fc9c6a1a").module
    legacy_receipt, pending_receipt, dispatch_id = uuid4(), uuid4(), uuid4()

    def check(connection: Connection) -> None:
        def insert_receipt(receipt_id: UUID, content_hash: str) -> None:
            connection.execute(
                text(
                    "INSERT INTO regulatory_tracker.notification_records "
                    "(id, document_id, recipient_open_id, content_hash, "
                    "document_title) VALUES "
                    "(:receipt_id, :document_id, 'ou_migration', :hash, 'fixture')"
                ),
                {
                    "receipt_id": receipt_id, "document_id": uuid4(),
                    "hash": content_hash,
                },
            )

        ops = MigrationContext.configure(connection)
        with Operations.context(ops):
            review_migration.downgrade()
            migration.downgrade()
            insert_receipt(legacy_receipt, "legacy")
            migration.upgrade()
            read_legacy = text(
                "SELECT notified_at, dispatch_id "
                "FROM regulatory_tracker.notification_records WHERE id = :receipt_id"
            )
            values = {"receipt_id": legacy_receipt}
            legacy_timestamp, legacy_dispatch = connection.execute(
                read_legacy, values,
            ).one()
            assert legacy_timestamp is not None and legacy_dispatch is None

            connection.execute(
                text(
                    "INSERT INTO regulatory_tracker.notification_dispatches "
                    "(id, recipient_open_id, destination_key, card_title, "
                    "card_content) VALUES "
                    "(:dispatch_id, 'ou_migration', 'test-key', 'test', 'fixture')"
                ),
                {"dispatch_id": dispatch_id},
            )
            insert_receipt(pending_receipt, "pending")
            connection.execute(
                text(
                    "UPDATE regulatory_tracker.notification_records "
                    "SET notified_at = NULL, dispatch_id = :dispatch_id "
                    "WHERE id = :receipt_id"
                ),
                {"receipt_id": pending_receipt, "dispatch_id": dispatch_id},
            )
            with pytest.raises(IntegrityError), connection.begin_nested():
                migration.downgrade()
            connection.execute(
                text(
                    "DELETE FROM regulatory_tracker.notification_records "
                    "WHERE id = :receipt_id"
                ),
                {"receipt_id": pending_receipt},
            )
            migration.downgrade()
            migration.upgrade()
            assert connection.execute(read_legacy, values).one() == (
                legacy_timestamp, None,
            )
            review_migration.upgrade()

    connection = await db_session.connection()
    savepoint = await connection.begin_nested()
    try:
        await connection.run_sync(check)
    finally:
        await savepoint.rollback()


@pytest.mark.asyncio
async def test_review_migration_preserves_released_history_on_downgrade(
    db_session: AsyncSession,
) -> None:
    alembic_ini = Path(__file__).resolve().parents[3] / "alembic.ini"
    migration = ScriptDirectory.from_config(Config(str(alembic_ini))).get_revision(
        "f2b4fc9c6a1a",
    ).module
    receipt_id = uuid4()

    def check(connection: Connection) -> None:
        connection.execute(
            text(
                "INSERT INTO regulatory_tracker.notification_records "
                "(id, document_id, recipient_open_id, content_hash, document_title, "
                "notified_at, released_at) VALUES "
                "(:receipt, :document, 'ou_review_migration', 'v1', 'fixture', "
                "NULL, now())"
            ),
            {"receipt": receipt_id, "document": uuid4()},
        )
        ops = MigrationContext.configure(connection)
        with Operations.context(ops):
            with (
                pytest.raises(DBAPIError, match="Regulatory notification review"),
                connection.begin_nested(),
            ):
                migration.downgrade()
            connection.execute(
                text("DELETE FROM regulatory_tracker.notification_records "
                     "WHERE id = :id"),
                {"id": receipt_id},
            )
            migration.downgrade()
            migration.upgrade()
            result = connection.execute(text(
                "SELECT released_at FROM regulatory_tracker.notification_records "
                "WHERE id=:id",
            ), {"id": receipt_id})
            assert result.one_or_none() is None

    connection = await db_session.connection()
    savepoint = await connection.begin_nested()
    try:
        await connection.run_sync(check)
    finally:
        await savepoint.rollback()
