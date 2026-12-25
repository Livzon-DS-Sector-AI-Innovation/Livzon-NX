"""One optional child per API lifespan. Never fall back to duplicate local listeners."""

import asyncio
import json
import logging
import sys
from typing import Any

logger = logging.getLogger(__name__)


class FeishuWorker:
    def __init__(self) -> None:
        self._process: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._pending: asyncio.subprocess.Process | None = None
        self._monitor: asyncio.Task[None] | None = None
        self._closed = asyncio.Event()

    async def _spawn(self) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.shared.feishu_worker",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=4 * 1024 * 1024,
        )

    async def start(self) -> None:
        self._process = await self._spawn()
        self._monitor = asyncio.create_task(self._supervise())

    async def _supervise(self) -> None:
        while True:
            if self._process is not None:
                await self._process.wait()
                self._process = None
                self._pending = None
            if self._closed.is_set():
                return
            logger.warning("Feishu worker unavailable, retrying in 5 seconds")
            try:
                await asyncio.wait_for(self._closed.wait(), timeout=5)
                return
            except TimeoutError:
                pass
            try:
                self._process = await self._spawn()
            except OSError:
                logger.error("Feishu worker spawn failed")

    async def call(self, command: str) -> dict[str, Any]:
        # A cancelled HTTP request must not restart listeners or leave a stale
        # reply for another caller. Drain it under the same lock before writing.
        async with asyncio.timeout(120), self._lock:
            process = self._process
            if (
                self._closed.is_set()
                or process is None
                or process.returncode is not None
            ):
                raise RuntimeError("Feishu worker unavailable")
            assert process.stdin is not None and process.stdout is not None
            if process.stdin.is_closing():
                raise RuntimeError("Feishu worker stopping")
            try:
                if self._pending is process:
                    if not await process.stdout.readline():
                        raise RuntimeError("Feishu worker disconnected")
                process.stdin.write(json.dumps(command).encode() + b"\n")
                self._pending = process
                await process.stdin.drain()
                line = await process.stdout.readline()
                self._pending = None
                if not line:
                    raise RuntimeError("Feishu worker disconnected")
                reply = json.loads(line)
            except asyncio.CancelledError:
                raise
            except Exception:
                process.stdin.close()
                raise
            if not isinstance(reply, dict) or "error" in reply:
                raise RuntimeError("Feishu worker command failed")
            return reply

    async def close(self) -> None:
        self._closed.set()
        if self._monitor is None:
            return
        # A spawn already in progress must finish before we close its input.
        while not self._monitor.done():
            process = self._process
            if process is None:
                await asyncio.wait({self._monitor}, timeout=0.05)
                continue
            assert process.stdin is not None
            process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), timeout=30)
            except TimeoutError:
                logger.error("Feishu worker shutdown timed out")
                process.kill()
                await process.wait()
            break
        await self._monitor


worker: FeishuWorker | None = None
