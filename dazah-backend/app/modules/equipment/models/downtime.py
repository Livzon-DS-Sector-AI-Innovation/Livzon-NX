from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base_model import BaseModel


class DowntimeEvent(BaseModel):
    __tablename__ = "downtime_events"
    __table_args__ = (
        CheckConstraint(
            "ended_at IS NULL OR ended_at > started_at", name="ck_downtime_interval"
        ),
        Index("ix_downtime_workshop_started", "workshop_code", "started_at"),
        {"schema": "equipment"},
    )

    equipment_id: Mapped[UUID] = mapped_column(ForeignKey("equipment.equipments.id"))
    workshop_code: Mapped[str] = mapped_column(String(10))
    equipment_name: Mapped[str] = mapped_column(String(200))
    repair_id: Mapped[UUID | None] = mapped_column()
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(String(500))
    revision: Mapped[int] = mapped_column()


class DowntimeImpact(BaseModel):
    __tablename__ = "downtime_impacts"
    __table_args__ = (
        Index("uq_downtime_impact", "event_id", "product", "batch_no", unique=True),
        Index(
            "uq_downtime_confirmed_loss",
            "product",
            "batch_no",
            unique=True,
            postgresql_where=text("loss_kg > 0 AND is_deleted = false"),
        ),
        Index("ix_downtime_impact_batch", "product", "batch_no"),
        CheckConstraint(
            "loss_kg IS NULL OR loss_kg >= 0", name="ck_downtime_loss_amount"
        ),
        CheckConstraint(
            "outcome IN ('delayed','moved','reduced','cancelled','none')",
            name="ck_downtime_outcome",
        ),
        {"schema": "equipment"},
    )

    event_id: Mapped[UUID] = mapped_column(ForeignKey("equipment.downtime_events.id"))
    product: Mapped[str] = mapped_column(String(8))
    batch_no: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(12))
    note: Mapped[str] = mapped_column(String(500))
    loss_kg: Mapped[float | None] = mapped_column()
    loss_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_by: Mapped[str] = mapped_column(String(160))
