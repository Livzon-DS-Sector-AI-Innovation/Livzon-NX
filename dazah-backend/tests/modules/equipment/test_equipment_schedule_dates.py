from datetime import date
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.modules.equipment.schemas import CalibrationPlanCreate, MaintenancePlanCreate
from app.modules.equipment.schemas.maintenance_plan import FrequencyUnit
from app.modules.equipment.service import calibration, maintenance_plan


@pytest.mark.parametrize(
    ("start", "months", "due"),
    [
        (date(2024, 1, 31), 1, date(2024, 2, 29)),
        (date(2025, 1, 31), 1, date(2025, 2, 28)),
        (date(2099, 12, 31), 2, date(2100, 2, 28)),
        (date(2025, 12, 15), 2, date(2026, 2, 15)),
    ],
)
async def test_calibration_plan_uses_the_last_valid_day_of_the_target_month(
    monkeypatch: pytest.MonkeyPatch, start: date, months: int, due: date
) -> None:
    create = AsyncMock()
    monkeypatch.setattr(calibration.repo, "create_calibration_plan", create)
    db = AsyncMock()
    request = CalibrationPlanCreate(
        equipment_id=uuid4(),
        calibration_type="内部校准",
        cycle_months=months,
        last_calibration_date=start,
    )

    await calibration.create_calibration_plan(db, request)

    create.assert_awaited_once_with(
        db, {**request.model_dump(), "next_calibration_date": due}
    )


@pytest.mark.parametrize(
    ("start", "frequency", "unit", "due"),
    [
        (date(2024, 1, 31), 1, "月", date(2024, 2, 29)),
        (date(2024, 2, 29), 1, "年", date(2025, 2, 28)),
        (date(2024, 2, 29), 1, "天", date(2024, 3, 1)),
        (date(2025, 12, 31), 1, "周", date(2026, 1, 7)),
    ],
)
async def test_maintenance_plan_preserves_calendar_and_fixed_duration_frequencies(
    monkeypatch: pytest.MonkeyPatch,
    start: date,
    frequency: int,
    unit: FrequencyUnit,
    due: date,
) -> None:
    create = AsyncMock()
    monkeypatch.setattr(maintenance_plan.repo, "create_maintenance_plan", create)
    db = AsyncMock()
    request = MaintenancePlanCreate(
        equipment_id=uuid4(),
        plan_name="例行检查",
        frequency=frequency,
        frequency_unit=unit,
        last_maintenance_date=start,
    )

    await maintenance_plan.create_maintenance_plan(db, request)

    create.assert_awaited_once_with(
        db, {**request.model_dump(), "next_maintenance_date": due}
    )
