"""Regression coverage for upstream listing failures and incomplete results."""

from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.modules.regulatory_tracker.crawler import listing_http
from app.modules.regulatory_tracker.crawler.adapters import domestic, international
from app.modules.regulatory_tracker.crawler.cde_crawler import (
    CdeDomesticGuidelineAdapter,
)
from app.modules.regulatory_tracker.crawler.types import (
    SiteListing,
    SiteListingError,
    SiteListingIssue,
)
from app.modules.regulatory_tracker.services.tracker_sync_service import (
    TrackerSyncService,
)


@pytest.fixture
def http_fixture(monkeypatch):
    async_client = httpx.AsyncClient
    waits = AsyncMock()
    monkeypatch.setattr(listing_http, "sleep", waits)

    def serve(handler: Callable[[httpx.Request], httpx.Response]) -> None:
        def client(**_kwargs):
            return async_client(transport=httpx.MockTransport(handler))

        monkeypatch.setattr(international, "_http_client", client)
        monkeypatch.setattr(domestic, "httpx", SimpleNamespace(AsyncClient=client))

    return serve, waits


@pytest.mark.asyncio
async def test_exhausted_ema_rate_limit_is_a_site_error(http_fixture) -> None:
    serve, waits = http_fixture
    requests: list[httpx.Request] = []

    def limited(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(429)

    serve(limited)

    batch = await TrackerSyncService(SimpleNamespace(bind=None))._prepare_site("ema")

    assert batch.error == "上游站点限流"
    assert batch.totals["checked"] == 0
    assert len(requests) == 3
    assert [call.args[0] for call in waits.await_args_list] == [2, 4]


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{}, {"data": None}, {"data": [None]}])
async def test_invalid_json_collection_is_a_site_error(http_fixture, payload) -> None:
    serve, waits = http_fixture
    serve(lambda _request: httpx.Response(200, json=payload))

    with pytest.raises(SiteListingError) as error:
        await international.EmaCrawlerAdapter().fetch_recent_documents()

    assert error.value.issue is SiteListingIssue.INVALID_RESPONSE
    waits.assert_not_awaited()


@pytest.mark.asyncio
async def test_valid_empty_listing_after_retry_completes(http_fixture) -> None:
    serve, waits = http_fixture
    responses = iter([httpx.Response(429), httpx.Response(200, json={"data": []})])
    serve(lambda _request: next(responses))

    assert (
        await international.EmaCrawlerAdapter().fetch_recent_documents()
        == SiteListing([])
    )
    waits.assert_awaited_once_with(2)


@pytest.mark.asyncio
async def test_fda_without_guidance_table_is_a_format_error(http_fixture) -> None:
    serve, waits = http_fixture
    serve(lambda _request: httpx.Response(200, text="<html>Unexpected page</html>"))

    with pytest.raises(SiteListingError) as error:
        await international.FdaCrawlerAdapter().fetch_recent_documents()

    assert error.value.issue is SiteListingIssue.INVALID_RESPONSE
    waits.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("pages", [1, 2])
async def test_domestic_listing_retains_good_page_and_optional_detail_fallback(
    http_fixture,
    monkeypatch,
    pages: int,
) -> None:
    serve, waits = http_fixture
    requests: list[str] = []
    adapter = domestic.MoaCrawlerAdapter(max_pages=pages)

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path == "/zwfw/":
            return httpx.Response(
                200,
                text=(
                    '<html><a href="./202604/t20260428_6483711.htm">'
                    "兽药质量公告2026-04-28</a></html>"
                ),
            )
        return httpx.Response(503)

    serve(respond)
    monkeypatch.setattr(domestic, "asyncio", SimpleNamespace(sleep=AsyncMock()))
    result = await adapter.fetch_recent_documents()

    expected_issue = SiteListingIssue.HTTP_ERROR if pages == 2 else None
    assert result.partial_failure is expected_issue
    assert [entry.document_id for entry in result.records] == ["moa:6483711"]
    expected = ["/zwfw/"]
    if pages == 2:
        expected.append("/zwfw/index_1.htm")
    assert requests == [*expected, "/zwfw/202604/t20260428_6483711.htm"]
    waits.assert_not_awaited()


@pytest.mark.asyncio
async def test_domestic_listing_with_no_successful_page_fails(http_fixture) -> None:
    serve, waits = http_fixture
    serve(lambda _request: httpx.Response(503))

    with pytest.raises(SiteListingError) as error:
        await domestic.MoaCrawlerAdapter(max_pages=2).fetch_recent_documents()

    assert error.value.issue is SiteListingIssue.HTTP_ERROR
    waits.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("successful_page", [False, True])
async def test_cde_distinguishes_failed_page_from_empty_page(
    monkeypatch, successful_page: bool,
) -> None:
    browser = AsyncMock()
    pages = [{"success": False, "records": []}]
    if successful_page:
        pages.insert(0, {"success": True, "records": []})
    browser.__aenter__.return_value.sync_pages.return_value = pages
    monkeypatch.setattr(
        domestic, "CdeDomesticGuidelineAdapter", lambda **_kwargs: browser,
    )
    adapter = domestic.CdeCrawlerAdapter()
    if successful_page:
        assert await adapter.fetch_recent_documents() == SiteListing(
            [], SiteListingIssue.UNAVAILABLE,
        )
    else:
        with pytest.raises(SiteListingError) as error:
            await adapter.fetch_recent_documents()
        assert error.value.issue is SiteListingIssue.UNAVAILABLE


@pytest.mark.asyncio
async def test_cde_does_not_request_pages_beyond_reported_count(monkeypatch) -> None:
    adapter = CdeDomesticGuidelineAdapter()
    initial = {"success": True, "page_num": 1, "pages": 1, "records": []}
    monkeypatch.setattr(
        adapter,
        "_open_page_and_wait_for_first_response",
        AsyncMock(return_value=initial),
    )
    next_page = AsyncMock()
    monkeypatch.setattr(adapter, "_click_next_page_and_capture", next_page)

    assert await adapter.sync_pages(start_page=1, end_page=3) == [
        {**initial, "error": None}
    ]
    next_page.assert_not_awaited()
