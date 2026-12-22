from datetime import date
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.dr_schedule_api import _sync_receiving_tasks


@pytest.mark.anyio
async def test_new_receiving_task_survives_schedule_refresh(
    db_session: AsyncSession,
) -> None:
    batch = f"DR-{uuid4().hex[:12]}"
    connection = await db_session.connection()
    async with AsyncSession(
        bind=connection, join_transaction_mode="create_savepoint"
    ) as session:
        await _sync_receiving_tasks(session, [(2026, 8, 25, batch, "B401")])
        await _sync_receiving_tasks(session, [(2026, 8, 26, batch, "B402")])
    row = (
        await db_session.execute(
            text(
                "SELECT id, status, tank_no, plan_date, created_at, updated_at "
                "FROM production.receiving_task WHERE batch_no = :batch"
            ),
            {"batch": batch},
        )
    ).one()
    assert UUID(row.id).version == 4
    assert row.status == "pending"
    assert row.tank_no == "B402"
    assert row.plan_date == date(2026, 8, 26)
    assert row.created_at <= row.updated_at
