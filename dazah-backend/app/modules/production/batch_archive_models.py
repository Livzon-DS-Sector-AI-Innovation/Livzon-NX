from typing import Any

from sqlalchemy import Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base_model import BaseModel


class BatchArchiveVersion(BaseModel):
    __tablename__ = "batch_archive_versions"
    __table_args__ = (
        UniqueConstraint(
            "product", "batch_no", "version", name="uq_batch_archive_version"
        ),
        {"schema": "production"},
    )

    product: Mapped[str] = mapped_column(String(8))
    batch_no: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    author: Mapped[str] = mapped_column(String(160))
    reason: Mapped[str] = mapped_column(String(500))
    missing_reason: Mapped[str] = mapped_column(String(500))
