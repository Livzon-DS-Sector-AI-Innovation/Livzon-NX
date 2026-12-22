"""MC workshop renumbering on isolated copies of the deployed columns."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.equipment import service
from app.modules.equipment.api import equipment, repair_ledger
from app.modules.equipment.api.workshop_params import (
    CostWorkshopQuery,
    CrossWorkshopQuery,
    DowntimeWorkshopQuery,
    ImportWorkshopForm,
    OptionalDowntimeWorkshopQuery,
    OptionalWorkshopQuery,
    QrWorkshopQuery,
    WorkshopQuery,
)
from app.modules.equipment.models.workshop import EquipmentWorkshop
from app.modules.equipment.schemas.downtime import DowntimeOut
from app.modules.equipment.schemas.equipment import EquipmentCreate
from app.modules.equipment.schemas.repair_ledger import RepairSummarySettingsUpdate
from app.modules.equipment.service import spare_part_sync, workshop
from app.modules.equipment.workshop_codes import WorkshopCode
from app.platform.identity.data_scope import current_page_visible_sections

OLD = "201-2"
MC = "201-2-mc"
DR = "201-2-dr"


@pytest.fixture
async def registry(db_session: AsyncSession) -> AsyncSession:
    await db_session.connection(
        execution_options={
            "schema_translate_map": dict.fromkeys(
                ("equipment", "identity", "core"), "pg_temp"
            )
        }
    )
    await db_session.execute(
        sa.text(
            "CREATE TEMP TABLE workshops "
            "(LIKE equipment.workshops INCLUDING ALL) ON COMMIT DROP"
        )
    )
    db_session.add_all(
        [
            EquipmentWorkshop(
                code=OLD, name="201二车间（MC）", feishu_chat_id="test-route"
            ),
            EquipmentWorkshop(code=DR, name="201二车间（DR）"),
        ]
    )
    await db_session.flush()
    return db_session


async def _apply(db: AsyncSession, *directions: str) -> None:
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    revision = script.get_revision("8b3c2ea5d714")
    assert revision is not None

    def run(connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(connection)):
            for direction in directions:
                getattr(revision.module, direction)()

    connection = await db.connection()
    await connection.run_sync(run)
    db.expire_all()


async def _references(db: AsyncSession) -> list[str]:
    # Derive expected tables from the real schema rather than the migration's list.
    tables = list(
        await db.scalars(
            sa.text(
                "SELECT table_name FROM information_schema.columns "
                "WHERE table_schema='equipment' "
                "AND column_name='workshop_code' ORDER BY 1"
            )
        )
    )
    assert {"equipments", "repair_records", "spare_parts", "downtime_events"} <= set(
        tables
    )
    for table in tables:
        await db.execute(
            sa.text(
                f"CREATE TEMP TABLE {table} ON COMMIT DROP AS "
                f"SELECT workshop_code FROM equipment.{table} WITH NO DATA"
            )
        )
        await db.execute(
            sa.text(
                f"INSERT INTO pg_temp.{table} VALUES ('201-2'),('201-2-dr'),('103')"
            )
        )
    for table in ("source_sync_logs", "source_sync_policies"):
        await db.execute(
            sa.text(
                f"CREATE TEMP TABLE {table} ON COMMIT DROP AS "
                f"SELECT source FROM core.{table} WITH NO DATA"
            )
        )
        await db.execute(
            sa.text(f"INSERT INTO pg_temp.{table} VALUES (:source)"),
            [
                {"source": s}
                for s in (
                    "equipment:inspection:201-2",
                    "equipment:maintenance:201-2",
                    "production:inspection:201-2",
                    "equipment:maintenance:201-2-dr",
                )
            ],
        )
    for table in ("role_page_grants", "user_page_grants"):
        await db.execute(
            sa.text(
                f"CREATE TEMP TABLE {table} ON COMMIT DROP AS "
                f"SELECT id,page_key,visible_sections FROM identity.{table} "
                "WITH NO DATA"
            )
        )
        await db.execute(
            sa.text(
                f"INSERT INTO pg_temp.{table} VALUES (gen_random_uuid(), :page, "
                """ '["101-1","201-2","201-2-dr"]'::jsonb)"""
            ),
            [
                {"page": page}
                for page in (
                    "equipment:inspection",
                    "equipment:assets",
                    "equipment:maintenance",
                    "equipment:summary",
                    "production:overview",
                )
            ],
        )
    await db.execute(
        sa.text(
            "CREATE TEMP TABLE repair_summary_settings ON COMMIT DROP AS "
            "SELECT id,workshops FROM equipment.repair_summary_settings WITH NO DATA"
        )
    )
    await db.execute(
        sa.text(
            """INSERT INTO pg_temp.repair_summary_settings VALUES
           (gen_random_uuid(), '["201-2","201-2-dr"]'),(gen_random_uuid(),NULL)"""
        )
    )
    return tables


async def test_existing_mc_associations_round_trip(registry: AsyncSession) -> None:
    db = registry
    tables = await _references(db)
    old_id = await db.scalar(
        sa.select(EquipmentWorkshop.id).where(EquipmentWorkshop.code == OLD)
    )
    await _apply(db, "upgrade", "upgrade")
    assert [x.code for x in await workshop.list_enabled(db)] == [MC, DR]
    row = await db.get(EquipmentWorkshop, old_id)
    assert (
        row
        and row.code == MC
        and row.name == "201二车间（MC）"
        and row.feishu_chat_id == "test-route"
    )
    for table in tables:
        assert sorted(
            await db.scalars(sa.text(f"SELECT workshop_code FROM pg_temp.{table}"))
        ) == ["103", DR, MC]
    for table in ("source_sync_logs", "source_sync_policies"):
        assert set(
            await db.scalars(sa.text(f"SELECT source FROM pg_temp.{table}"))
        ) == {
            "equipment:inspection:201-2-mc",
            "equipment:maintenance:201-2-mc",
            "production:inspection:201-2",
            "equipment:maintenance:201-2-dr",
        }
    for table in ("role_page_grants", "user_page_grants"):
        rows = await db.execute(
            sa.text(f"SELECT page_key,visible_sections FROM pg_temp.{table}")
        )
        for page, codes in rows:
            assert codes == ["101-1", MC if page.startswith("equipment:") else OLD, DR]
    assert (
        await db.scalars(
            sa.text(
                "SELECT workshops FROM pg_temp.repair_summary_settings "
                "ORDER BY workshops NULLS LAST"
            )
        )
    ).all() == [[MC, DR], None]
    await _apply(db, "downgrade")
    assert (
        await db.scalar(
            sa.select(EquipmentWorkshop.code).where(EquipmentWorkshop.id == old_id)
        )
    ) == OLD
    assert set(
        await db.scalars(sa.text("SELECT workshop_code FROM pg_temp.equipments"))
    ) == {OLD, DR, "103"}


async def test_existing_target_never_merges_two_workshops(
    registry: AsyncSession,
) -> None:
    registry.add(EquipmentWorkshop(code=MC, name="独立车间"))
    await registry.flush()
    with pytest.raises(RuntimeError, match="201-2-mc"):
        await _apply(registry, "upgrade")
    assert {x.code for x in await workshop.list_enabled(registry)} == {OLD, MC, DR}


async def test_legacy_equipment_query_checks_mc_access(
    registry: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def statistics(db: AsyncSession, code: str) -> dict[str, object]:
        assert db is registry and code == MC
        return {"total": 1, "by_status": {}, "by_category": {}, "by_location": {}}

    monkeypatch.setattr(service, "get_equipment_statistics", statistics)
    app = FastAPI()
    app.include_router(equipment.router)
    app.dependency_overrides[get_db] = lambda: registry
    scope = current_page_visible_sections.set([MC])
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as c:
            response = await c.get("/equipments/statistics?workshop=201-2")
            assert response.status_code == 200
            assert response.json()["data"]["total"] == 1
            assert (
                await c.get("/equipments/statistics?workshop=201-2-dr")
            ).status_code == 403
            assert (
                await c.get("/equipments/statistics?workshop=BAD!")
            ).status_code == 422
            dr_scope = current_page_visible_sections.set([DR])
            try:
                assert (
                    await c.get("/equipments/statistics?workshop=201-2")
                ).status_code == 403
            finally:
                current_page_visible_sections.reset(dr_scope)
    finally:
        current_page_visible_sections.reset(scope)


async def test_mc_query_form_and_sync_path_parameters() -> None:
    app = FastAPI()

    @app.post("/{code}")
    async def resolve(
        code: WorkshopCode,
        inspection: WorkshopQuery,
        qr: QrWorkshopQuery,
        downtime: DowntimeWorkshopQuery,
        ledger: OptionalWorkshopQuery = None,
        cost: CostWorkshopQuery = None,
        repair: CrossWorkshopQuery = None,
        summary: OptionalDowntimeWorkshopQuery = None,
        upload: ImportWorkshopForm = "201-1",
    ) -> list[str | None]:
        return [code, inspection, qr, downtime, ledger, cost, repair, summary, upload]

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        required = ["inspection", "qr", "downtime"]
        optional = ["ledger", "cost", "repair", "summary"]
        for code in (OLD, MC, DR, "201-1"):
            response = await client.post(
                f"/{code}",
                params=dict.fromkeys(required + optional, code),
                data={"upload": code},
            )
            assert response.status_code == 200
            assert response.json() == [MC if code == OLD else code] * 9
        response = await client.post(f"/{OLD}", params=dict.fromkeys(required, OLD))
        assert response.json() == [MC] * 4 + [None] * 4 + ["201-1"]


def test_legacy_codes_and_archived_downtime_use_mc() -> None:
    assert repair_ledger._parse_workshops("201-2,201-2-mc,201-2-dr") == [MC, DR]
    assert RepairSummarySettingsUpdate(workshops=[OLD, DR]).workshops == [MC, DR]
    assert (
        EquipmentCreate(
            name="发酵罐",
            equipment_no="MC-1",
            workshop_code=OLD,
            category_ids=[uuid4()],
            location_id=uuid4(),
        ).workshop_code
        == MC
    )
    assert spare_part_sync.WORKSHOP_HARDWARE_PAGE_KEYS[MC] == "hardware-201-2-workshop"
    assert OLD not in spare_part_sync.WORKSHOP_HARDWARE_PAGE_KEYS
    snapshot = dict(
        id=uuid4(),
        workshop_code=OLD,
        equipment_id=uuid4(),
        equipment_name="罐",
        repair_id=None,
        started_at=datetime.now(UTC),
        ended_at=None,
        reason="检修",
        revision=1,
    )
    assert DowntimeOut.model_validate(snapshot).workshop_code == MC
    assert snapshot["workshop_code"] == OLD
