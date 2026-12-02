"""Regulatory tracker ledger page schemas."""

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class TrackerLedgerItemRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    capture_date: date | None = None
    title: str
    version_text: str | None = None
    publish_date: date | None = None
    effective_date: date | None = None
    summary_text: str | None = None
    source_url: str | None = None
    source_site_name: str | None = None
    is_new: bool
    ai_summary: str | None = None
    ai_analysis_status: str | None = None
    ai_analyzed_at: datetime | None = None


class TrackerLedgerDetailRead(TrackerLedgerItemRead):
    """Regulatory tracker ledger detail payload."""

    ai_summary: str | None = None
    ai_key_points: list[str] | None = None
    ai_relevance_score: float | None = None
    ai_analysis_status: str | None = None
    ai_analyzed_at: datetime | None = None


class TrackerLedgerPageRead(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    items: list[TrackerLedgerItemRead]
    total: int
    page: int
    page_size: int = Field(serialization_alias="pageSize")
    total_pages: int = Field(serialization_alias="totalPages")


class TrackerLedgerListResponse(BaseModel):
    code: int
    message: str
    data: TrackerLedgerPageRead


class TrackerLedgerDetailResponse(BaseModel):
    code: int
    message: str
    data: TrackerLedgerDetailRead | None


class TrackerSyncStartRead(BaseModel):
    job_id: uuid.UUID
    status: Literal["started", "running"]
    message: str
    max_wait_ms: int = Field(
        gt=0, description="任务进入终态前的最长剩余等待时间，单位毫秒",
    )


class TrackerAnalysisJobAccepted(BaseModel):
    job_id: uuid.UUID


class TrackerAnalysisStats(BaseModel):
    analyzed: int = Field(ge=0)
    failed: int = Field(ge=0)
    skipped: int = Field(ge=0)


class TrackerAnalysisJobRead(TrackerAnalysisJobAccepted):
    status: Literal["running", "completed", "failed", "interrupted"]
    stats: TrackerAnalysisStats | None = None


class TrackerSummaryBackfillCursor(BaseModel):
    publish_date: date | None
    created_at: AwareDatetime
    document_id: uuid.UUID


class TrackerSummaryBackfillResult(BaseModel):
    checked: int = Field(ge=0)
    updated: int = Field(ge=0)
    unchanged: int = Field(ge=0)
    skipped: int = Field(ge=0)
    next_cursor: TrackerSummaryBackfillCursor | None = None
    deadline_reached: bool = False


class TrackerSummaryBackfillJobAccepted(BaseModel):
    job_id: uuid.UUID


class TrackerSummaryBackfillJobRead(TrackerSummaryBackfillJobAccepted):
    status: Literal["running", "completed", "failed", "interrupted"]
    stats: TrackerSummaryBackfillResult | None = None
