"""Manual sync response schemas for regulatory tracker."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

TrackerSyncOutcome = Literal["completed", "partial", "failed"]
TrackerSiteSyncOutcome = Literal["completed", "partial", "failed", "skipped"]


class TrackerManualSyncTotalsRead(BaseModel):
    checked: int
    accepted: int
    inserted: int
    updated: int
    unchanged: int
    rejected: int


class TrackerManualSyncAnalysisRead(BaseModel):
    """自动分析未完成时，计数为 null。"""

    analyzed: int | None
    failed: int | None
    skipped: int | None


class TrackerManualSyncSiteResultRead(BaseModel):
    site_code: str
    site_name: str
    totals: TrackerManualSyncTotalsRead
    rejection_reasons: dict[str, int]
    changed_document_ids: list[str] = Field(default_factory=list)
    status: TrackerSiteSyncOutcome | None = None
    error: str | None = None


class TrackerManualSyncBootstrapRead(BaseModel):
    created_sources: int
    created_channels: int
    site_count: int
    sites: list[str]


class TrackerManualSyncResultRead(BaseModel):
    bootstrap: TrackerManualSyncBootstrapRead
    totals: TrackerManualSyncTotalsRead
    sites: list[TrackerManualSyncSiteResultRead]
    analysis: TrackerManualSyncAnalysisRead
    changed_document_ids: list[str] = Field(default_factory=list)


class TrackerManualSyncStateRead(BaseModel):
    job_id: UUID
    status: Literal["running"] | TrackerSyncOutcome
    started_at: float | None
    completed_at: float | None
    result: TrackerManualSyncResultRead | None
    error: str | None
