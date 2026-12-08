"""Prepare replacement API processes before interrupting development traffic."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import sys
from asyncio.subprocess import Process
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

import uvicorn
from pydantic import TypeAdapter, ValidationError
from watchfiles import PythonFilter, awatch
from watchfiles._rust_notify import WatchfilesRustInternalError

if TYPE_CHECKING:
    from fastapi import FastAPI

logger = logging.getLogger(__name__)

_WORKER_READY = b"R"
_START_WORKER = b"S"
_IMPORT_TIMEOUT = 120
_SHUTDOWN_TIMEOUT = 30
_WATCH_RETRY_DELAY = 2

type ScheduleHistory = dict[str, dict[str, datetime]]
_SCHEDULE_HISTORY: TypeAdapter[ScheduleHistory] = TypeAdapter(ScheduleHistory)


def _save_schedule_history(path: Path, history: ScheduleHistory) -> None:
    pending = path.with_suffix(".new")
    pending.write_bytes(_SCHEDULE_HISTORY.dump_json(history))
    pending.replace(path)


class _DevelopmentServer(uvicorn.Server):
    def __init__(
        self, config: uvicorn.Config, application: FastAPI, history_path: Path
    ) -> None:
        super().__init__(config)
        self._application = application
        self._history_path = history_path

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        drain: Callable[[], Awaitable[ScheduleHistory]] | None = getattr(
            self._application.state, "dev_drain_schedulers", None
        )
        try:
            if drain is not None:
                logger.info(
                    "Development API worker %d started draining schedulers",
                    os.getpid(),
                )
                # Uvicorn closes its listeners at the start of its own shutdown.
                history = await drain()
                try:
                    await asyncio.to_thread(
                        _save_schedule_history, self._history_path, history
                    )
                except OSError as error:
                    logger.warning(
                        "Could not save development scheduler history (%s)",
                        type(error).__name__,
                    )
                logger.info(
                    "Development API worker %d finished draining schedulers",
                    os.getpid(),
                )
        finally:
            await super().shutdown(sockets)


def _run_worker(channel_fd: int, history_path: Path) -> None:
    with socket.socket(fileno=channel_fd) as channel:
        # Import the application before starting its lifespan or opening the port.
        from app.main import app

        config = uvicorn.Config(app, host="0.0.0.0", port=8000, workers=1)
        config.load()
        channel.sendall(_WORKER_READY)
        if channel.recv(1) != _START_WORKER:
            return

    try:
        history = _SCHEDULE_HISTORY.validate_json(history_path.read_bytes())
        app.state.dev_schedule_history = history
        logger.info(
            "Development API worker %d restored %d scheduler timestamps",
            os.getpid(),
            sum(len(timestamps) for timestamps in history.values()),
        )
    except FileNotFoundError:
        pass
    except (OSError, ValidationError) as error:
        logger.warning(
            "Could not restore development scheduler history (%s)",
            type(error).__name__,
        )
    _DevelopmentServer(config, app, history_path).run()


async def _stop_worker(worker: Process | None) -> None:
    if worker is None or worker.returncode is not None:
        return
    with suppress(ProcessLookupError):
        worker.send_signal(signal.SIGINT)
    try:
        await asyncio.wait_for(worker.wait(), timeout=_SHUTDOWN_TIMEOUT)
    except TimeoutError:
        logger.warning("Development API worker did not finish shutting down")
        with suppress(ProcessLookupError):
            worker.kill()
        await worker.wait()


async def _prepare_worker(history_path: Path) -> tuple[Process, socket.socket] | None:
    channel, child_channel = socket.socketpair()
    worker = None
    ready = False
    try:
        with child_channel:
            fd = child_channel.fileno()
            worker = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "app.core.dev_reload",
                str(fd),
                str(history_path),
                pass_fds=(fd,),
            )
        channel.setblocking(False)
        loop = asyncio.get_running_loop()
        async with asyncio.timeout(_IMPORT_TIMEOUT):
            ready = await loop.sock_recv(channel, 1) == _WORKER_READY
        if ready:
            logger.info("Development API worker %d finished importing", worker.pid)
            return worker, channel
        logger.warning("Development API worker exited before completing its import")
    except (OSError, TimeoutError) as error:
        logger.warning(
            "Development API worker preparation failed (%s)", type(error).__name__
        )
    finally:
        if not ready:
            channel.close()
            await _stop_worker(worker)
    return None


async def _reload_on_changes(changes: asyncio.Event, history_path: Path) -> None:
    active_worker: Process | None = None
    loop = asyncio.get_running_loop()
    try:
        while True:
            await changes.wait()
            changes.clear()
            replacement = await _prepare_worker(history_path)
            if replacement is None:
                continue
            worker, channel = replacement
            try:
                if changes.is_set():
                    # A save during import may have changed modules already loaded.
                    continue
                if active_worker is not None:
                    await _stop_worker(active_worker)
                    logger.info(
                        "Development API worker %d exited before replacement %d starts",
                        active_worker.pid,
                        worker.pid,
                    )
                await loop.sock_sendall(channel, _START_WORKER)
                active_worker = worker
            except OSError as error:
                logger.warning(
                    "Development API handover failed (%s)", type(error).__name__
                )
            finally:
                channel.close()
                if active_worker is not worker:
                    await _stop_worker(worker)
    finally:
        await _stop_worker(active_worker)


async def _watch_source(changes: asyncio.Event) -> None:
    source = Path(__file__).resolve().parents[1]
    watch_filter = PythonFilter()
    recovering = False
    while True:
        try:
            async for updates in awatch(
                source, watch_filter=watch_filter, yield_on_timeout=True
            ):
                # Reload once after recovery in case a save was missed.
                if updates or recovering:
                    changes.set()
                recovering = False
            return
        except* WatchfilesRustInternalError:
            logger.warning("Development source watcher failed and will retry")
            recovering = True
        await asyncio.sleep(_WATCH_RETRY_DELAY)


async def _serve(history_path: Path) -> None:
    supervisor = asyncio.current_task()
    assert supervisor is not None
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, supervisor.cancel)
    changes = asyncio.Event()
    changes.set()
    try:
        async with asyncio.TaskGroup() as tasks:
            watcher = tasks.create_task(_watch_source(changes))
            try:
                await _reload_on_changes(changes, history_path)
            finally:
                watcher.cancel()
    finally:
        loop.remove_signal_handler(signal.SIGTERM)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        with suppress(KeyboardInterrupt):
            _run_worker(int(sys.argv[1]), Path(sys.argv[2]))
    else:
        logging.basicConfig(level=logging.INFO)
        with (
            TemporaryDirectory(prefix="dazah-dev-reload-") as directory,
            suppress(asyncio.CancelledError, KeyboardInterrupt),
        ):
            asyncio.run(_serve(Path(directory) / "schedule.json"))
