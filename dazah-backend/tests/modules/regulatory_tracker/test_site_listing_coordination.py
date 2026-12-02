"""Verify shared listings, distinct downstream filters and failure recovery."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.modules.regulatory_tracker.crawler.adapters.domestic import CdeCrawlerAdapter
from app.modules.regulatory_tracker.crawler.types import (
    BaseRegulationCrawlerAdapter,
    CdeListingOptions,
    CrawledRegulationRecord,
    SiteListing,
    SiteListingError,
    SiteListingIssue,
)
from app.modules.regulatory_tracker.services import site_listing_coordination as listing
from app.modules.regulatory_tracker.services import tracker_sync_service as sync

pytest_plugins = ("tests.maintenance_fixtures",)


class Adapter(BaseRegulationCrawlerAdapter):
    def __init__(
        self,
        fetch: Callable[[], Awaitable[list[CrawledRegulationRecord]]],
        variant: tuple[int | bool, ...] = (),
        *,
        issue: SiteListingIssue | None = None,
    ) -> None:
        self.fetch = fetch
        self.variant = variant
        self.issue = issue

    @property
    def listing_variant(self) -> tuple[int | bool, ...]:
        return self.variant

    async def fetch_recent_documents(self) -> SiteListing:
        return SiteListing(await self.fetch(), self.issue)


def _record(document_id: str, date_of_publication: date) -> CrawledRegulationRecord:
    return CrawledRegulationRecord(
        source_site="ema",
        document_id=document_id,
        title="Quality guideline",
        original_url=f"https://www.ema.europa.eu/en/{document_id}",
        publish_date=date_of_publication,
        effective_date=date(2026, 7, 14),
        raw_data={"publication_time": datetime(2026, 7, 14, tzinfo=UTC)},
    )


@pytest.fixture
def listing_redis(isolated_redis, isolated_listing_transport, monkeypatch):
    monkeypatch.setattr(listing, "redis_client", isolated_redis)
    monkeypatch.setattr(listing, "_POLL_SECONDS", 0.01)
    return isolated_redis


@pytest.fixture
def peer_waiting(monkeypatch):
    waiting = asyncio.Event()
    transition = listing.lease_transition

    async def observe(*args):
        state = await transition(*args)
        if isinstance(state, str) and state.startswith("running:"):
            waiting.set()
        return state

    monkeypatch.setattr(listing, "lease_transition", observe)
    return waiting


async def _fetch(adapter: BaseRegulationCrawlerAdapter):
    return await listing.fetch_site_observation("ema", adapter, timeout_seconds=5)


@pytest.mark.asyncio
async def test_preparation_shares_listing_but_preserves_filter_windows(
    listing_redis,
    peer_waiting,
    monkeypatch,
) -> None:
    started, release = asyncio.Event(), asyncio.Event()

    async def upstream():
        started.set()
        await release.wait()
        return [_record("new", date(2026, 7, 14)), _record("old", date(2026, 7, 10))]

    fetch = AsyncMock(side_effect=upstream)
    monkeypatch.setattr(sync, "create_site_adapter", lambda _site: Adapter(fetch))
    monkeypatch.setattr(
        sync, "generate_short_summary", AsyncMock(return_value="合成摘要")
    )
    short_window = sync.TrackerSyncService(
        SimpleNamespace(bind=None),
        recent_days=2,
        reference_date=date(2026, 7, 14),
    )
    long_window = sync.TrackerSyncService(
        SimpleNamespace(bind=None),
        recent_days=7,
        reference_date=date(2026, 7, 14),
    )

    async with asyncio.timeout(3), asyncio.TaskGroup() as group:
        short = group.create_task(short_window._prepare_site("ema"))
        await started.wait()
        long = group.create_task(long_window._prepare_site("ema"))
        await peer_waiting.wait()
        release.set()

    assert short.result().error is long.result().error is None
    assert short.result().totals["checked"] == long.result().totals["checked"] == 2
    assert short.result().rejection_reasons == {"not_recent": 1}
    assert [doc["document_id"] for doc in short.result().documents] == ["new"]
    assert [doc["document_id"] for doc in long.result().documents] == ["new", "old"]
    assert short.result().documents[0] == long.result().documents[0]
    fetch.assert_awaited_once()

    key = listing._listing_key("ema", Adapter(fetch))
    assert 0 < await listing_redis.pttl(key) <= listing._RESULT_TTL_MS
    await listing_redis.pexpire(key, 1)
    async with asyncio.timeout(1):
        while await listing_redis.exists(key):
            await asyncio.sleep(0.01)
    await _fetch(Adapter(fetch))
    assert fetch.await_count == 2


@pytest.mark.asyncio
async def test_different_listing_options_keep_separate_leases(listing_redis) -> None:
    entered, release = asyncio.Event(), asyncio.Event()

    async def blocked():
        entered.set()
        await release.wait()
        return []

    first_fetch = AsyncMock(side_effect=blocked)
    other_fetch = AsyncMock(return_value=[])
    async with asyncio.timeout(3), asyncio.TaskGroup() as group:
        group.create_task(_fetch(Adapter(first_fetch, (1, True))))
        await entered.wait()
        await _fetch(Adapter(other_fetch, (2, True)))
        release.set()
    first_fetch.assert_awaited_once()
    other_fetch.assert_awaited_once()

    ranges = (
        CdeListingOptions(1, 1, True),
        CdeListingOptions(1, 2, True),
        CdeListingOptions(2, 2, True),
        CdeListingOptions(1, None, True),
        CdeListingOptions(1, 1, False),
    )
    variants = [CdeCrawlerAdapter(options) for options in ranges]
    variants.append(CdeCrawlerAdapter())
    assert len({listing._listing_key("cde", adapter) for adapter in variants}) == 6


@pytest.mark.asyncio
async def test_cancelled_listing_owner_releases_the_waiting_peer(
    listing_redis,
    peer_waiting,
) -> None:
    started = asyncio.Event()

    async def abandoned():
        started.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    replacement = AsyncMock(return_value=[])
    async with asyncio.timeout(3), asyncio.TaskGroup() as group:
        owner = group.create_task(_fetch(Adapter(abandoned)))
        await started.wait()
        peer = group.create_task(_fetch(Adapter(replacement)))
        await peer_waiting.wait()
        owner.cancel()

    assert owner.cancelled()
    assert peer.result().records == []
    replacement.assert_awaited_once()


@pytest.mark.asyncio
async def test_expired_listing_owner_cannot_overwrite_the_replacement(
    listing_redis,
) -> None:
    entered, release = asyncio.Event(), asyncio.Event()
    current = [_record("current", date(2026, 7, 14))]

    async def delayed():
        entered.set()
        await release.wait()
        return [_record("stale", date(2026, 7, 14))]

    key = listing._listing_key("ema", Adapter(delayed))
    async with asyncio.timeout(3), asyncio.TaskGroup() as group:
        earlier = group.create_task(_fetch(Adapter(delayed)))
        await entered.wait()
        await listing_redis.pexpire(key, 1)
        while await listing_redis.exists(key):
            await asyncio.sleep(0.01)
        later = await _fetch(Adapter(AsyncMock(return_value=current)))
        release.set()

    uncalled = AsyncMock()
    shared = await _fetch(Adapter(uncalled))
    assert shared.observed_at == later.observed_at > earlier.result().observed_at
    assert shared.records[0].document_id == "current"
    uncalled.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [RuntimeError, TimeoutError])
async def test_list_failures_are_shared_without_publishing_internal_details(
    listing_redis,
    failure,
    caplog,
) -> None:
    fetch = AsyncMock(side_effect=failure("synthetic private upstream diagnostics"))
    adapter = Adapter(fetch)
    public_error = (
        TimeoutError if failure is TimeoutError else SiteListingError
    )
    with pytest.raises(public_error):
        await _fetch(adapter)
    with pytest.raises(public_error):
        await _fetch(adapter)
    fetch.assert_awaited_once()
    payload = await listing_redis.get(listing._listing_key("ema", adapter))
    assert payload == ("timeout" if failure is TimeoutError else "failed:unavailable")
    assert "synthetic private upstream diagnostics" not in caplog.text


@pytest.mark.asyncio
async def test_partial_listing_and_reason_are_shared(listing_redis) -> None:
    fetch = AsyncMock(return_value=[_record("good-page", date(2026, 7, 14))])
    first = await _fetch(Adapter(fetch, issue=SiteListingIssue.RATE_LIMIT))
    second = await _fetch(Adapter(fetch))

    assert first.partial_failure is SiteListingIssue.RATE_LIMIT
    assert second.partial_failure is first.partial_failure
    assert first.observed_at == second.observed_at
    assert second.records[0].document_id == "good-page"
    fetch.assert_awaited_once()


@pytest.mark.asyncio
async def test_invalid_or_oversized_observation_keeps_the_direct_path(
    listing_redis,
    monkeypatch,
) -> None:
    record = _record("example", date(2026, 7, 14))
    fetch = AsyncMock(return_value=[record])
    adapter = Adapter(fetch)
    key = listing._listing_key("ema", adapter)
    await listing_redis.set(key, "ready:{invalid", ex=5)
    assert (await _fetch(adapter)).records == [record]

    monkeypatch.setattr(listing, "_MAX_RESULT_BYTES", 32)
    await listing_redis.delete(key)
    assert (await _fetch(adapter)).records == [record]
    assert await listing_redis.get(key) == "uncached"
    assert (await _fetch(adapter)).records == [record]
    assert fetch.await_count == 3


@pytest.mark.asyncio
async def test_waiter_does_not_start_an_uncoordinated_fetch_at_the_deadline(
    listing_redis,
) -> None:
    fetch = AsyncMock(return_value=[])
    adapter = Adapter(fetch)
    key = listing._listing_key("ema", adapter)
    await listing_redis.set(key, "running:fixture-owner", ex=30)

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await _fetch(adapter)

    assert await listing_redis.get(key) == "running:fixture-owner"
    fetch.assert_not_awaited()
