"""Track admitted requests through ASGI completion, including dependency cleanup."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Literal, cast

from redis.exceptions import RedisError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import get_settings
from app.core.maintenance import MaintenanceActiveError, business_activity
from app.core.redis import redis_client
from app.core.request_timing import RequestTiming, measure_request

OPERATION_ID = re.compile(
    r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$"
)
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
CLAIM = """
if redis.call('HEXISTS', KEYS[1], ARGV[1]) == 1 then return 0 end
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
redis.call('PERSIST', KEYS[1])
return 1
"""
READ_START = """
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
redis.call('PERSIST', KEYS[1])
return 1
"""
COMPLETE = """
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
local writes = false
for _, value in ipairs(redis.call('HVALS', KEYS[1])) do
  local record = cjson.decode(value)
  if record.method ~= 'GET' and record.method ~= 'HEAD'
      and record.method ~= 'OPTIONS' then
    writes = true
  end
  if record.state == 'unknown' then
    redis.call('PERSIST', KEYS[1])
    return 0
  end
end
redis.call('EXPIRE', KEYS[1], writes and ARGV[3] or ARGV[4])
return 1
"""


def receipt_key(owner: str, operation_id: str) -> str:
    return f"dazah:operation:{owner}:{operation_id}"


# Only compare pending requests in memory. Never include query bytes in logs.
_BulkKey = tuple[str, bytes]
_BURST_WAIT_SECONDS = 0.25


class _BulkQueue:
    """FIFO. Only a completed cache hit may lend capacity to identical reads."""

    def __init__(self, available: int) -> None:
        self._base = max(1, min(2, available // 2))
        self._limit = max(self._base, min(6, available - 3))
        self._active = 0
        self._interactive = 0
        self._waiting: dict[asyncio.Future[None], _BulkKey] = {}

    def locked(self) -> bool:
        return self._active >= self._base

    def _release(self, hot_key: _BulkKey | None = None) -> None:
        self._active -= 1
        while self._waiting:
            waiter = next(iter(self._waiting))
            if waiter.cancelled():
                del self._waiting[waiter]
                continue
            borrow = not self._interactive and hot_key == self._waiting[waiter]
            if self._active >= (self._limit if borrow else self._base):
                break
            del self._waiting[waiter]
            self._active += 1
            waiter.set_result(None)

    @asynccontextmanager
    async def admit(
        self, key: _BulkKey | None, timing: RequestTiming
    ) -> AsyncIterator[None]:
        if key is None:
            self._interactive += 1
            try:
                yield
            finally:
                self._interactive -= 1
            return

        if self.locked():
            waiter = asyncio.get_running_loop().create_future()
            self._waiting[waiter] = key
            try:
                await waiter
            except asyncio.CancelledError:
                # Cancellation may race with the transfer of a reserved slot.
                if not waiter.cancelled():
                    self._release()
                self._waiting.pop(waiter, None)
                raise
            finally:
                timing.bulk_seconds = time.perf_counter() - timing.started
        else:
            self._active += 1
        try:
            yield
        except BaseException:
            self._release()
            raise
        else:
            # Short bursts should leave room for interactive traffic that
            # arrives just after the first reads.
            expand = (
                timing.report_mode == "hit"
                and timing.bulk_seconds >= _BURST_WAIT_SECONDS
            )
            self._release(key if expand else None)


_Lane = Literal["login", "interactive", "bulk"]


class _RequestSlots:
    """Bound priority inversions without taking extra database connections."""

    def __init__(self, capacity: int) -> None:
        # Keep the last two foreground slots in reserve on larger pools.
        # The separate allowance for audit/background SQL is never borrowed.
        self._reserve = min(2, max(0, capacity - 8))
        self._free = capacity - self._reserve
        self._borrowed = 0
        self._slow_samples = 0
        self._cooldown = 0
        self._login: deque[asyncio.Future[None]] = deque()
        self._interactive: deque[asyncio.Future[None]] = deque()
        self._bulk: deque[asyncio.Future[None]] = deque()
        self._queues = {
            "login": self._login,
            "interactive": self._interactive,
            "bulk": self._bulk,
        }
        self._login_gap = min(self._free, 12)
        self._until_login = 0
        self._bulk_gap = min(8 * capacity, 64)
        self._foreground_run = 0

    async def acquire(self, lane: _Lane) -> None:
        if self._free:
            self._free -= 1
            return
        waiter = asyncio.get_running_loop().create_future()
        queue = self._queues[lane]
        queue.append(waiter)
        try:
            await waiter
        except asyncio.CancelledError:
            if not waiter.cancelled():
                # The slot was already granted when cancellation arrived.
                self._release()
            elif waiter in queue:
                queue.remove(waiter)
            raise

    def _observe(self, timing: RequestTiming) -> None:
        # Overlap moderate DB round trips, but never fan out on pool
        # exhaustion or a stalled database. Only sample queued foreground work.
        if not self._reserve or not self._interactive:
            return
        if timing.pool_seconds >= 0.025 or timing.sql_seconds >= 0.150:
            # Drain the borrowed slots and require eight healthy completions
            # before probing again, even when the backlog never clears.
            self._cooldown = 8
            self._slow_samples = 0
            return
        if not timing.sql_count or timing.pool_seconds >= 0.015:
            self._slow_samples = 0
            if self._cooldown:
                self._cooldown = 8
            return
        if self._cooldown:
            self._cooldown -= 1
            return
        # More SQL concurrency cannot relieve CPU or external I/O pressure.
        # Exclude time spent waiting for admission from this comparison.
        elapsed = (
            time.perf_counter() - timing.admitted
            if timing.admitted is not None
            else 0.0
        )
        if (
            self._borrowed == self._reserve
            or timing.sql_seconds < 0.010 * timing.sql_count
            or timing.sql_seconds * 2 < elapsed
        ):
            self._slow_samples = 0
            return
        self._slow_samples += 1
        if self._slow_samples >= 3:
            self._slow_samples = 0
            self._borrowed += 1
            self._until_login = min(self._until_login, 5)
            self._release()

    def _release(self) -> None:
        if self._cooldown and self._borrowed:
            self._borrowed -= 1
            return
        # During contention spread costly logins across handoffs. Reports
        # still make progress even when interactive arrivals never stop.
        while self._login or self._interactive or self._bulk:
            if self._bulk and self._foreground_run >= self._bulk_gap:
                queue = self._bulk
            elif self._login and (not self._interactive or not self._until_login):
                queue = self._login
            else:
                queue = self._interactive or self._bulk
            waiter = queue.popleft()
            if waiter.cancelled():
                continue
            if queue is self._login:
                self._until_login = 5 if self._borrowed else self._login_gap
            elif queue is self._interactive and self._until_login:
                self._until_login -= 1
            if queue is self._bulk or not self._bulk:
                self._foreground_run = 0
            else:
                self._foreground_run += 1
            waiter.set_result(None)
            return
        self._until_login = self._foreground_run = 0
        self._slow_samples = 0
        self._cooldown = 0
        if self._borrowed:
            self._borrowed -= 1
        else:
            self._free += 1

    @asynccontextmanager
    async def admit(
        self, lane: _Lane, timing: RequestTiming | None = None
    ) -> AsyncIterator[None]:
        await self.acquire(lane)
        try:
            yield
            if timing is not None and lane == "interactive":
                self._observe(timing)
        finally:
            self._release()


class MaintenanceMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        journal: bool = True,
        bulk_reads: frozenset[str] = frozenset(),
    ) -> None:
        self.app = app
        self.journal = journal
        # Only the outer barrier queues requests. Reserve headroom for
        # audit, schedulers and nested sessions in the same process.
        settings = get_settings()
        capacity = settings.DATABASE_POOL_SIZE + settings.DATABASE_MAX_OVERFLOW
        available = max(1, capacity - 2)
        self._slots = _RequestSlots(available) if not journal else None
        auth = f"{settings.API_V1_PREFIX}/identity/auth"
        self._login_routes = {
            ("POST", f"{auth}/local/login"),
            ("GET", f"{auth}/callback"),
        }
        self._bulk_reads = bulk_reads
        self._bulk_slots = _BulkQueue(available)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith(("/api/v1/", "/mcp")):
            await self.app(scope, receive, send)
            return
        if self._slots is None:
            await self._dispatch(scope, receive, send)
            return
        with measure_request(scope) as timing:
            await self._admit(scope, receive, send, self._slots, timing)

    async def _admit(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
        slots: _RequestSlots,
        timing: RequestTiming,
    ) -> None:
        # Queue heavy reads before competing for shared slots or checking out
        # an identity connection. Both queues share the original admission deadline.
        async with AsyncExitStack() as admission:
            try:
                async with asyncio.timeout(12):
                    bulk = (
                        scope.get("method") == "GET"
                        and scope["path"] in self._bulk_reads
                    )
                    key = (
                        (scope["path"], scope.get("query_string", b""))
                        if bulk
                        else None
                    )
                    await admission.enter_async_context(
                        self._bulk_slots.admit(key, timing)
                    )
                    lane: _Lane = "bulk" if bulk else "interactive"
                    if (scope.get("method"), scope["path"]) in self._login_routes:
                        lane = "login"
                    await admission.enter_async_context(slots.admit(lane, timing))
            except TimeoutError:
                await JSONResponse(
                    {"message": "请求繁忙，尚未受理本次操作"},
                    status_code=503,
                    headers={"Retry-After": "5"},
                )(scope, receive, send)
                return
            timing.admitted = time.perf_counter()
            await self._dispatch(scope, receive, send)

    async def _dispatch(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope["path"]
        request = Request(scope, receive)
        operation_id = request.headers.get("X-Dazah-Operation-ID")
        owner = str(scope.get("state", {}).get("audit_user_id") or "")
        write = request.method in WRITE_METHODS
        key: str | None = None
        field = ""
        receipt: dict[str, str | int | float] = {}
        downstream_receive: Receive = receive
        # Reads called through Server Actions also use POST in the browser.
        read = request.method in {"GET", "HEAD", "OPTIONS"}
        if self.journal and (write or read) and operation_id and owner:
            if not OPERATION_ID.fullmatch(operation_id):
                await JSONResponse({"message": "操作编号无效"}, status_code=422)(
                    scope, receive, send
                )
                return
            # No inputs, tokens or response bodies are retained. JSON requests
            # include a digest; other bodies are never buffered by this layer.
            body_hash = "unbuffered"
            if "application/json" in request.headers.get("content-type", ""):
                try:
                    size = int(request.headers.get("content-length", "0"))
                except ValueError:
                    size = 0
                if 0 < size <= 2 * 1024 * 1024:
                    body = await request.body()
                    body_hash = hashlib.sha256(body).hexdigest()
                    delivered = False

                    async def replay_receive() -> Message:
                        nonlocal delivered
                        if not delivered:
                            delivered = True
                            return {
                                "type": "http.request",
                                "body": body,
                                "more_body": False,
                            }
                        return await receive()

                    downstream_receive = replay_receive
                else:
                    downstream_receive = receive
            else:
                downstream_receive = receive
            # One Server Action may contain multiple distinct backend writes.
            # Each gets its own receipt within the same user-operation group.
            field = hashlib.sha256(
                (
                    f"{request.method}:{path}:"
                    f"{scope.get('query_string', b'').hex()}:{body_hash}"
                ).encode()
            ).hexdigest()
            key = receipt_key(owner, operation_id)
            receipt = {
                "method": request.method,
                "path": path,
                "state": "unknown",
                "updated_at": time.time(),
            }
        else:
            downstream_receive = receive

        status = 0

        async def observe_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            async with business_activity("request"):
                if key:
                    async with asyncio.timeout(3):
                        claimed = await cast(
                            Awaitable[int],
                            redis_client.eval(
                                CLAIM if write else READ_START,
                                1,
                                key,
                                field,
                                json.dumps(receipt),
                            ),
                        )
                    if not claimed:
                        await JSONResponse(
                            {
                                "message": "本次操作已受理，请先查询操作结果，"
                                "勿重复提交",
                                "operation_id": operation_id,
                            },
                            status_code=409,
                        )(scope, receive, send)
                        return
                await self.app(scope, downstream_receive, observe_send)
                if key:
                    receipt.update(
                        state="completed"
                        if 200 <= status < 300
                        else "rejected"
                        if 400 <= status < 500
                        else "unknown",
                        http_status=status,
                        updated_at=time.time(),
                    )
                    async with asyncio.timeout(3):
                        # Atomically retain pending siblings when another write
                        # joins this Server Action while completion is recorded.
                        await cast(
                            Awaitable[int],
                            redis_client.eval(
                                COMPLETE,
                                1,
                                key,
                                field,
                                json.dumps(receipt),
                                7 * 24 * 3600,
                                300,
                            ),
                        )
        except MaintenanceActiveError:
            await JSONResponse(
                {"message": "系统维护中，尚未受理本次操作"},
                status_code=503,
                headers={"X-Dazah-Maintenance": "1", "Retry-After": "15"},
            )(scope, receive, send)
        except (RedisError, TimeoutError):
            if status:
                raise
            await JSONResponse(
                {"message": "操作保护服务暂不可用，本次操作未受理"}, status_code=503
            )(scope, receive, send)
