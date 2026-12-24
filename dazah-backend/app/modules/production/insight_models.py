"""Scoped review records. A changed source snapshot creates a new record."""

from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base_model import BaseModel


class ProductionInsight(BaseModel):
    __tablename__ = "production_insights"
    __table_args__ = (
        Index(
            "ux_insight_scope_digest",
            "workshop",
            "product",
            "stage",
            "digest",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        Index(
            "ix_insight_scope_state",
            "workshop",
            "product",
            "stage",
            "state",
            "updated_at",
        ),
        CheckConstraint("revision > 0", name="ck_insight_revision"),
        CheckConstraint(
            "state in ('open','pending','review','closed','accepted')",
            name="ck_insight_state",
        ),
        CheckConstraint(
            "source in ('production','equipment','anomaly')", name="ck_insight_source"
        ),
        {"schema": "production"},
    )

    workshop: Mapped[str] = mapped_column(String(16))
    product: Mapped[str] = mapped_column(String(16))
    stage: Mapped[str] = mapped_column(String(24))
    digest: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict[str, object]] = mapped_column(JSONB)


class FaInquiryThread(BaseModel):
    """Legacy FA table. Reopening requires access to all sources used."""

    __tablename__ = "fa_inquiry_threads"
    __table_args__ = (
        Index(
            "ix_fa_inquiry_owner",
            "owner_id",
            "updated_at",
            postgresql_where=text("is_deleted = false"),
        ),
        Index(
            "ix_inquiry_owner_scope",
            "owner_id",
            "workshop",
            "product",
            "stage",
            "updated_at",
            postgresql_where=text("is_deleted = false"),
        ),
        CheckConstraint("revision > 0", name="ck_fa_inquiry_revision"),
        {"schema": "production"},
    )

    workshop: Mapped[str] = mapped_column(String(16))
    product: Mapped[str] = mapped_column(String(16))
    stage: Mapped[str] = mapped_column(String(24))
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("identity.users.id"))
    title: Mapped[str] = mapped_column(String(80))
    revision: Mapped[int] = mapped_column(Integer)
    sources: Mapped[list[str]] = mapped_column(JSONB)


class FaInquiryTurn(BaseModel):
    __tablename__ = "fa_inquiry_turns"
    __table_args__ = (
        CheckConstraint("sequence > 0", name="ck_fa_inquiry_sequence"),
        UniqueConstraint("thread_id", "sequence", name="uq_fa_inquiry_turn"),
        {"schema": "production"},
    )

    thread_id: Mapped[UUID] = mapped_column(
        ForeignKey("production.fa_inquiry_threads.id")
    )
    sequence: Mapped[int] = mapped_column(Integer)
    question: Mapped[str] = mapped_column(String(2000))
    answer: Mapped[dict[str, object]] = mapped_column(JSONB)
