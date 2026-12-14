"""Paper IPC logs and their immutable original photos."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base_model import BaseModel


class IpcPhotoBatch(BaseModel):
    __tablename__ = "ipc_photo_batches"
    __table_args__ = (
        Index(
            "uq_ipc_photo_batches_product_batch",
            "product_code",
            "batch_no",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        {"schema": "production"},
    )

    product_code: Mapped[str] = mapped_column(String(8), nullable=False)
    batch_no: Mapped[str] = mapped_column(String(64), nullable=False)
    last_uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_by: Mapped[UUID | None] = mapped_column(ForeignKey("identity.users.id"))


class IpcPhotoVersion(BaseModel):
    __tablename__ = "ipc_photo_versions"
    __table_args__ = (
        Index(
            "uq_ipc_photo_versions_sheet_version",
            "batch_id",
            "sheet_number",
            "version",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        Index(
            "uq_ipc_photo_versions_sheet_digest",
            "batch_id",
            "sheet_number",
            "sha256",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        CheckConstraint(
            "sheet_number > 0 AND version > 0", name="ck_ipc_photo_sequence"
        ),
        CheckConstraint(
            "stage IN ('seed', 'fermentation', 'both')", name="ck_ipc_photo_stage"
        ),
        {"schema": "production"},
    )

    batch_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("production.ipc_photo_batches.id"),
        nullable=False,
    )
    sheet_number: Mapped[int] = mapped_column(Integer, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    stage: Mapped[str] = mapped_column(String(16), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(32), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
