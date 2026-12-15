from datetime import date
from typing import Any

from sqlalchemy import Date, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base_model import BaseModel


class DailyReportVersion(BaseModel):
    __tablename__ = "daily_report_versions"
    __table_args__ = (
        UniqueConstraint(
            "report_date", "products", "version", name="uq_daily_report_scope_version"
        ),
        {"schema": "production"},
    )

    report_date: Mapped[date] = mapped_column(Date)
    products: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    author: Mapped[str] = mapped_column(String(160))
    reason: Mapped[str] = mapped_column(String(255))
