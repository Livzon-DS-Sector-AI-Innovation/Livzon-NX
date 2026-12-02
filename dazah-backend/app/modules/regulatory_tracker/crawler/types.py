"""Shared crawler contracts for regulatory tracker adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Any, ClassVar

CDE_BACKFILL_TIMEOUT_SECONDS = 30 * 60
CDE_BACKFILL_LISTING_TIMEOUT_SECONDS = CDE_BACKFILL_TIMEOUT_SECONDS - 5 * 60


@dataclass(frozen=True, slots=True)
class CdeListingOptions:
    """Explicit options for a CDE backfill; a missing end means the last page."""

    start_page: int = 1
    end_page: int | None = None
    headless: bool = True

    def __post_init__(self) -> None:
        if type(self.start_page) is not int or self.start_page < 1:
            raise ValueError("CDE 起始页必须是大于等于 1 的整数")
        if self.end_page is not None and (
            type(self.end_page) is not int or self.end_page < self.start_page
        ):
            raise ValueError("CDE 结束页必须是大于等于起始页的整数")
        if type(self.headless) is not bool:
            raise ValueError("CDE 浏览器模式必须是布尔值")


@dataclass(slots=True, frozen=True)
class CrawledRegulationRecord:
    """Normalized crawler output for downstream ingestion."""

    source_site: str
    document_id: str
    title: str
    original_url: str
    publish_date: date | None = None
    effective_date: date | None = None
    version: str | None = None
    summary: str | None = None
    raw_data: dict[str, Any] = field(default_factory=dict)


class SiteListingIssue(StrEnum):
    RATE_LIMIT = "rate_limit"
    HTTP_ERROR = "http_error"
    NETWORK_ERROR = "network_error"
    TIMEOUT = "timeout"
    INVALID_RESPONSE = "invalid_response"
    UNAVAILABLE = "unavailable"

    @property
    def message(self) -> str:
        return _LISTING_MESSAGES[self]

    @property
    def partial_message(self) -> str:
        return f"部分列表页面未抓取（{self.message}）"


_LISTING_MESSAGES = {
    SiteListingIssue.RATE_LIMIT: "上游站点限流",
    SiteListingIssue.HTTP_ERROR: "上游站点返回错误",
    SiteListingIssue.NETWORK_ERROR: "上游站点连接失败",
    SiteListingIssue.TIMEOUT: "上游站点请求超时",
    SiteListingIssue.INVALID_RESPONSE: "上游站点列表格式异常",
    SiteListingIssue.UNAVAILABLE: "站点列表抓取失败",
}


class SiteListingError(RuntimeError):
    """A listing failed before any page could be read."""

    def __init__(
        self, issue: SiteListingIssue, *, http_status: int | None = None,
    ) -> None:
        super().__init__(issue.message)
        self.issue = issue
        self.http_status = http_status


@dataclass(frozen=True, slots=True)
class SiteListing:
    records: list[CrawledRegulationRecord]
    partial_failure: SiteListingIssue | None = None


class BaseRegulationCrawlerAdapter(ABC):
    """Base contract for all regulatory tracker crawler adapters."""

    site_code: ClassVar[str]
    site_name: ClassVar[str]

    @property
    def listing_variant(self) -> tuple[int | bool | None, ...]:
        """Runtime options that affect the upstream listing request."""
        return ()

    @abstractmethod
    async def fetch_recent_documents(self) -> SiteListing:
        """Fetch recently published documents for a site."""


class EmptyRegulationCrawlerAdapter(BaseRegulationCrawlerAdapter):
    """Task 2 skeleton adapter that intentionally returns no records."""

    async def fetch_recent_documents(self) -> SiteListing:
        return SiteListing([])
