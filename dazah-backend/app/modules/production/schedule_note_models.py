"""排产备注的忽略记录模型。

排产表「备注」行里写明的减批（如"303A异常，5号减一批查罐"）会被读成待确认草稿。
登记人看过后认为不用登记的，在这里记一笔：以后换表时同一条备注不再提示。
登记了的备注不用记——异常记录上带着同一个备注标识，作废后草稿会重新出现。
"""

from __future__ import annotations

from sqlalchemy import String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base_model import BaseModel


class ScheduleNoteDismissal(BaseModel):
    """一条被确认"不用登记"的减批备注"""

    __tablename__ = "schedule_note_dismissals"
    __table_args__ = (
        UniqueConstraint(
            "product_code",
            "note_key",
            name="uq_schedule_note_dismissals_product_note",
        ),
        {"schema": "production"},
    )

    product_code: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        server_default="FA",
        comment="产品代码（如 FA/MC/DR），备注按产品隔离",
    )
    note_key: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="被忽略的备注标识（产品 + 备注原文算出）",
    )
    note_text: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="被忽略的备注原文，供日后核对",
    )
