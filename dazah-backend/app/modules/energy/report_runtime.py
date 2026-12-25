"""Isolate data-only workbook reads. The parent retains authorization and all SQL."""

import asyncio
import logging
import multiprocessing
import os
import sys
from concurrent.futures import ProcessPoolExecutor

from app.core.request_timing import current_timing
from app.modules.energy.ledger_numbers import (
    NumberSnapshot,
    _build_snapshot,
    _cached_snapshot,
    _read_snapshot,
)
from app.modules.energy.ledger_schemas import EnergyApiResponse, WorkbookReport
from app.modules.energy.ledger_workbook import (
    EnergyWorkbookService,
    SnapshotIncompleteError,
)
from app.modules.energy.ledger_workbook_edits import WorkbookEdits

logger = logging.getLogger(__name__)
_IDLE_SECONDS = 60
_MAX_BYTES = 8 * 1024 * 1024
_MAX_SHEETS = 24
_PROCESS_THRESHOLD = 64 * 1024
_Key = tuple[int, int, str, NumberSnapshot]


def _ready() -> int:
    return os.getpid()


def _observe_startup(future: asyncio.Future[int]) -> None:
    # A process may fail during startup without another request awaiting it.
    if not future.cancelled():
        future.exception()


def render_snapshot(key: _Key, *, retain: bool = True) -> bytes | None:
    """Run the regular formula engine with no database or user session."""
    year, month, dataset, rows = key
    workbook = EnergyWorkbookService(None)
    read = _read_snapshot if retain else _build_snapshot
    workbook.number_months[year, month] = read(year, month, rows)
    edits = WorkbookEdits(workbook, year, month)
    try:
        report = asyncio.run(edits.report(dataset))
    except SnapshotIncompleteError:
        return None
    return EnergyApiResponse[WorkbookReport](data=report).model_dump_json().encode()


class ReportRuntime:
    """One worker and a bounded set of immutable replies for one input snapshot."""

    def __init__(self) -> None:
        self._pool: ProcessPoolExecutor | None = None
        self._ready: asyncio.Future[int] | None = None
        self._timer: asyncio.TimerHandle | None = None
        self._last_hit: float | None = None
        self._snapshot: tuple[int, int, NumberSnapshot] | None = None
        self._replies: dict[str, bytes | None] = {}
        self._bytes = 0
        self._pending: dict[_Key, asyncio.Task[bytes | None]] = {}
        self._closed = False

    def _release_worker(self) -> None:
        _cached_snapshot.cache_clear()
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None
            self._ready = None

    def _expire(self) -> None:
        self._release_worker()
        self._timer = None
        self._last_hit = None
        self._snapshot = None
        self._replies.clear()
        self._bytes = 0

    def _on_idle(self) -> None:
        # Repeated reads of the same snapshot need only the bounded reply.
        # Do not restart a worker just because its idle timeout has elapsed.
        loop = asyncio.get_running_loop()
        if self._last_hit is not None:
            deadline = self._last_hit + _IDLE_SECONDS
            if deadline > loop.time():
                self._release_worker()
                self._timer = loop.call_at(deadline, self._on_idle)
                return
        self._expire()

    def _schedule_expiry(self) -> None:
        if self._timer:
            self._timer.cancel()
        if not self._pending and not self._closed:
            self._timer = asyncio.get_running_loop().call_later(
                _IDLE_SECONDS, self._on_idle
            )

    async def close(self) -> None:
        self._closed = True
        if self._timer:
            self._timer.cancel()
        await asyncio.gather(*self._pending.values(), return_exceptions=True)
        pool, self._pool = self._pool, None
        self._ready = None
        self._expire()
        if pool:
            await asyncio.to_thread(pool.shutdown, cancel_futures=True)

    async def render(
        self, year: int, month: int, dataset: str, rows: NumberSnapshot
    ) -> bytes | None:
        if self._closed or not rows:
            return None
        timing = current_timing()
        key = year, month, dataset, rows
        if self._snapshot == (year, month, rows) and dataset in self._replies:
            # A hit does not keep an otherwise idle worker resident.
            self._last_hit = asyncio.get_running_loop().time()
            result = self._replies[dataset]
            if timing is not None and result is not None:
                timing.report_mode = "hit"
            return result
        task = self._pending.get(key)
        if timing is not None:
            timing.report_mode = "compute" if task is None else "join"
        if task is None:
            if self._timer:
                self._timer.cancel()
            task = asyncio.create_task(self._compute(key))
            self._pending[key] = task
        return await asyncio.shield(task)

    async def _compute(self, key: _Key) -> bytes | None:
        try:
            loop = asyncio.get_running_loop()
            year, month, dataset, rows = key
            size = sum(sys.getsizeof(data) for _, data in rows)
            if size >= _PROCESS_THRESHOLD and self._pool is None:
                self._pool = ProcessPoolExecutor(
                    max_workers=1, mp_context=multiprocessing.get_context("spawn")
                )
                self._ready = loop.run_in_executor(self._pool, _ready)
                self._ready.add_done_callback(_observe_startup)
            if self._pool and self._ready and self._ready.done():
                self._ready.result()
                result = await loop.run_in_executor(self._pool, render_snapshot, key)
            elif self._pool:
                # The worker will keep its own parsed month once ready.
                result = await asyncio.to_thread(render_snapshot, key, retain=False)
            else:
                result = await asyncio.to_thread(render_snapshot, key)
            snapshot = year, month, rows
            cost = sys.getsizeof(result)
            if size + cost <= _MAX_BYTES:
                if (
                    self._snapshot != snapshot
                    or len(self._replies) >= _MAX_SHEETS
                    or self._bytes + cost > _MAX_BYTES
                ):
                    self._replies.clear()
                    self._snapshot = snapshot
                    self._bytes = size
                self._replies[dataset] = result
                self._bytes += cost
            return result
        except Exception as exc:
            # Let the original service reproduce and map any domain error locally.
            logger.warning("Workbook fast path unavailable (%s)", type(exc).__name__)
            self._expire()
            return None
        finally:
            self._pending.pop(key, None)
            self._schedule_expiry()
