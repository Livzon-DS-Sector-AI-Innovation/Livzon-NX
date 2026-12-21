from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from app.modules.equipment.workshop_codes import WorkshopCode

Reason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]
BatchNumber = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_upper=True, min_length=1, max_length=64
    ),
]
Outcome = Literal["delayed", "moved", "reduced", "cancelled", "none"]


class DowntimeCreate(BaseModel):
    equipment_id: UUID
    repair_id: UUID | None = None
    started_at: AwareDatetime
    ended_at: AwareDatetime | None = None
    reason: Reason


class DowntimeUpdate(BaseModel):
    started_at: AwareDatetime
    ended_at: AwareDatetime | None
    reason: Reason
    expected_revision: int = Field(ge=1)


class ImpactConfirmation(BaseModel):
    product: str = Field(pattern=r"^[A-Z]{2}$")
    batch_no: BatchNumber
    outcome: Outcome
    note: Reason
    loss_kg: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    expected_revision: int = Field(ge=1)


class ImpactOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    product: str
    batch_no: str
    outcome: Outcome
    note: str
    loss_kg: float | None
    loss_confirmed_at: datetime | None
    confirmed_by: str


class DowntimeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workshop_code: WorkshopCode
    equipment_id: UUID
    equipment_name: str
    repair_id: UUID | None
    started_at: datetime
    ended_at: datetime | None
    reason: str
    revision: int
    impacts: list[ImpactOut] = Field(default_factory=list)


class DowntimeList(BaseModel):
    items: list[DowntimeOut]
    total: int
    event_count: int
    stopped_minutes: int
    confirmed_batches: int
    confirmed_loss_kg: float | None
    pending_losses: int


class DowntimeEquipment(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    equipment_no: str
    name: str
    workshop_code: str
