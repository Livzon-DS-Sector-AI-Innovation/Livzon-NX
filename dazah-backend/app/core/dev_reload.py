"""Reload the development API and background workers on mounted source changes."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import sys
import time
from asyncio.subprocess import Process
from collections.abc import Awaitable, Callable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

import uvicorn
from pydantic import TypeAdapter, ValidationError
from watchfiles import DefaultFilter, PythonFilter, awatch
from watchfiles._rust_notify import WatchfilesRustInternalError

from app.core import dev_hot

if TYPE_CHECKING:
    from fastapi import FastAPI

logger = logging.getLogger(__name__)

_ADDRESS = ("0.0.0.0", 8000)
_WORKER_READY = b"R"
_START_WORKER = b"S"
_PREPARE_API = b"P"
_API_PREPARED = b"W"
_API_STOPPED = b"D"
_UPDATED = b"U"
_PENDING = b"E"
_RETRY = b"C"
_MAX_EDIT_BYTES = 64 * 1024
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

    handover_channel: socket.socket | None = None

    async def _receive_update(self, channel: socket.socket) -> bool:
        loop = asyncio.get_running_loop()
        packet = await loop.sock_recv(channel, _MAX_EDIT_BYTES + 1)
        if not packet:
            return False
        paths = {os.fsdecode(p) for p in packet.split(b"\0")}
        started = time.monotonic()
        try:
            updated = len(packet) <= _MAX_EDIT_BYTES and await dev_hot.update_batch(
                paths, application=self._application
            )
        except dev_hot.EditConflictError:
            reply = _RETRY
        except dev_hot.EditPendingError:
            reply = _PENDING
        else:
            reply = _UPDATED if updated else b"F"
        await loop.sock_sendall(channel, reply)
        logger.info("Development API processing %.3fs", time.monotonic() - started)
        return True

    async def main_loop(self) -> None:
        channel = self.handover_channel
        if channel is None:
            await super().main_loop()
            return

        async def listen() -> None:
            with suppress(ConnectionError):
                while await self._receive_update(channel):
                    pass

        # Wake on the control socket independently of Uvicorn's 100ms tick.
        async with asyncio.TaskGroup() as tasks:
            listener = tasks.create_task(listen())
            try:
                await super().main_loop()
            finally:
                listener.cancel()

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
        # The interpreter may spend seconds joining threads after ASGI shutdown.
        # On shutdown failure the supervisor must wait for actual process exit.
        if (
            self.handover_channel is not None
            and not self.lifespan.shutdown_failed
            and not self.lifespan.error_occurred
        ):
            with suppress(OSError):
                self.handover_channel.sendall(_API_STOPPED)


def _restore_history(app: FastAPI, history_path: Path) -> None:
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


async def _wait_for_handover(
    app: FastAPI, channel: socket.socket, history_path: Path
) -> None:
    loop = asyncio.get_running_loop()
    await loop.sock_sendall(channel, _API_PREPARED)
    if await loop.sock_recv(channel, 1) != _START_WORKER:
        raise RuntimeError("Development API handover cancelled")
    _restore_history(app, history_path)


def _run_worker(channel_fd: int, history_path: Path, listener: socket.socket) -> None:
    with socket.socket(fileno=channel_fd) as channel:
        # Import the application before starting its lifespan or accepting requests.
        from app.core.dev_import import accelerated_import, freeze_startup_objects

        if "app.main" in sys.modules:
            from app.main import app
        else:
            with accelerated_import(history_path.parent):
                from app.main import app
            freeze_startup_objects()

        config = uvicorn.Config(app, host=_ADDRESS[0], port=_ADDRESS[1], workers=1)
        config.load()
        channel.sendall(_WORKER_READY)
        command = channel.recv(1)
        if command == _PREPARE_API:
            channel.setblocking(False)
            app.state.dev_wait_for_handover = lambda: _wait_for_handover(
                app, channel, history_path
            )
        elif command == _START_WORKER:
            _restore_history(app, history_path)
        else:
            return
        channel.setblocking(False)
        server = _DevelopmentServer(config, app, history_path)
        server.handover_channel = channel
        server.run(sockets=[listener])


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


def _python_command() -> list[str]:
    return [sys.executable, "-B", "-m", "app.core.dev_hot"]


async def _prepare_worker(
    history_path: Path, listener: socket.socket
) -> tuple[Process, socket.socket] | None:
    # Linux development containers use message boundaries for update paths.
    channel, child_channel = socket.socketpair(
        type=getattr(socket, "SOCK_SEQPACKET", socket.SOCK_STREAM)
    )
    worker = None
    ready = False
    try:
        with child_channel:
            fd = child_channel.fileno()
            worker = await asyncio.create_subprocess_exec(
                *_python_command(),
                "app.core.dev_reload",
                str(fd),
                str(history_path),
                str(listener.fileno()),
                pass_fds=(fd, listener.fileno()),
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


async def _handover(
    current: Process, current_channel: socket.socket, replacement: socket.socket
) -> None:
    loop = asyncio.get_running_loop()
    stopping = asyncio.create_task(_stop_worker(current))
    try:
        stopped = False
        with suppress(OSError, TimeoutError):
            async with asyncio.timeout(_SHUTDOWN_TIMEOUT):
                stopped = await loop.sock_recv(current_channel, 1) == _API_STOPPED
        if not stopped:
            await stopping
        await loop.sock_sendall(replacement, _START_WORKER)
        logger.info("Development API handover complete")
    finally:
        await stopping


def _encode_edits(edits: set[str]) -> bytes:
    # Each SOCK_SEQPACKET message carries one complete save batch.
    return b"\0".join(os.fsencode(path) for path in sorted(edits))


async def _try_update(channel: socket.socket, edits: set[str]) -> bool:
    if not edits or not hasattr(socket, "SOCK_SEQPACKET"):
        return False
    if not all(path.endswith(".py") for path in edits):
        return False
    packet = _encode_edits(edits)
    if len(packet) > _MAX_EDIT_BYTES:
        return False
    loop = asyncio.get_running_loop()
    try:
        # A cold dependency graph can take longer than five seconds under
        # contention. A premature fallback would race a still-staging batch.
        async with asyncio.timeout(15):
            started = time.monotonic()
            await loop.sock_sendall(channel, packet)
            reply = await loop.sock_recv(channel, 1)
            logger.info("Development round trip %.3fs", time.monotonic() - started)
            if reply == _RETRY:
                raise dev_hot.EditConflictError
            if reply == _PENDING:
                raise dev_hot.EditPendingError
            return reply == _UPDATED
    except (OSError, TimeoutError):
        return False


async def _prepare_latest(
    changes: asyncio.Event, history_path: Path, listener: socket.socket
) -> tuple[Process, socket.socket] | None:
    # Only interrupt imports. Lifespan startup and shutdown can own resources.
    started = time.monotonic()
    preparing = asyncio.create_task(_prepare_worker(history_path, listener))

    async def cancel_obsolete() -> None:
        await changes.wait()
        preparing.cancel()

    watcher = asyncio.create_task(cancel_obsolete())
    try:
        result = await preparing
        if result:
            logger.info("Development API import took %.2fs", time.monotonic() - started)
        return result
    except asyncio.CancelledError:
        owner = asyncio.current_task()
        if owner is None or owner.cancelling() or not changes.is_set():
            raise
        return None
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


class _PollBarrier:
    """Ask the poller to check all paths after a failed incremental update."""

    def __init__(self) -> None:
        self.requested = asyncio.Event()
        self.complete = asyncio.Event()
        self.idle = asyncio.Event()
        self.idle.set()

    async def confirm(self) -> None:
        self.complete.clear()
        self.requested.set()
        await self.complete.wait()


async def _reload_on_changes(
    changes: asyncio.Event,
    history_path: Path,
    edits: set[str] | None = None,
    barrier: _PollBarrier | None = None,
) -> None:
    active: tuple[Process, socket.socket] | None = None
    require_import = True
    loop = asyncio.get_running_loop()
    # Keep the accept queue alive across worker shutdown and lifespan startup.
    listener = socket.create_server(_ADDRESS, backlog=2048)
    try:
        while True:
            await changes.wait()
            changes.clear()
            pending = edits.copy() if edits else set()
            if edits is not None:
                edits.clear()
            if active and not require_import and edits is not None:
                try:
                    if barrier is not None:
                        barrier.idle.clear()
                    try:
                        updated = await _try_update(active[1], pending)
                    finally:
                        if barrier is not None:
                            barrier.idle.set()
                    if updated:
                        continue
                    if barrier is not None and not changes.is_set():
                        await barrier.confirm()
                    if changes.is_set():
                        edits.update(pending)
                        continue
                except dev_hot.EditConflictError:
                    edits.update(pending)
                    changes.set()
                    continue
                except dev_hot.EditPendingError:
                    # Merge with any saves received during validation. Wait for
                    # the next edit instead of repeatedly importing broken code.
                    edits.update(pending)
                    continue
            # A failed or superseded import must be retried in full.
            require_import = True
            replacement = await _prepare_latest(changes, history_path, listener)
            if replacement is None:
                continue
            worker, channel = replacement
            try:
                if changes.is_set():
                    continue
                if active is None:
                    await loop.sock_sendall(channel, _START_WORKER)
                else:
                    async with asyncio.timeout(_IMPORT_TIMEOUT):
                        await loop.sock_sendall(channel, _PREPARE_API)
                        if await loop.sock_recv(channel, 1) != _API_PREPARED:
                            logger.warning("Development API preflight failed")
                            continue
                    if changes.is_set():
                        continue
                    logger.info("Development API prepared for handover")
                    await _handover(*active, channel)
                    active[1].close()
                active = replacement
                require_import = False
            except OSError as error:
                logger.warning(
                    "Development API handover failed (%s)", type(error).__name__
                )
            finally:
                if active is not replacement:
                    channel.close()
                    await _stop_worker(worker)
    finally:
        listener.close()
        if active is not None:
            active[1].close()
            await _stop_worker(active[0])


def _source_roots() -> tuple[Path, ...]:
    source = Path(__file__).resolve().parents[1]
    runtime = source.parents[1] / "dazah-agent-runtime" / "src"
    return (source, runtime) if runtime.is_dir() else (source,)


_SOURCE_FILTER = PythonFilter(extra_extensions=(".json",))
type SourceSnapshot = dict[str, tuple[int, int, int]]


def _changed_paths(before: SourceSnapshot, after: SourceSnapshot) -> set[str]:
    return {
        path
        for path in before.keys() | after.keys()
        if before.get(path) != after.get(path)
    }


def _polling_enabled() -> bool:
    return os.getenv("WATCHFILES_FORCE_POLLING", "").lower() in {"true", "1", "yes"}


def _scan_directory(directory: Path) -> tuple[list[Path], SourceSnapshot]:
    children = []
    files: SourceSnapshot = {}
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                if entry.name not in DefaultFilter.ignore_dirs:
                    children.append(Path(entry.path))
            elif entry.name.endswith(_SOURCE_FILTER.extensions):
                stat = entry.stat(follow_symlinks=False)
                files[entry.path] = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
    return children, files


def _snapshot(roots: tuple[Path, ...]) -> SourceSnapshot:
    # Overlap the high latency of stat calls across Docker Desktop mounts.
    files: SourceSnapshot = {}
    pending = list(roots)
    with ThreadPoolExecutor(max_workers=4) as pool:
        while pending:
            directories, pending = pending, []
            for children, entries in pool.map(_scan_directory, directories):
                pending.extend(children)
                files.update(entries)
    return files


class _FileIndex:
    """Use Linux O_PATH handles for polling high-latency Docker Desktop mounts."""

    def __init__(self, roots: tuple[Path, ...]) -> None:
        self.roots = roots
        self.handles: dict[str, int] = {}
        self.directories: SourceSnapshot = {}
        self.pool = ThreadPoolExecutor(max_workers=12)
        self.flags = getattr(os, "O_PATH", 0)
        self.audit: Future[tuple[list[Path], SourceSnapshot]] | None = None
        self.audit_at = 0.0
        self.audit_cursor = 0
        self.audit_folder = ""
        self.active_until = 0.0
        self.recent: dict[str, None] = {}
        self.focus: dict[str, None] = {}
        self.pending: list[Future[list[os.stat_result | None]]] = []
        self.pending_paths: list[str] = []
        self.parts: list[list[str]] = []
        self.cursor = 0
        self.latest: SourceSnapshot = {}

    def __enter__(self) -> _FileIndex:
        return self

    def __exit__(self, *args: object) -> None:
        self.pool.shutdown()
        self._reset()

    def _reset(self) -> None:
        self._drain()
        for fd in self.handles.values():
            os.close(fd)
        self.handles.clear()
        self.directories.clear()
        self.latest = {}
        self.parts.clear()
        if self.audit is not None:
            self.audit.cancel()
            self.audit = None

    def _open(self, path: str) -> int | OSError:
        try:
            return os.open(path, self.flags | getattr(os, "O_NOFOLLOW", 0))
        except OSError as error:
            return error

    def _rebuild(self) -> None:
        self._reset()
        pending = list(self.roots)
        paths: list[str] = []
        while pending:
            batch, pending = pending, []
            for directory in batch:
                path = str(directory)
                stat = directory.stat()
                self.directories[path] = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
            for children, files in self.pool.map(_scan_directory, batch):
                pending.extend(children)
                paths.extend(files)
        paths.extend(self.directories)
        self.parts = [paths[i::10] for i in range(10)]
        failure = None
        for path, result in zip(paths, self.pool.map(self._open, paths), strict=True):
            if isinstance(result, OSError):
                failure = result
            else:
                self.handles[path] = result
        if failure:
            raise failure
        self.audit_at = time.monotonic() + 1

    def _audit_next(self, dirty: set[str]) -> None:
        # A full descriptor rebuild can take seconds on a busy 9P mount.
        # Check one directory in the background. An old observation may
        # request a fresh scan, but must never replace the current snapshot.
        if self.audit is not None:
            if not self.audit.done():
                return
            audit, self.audit = self.audit, None
            folder = self.audit_folder
            children, files = audit.result()
            if files != {
                path: stamp
                for path, stamp in self.latest.items()
                if os.path.dirname(path) == folder
            } or set(map(str, children)) != {
                path for path in self.directories if os.path.dirname(path) == folder
            }:
                dirty.add(folder)
        now = time.monotonic()
        if now >= self.audit_at:
            folders = list(self.directories)
            self.audit_folder = folders[self.audit_cursor % len(folders)]
            self.audit_cursor += 1
            self.audit = self.pool.submit(_scan_directory, Path(self.audit_folder))
            self.audit_at = now + 60 / len(folders)

    @staticmethod
    def _stat(fd: int) -> os.stat_result | None:
        try:
            return os.fstat(fd)
        except FileNotFoundError:
            return None

    def _stat_group(self, paths: list[str]) -> list[os.stat_result | None]:
        return [self._stat(self.handles[path]) for path in paths]

    def prioritize(self, paths: set[str]) -> None:
        # Remember siblings as well as the files just saved. Never reset the
        # rotation through the rest of the tree, even during sustained writes.
        parents = {os.path.dirname(path) for path in paths}
        for path in self.latest:
            if os.path.dirname(path) in parents and path not in paths:
                self.recent[path] = None
        for path in paths:
            self.recent.pop(path, None)
            self.recent[path] = None
            self.focus.pop(path, None)
            self.focus[path] = None
        self.focus = dict.fromkeys(list(self.focus)[-16:])
        self.recent = dict.fromkeys(list(self.recent)[-128:])
        self.active_until = time.monotonic() + 8

    @property
    def active(self) -> bool:
        return bool(self.flags) and time.monotonic() < self.active_until

    def _refresh_folder(self, folder: str, result: SourceSnapshot) -> None:
        # Editors often save via rename. Reopen just the replaced files when
        # the directory layout is unchanged, not every file on the mount.
        directory = Path(folder)
        stat = directory.stat()
        children, files = _scan_directory(directory)
        if (
            stat.st_ino != self.directories[folder][2]
            or set(map(str, children))
            != {path for path in self.directories if os.path.dirname(path) == folder}
            or files.keys()
            != {path for path in self.latest if os.path.dirname(path) == folder}
        ):
            raise FileNotFoundError(folder)
        for path, stamp in files.items():
            if stamp != self.latest[path]:
                fd = self._open(path)
                if isinstance(fd, OSError):
                    raise fd
                os.close(self.handles[path])
                self.handles[path] = fd
        result.update(files)
        self.directories[folder] = stat.st_mtime_ns, stat.st_size, stat.st_ino

    def _drain(self) -> None:
        if self.pending:
            wait(self.pending)
            self.pending.clear()
            self.pending_paths.clear()

    def poll(self) -> SourceSnapshot:
        """Keep slow rotating reads off the recent-file path during a burst."""
        if not self.active or not self.latest:
            return self.scan(partial=True)
        paths = [p for p in self.focus if p in self.handles]
        paths.extend({os.path.dirname(p) for p in paths})
        try:
            if self.pending and all(job.done() for job in self.pending):
                # Old results are hints only. Recheck differences against
                # current handles before publishing anything to the watcher.
                stats = (s for job in self.pending for s in job.result())
                for path, stat in zip(self.pending_paths, stats, strict=True):
                    baseline = self.directories.get(path, self.latest.get(path))
                    if (
                        stat is None
                        or not stat.st_nlink
                        or (stat.st_mtime_ns, stat.st_size, stat.st_ino) != baseline
                    ):
                        paths.append(path)
                self._drain()
            if not self.pending:
                part = self.parts[self.cursor]
                self.cursor = (self.cursor + 1) % len(self.parts)
                self.pending_paths = [p for p in part if p not in self.focus]
                size = max(1, (len(self.pending_paths) + 5) // 6)
                self.pending = [
                    self.pool.submit(self._stat_group, self.pending_paths[i : i + size])
                    for i in range(0, len(self.pending_paths), size)
                ]
            return self._read_paths(list(dict.fromkeys(paths)))
        except OSError:
            return self.scan()

    def _read(self, partial: bool = False, settle: bool = False) -> SourceSnapshot:
        if partial and self.latest:
            recent = (
                [p for p in self.recent if p in self.handles] if self.active else []
            )
            parents = {os.path.dirname(p) for p in recent}
            # Recheck recent directories for atomic replacements immediately.
            # Ordinary passes keep advancing even under continuous saves.
            if not settle:
                recent.extend(self.parts[self.cursor])
                self.cursor = (self.cursor + 1) % len(self.parts)
            paths = list(dict.fromkeys([*recent, *parents]))
        else:
            paths = list(self.handles)
        return self._read_paths(paths)

    def _read_paths(self, paths: list[str]) -> SourceSnapshot:
        # Finish the outstanding stats before closing or replacing descriptors.
        # Amortize executor scheduling across adjacent handles. Collect every
        # result before mutating the index, including on a failing stat.
        size = min(24, max(1, (len(paths) + 11) // 12))
        jobs = [
            self.pool.submit(self._stat_group, paths[i : i + size])
            for i in range(0, len(paths), size)
        ]
        wait(jobs)
        stats = [stat for job in jobs for stat in job.result()]
        result = self.latest.copy()
        dirty: set[str] = set()
        for path, stat in zip(paths, stats, strict=True):
            if stat is None or not stat.st_nlink:
                if path in self.directories:
                    raise FileNotFoundError(path)
                dirty.add(os.path.dirname(path))
                continue
            stamp = stat.st_mtime_ns, stat.st_size, stat.st_ino
            if path in self.directories:
                if stamp != self.directories[path]:
                    dirty.add(path)
            else:
                result[path] = stamp
        self._audit_next(dirty)
        if dirty and self.pending:
            # A refresh can close descriptors. Retain the completed hints so
            # repeated atomic saves cannot starve an unrelated directory.
            wait(self.pending)
        for folder in dirty:
            self._refresh_folder(folder, result)
        self.latest = result
        return result

    def scan(self, partial: bool = False, settle: bool = False) -> SourceSnapshot:
        if not settle or not partial:
            self._drain()
        if self.flags:
            try:
                if not self.handles:
                    self._rebuild()
                try:
                    return self._read(partial, settle)
                except OSError:
                    # Atomic saves, moves and new directories invalidate the index.
                    self._rebuild()
                    return self._read()
            except OSError as error:
                self._reset()
                if not isinstance(error, FileNotFoundError):
                    self.flags = 0
                    logger.warning(
                        "Development polling using path scans (%s)",
                        type(error).__name__,
                    )
        return _snapshot(self.roots)


async def _watch_source(
    changes: asyncio.Event,
    edits: set[str] | None = None,
    barrier: _PollBarrier | None = None,
) -> None:
    roots = _source_roots()
    if _polling_enabled():
        delay = os.getenv("WATCHFILES_POLL_DELAY_MS", "2000")
        interval = max(0.02, int(delay) / 1000) if delay.isdecimal() else 2.0
        previous = None
        loop = asyncio.get_running_loop()
        # The single owner finishes before the index closes on cancellation.
        with _FileIndex(roots) as index, ThreadPoolExecutor(max_workers=1) as owner:

            async def scan(full: bool, settle: bool = False) -> SourceSnapshot:
                if edits is not None and not full and not settle:
                    return await loop.run_in_executor(owner, index.poll)
                return await loop.run_in_executor(
                    owner, index.scan, edits is not None and not full, settle
                )

            while True:
                # Avoid competing with the worker's two source reads over 9P.
                # A slow update must not block collection of the next batch.
                if barrier is not None and not barrier.idle.is_set():
                    with suppress(TimeoutError):
                        async with asyncio.timeout(0.25):
                            await barrier.idle.wait()
                started = time.monotonic()
                confirm = barrier is not None and barrier.requested.is_set()
                try:
                    current = await scan(confirm)
                    first = time.monotonic()
                    if (
                        edits is not None
                        and previous is not None
                        and current != previous
                    ):
                        index.prioritize(_changed_paths(previous, current))
                        # A model, service and router often arrive ~50ms apart.
                        # Use one bounded window so a burst cannot keep delaying
                        # publication, or rebuild the same mounts twice.
                        await asyncio.sleep(0.11)
                        current = await scan(confirm, settle=True)
                except OSError as error:
                    logger.warning(
                        "Development scan will retry (%s)", type(error).__name__
                    )
                else:
                    if current != previous:
                        if edits is not None and previous is not None:
                            batch = _changed_paths(previous, current)
                            index.prioritize(batch)
                            edits.update(batch)
                            logger.info(
                                "Development detected %d files, "
                                "scan %.3fs, settle %.3fs",
                                len(batch),
                                first - started,
                                time.monotonic() - first,
                            )
                        changes.set()
                        previous = current
                    if confirm and barrier is not None:
                        barrier.requested.clear()
                        barrier.complete.set()
                # Include time spent scanning in the API cadence.
                elapsed = time.monotonic() - started if edits is not None else 0.0
                cadence = interval
                if edits is not None and index.parts:
                    # Spread a full sweep across the polling interval instead
                    # of making the first edit wait for all mounted files.
                    cadence = interval / len(index.parts)
                    if index.active:
                        cadence = min(interval, 0.035)
                await asyncio.sleep(max(0.02, cadence - elapsed))

    changes.set()
    recovering = False
    while True:
        try:
            async for updates in awatch(
                *roots, watch_filter=_SOURCE_FILTER, yield_on_timeout=True
            ):
                # Reload once after recovery in case a save was missed.
                if updates or recovering:
                    if edits is not None:
                        edits.update(path for _, path in updates)
                        if recovering:
                            edits.add("")
                    changes.set()
                recovering = False
            return
        except* WatchfilesRustInternalError:
            logger.warning("Development source watcher failed and will retry")
            recovering = True
        await asyncio.sleep(_WATCH_RETRY_DELAY)


async def _settle_background(
    changes: asyncio.Event, *, quiet: float = 3.0, limit: float = 10.0
) -> None:
    # The worker poll is normally two seconds plus mounted directory I/O.
    # Bound the wait even when an editor continuously writes new versions.
    with suppress(TimeoutError):
        async with asyncio.timeout(limit):
            while True:
                changes.clear()
                async with asyncio.timeout(quiet):
                    await changes.wait()


async def _run_background(changes: asyncio.Event, module: str) -> None:
    previous_restart: float | None = None
    while True:
        changes.clear()
        worker = await asyncio.create_subprocess_exec(*_python_command(), module)
        logger.info("Started development worker %s pid=%d", module, worker.pid)
        changed = asyncio.create_task(changes.wait())
        exited = asyncio.create_task(worker.wait())
        try:
            await asyncio.wait((changed, exited), return_when=asyncio.FIRST_COMPLETED)
            if exited.done():
                # Preserve Compose restart behavior for unexpected worker exits.
                raise RuntimeError(
                    f"Development worker exited with code {exited.result()}"
                )
        finally:
            changed.cancel()
            if worker.returncode is None:
                with suppress(ProcessLookupError):
                    worker.terminate()
            # Both workers drain on SIGTERM. Never start overlapping consumers.
            await exited
        # Restart immediately on a single save. If another save interrupts
        # that fresh import, collect the burst before starting the next one.
        if previous_restart is not None and time.monotonic() - previous_restart < 10:
            await _settle_background(changes)
        previous_restart = time.monotonic()


async def _serve(history_path: Path, module: str | None = None) -> None:
    supervisor = asyncio.current_task()
    assert supervisor is not None
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, supervisor.cancel)
    changes = asyncio.Event()
    try:
        async with asyncio.TaskGroup() as tasks:
            edits: set[str] | None = set() if module is None else None
            barrier = _PollBarrier() if module is None and _polling_enabled() else None
            watcher = tasks.create_task(_watch_source(changes, edits, barrier))
            try:
                if module is None:
                    await _reload_on_changes(changes, history_path, edits, barrier)
                else:
                    await changes.wait()
                    await _run_background(changes, module)
            finally:
                watcher.cancel()
    finally:
        loop.remove_signal_handler(signal.SIGTERM)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] != "--worker":
        with (
            socket.socket(fileno=int(sys.argv[3])) as worker_listener,
            suppress(KeyboardInterrupt),
        ):
            _run_worker(int(sys.argv[1]), Path(sys.argv[2]), worker_listener)
    else:
        logging.basicConfig(level=logging.INFO)
        with (
            TemporaryDirectory(prefix="dazah-dev-reload-") as directory,
            suppress(asyncio.CancelledError, KeyboardInterrupt),
        ):
            module = sys.argv[2] if len(sys.argv) > 1 else None
            asyncio.run(_serve(Path(directory) / "schedule.json", module))
