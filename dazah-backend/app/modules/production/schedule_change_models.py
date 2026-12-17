"""排产变动记录模型。

每次上传或同步排产表生成新存档时，系统把新旧存档的安排逐项比对，把
「少了哪一批、哪一批挪了日期或换了罐、新加了哪一批」记在本表，
让人知道排产是从哪一版开始变的、变了什么。

只记事实，不改排产，也不判断原因；原因由人工在异常记录里按日期登记，
按日期汇总时两者对上即算"已说明"。
"""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import Date, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base_model import BaseModel


class ScheduleChangeEvent(BaseModel):
    """一次换表中某批号某阶段的一处安排变动"""

    __tablename__ = "schedule_change_events"
    __table_args__ = (
        Index(
            "ix_schedule_change_events_product_date",
            "product_code",
            "event_date",
        ),
        {"schema": "production"},
    )

    product_code: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        server_default="FA",
        comment="产品代码（如 FA/MC/DR），变动按产品隔离",
    )
    event_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        comment="变动涉及的日期：减批/调整取原安排日期，加批取新安排日期",
    )
    stage: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        comment="阶段：seed（种子）/seed2（二级种子）/ferment（发酵）/turn（倒罐）/dump（放罐）",
    )
    batch_no: Mapped[str] = mapped_column(String(64), nullable=False, comment="批号")
    tank_no: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="原安排罐号"
    )
    change_kind: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        comment="变动类型：removed（减批）/added（加批）/moved（调整时间或罐号）",
    )
    new_tank_no: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="调整后的罐号（仅调整有值）"
    )
    old_at: Mapped[datetime | None] = mapped_column(
        DateTime(), nullable=True, comment="原安排时刻（排产表上的北京时间）"
    )
    new_at: Mapped[datetime | None] = mapped_column(
        DateTime(), nullable=True, comment="新安排时刻（排产表上的北京时间）"
    )
    source_archive_id: Mapped[UUID] = mapped_column(
        ForeignKey("production.schedule_excel_archives.id", ondelete="CASCADE"),
        nullable=False,
        comment="产生该变动的新存档",
    )
    dismissed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment='标记"不用处理"的时间；非空表示这处变动不再提示补录',
    )
    dismissed_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("identity.users.id", name="fk_schedule_change_events_dismissed_by"),
        nullable=True,
        comment="标记人",
    )
