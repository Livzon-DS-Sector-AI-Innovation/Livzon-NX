"""CDE backfill must visit the requested pages and detect incomplete coverage."""

import asyncio
from datetime import date
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.modules.regulatory_tracker.crawler import cde_crawler
from app.modules.regulatory_tracker.crawler.types import (
    CdeListingOptions,
    SiteListingIssue,
)
from app.modules.regulatory_tracker.services.filter_service import filter_record


def _page(number: int, *, pages: int | None = 5) -> dict[str, Any]:
    return {"page_num": number, "records": [], "pages": pages, "success": True}


@pytest.mark.asyncio
async def test_full_backfill_walks_all_reported_pages_from_requested_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = cde_crawler.CdeDomesticGuidelineAdapter()
    monkeypatch.setattr(
        adapter,
        "_open_page_and_wait_for_first_response",
        AsyncMock(return_value=_page(1)),
    )
    next_page = AsyncMock(side_effect=[_page(number) for number in range(2, 6)])
    monkeypatch.setattr(adapter, "_click_next_page_and_capture", next_page)
    monkeypatch.setattr(cde_crawler.asyncio, "sleep", AsyncMock())

    results = await adapter.sync_pages(start_page=3, end_page=None)

    assert [result["page_num"] for result in results] == [3, 4, 5]
    assert all(result["success"] for result in results)
    assert next_page.await_count == 4


@pytest.mark.asyncio
async def test_pages_already_read_remain_available_at_listing_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = cde_crawler.CdeDomesticGuidelineAdapter()
    monkeypatch.setattr(
        adapter,
        "_open_page_and_wait_for_first_response",
        AsyncMock(return_value=_page(1)),
    )
    blocker = asyncio.Event()
    next_page = AsyncMock(side_effect=blocker.wait)
    monkeypatch.setattr(adapter, "_click_next_page_and_capture", next_page)
    monkeypatch.setattr(cde_crawler.asyncio, "sleep", AsyncMock())

    results = await adapter.sync_pages(end_page=None, timeout_seconds=0.05)

    assert [result["page_num"] for result in results] == [1, 2]
    assert results[0]["success"] is True
    assert results[1]["issue"] is SiteListingIssue.TIMEOUT
    assert results[1]["success"] is False
    next_page.assert_awaited_once()


@pytest.mark.asyncio
async def test_repeated_page_is_reported_without_importing_it_twice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = cde_crawler.CdeDomesticGuidelineAdapter()
    first = _page(1)
    monkeypatch.setattr(
        adapter,
        "_open_page_and_wait_for_first_response",
        AsyncMock(return_value=first),
    )
    next_page = AsyncMock(return_value=first)
    monkeypatch.setattr(adapter, "_click_next_page_and_capture", next_page)
    monkeypatch.setattr(cde_crawler.asyncio, "sleep", AsyncMock())

    results = await adapter.sync_pages(end_page=None)

    assert [result["page_num"] for result in results] == [1, 2]
    assert [result["success"] for result in results] == [True, False]
    next_page.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("start_page", "reported", "pages"),
    [(1, None, [1, 2]), (6, 5, [6])],
)
async def test_full_backfill_fails_without_a_confirmed_requested_range(
    monkeypatch: pytest.MonkeyPatch,
    start_page: int,
    reported: int | None,
    pages: list[int],
) -> None:
    adapter = cde_crawler.CdeDomesticGuidelineAdapter()
    monkeypatch.setattr(
        adapter,
        "_open_page_and_wait_for_first_response",
        AsyncMock(return_value=_page(1, pages=reported)),
    )
    next_page = AsyncMock()
    monkeypatch.setattr(adapter, "_click_next_page_and_capture", next_page)

    results = await adapter.sync_pages(start_page=start_page, end_page=None)

    assert [result["page_num"] for result in results] == pages
    assert results[-1]["success"] is False
    next_page.assert_not_awaited()


def test_bounded_backfill_cli_parses_resume_range() -> None:
    from scripts.backfill_regulatory import parse_options

    assert parse_options([]) == CdeListingOptions(1, 3)
    assert parse_options(["--start-page", "4", "--end-page", "7", "--headed"]) == (
        CdeListingOptions(4, 7, False)
    )
    with pytest.raises(SystemExit) as invalid:
        parse_options(["--start-page", "7", "--end-page", "4"])
    assert invalid.value.code == 2


@pytest.mark.parametrize(
    ("published", "url", "title", "outcome"),
    [
        (
            date(2020, 1, 1),
            "https://www.cde.org.cn/valid",
            "化学原料药质量",
            "accepted",
        ),
        (
            date(2026, 1, 2),
            "https://www.cde.org.cn/valid",
            "化学原料药质量",
            "not_recent",
        ),
        (None, "https://www.cde.org.cn/valid", "化学原料药质量", "not_recent"),
        (
            date(2020, 1, 1),
            "https://example.invalid/record",
            "化学原料药质量",
            "unofficial_url",
        ),
        (
            date(2020, 1, 1),
            "https://www.cde.org.cn/valid",
            "疫苗临床试验",
            "excluded_keyword:临床试验",
        ),
    ],
)
def test_historical_filter_keeps_quality_rules(
    published: date | None,
    url: str,
    title: str,
    outcome: str,
) -> None:
    record = {
        "source_site": "cde",
        "original_url": url,
        "title": title,
        "publish_date": published,
    }

    accepted, reason = filter_record(
        record, recent_days=None, reference_date=date(2026, 1, 1)
    )

    assert reason == outcome
    assert accepted is (outcome == "accepted")
