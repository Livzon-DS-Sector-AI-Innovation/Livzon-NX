"""Distributed admission and drain barrier shared by HTTP, jobs and schedulers.

Active entries deliberately have no TTL: a dead worker must never be mistaken
for successfully completed work. Only a verified previous host boot permits
automatic removal of abandoned registrations, never replay of business work.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import TypedDict, cast
from uuid import UUID, uuid4

from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.core.redis import redis_client

logger = logging.getLogger(__name__)
_REDIS_INTERRUPTED = (RedisConnectionError, RedisTimeoutError, TimeoutError)
_FINISH_TIMEOUT = 30
_FINISH_DIR = Path.home() / ".dazah-finished"
_check_pending = asyncio.Event()
_check_pending.set()

STATE_KEY = "dazah:maintenance:phase"
ACTIVE_KEY = "dazah:maintenance:active"
BACKGROUND_PAUSE_KEY = "dazah:maintenance:background-pause"
LONG_REQUEST_SECONDS = 120
ACTIVITY_KINDS = {"request", "job", "scheduler", "sync", "database-task", "event"}
_activity: ContextVar[str | None] = ContextVar("maintenance_activity", default=None)
_instance_id = uuid4().hex
try:
    _boot_id: str | None = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
except OSError:
    _boot_id = None

ADMIT = """
local phase = redis.call('GET', KEYS[1])
if (phase == 'draining' or (phase == 'starting' and ARGV[2] ~= 'database-task'))
  and (ARGV[3] == '' or redis.call('HEXISTS', KEYS[2], ARGV[3]) == 0) then
  return 0
end
if (ARGV[2] == 'scheduler' or ARGV[2] == 'sync')
  and redis.call('EXISTS', KEYS[3]) == 1 then
  return -1
end
redis.call('HSET', KEYS[2], ARGV[1], ARGV[4])
return 1
"""

RELEASE_PAUSE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""

# Inspect and delete in one Redis operation. No client-side snapshot can race
# an admission or completion. Never remove receipts or infer success from age.
RECOVER_BOOT = """
local previous = {}
for i = 3, #ARGV do previous[ARGV[i]] = true end
local kinds = cjson.decode(ARGV[2])
local entries = redis.call('HGETALL', KEYS[1])
local removed = 0
for i = 1, #entries, 2 do
  local ok, entry = pcall(cjson.decode, entries[i+1])
  if ok and type(entry) == 'table' and previous[entry.boot_id]
     and #entries[i] == 32 and entries[i]:match('^[0-9a-f]+$')
     and type(entry.instance) == 'string' and #entry.instance == 32
     and entry.instance:match('^[0-9a-f]+$')
     and kinds[entry.kind] and type(entry.started_at) == 'number'
     and entry.started_at > 0 and type(entry.parent) == 'string' then
    removed = removed + redis.call('HDEL', KEYS[1], entries[i])
  end
end
if ARGV[1] == '1' and redis.call('GET', KEYS[2]) == 'draining'
   and redis.call('HLEN', KEYS[1]) == 0 then
  redis.call('SET', KEYS[2], 'starting')
