from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, func, insert, null, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.registration.models import RegistrationCertificateReminderNotification


@pytest.mark.asyncio
async def test_reminder_attempt_migration_preserves_receipts_and_guards_claims(
    db_session: AsyncSession,
) -> None:
    config = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    revision = ScriptDirectory.from_config(config).get_revision("a65d810e32bf")
    assert revision is not None
    notice = RegistrationCertificateReminderNotification

    def exercise(connection: Connection) -> None:
        historical_id = uuid4()
        connection.execute(
            insert(notice).values(
                id=historical_id, entry_id=uuid4(), recipient_open_id="historical-test",
                reminder_days=90,
            )
        )
        historical_timestamp = connection.scalar(
            select(notice.notified_at).where(notice.id == historical_id)
        )
        assert historical_timestamp is not None
        with Operations.context(MigrationContext.configure(connection)):
            revision.module.downgrade()
            revision.module.upgrade()
            assert connection.scalar(
                select(notice.notified_at).where(notice.id == historical_id)
            ) == historical_timestamp

            key = {
                "entry_id": uuid4(),
                "recipient_open_id": "current-test",
                "reminder_days": 90,
                "notified_at": null(),
            }
            connection.execute(
                insert(notice).values(
                    **key, dispatch_id=uuid4(), cancelled_at=func.now()
                )
            )
            connection.execute(insert(notice).values(**key, dispatch_id=uuid4()))
            with pytest.raises(IntegrityError), connection.begin_nested():
                connection.execute(insert(notice).values(**key, dispatch_id=uuid4()))
            with pytest.raises(IntegrityError), connection.begin_nested():
                revision.module.downgrade()

    connection = await db_session.connection()
    savepoint = await connection.begin_nested()
    try:
        await connection.run_sync(exercise)
    finally:
        await savepoint.rollback()


@pytest.mark.asyncio
async def test_reminder_expiry_migration_preserves_and_scopes_receipts(
    db_session: AsyncSession,
) -> None:
    config = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    revision = ScriptDirectory.from_config(config).get_revision("f217c9d5248a")
    assert revision is not None
    notice = RegistrationCertificateReminderNotification

    def exercise(connection: Connection) -> None:
        key = {
            "entry_id": uuid4(),
            "recipient_open_id": "expiry-migration-test",
            "reminder_days": 90,
        }
        receipt_id = uuid4()
        old_expiry = "2026.06.15"
        renewed_expiry = "2027.06.15"
        renewed = insert(notice).values(**key, expiry_date=renewed_expiry)
        with Operations.context(MigrationContext.configure(connection)):
            revision.module.downgrade()
            connection.execute(
                insert(notice).values(
                    **key,
                    id=receipt_id,
                    expiry_date=old_expiry,
                    message_id="om_original",
                )
            )
            with pytest.raises(IntegrityError), connection.begin_nested():
                connection.execute(renewed)

            revision.module.upgrade()
            receipt = connection.execute(
                select(notice.expiry_date, notice.message_id).where(
                    notice.id == receipt_id
                )
            ).one()
            assert receipt == (old_expiry, "om_original")
            connection.execute(renewed)
            connection.execute(renewed.values(cancelled_at=func.now()))
            with pytest.raises(IntegrityError), connection.begin_nested():
                connection.execute(renewed)

            legacy = {**key, "entry_id": uuid4()}
            connection.execute(insert(notice).values(**legacy))
            with pytest.raises(IntegrityError), connection.begin_nested():
                connection.execute(insert(notice).values(**legacy))

            with pytest.raises(IntegrityError), connection.begin_nested():
                revision.module.downgrade()

    connection = await db_session.connection()
    savepoint = await connection.begin_nested()
    try:
        await connection.run_sync(exercise)
    finally:
        await savepoint.rollback()
