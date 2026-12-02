"""Notification schemas for regulatory tracker."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints


class RegulatoryTrackerNotificationRecipientRead(BaseModel):
    """注册设置页所需的接收人选项。"""

    open_id: str = Field(..., description="飞书 open_id")
    name: str = Field(..., description="联系人姓名")
    department: str | None = Field(None, description="所属部门")


class RegulatoryTrackerNotificationRecipientOption(
    RegulatoryTrackerNotificationRecipientRead,
):
    """包含发送兜底标识的内部接收人选项。"""

    enterprise_email: str | None = Field(None, description="企业邮箱")


class RegulatoryTrackerNotificationSettingUpdate(BaseModel):
    """法规跟踪推送配置更新入参。"""

    is_enabled: bool = Field(..., description="是否启用每日自动抓取推送")
    recent_days: int = Field(..., ge=1, le=30, description="自动抓取最近天数窗口")
    recipient_open_id: str | None = Field(None, description="接收人飞书 open_id")
    header_template: str | None = Field(
        None, max_length=500, description="消息开头语模板（空用内置默认）"
    )
    footer_template: str | None = Field(
        None, max_length=500, description="消息结尾语模板（空用内置默认）"
    )


class RegulatoryTrackerNotificationStatusRead(BaseModel):
    """法规台账所展示的推送状态。"""

    is_enabled: bool = Field(..., description="是否启用每日自动抓取推送")
    recipient_name: str | None = Field(None, description="接收人姓名")
    recipient_department: str | None = Field(None, description="接收人部门")
    schedule_time: str = Field(..., description="每日固定执行时间")
    pending_count: int = Field(..., description="当前配置下待推送的更新数")


class RegulatoryTrackerNotificationSettingRead(RegulatoryTrackerNotificationStatusRead):
    """注册设置页的法规跟踪推送配置。"""

    recent_days: int = Field(..., description="自动抓取最近天数窗口")
    recipient_open_id: str | None = Field(None, description="接收人飞书 open_id")
    header_template: str | None = Field(
        None, description="消息开头语模板（空用内置默认）"
    )
    footer_template: str | None = Field(
        None, description="消息结尾语模板（空用内置默认）"
    )


class RegulatoryTrackerNotificationTestRequest(BaseModel):
    """法规推送测试消息入参。"""

    recipient_open_id: str = Field(..., description="测试接收人飞书 open_id")
    header_template: str | None = Field(
        None, max_length=500, description="开头语模板草稿（空用内置默认）"
    )
    footer_template: str | None = Field(
        None, max_length=500, description="结尾语模板草稿（空用内置默认）"
    )


class RegulatoryTrackerNotificationTestResult(BaseModel):
    """法规推送测试消息结果。"""

    sent: bool = Field(..., description="是否发送成功")
    recipient_name: str | None = Field(None, description="接收人姓名")
    detail: str = Field(..., description="结果说明")


class RegulatoryNotificationDispatchReviewItem(BaseModel):
    dispatch_id: UUID
    recipient_name: str | None
    attempted_at: datetime
    record_count: int
    card_title: str
    card_content: str
    review_reason: str
    reviewed_at: datetime | None
    reviewer_name: str | None
    review_note: str | None
    message_id: str | None


class RegulatoryNotificationDispatchReviewPage(BaseModel):
    items: list[RegulatoryNotificationDispatchReviewItem]
    total: int


class RegulatoryNotificationReviewEvidence(BaseModel):
    note: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]


class RegulatoryNotificationReviewSent(RegulatoryNotificationReviewEvidence):
    outcome: Literal["sent"]
    message_id: str = Field(pattern=r"^om_\S+$", min_length=4, max_length=128)


class RegulatoryNotificationReviewNotSent(RegulatoryNotificationReviewEvidence):
    outcome: Literal["not_sent"]


type RegulatoryNotificationReviewInput = Annotated[
    RegulatoryNotificationReviewSent | RegulatoryNotificationReviewNotSent,
    Field(discriminator="outcome"),
]


class RegulatoryNotificationReviewResult(BaseModel):
    dispatch_id: UUID
    outcome: Literal["sent", "not_sent"]
    record_count: int
    pending_count: int


class RegulatoryNotificationReviewConflictDetail(BaseModel):
    error_code: Literal[
        "REGULATORY_NOTIFICATION_ALREADY_HANDLED",
        "REGULATORY_NOTIFICATION_RECOVERY_ACTIVE",
        "REGULATORY_NOTIFICATION_NO_ACTIVE_RECORDS",
    ]


class RegulatoryNotificationReviewConflict(BaseModel):
    code: Literal[409]
    message: str
    detail: RegulatoryNotificationReviewConflictDetail
