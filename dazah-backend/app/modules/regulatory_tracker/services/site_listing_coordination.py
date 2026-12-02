"""Share one upstream site observation between concurrent ingestion workers."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from uuid import uuid4

from pydantic import AwareDatetime, TypeAdapter, ValidationError
from redis.exceptions import RedisError

from app.core.redis import redis_client
from app.modules.regulatory_tracker.crawler.types import (
    BaseRegulationCrawlerAdapter,
    CrawledRegulationRecord,
    SiteListingError,
    SiteListingIssue,
)
from app.modules.regulatory_tracker.services.request_lease import (
    CLAIM,
    PUBLISH,
    RELEASE,
    lease_transition,
)

logger = logging.getLogger(__name__)
_POLL_SECONDS = 0.2
_RESULT_TTL_MS = 5_000
_MAX_RESULT_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class SiteObservation:
    observed_at: AwareDatetime
    records: list[CrawledRegulationRecord]
    partial_failure: SiteListingIssue | None = None


_OBSERVATION = TypeAdapter(SiteObservation)


def _listing_key(site_code: str, adapter: BaseRegulationCrawlerAdapter) -> str:
    cls = type(adapter)
    scope = json.dumps([cls.__module__, cls.__qualname__, adapter.listing_variant])
    checksum = hashlib.sha256(scope.encode("utf-8")).hexdigest()
    return f"dazah:regulatory_tracker:listing:v2:{site_code}:{checksum}"


def _encode_date(value: object) -> str:
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError("Non-JSON value in regulatory site observation")


def _encode_observation(observation: SiteObservation) -> str:
    try:
        payload = json.dumps(
            asdict(observation),
            ensure_ascii=False,
            allow_nan=False,
            default=_encode_date,
        )
        if len(payload.encode("utf-8")) <= _MAX_RESULT_BYTES:
            return f"ready:{payload}"
    except (ValueError, TypeError, RecursionError):
        pass
    return "uncached"


async def _observe(
    site_code: str, adapter: BaseRegulationCrawlerAdapter
) -> SiteObservation:
    observed_at = datetime.now(UTC)
    try:
        listing = await adapter.fetch_recent_documents()
        return SiteObservation(observed_at, listing.records, listing.partial_failure)
    except SiteListingError as exc:
        logger.warning("Regulatory site %s listing failed: %s", site_code, exc.issue)
        raise
    except TimeoutError:
        raise
    except Exception as exc:
        logger.warning(
            "Regulatory site %s listing failed: %s", site_code, type(exc).__name__
        )
        raise SiteListingError(SiteListingIssue.UNAVAILABLE) from exc


async def _publish(site_code: str, key: str, owner: str, value: str) -> None:
    try:
        await lease_transition(redis_client, PUBLISH, key, owner, value, _RESULT_TTL_MS)
    except (RedisError, TimeoutError) as exc:
        logger.warning(
            "Regulatory site %s listing result unavailable to peers: %s",
            site_code,
            type(exc).__name__,
        )


async def _produce(
    site_code: str,
    adapter: BaseRegulationCrawlerAdapter,
    key: str,
    owner: str,
) -> SiteObservation:
    try:
        try:
            observation = await _observe(site_code, adapter)
        except (SiteListingError, TimeoutError) as exc:
            await _publish(
                site_code,
                key,
                owner,
                f"failed:{exc.issue}"
                if isinstance(exc, SiteListingError) else "timeout",
            )
            raise
        await _publish(site_code, key, owner, _encode_observation(observation))
        return observation
    except asyncio.CancelledError:
        try:
            await lease_transition(redis_client, RELEASE, key, owner)
        except (RedisError, TimeoutError) as exc:
            logger.warning(
                "Regulatory site %s listing lease could not be released: %s",
                site_code,
                type(exc).__name__,
            )
        raise


async def fetch_site_observation(
    site_code: str,
    adapter: BaseRegulationCrawlerAdapter,
    *,
    timeout_seconds: float,
) -> SiteObservation:
    """Run within the ingestion caller's site timeout, including coordination."""
    key = _listing_key(site_code, adapter)
    owner = f"running:{uuid4().hex}"
    lease_ms = int(timeout_seconds * 1000) + 5_000
    while True:
        try:
            state = await lease_transition(redis_client, CLAIM, key, owner, lease_ms)
        except (RedisError, TimeoutError) as exc:
            logger.warning(
                "Regulatory site %s listing coordination unavailable: %s",
                site_code,
                type(exc).__name__,
            )
            break
        if state == "claimed":
            return await _produce(site_code, adapter, key, owner)
        if state == "timeout":
            raise TimeoutError
        if isinstance(state, str):
            if state.startswith("failed:"):
                try:
                    issue = SiteListingIssue(state.removeprefix("failed:"))
                except ValueError:
                    break
                raise SiteListingError(issue)
            if state.startswith("running:"):
                await asyncio.sleep(_POLL_SECONDS)
                continue
            if state.startswith("ready:"):
                try:
                    return _OBSERVATION.validate_json(
                        state.removeprefix("ready:"), strict=True
                    )
                except ValidationError:
                    logger.warning(
                        "Regulatory site %s shared listing is invalid", site_code
                    )
        break
    return await _observe(site_code, adapter)
