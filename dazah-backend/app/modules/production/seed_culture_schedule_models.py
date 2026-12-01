"""菌种排产任务 ORM model.

从发酵排产 Excel 的「配」「传」行解析生成菌种每日任务清单
（配培养基 / 传斜面 或 上摇床），供菌种车间日常执行与勾选。
"""

import uuid
from datetime import date

from sqlalchemy import Boolean, Date, Float, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base_model import BaseModel


class SeedCultureScheduleTask(BaseModel):
    """菌种排产任务表（按品种从排产归档解析）"""

    __tablename__ = "seed_culture_schedule_tasks"
    __table_args__ = (
        Index(
            "ix_seed_sched_tasks_product_date",
            "product_name",
            "task_date",
        ),
        UniqueConstraint(
            "product_name",
            "task_date",
            "task_type",
            "batch_no",
            name="uq_seed_sched_tasks_date_type_batch",
        ),
        {"schema": "production"},
    )

    product_name: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="产品名称"
    )
    task_date: Mapped[date] = mapped_column(Date, nullable=False, comment="任务日期")
    # media=配培养基 / transfer=传斜面或上摇床 / inoculation=发酵接种
    task_type: Mapped[str] = mapped_column(
        String(24), nullable=False, comment="任务类型"
    )
    # 展示名：配培养基 / 传斜面 / 上摇床（按品种形式二选一）
    label: Mapped[str] = mapped_column(
        String(32), nullable=False, comment="任务展示名"
    )
    batch_no: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="批次编号"
    )
    quantity: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="接种量（种子罐接种行）"
    )
    done: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
        comment="完成勾选",
    )
    source_archive_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("production.schedule_excel_archives.id"),
        nullable=True,
        comment="来源排产归档",
    )
