"""seed_culture_schedule_tasks 迁移验收：表结构、唯一约束、默认值。"""

from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark: list[pytest.MarkDecorator] = [pytest.mark.anyio]


async def test_seed_schedule_task_table_exists(db_session: AsyncSession) -> None:
    """迁移建表：production.seed_culture_schedule_tasks 存在且列齐全。"""
    rows = (
        (
            await db_session.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = 'production' "
                    "AND table_name = 'seed_culture_schedule_tasks' "
                    "ORDER BY column_name"
                )
            )
        )
        .scalars()
        .all()
    )
    for expected in (
        "id",
        "product_name",
        "task_date",
        "task_type",
        "label",
        "batch_no",
        "quantity",
        "source_archive_id",
    ):
        assert expected in rows, f"missing column {expected}"


async def test_seed_culture_schedule_task_unique_constraint(
    db_session: AsyncSession,
) -> None:
    """唯一约束 (product_name, task_date, task_type, batch_no) 防重复任务。"""
    from app.modules.production.seed_culture_schedule_models import (
        SeedCultureScheduleTask,
    )

    row = SeedCultureScheduleTask(
        product_name="美伐他汀",
        task_date=date(2026, 11, 30),
        task_type="media",
        label="配培养基",
        batch_no="MIG-CHECK",
    )
    db_session.add(row)
    await db_session.flush()

    duplicate = SeedCultureScheduleTask(
        product_name="美伐他汀",
        task_date=date(2026, 11, 30),
        task_type="media",
        label="配培养基",
        batch_no="MIG-CHECK",
    )
    db_session.add(duplicate)
    with pytest.raises(Exception):
        await db_session.flush()

    await db_session.rollback()

    remaining = (
        (
            await db_session.execute(
                text(
                    "SELECT count(*) FROM production.seed_culture_schedule_tasks "
                    "WHERE batch_no = 'MIG-CHECK'"
                )
            )
        )
        .scalar_one()
    )
    assert remaining == 0
