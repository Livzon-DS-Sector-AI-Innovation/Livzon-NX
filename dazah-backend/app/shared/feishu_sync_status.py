"""Read-only Feishu health summaries. Never expose raw provider diagnostics."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator


class SyncObservation(BaseModel):
    label: str
    at: datetime | None
    result: Literal["success", "failed", "unchanged", "archived"]
    actor: str | None = None
    duration_ms: int | None = None
    detail: str | None = None
    rows: int | None = None
    issue: str | None = None


class FeishuSyncSource(BaseModel):
    category: str
    code: str
    name: str
    cadence: str
    automatic: bool = False
    minutes: int | None = None
    daily_at: str | None = None
    event_only: bool = False
    next_due: datetime | None = None
    history: list[SyncObservation] = Field(default_factory=list)
    state: Literal[
        "missing", "disabled", "configured", "success", "failed", "partial", "archived"
    ]
    records: list[SyncObservation] = Field(default_factory=list)
    issue: str | None = None


def sync_issue(message: str | None) -> str:
    reason = (message or "").lower()
    if any(word in reason for word in ("wrongtableid", "1254004", "tableidnotfound")):
        return "找不到数据表，请核对表格链接和应用访问权限"
    if "表头" in reason or "模板" in reason:
        return "表头与模板不一致，请核对原表"
    if any(word in reason for word in ("permission", "权限", "forbidden")):
        return "应用权限不足，请检查飞书授权和文档共享范围"
    if "timeout" in reason or "超时" in reason:
        return "飞书请求超时，请稍后重试"
    return "同步未完成，请到业务页核对数据源"


class SyncChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool | None = None
    minutes: Literal[5, 10, 15, 30, 60, 120, 360, 720] | None = None
    daily_at: str | None = Field(None, pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")

    @model_validator(mode="after")
    def valid(self) -> "SyncChange":
        if self.enabled is None and self.minutes is None and self.daily_at is None:
            raise ValueError("请指定自动同步状态或频率")
        if self.minutes is not None and self.daily_at is not None:
            raise ValueError("同步间隔和每日定时只能选择一种")
        return self
