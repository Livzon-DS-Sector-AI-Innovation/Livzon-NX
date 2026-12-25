"""Request-local timing. Never log raw URLs, SQL, parameters or response bodies."""

import hashlib
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from time import perf_counter
from typing import Literal
from uuid import uuid4

from sqlalchemy import event, pool
from sqlalchemy.engine import Engine, ExceptionContext, ExecutionContext
from starlette.types import Scope

logger = logging.getLogger(__name__)
SLOW_REQUEST_SECONDS = 1.0
SLOW_SQL_SECONDS = 0.25


@dataclass(slots=True)
class RequestTiming:
    started: float
    admitted: float | None = None
    pool_seconds: float = 0.0
    sql_seconds: float = 0.0
    sql_count: int = 0
    scope: Scope | None = None
    bulk_seconds: float = 0.0
    edits_seconds: float = 0.0
    snapshot_seconds: float = 0.0
    render_seconds: float = 0.0
    report_mode: str = "-"
    trace_id: str = ""

    def trace(self) -> str:
        if not self.trace_id:
            self.trace_id = uuid4().hex
        return self.trace_id


_current: ContextVar[RequestTiming | None] = ContextVar("request_timing", default=None)


def current_timing() -> RequestTiming | None:
    timing = _current.get()
    return timing if timing is not None and timing.scope is not None else None


@contextmanager
def report_stage(stage: Literal["edits", "snapshot", "render"]) -> Iterator[None]:
    timing = current_timing()
    if timing is None:
        yield
        return
    start = perf_counter()
    try:
        yield
    finally:
        elapsed = perf_counter() - start
        if stage == "edits":
            timing.edits_seconds += elapsed
        elif stage == "snapshot":
            timing.snapshot_seconds += elapsed
        else:
            timing.render_seconds += elapsed


@contextmanager
def measure_request(scope: Scope) -> Iterator[RequestTiming]:
    timing = RequestTiming(perf_counter(), scope=scope)
    token = _current.set(timing)
    try:
        yield timing
    finally:
        timing.scope = None
        _current.reset(token)
        end = perf_counter()
        elapsed = end - timing.started
        if elapsed >= SLOW_REQUEST_SECONDS:
            route = getattr(scope.get("route"), "path", "<unmatched>")
            admitted = end if timing.admitted is None else timing.admitted
            queued = admitted - timing.started
            logger.warning(
                "slow_request route=%s total_ms=%.1f queue_ms=%.1f "
                "trace=%s bulk_queue_ms=%.1f shared_queue_ms=%.1f "
                "report=%s edits_ms=%.1f snapshot_ms=%.1f render_ms=%.1f "
                "pool_acquire_ms=%.1f sql_ms=%.1f sql_count=%d",
                route,
                elapsed * 1000,
                queued * 1000,
                timing.trace(),
                timing.bulk_seconds * 1000,
                max(0, queued - timing.bulk_seconds) * 1000,
                timing.report_mode,
                timing.edits_seconds * 1000,
                timing.snapshot_seconds * 1000,
                timing.render_seconds * 1000,
                timing.pool_seconds * 1000,
                timing.sql_seconds * 1000,
                timing.sql_count,
            )


class TimedQueuePool(pool.AsyncAdaptedQueuePool):
    """Measure acquisition including queueing, connection creation and pre-ping."""

    def connect(self) -> pool.PoolProxiedConnection:
        started = perf_counter()
        failed = True
        try:
            connection = super().connect()
            failed = False
            return connection
        finally:
            elapsed = perf_counter() - started
            timing = _current.get()
            route = "<background>"
            if timing is not None and timing.scope is not None:
                timing.pool_seconds += elapsed
                route = getattr(timing.scope.get("route"), "path", "<unmatched>")
            if elapsed >= 0.25:
                logger.warning(
                    "slow_pool_acquire route=%s elapsed_ms=%.1f failed=%s trace=%s",
                    route,
                    elapsed * 1000,
                    failed,
                    timing.trace() if timing and timing.scope is not None else "-",
                )


def install_sql_timing(engine: Engine) -> None:
    """Sum completed cursor executions, including concurrent queries separately."""

    @event.listens_for(engine, "before_cursor_execute")
    def before(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: ExecutionContext,
        executemany: bool,
    ) -> None:
        # ExecutionContext belongs to one execution, including background SQL.
        setattr(context, "_dazah_sql_start", perf_counter())

    @event.listens_for(engine, "after_cursor_execute")
    def after(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: ExecutionContext,
        executemany: bool,
    ) -> None:
        _finish_sql(context, statement, failed=False)

    @event.listens_for(engine, "handle_error")
    def failed(error: ExceptionContext) -> None:
        if error.execution_context is not None:
            _finish_sql(error.execution_context, error.statement or "", failed=True)


def _finish_sql(context: ExecutionContext, statement: str, *, failed: bool) -> None:
    started = getattr(context, "_dazah_sql_start", None)
    if started is None:
        return
    delattr(context, "_dazah_sql_start")
    elapsed = perf_counter() - started
    timing = _current.get()
    if timing is not None and timing.scope is not None and not failed:
        timing.sql_count += 1
        timing.sql_seconds += elapsed
    if elapsed < SLOW_SQL_SECONDS:
        return

    route = "<background>"
    if timing is not None and timing.scope is not None:
        route = getattr(timing.scope.get("route"), "path", "<unmatched>")
    operation = statement[:32].lstrip().partition(" ")[0].upper()
    if operation not in {"SELECT", "INSERT", "UPDATE", "DELETE", "WITH", "CALL"}:
        operation = "OTHER"
    fingerprint = hashlib.sha256(statement.encode("utf-8", "replace")).hexdigest()[:16]
    logger.warning(
        "slow_sql route=%s op=%s fingerprint=%s elapsed_ms=%.1f failed=%s trace=%s",
        route,
        operation,
        fingerprint,
        elapsed * 1000,
        failed,
        timing.trace() if timing and timing.scope is not None else "-",
    )
