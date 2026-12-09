"""排产异常记录模型。

看板与排产表只呈现「当前正常状态」，计划外的变化（延后、减批、补种、
染菌等）会被静默吸收，系统里不留任何痕迹。本表由人工按发生日期登记这类
计划外异常，记录"哪一天、为什么和排产不一样"，供事后按日期追查。

登记以日期为主：批号、罐号、阶段均为选填，原因必填；登记不修改排产，
也不做审批流转。登记错了可以修改，不再适用的可以作废——作废保留记录、
作废时间和原因（作废人取 updated_by），不做物理删除。
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, DateTime, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base_model import BaseModel


class ScheduleAnomalyRecord(BaseModel):
    """排产计划外异常的人工登记记录（按发生日期）"""

    __tablename__ = "schedule_anomaly_records"
    __table_args__ = (
        Index(
            "ix_schedule_anomaly_records_product_date",
            "product_code",
            "event_date",
        ),
        Index("ix_schedule_anomaly_records_batch", "batch_no"),
        Index("ix_schedule_anomaly_records_note_key", "note_key"),
        {"schema": "production"},
    )

    product_code: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        server_default="FA",
        comment="产品代码（如 FA/MC/DR），记录按产品隔离",
    )
    note_key: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment=(
            "来源备注标识：由待确认的减批备注登记而来时记下，"
            "同一条备注不再提示；作废后该备注重新出现"
        ),
    )
    batch_no: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="批号（选填）"
    )
    tank_no: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="罐号（选填）"
    )
    stage: Mapped[str | None] = mapped_column(
        String(16),
        nullable=True,
        comment="异常所在阶段（选填）：seed/ferment/turn/dump",
    )
    anomaly_type: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        comment="异常类型：delayed/reduced/reseeded/contamination/other",
    )
    event_date: Mapped[date] = mapped_column(
        Date, nullable=False, comment="异常发生日期"
    )
    reason: Mapped[str] = mapped_column(
        String(255), nullable=False, comment="原因（必填）"
    )
    remark: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="备注（选填）"
    )
    voided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="作废时间；非空表示该记录已作废（作废人为 updated_by）",
    )
    void_reason: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="作废原因（作废时必填）"
    )
