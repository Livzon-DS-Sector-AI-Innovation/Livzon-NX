"""Coordinate identical regulatory model requests across application workers."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import Enum
from typing import Literal
from uuid import uuid4

from redis.exceptions import RedisError

from app.core.redis import redis_client
from app.modules.regulatory_tracker.services.request_lease import (
    CLAIM,
    PUBLISH,
    lease_transition,
)

logger = logging.getLogger(__name__)

_MODEL_TIMEOUT_SECONDS = 120
_LEASE_MS = 130_000
_WAIT_SECONDS = 133
_POLL_SECONDS = 0.2
_RESULT_TTL_MS = 45_000
_FALLBACK_TTL_MS = 10_000
_KEY_PREFIX = "dazah:regulatory_tracker:"


class ModelOutcome(Enum):
    EMPTY = "empty"
    FALLBACK = "fallback"


ModelResult = str | ModelOutcome
ModelRequestKind = Literal["summary", "analysis"]


@dataclass(frozen=True, slots=True)
class CoordinatedResult:
    value: ModelResult | None
    executed: bool = False


async def _produce(
    key: str, owner: str, produce: Callable[[], Awaitable[ModelResult]],
) -> ModelResult:
    try:
        async with asyncio.timeout(_MODEL_TIMEOUT_SECONDS):
            result = await produce()
    except TimeoutError:
        logger.warning("Regulatory model request deadline exceeded")
        result = ModelOutcome.FALLBACK
    # Cancellation leaves the bounded lease in place. The provider may have
    # accepted the request even if this worker could no longer await its reply.
    if isinstance(result, ModelOutcome):
        value, ttl = result.value, _FALLBACK_TTL_MS
    else:
        value, ttl = f"ready:{result}", _RESULT_TTL_MS
    try:
        await lease_transition(redis_client, PUBLISH, key, owner, value, ttl)
    except (RedisError, TimeoutError) as exc:
        logger.warning(
            "Regulatory model result unavailable to peers: %s", type(exc).__name__,
        )
    return result


async def coordinate_model_request(
    kind: ModelRequestKind,
    request: bytes,
    produce: Callable[[], Awaitable[ModelResult]],
) -> CoordinatedResult:
    """Return the worker's result, a shared result, or an unconfirmed outcome."""
    key = f"{_KEY_PREFIX}{kind}:v1:{hashlib.sha256(request).hexdigest()}"
    owner = f"running:{uuid4().hex}"
    try:
        async with asyncio.timeout(_WAIT_SECONDS):
            while True:
                state = await lease_transition(
                    redis_client, CLAIM, key, owner, _LEASE_MS,
                )
                if state == "claimed":
                    break
                if isinstance(state, str) and state.startswith("ready:"):
                    return CoordinatedResult(state.removeprefix("ready:") or None)
                if state == ModelOutcome.EMPTY.value:
                    return CoordinatedResult(ModelOutcome.EMPTY)
                if state == ModelOutcome.FALLBACK.value:
                    return CoordinatedResult(ModelOutcome.FALLBACK)
                if not isinstance(state, str) or not state.startswith("running:"):
                    return CoordinatedResult(None)
                await asyncio.sleep(_POLL_SECONDS)
    except (RedisError, TimeoutError) as exc:
        logger.warning(
            "Regulatory %s coordination unavailable: %s", kind, type(exc).__name__,
        )
        return CoordinatedResult(None)
    return CoordinatedResult(await _produce(key, owner, produce), executed=True)
