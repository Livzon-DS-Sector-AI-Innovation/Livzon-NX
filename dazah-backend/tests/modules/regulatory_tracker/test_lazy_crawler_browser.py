from unittest.mock import AsyncMock, Mock

from app.modules.regulatory_tracker.crawler import cde_crawler
from app.modules.regulatory_tracker.crawler.adapters import domestic


async def test_browser_paths_load_driver_on_demand(monkeypatch):
    from playwright import async_api

    driver = AsyncMock()
    manager = AsyncMock()
    manager.start.return_value = driver
    manager.__aenter__.return_value = driver
    factory = Mock(return_value=manager)
    monkeypatch.setattr(async_api, "async_playwright", factory)
    monkeypatch.setattr(cde_crawler, "CRAWLER_BROWSERS_PATH", "")
    adapter = cde_crawler.CdeDomesticGuidelineAdapter()
    factory.assert_not_called()
    async with adapter:
        driver.chromium.launch.assert_awaited_once()
    driver.stop.assert_awaited_once()
    context = driver.chromium.launch.return_value.new_context.return_value
    context.new_page.return_value.content.return_value = "sample"
    assert (
        await domestic._fetch_html_with_playwright("https://example.invalid")
        == "sample"
    )
    assert context.close.await_count == 2
    assert driver.chromium.launch.return_value.close.await_count == 2
