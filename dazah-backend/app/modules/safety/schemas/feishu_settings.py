"""安全模块飞书设置 Schema。"""

from datetime import datetime

from pydantic import BaseModel, Field


class SafetyFeishuAppSettingsDetail(BaseModel):
    """飞书应用配置回显（Secret 仅返回掩码）。"""

    app_id: str = ""
    app_secret_masked: str = ""
    bitable_app_token: str | None = None
    bitable_hazard_table_id: str | None = None
    knowledge_app_token: str | None = None
    knowledge_table_id: str | None = None
    radar_scan_enabled: bool = True
    radar_notify_enabled: bool = False
    radar_notify_chat_ids: list[str] = Field(default_factory=list)
    radar_notify_user_ids: list[str] = Field(default_factory=list)
    hazard_due_notify_enabled: bool = False
    hazard_due_notify_milestones: list[int] = Field(
        default_factory=lambda: [30, 15, 7]
    )
    hazard_due_notify_chat_ids: list[str] = Field(default_factory=list)
    hazard_due_notify_user_ids: list[str] = Field(default_factory=list)
    fire_expiry_notify_enabled: bool = False
    fire_expiry_notify_milestones: list[int] = Field(
        default_factory=lambda: [30, 15, 7]
    )
    fire_expiry_notify_chat_ids: list[str] = Field(default_factory=list)
    fire_expiry_notify_user_ids: list[str] = Field(default_factory=list)
    permit_notify_enabled: bool = False
    permit_notify_chat_ids: list[str] = Field(default_factory=list)
    permit_notify_user_ids: list[str] = Field(default_factory=list)
    cert_expiry_notify_enabled: bool = False
    cert_expiry_notify_milestones: list[int] = Field(
        default_factory=lambda: [30, 15, 7]
    )
    cert_expiry_notify_chat_ids: list[str] = Field(default_factory=list)
    cert_expiry_notify_user_ids: list[str] = Field(default_factory=list)
    commitment_notify_enabled: bool = False
    commitment_push_time: str = "08:30"
    commitment_user_ids: list[str] = Field(default_factory=list)
    commitment_signers: list[dict[str, str]] = Field(default_factory=list)
    commitment_safety_user_ids: list[str] = Field(default_factory=list)
    commitment_announce_user_ids: list[str] = Field(default_factory=list)
    commitment_summary_push_time: str = "14:00"
    commitment_remind_interval_minutes: int = 30
    # 妙搭作业票对接（只读同步）
    miao_api_base_url: str = ""
    miao_api_key_masked: str = ""
    miao_sync_enabled: bool = False
    miao_last_sync_at: datetime | None = None
    miao_last_sync_status: str | None = None
    miao_last_sync_error: str | None = None
    is_enabled: bool = True
    knowledge_last_sync_status: str | None = None
    knowledge_last_sync_error: str | None = None
    knowledge_last_synced_at: datetime | None = None
    last_test_status: str | None = None
    last_test_error: str | None = None
    last_tested_at: datetime | None = None


class UpdateSafetyFeishuAppSettingsRequest(BaseModel):
    """保存飞书应用配置。

    app_secret 留空或传回掩码值表示保持当前 Secret 不变；
    首次保存（尚无存量配置）时必须提供明文 Secret。
    """

    app_id: str = Field(min_length=1, max_length=100)
    app_secret: str = Field(default="", max_length=200)
    bitable_app_token: str | None = Field(default=None, max_length=100)
    bitable_hazard_table_id: str | None = Field(default=None, max_length=100)
    knowledge_app_token: str | None = Field(default=None, max_length=100)
    knowledge_table_id: str | None = Field(default=None, max_length=100)
    radar_scan_enabled: bool = True
    radar_notify_enabled: bool = False
    radar_notify_chat_ids: list[str] = Field(default_factory=list)
    radar_notify_user_ids: list[str] = Field(default_factory=list)
    hazard_due_notify_enabled: bool = False
    hazard_due_notify_milestones: list[int] = Field(
        default_factory=lambda: [30, 15, 7]
    )
    hazard_due_notify_chat_ids: list[str] = Field(default_factory=list)
    hazard_due_notify_user_ids: list[str] = Field(default_factory=list)
    fire_expiry_notify_enabled: bool = False
    fire_expiry_notify_milestones: list[int] = Field(
        default_factory=lambda: [30, 15, 7]
    )
    fire_expiry_notify_chat_ids: list[str] = Field(default_factory=list)
    fire_expiry_notify_user_ids: list[str] = Field(default_factory=list)
    permit_notify_enabled: bool = False
    permit_notify_chat_ids: list[str] = Field(default_factory=list)
    permit_notify_user_ids: list[str] = Field(default_factory=list)
    cert_expiry_notify_enabled: bool = False
    cert_expiry_notify_milestones: list[int] = Field(
        default_factory=lambda: [30, 15, 7]
    )
    cert_expiry_notify_chat_ids: list[str] = Field(default_factory=list)
    cert_expiry_notify_user_ids: list[str] = Field(default_factory=list)
    commitment_notify_enabled: bool = False
    commitment_push_time: str = Field(default="08:30", max_length=5)
    commitment_user_ids: list[str] = Field(default_factory=list)
    commitment_signers: list[dict[str, str]] = Field(default_factory=list)
    commitment_safety_user_ids: list[str] = Field(default_factory=list)
    commitment_announce_user_ids: list[str] = Field(default_factory=list)
    commitment_summary_push_time: str = Field(default="14:00", max_length=5)
    commitment_remind_interval_minutes: int = Field(default=30, ge=5, le=720)
    # 妙搭作业票对接（只读同步）：Key 留空或传回掩码表示不修改
    miao_api_base_url: str = Field(default="", max_length=200)
    miao_api_key: str = Field(default="", max_length=200)
    miao_sync_enabled: bool = False
    is_enabled: bool = True


class SafetyFeishuSettingsTestResult(BaseModel):
    """飞书应用连接测试结果。"""

    success: bool
    message: str
    checked_at: datetime
