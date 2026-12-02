"""Production Feishu sync models."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base_model import Base, BaseModel


class FeishuSnapshotSource:
    feishu_source_key: Mapped[str | None] = mapped_column(String(64), nullable=True)


def feishu_snapshot_index(table_name: str) -> Index:
    return Index(
        f"uq_{table_name}_feishu_source_record",
        "feishu_source_key",
        "feishu_record_id",
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=text("feishu_record_id IS NOT NULL"),
    )


class ProductionFeishuConfig(BaseModel):
    __tablename__ = "production_feishu_configs"
    __table_args__ = ({"schema": "production"},)

    name: Mapped[str] = mapped_column(
        String(128), nullable=False, default="生产飞书配置", comment="配置名称"
    )
    product_name: Mapped[str] = mapped_column(
        String(128), nullable=False, comment="关联产品（L-苯丙氨酸/洛伐他汀/美伐他汀）"
    )
    app_id: Mapped[str] = mapped_column(
        String(128), nullable=False, comment="飞书应用 App ID"
    )
    encrypted_app_secret: Mapped[str] = mapped_column(
        String(1024), nullable=False, comment="加密后的 App Secret"
    )
    bitable_app_token: Mapped[str] = mapped_column(
        String(128), nullable=False, comment="多维表格 app_token"
    )
    table_id: Mapped[str] = mapped_column(
        String(128), nullable=False, comment="发酵记录表 table_id"
    )
    legacy_snapshot_source_key: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    sync_target: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="production_plan",
        server_default="production_plan",
        comment="同步目标: production_plan / fermentation_record / batch / production_record / material_balance / fl_batch",  # noqa: E501
    )
    field_mapping: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="自动发现的字段映射 {feishu_field_id: {name, type, db_column}}",
    )
    sync_table_name: Mapped[str | None] = mapped_column(
        String(128), nullable=True, comment="动态创建的同步表名"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true", comment="是否启用"
    )
    remark: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")


class ProductionFeishuSyncEvent(Base):
    __tablename__ = "feishu_sync_events"
    __table_args__ = (
        Index(
            "ix_production_feishu_events_due",
            "next_attempt_at",
            "config_id",
            postgresql_where=text("completed_at IS NULL"),
        ),
        Index(
            "ix_production_feishu_events_completed",
            "completed_at",
            postgresql_where=text("completed_at IS NOT NULL"),
        ),
        {"schema": "production"},
    )

    config_id: Mapped[UUID] = mapped_column(
        ForeignKey("production.production_feishu_configs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    event_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_key: Mapped[str] = mapped_column(String(64), nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(64))
