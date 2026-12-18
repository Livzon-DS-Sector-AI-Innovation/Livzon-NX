import asyncio
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import delete, inspect, select

from app.modules.energy.models import EnergyMetric
from app.modules.production.models import ProductionMetric
from app.shared.metric_history import MetricHistory, MetricScope, Observation


@pytest.mark.asyncio
async def test_metric_history_migration_matches_both_domains(db_session):
    conn = await db_session.connection()
    for model in (ProductionMetric, EnergyMetric):
        table = model.__table__
        columns = await conn.run_sync(
            lambda sync: inspect(sync).get_columns(table.name, schema=table.schema)
        )
        assert {col["name"] for col in columns} == set(table.columns.keys())
        constraints = await conn.run_sync(
            lambda sync: inspect(sync).get_unique_constraints(
                table.name, schema=table.schema
            )
        )
        assert any(
            c["column_names"] == ["tenant", "scope", "digest"] for c in constraints
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("model", [ProductionMetric, EnergyMetric])
async def test_simultaneous_assessments_reuse_one_version(
    mirror_session_factory, model
):
    tenant = f"test-{uuid4()}"
    grant = MetricScope(tenant=tenant, page="test", scope="all")
    item = Observation(
        kind="plan" if model is ProductionMetric else "electricity",
        month=date(2024, 2, 1),
        through=date(2024, 2, 29),
        source="test",
        status="complete",
        expected=1,
        valid=1,
        values={"test": 20},
    )
    ready = asyncio.Barrier(2)

    async def assess():
        async with mirror_session_factory.begin() as session:
            await session.connection()
            await ready.wait()
            return await MetricHistory(session, model, grant).save(item, "v1")

    # Independent transactions must commit to release the unique index lock.
    try:
        async with asyncio.timeout(15), asyncio.TaskGroup() as tasks:
            first = tasks.create_task(assess())
            second = tasks.create_task(assess())
        assert first.result() == second.result()
        async with mirror_session_factory() as session:
            ids = await session.scalars(select(model.id).where(model.tenant == tenant))
            assert ids.all() == [first.result().revision]
    finally:
        async with mirror_session_factory.begin() as session:
            await session.execute(delete(model).where(model.tenant == tenant))