end
return removed
"""


async def recover_boot_activities(
    current: str, previous: list[str], gate_owned: bool
) -> int:
    """Reconcile local boot history under the single-host deployment lock."""
    if not _boot_id or current != _boot_id or UUID(current).version != 4:
        raise ValueError("host and container boot identities do not match")
    verified = {str(UUID(boot)) for boot in previous if UUID(boot).version == 4}
    verified.discard(str(UUID(current)))
    async with asyncio.timeout(3):
        return await cast(
            Awaitable[int],
            redis_client.eval(
                RECOVER_BOOT, 2, ACTIVE_KEY, STATE_KEY, int(gate_owned),
                json.dumps(dict.fromkeys(ACTIVITY_KINDS, True)), *verified,
            ),
        )


class ActivitySummary(TypedDict):
    count: int
    oldest_seconds: int | None


class ReleasePreflight(TypedDict):
    pause_owned: bool
    blocking: int
    activities: dict[str, ActivitySummary]


class MaintenanceActiveError(RuntimeError):
    """New work was refused by the release barrier."""


class BackgroundPausedError(MaintenanceActiveError):
    """New synchronization was deferred while public traffic is still open."""


def _save_finish(identifier: str) -> None:
    if not re.fullmatch("[0-9a-f]{32}", identifier):
        raise ValueError("invalid activity identifier")
    _FINISH_DIR.mkdir(mode=0o700, exist_ok=True)
    (_FINISH_DIR / identifier).touch(mode=0o600)


def _pending_finishes() -> list[str]:
    if not _FINISH_DIR.exists():
        return []
    return [
        p.name for p in _FINISH_DIR.iterdir()
        if re.fullmatch("[0-9a-f]{32}", p.name) and p.is_file()
    ]


def _forget_finishes(identifiers: list[str]) -> None:
    for identifier in identifiers:
        (_FINISH_DIR / identifier).unlink(missing_ok=True)


async def _replay_finishes() -> None:
    """Replay local completion evidence, never infer completion from age."""
    _check_pending.clear()
    try:
        pending = await asyncio.to_thread(_pending_finishes)
        for offset in range(0, len(pending), 256):
            batch = pending[offset : offset + 256]
            async with asyncio.timeout(3):
                await cast(Awaitable[int], redis_client.hdel(ACTIVE_KEY, *batch))
            await asyncio.to_thread(_forget_finishes, batch)
    except BaseException:
        _check_pending.set()
        raise


async def admit_activity(kind: str, *, reference: str | None = None) -> str:
    if _check_pending.is_set():
        await _replay_finishes()
    identifier = uuid4().hex
    parent = _activity.get() or ""
    metadata = json.dumps(
        {
            "kind": kind,
            "instance": _instance_id,
            "boot_id": _boot_id,
            "started_at": time.time(),
            "parent": parent,
            "reference": reference,
        }
    )
    try:
        async with asyncio.timeout(3):
            admitted = await cast(
                Awaitable[int],
                redis_client.eval(
                    ADMIT, 3, STATE_KEY, ACTIVE_KEY, BACKGROUND_PAUSE_KEY,
                    identifier, kind, parent, metadata,
                ),
            )
    except _REDIS_INTERRUPTED:
        # EVAL may have committed without a reply. No caller has received
        # this new identifier, so its work cannot have started.
        await finish_activity(identifier)
        raise
    if admitted == -1:
        raise BackgroundPausedError("发布准备期间暂缓同步，请稍后重试")
    if not admitted:
        raise MaintenanceActiveError("系统维护中，尚未受理本次操作")
    return identifier


async def finish_activity(identifier: str) -> None:
    """Retry only the idempotent acknowledgement, never the work itself."""
    delay = 0.25
    try:
        async with asyncio.timeout(_FINISH_TIMEOUT):
            while True:
                try:
                    async with asyncio.timeout(3):
                        await cast(
                            Awaitable[int], redis_client.hdel(ACTIVE_KEY, identifier)
                        )
                    return
                except _REDIS_INTERRUPTED:
                    if delay == 0.25:
                        logger.warning("Redis interrupted activity cleanup; retrying")
                    await asyncio.sleep(delay)
                    delay = min(delay * 2, 2.0)
    except TimeoutError:
        # A probe or worker may exit before Redis returns. Keep only the
        # idempotent acknowledgement, outside the Redis failure domain.
        await asyncio.to_thread(_save_finish, identifier)
        _check_pending.set()
        logger.error("Activity cleanup unconfirmed; queued for reconciliation")
        raise


@asynccontextmanager
async def admitted_activity(
    identifier: str, *, preserve_on_error: bool = False
) -> AsyncIterator[None]:
    """Keep uncertain resource cleanup registered until explicitly confirmed."""
    context = _activity.set(identifier)
    try:
        yield
    except asyncio.CancelledError:
        # Keep evidence of work whose outcome could not be confirmed.
        raise
    except Exception:
        if not preserve_on_error:
            await finish_activity(identifier)
        raise
    else:
        await finish_activity(identifier)
    finally:
        _activity.reset(context)


@asynccontextmanager
async def business_activity(kind: str) -> AsyncIterator[None]:
    async with admitted_activity(await admit_activity(kind)):
        yield


async def set_release_phase(phase: str) -> None:
    if phase not in {"normal", "draining", "starting"}:
        raise ValueError("invalid maintenance phase")
    async with asyncio.timeout(3):
        await redis_client.set(STATE_KEY, phase)


async def pause_background_work(token: str, lease_seconds: int) -> bool:
    async with asyncio.timeout(3):
        acquired = await redis_client.set(
            BACKGROUND_PAUSE_KEY, token, ex=lease_seconds, nx=True
        )
        return bool(acquired)


async def resume_background_work(token: str) -> bool:
    async with asyncio.timeout(3):
        removed = await cast(
            Awaitable[int],
            redis_client.eval(RELEASE_PAUSE, 1, BACKGROUND_PAUSE_KEY, token),
        )
        return removed == 1


async def release_preflight(token: str = "") -> ReleasePreflight:
    """Summarize active work without exposing identifiers or business data."""
    async with asyncio.timeout(3), redis_client.pipeline(transaction=True) as pipe:
        pipe.get(BACKGROUND_PAUSE_KEY)
        pipe.hgetall(ACTIVE_KEY)
        lease, raw_entries = await pipe.execute()
    entries: dict[str, dict[str, object]] = {}
    for identifier, value in raw_entries.items():
        try:
            decoded = json.loads(value)
        except (ValueError, TypeError):
            decoded = None
        entries[identifier] = decoded if isinstance(decoded, dict) else {}

    now = time.time()
    activities: dict[str, ActivitySummary] = {}
    blocking = 0
    for metadata in entries.values():
        kind = metadata.get("kind")
        if not isinstance(kind, str) or kind not in ACTIVITY_KINDS:
            kind = "unknown"
        started = metadata.get("started_at")
        age = None
        if (
            isinstance(started, (int, float))
            and not isinstance(started, bool)
            and 0 < started <= now
        ):
            age = int(now - started)
        summary = activities.setdefault(kind, {"count": 0, "oldest_seconds": None})
        summary["count"] += 1
        if age is not None:
            oldest = summary["oldest_seconds"]
            summary["oldest_seconds"] = age if oldest is None else max(age, oldest)

        if kind == "request" and age is not None and age < LONG_REQUEST_SECONDS:
            continue
        parent = metadata.get("parent")
        if (
            kind == "database-task"
            and isinstance(parent, str)
            and entries.get(parent, {}).get("kind") == "request"
        ):
            # The request already represents its database work during online preflight.
            continue
        blocking += 1
    return {
        "pause_owned": bool(token) and lease == token,
        "blocking": blocking,
        "activities": activities,
    }


async def active_work() -> dict[str, int]:
    async with asyncio.timeout(3):
        entries = await cast(
            Awaitable[dict[str, str]], redis_client.hgetall(ACTIVE_KEY)
        )
    counts: dict[str, int] = {}
    for value in entries.values():
        try:
            metadata = json.loads(value)
            kind = str(metadata.get("kind", "unknown"))
        except (json.JSONDecodeError, AttributeError):
            # Older records still count; malformed metadata never means idle.
            kind = value or "unknown"
        counts[kind] = counts.get(kind, 0) + 1
    return counts


async def drain_report() -> str:
    await _replay_finishes()
    return json.dumps({"active": sum((await active_work()).values())})
