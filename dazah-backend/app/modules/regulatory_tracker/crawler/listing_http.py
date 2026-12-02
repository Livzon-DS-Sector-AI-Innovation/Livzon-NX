"""Bounded request retries for regulatory crawler pages."""

import logging
from asyncio import sleep

import httpx

from app.modules.regulatory_tracker.crawler.types import (
    SiteListingError,
    SiteListingIssue,
)

logger = logging.getLogger(__name__)
_ATTEMPTS = 3


async def fetch_page(
    client: httpx.AsyncClient,
    url: str,
    *,
    site_code: str,
) -> httpx.Response:
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            response = await client.get(url)
            response.raise_for_status()
            return response
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            issue = (
                SiteListingIssue.RATE_LIMIT
                if status == 429
                else SiteListingIssue.HTTP_ERROR
            )
            if status != 429 or attempt == _ATTEMPTS:
                raise SiteListingError(issue, http_status=status) from exc
            wait = 2**attempt
        except httpx.RequestError as exc:
            issue = (
                SiteListingIssue.TIMEOUT
                if isinstance(exc, httpx.TimeoutException)
                else SiteListingIssue.NETWORK_ERROR
            )
            if attempt == _ATTEMPTS:
                raise SiteListingError(issue) from exc
            wait = 1
        logger.warning(
            "Regulatory site %s page retry %s/%s after %ss: %s",
            site_code,
            attempt,
            _ATTEMPTS,
            wait,
            issue,
        )
        await sleep(wait)
    raise AssertionError("Crawler retry budget exhausted without an outcome")
