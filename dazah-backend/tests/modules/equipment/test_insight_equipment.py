from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

from app.modules.equipment import downtime_public
from app.modules.equipment.models.downtime import DowntimeEvent
from app.modules.equipment.models.equipment import Equipment, Location
from app.modules.equipment.models.repair_ledger import RepairRecord
from app.modules.equipment.public_api import workshop_equipment_dates


async def test_same_name_tanks_are_not_combined_across_workshops(
    db_session, monkeypatch
):
    now = datetime.now(UTC)
    today = now.date()
    name = uuid4().hex[:10]
    location = Location(name="测试位置", code=uuid4().hex)
    db_session.add(location)
    await db_session.flush()
    for i, code in enumerate(["103", "203"]):
        equip = Equipment(
            name=name,
            workshop_code=code,
            equipment_no=uuid4().hex,
            status="在用",
            importance="中",
            location_id=location.id,
        )
        db_session.add(equip)
        await db_session.flush()
        for finished in [True, False]:
            db_session.add(
                DowntimeEvent(
                    equipment_id=equip.id,
                    workshop_code=code,
                    equipment_name=name,
                    started_at=now - timedelta(days=i + 1),
                    ended_at=now if finished else None,
                    reason="不下发原因",
                    revision=1,
                )
            )
        for days, deleted in [(0, False), (1, True), (31, False)]:
            db_session.add(
                RepairRecord(
                    workshop_code=code,
                    equipment_text=name,
                    record_id=uuid4().hex,
                    repaired_at=today - timedelta(days=days + i),
                    is_deleted=deleted,
                )
            )
    await db_session.flush()
    allowed = AsyncMock(return_value={"103"})
    monkeypatch.setattr(downtime_public, "downtime_workshops", allowed)
    since = today - timedelta(days=29)
    assert await workshop_equipment_dates(db_session, None, "203", {name}, since) == (
        [],
        [],
    )
    assert await workshop_equipment_dates(db_session, None, "103", set(), since) == (
        [],
        [],
    )
    assert await workshop_equipment_dates(
        db_session, None, "103", {name[:-1]}, since
    ) == ([], [])
    assert await workshop_equipment_dates(db_session, None, "103", {name}, since) == (
        [(name, now - timedelta(days=1))],
        [(name, today)],
    )
