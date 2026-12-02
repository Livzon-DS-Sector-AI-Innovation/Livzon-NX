"""飞书附件字节两级缓存（内存 LRU + 磁盘持久化）。

质量模块附件代理下载共用此缓存，避免同一附件反复回源飞书
（每次回源至少 2 次飞书 HTTP：get_record + 下载字节）。

特性：
- 内存 LRU 快速命中 + 磁盘持久化（进程重启后冷数据仍在）；
- TTL 过期自动失效（与飞书临时链接时效对齐，附件更新后自然失效）；
- 缓存键 = 实体 + 记录 + 附件三元组，保留附件归属校验的安全边界；
- 并发穿透控制：同一缓存键同时只有一次回源（per-key asyncio.Lock）；
- 降级：缓存读写异常只记日志返回 None，调用方走原链路，不影响可用性。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import tempfile
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from weakref import WeakValueDictionary

from app.core.config import get_settings

logger = logging.getLogger(__name__)

Fetcher = Callable[[], Awaitable[tuple[bytes, str, str] | None]]

# 磁盘超过上限后清理的触发间隔（避免每次写入都全量扫描）
_DISK_EVICT_EVERY = 20
# 清理到上限的 80%，减少频繁触发
_DISK_EVICT_TARGET_RATIO = 0.8
_DISK_RETRY_SECONDS = 60


class AttachmentCacheDiskError(OSError):
    """后台任务无法将附件预热到磁盘。"""


@dataclass(slots=True)
class _MemoryEntry:
    content: bytes
    content_type: str
    filename: str
    expires_at: float  # wall-clock，与磁盘 st_mtime 语义一致


class AttachmentCache:
    """飞书附件字节缓存。仅用于协程上下文（per-key asyncio.Lock）。"""

    def __init__(
        self,
        *,
        enabled: bool,
        cache_dir: str,
        max_memory_mb: int,
        max_disk_mb: int,
        ttl_seconds: int,
    ) -> None:
        self._enabled = enabled
        self._cache_dir = Path(cache_dir)
        self._max_memory_bytes = max_memory_mb * 1024 * 1024
        self._max_disk_bytes = max_disk_mb * 1024 * 1024
        self._ttl_seconds = ttl_seconds
        self._memory: OrderedDict[str, _MemoryEntry] = OrderedDict()
        self._memory_bytes = 0
        # 请求与等待者持有强引用，完成后无需为历史附件保留锁。
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self._disk_retry_at = 0.0
        self._disk_writes_since_evict = 0
        self._hits = 0
        self._misses = 0

    @property
    def enabled(self) -> bool:
        return self._enabled

    @staticmethod
    def _cache_key(
        entity_code: str,
        record_id: str,
        file_token: str,
        key_suffix: str = "",
    ) -> str:
        # 三元组隔离：缓存命中前提是该附件确实属于该记录
        # key_suffix 用于区分同一附件的派生内容（如缩略图尺寸），默认空 = 原图
        return f"{entity_code}\x1f{record_id}\x1f{file_token}\x1f{key_suffix}"

    def _disk_path(self, cache_key: str) -> Path:
        digest = hashlib.sha1(cache_key.encode("utf-8")).hexdigest()
        return self._cache_dir / digest[:2] / digest

    def _meta_path(self, cache_key: str) -> Path:
        return self._disk_path(cache_key).with_suffix(".meta")

    @staticmethod
    def _is_expired(expires_at: float) -> bool:
        return expires_at < time.time()

    # ---- 内存层 ----

    def _memory_get(self, cache_key: str) -> _MemoryEntry | None:
        entry = self._memory.get(cache_key)
        if entry is None:
            return None
        if self._is_expired(entry.expires_at):
            self._memory_pop(cache_key)
            return None
        self._memory.move_to_end(cache_key)
        return entry

    def _memory_pop(self, cache_key: str) -> None:
        entry = self._memory.pop(cache_key, None)
        if entry is not None:
            self._memory_bytes -= len(entry.content)

    def _memory_put(self, cache_key: str, entry: _MemoryEntry) -> None:
        if len(entry.content) > self._max_memory_bytes:
            self._memory_pop(cache_key)
            return
        old = self._memory.get(cache_key)
        if old is not None:
            self._memory_bytes -= len(old.content)
        self._memory[cache_key] = entry
        self._memory_bytes += len(entry.content)
        while self._memory_bytes > self._max_memory_bytes and self._memory:
            self._memory_pop(next(iter(self._memory)))

    # ---- 磁盘层 ----

    def _disk_failed(self, exc: OSError) -> None:
        now = time.monotonic()
        if now >= self._disk_retry_at:
            logger.warning("飞书附件磁盘缓存暂不可用: %s", type(exc).__name__)
            self._disk_retry_at = now + _DISK_RETRY_SECONDS

    def _probe_disk(self) -> None:
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=self._cache_dir) as probe:
            probe.write(b"1")

    async def prepare_disk(self) -> bool:
        """预热前确认磁盘层可写，避免为不可用的磁盘下载附件。"""
        if not self._enabled or time.monotonic() < self._disk_retry_at:
            return False
        try:
            await asyncio.to_thread(self._probe_disk)
        except OSError as exc:
            self._disk_failed(exc)
            return False
        return True

    async def _disk_read(
        self,
        cache_key: str,
        max_bytes: int | None,
    ) -> tuple[bytes, str, str] | None:
        path = self._disk_path(cache_key)
        meta_path = self._meta_path(cache_key)
        try:
            if not await asyncio.to_thread(path.exists):
                return None
            stat = await asyncio.to_thread(path.stat)
            if stat.st_mtime + self._ttl_seconds < time.time():
                await asyncio.to_thread(path.unlink, missing_ok=True)
                await asyncio.to_thread(meta_path.unlink, missing_ok=True)
                return None
            if max_bytes is not None and stat.st_size > max_bytes:
                return None
            meta = await asyncio.to_thread(self._read_meta, meta_path)
            if meta is None:
                await asyncio.to_thread(path.unlink, missing_ok=True)
                await asyncio.to_thread(meta_path.unlink, missing_ok=True)
                return None
            content = await asyncio.to_thread(path.read_bytes)
            return content, meta["content_type"], meta["filename"]
        except FileNotFoundError:
            return None  # 其他请求可能刚清理了过期文件
        except OSError as exc:
            self._disk_failed(exc)
            return None

    async def _disk_write(
        self,
        cache_key: str,
        content: bytes,
        content_type: str,
        filename: str,
    ) -> None:
        path = self._disk_path(cache_key)
        await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
        meta = {"content_type": content_type, "filename": filename}
        await asyncio.to_thread(path.write_bytes, content)
        await asyncio.to_thread(self._write_meta, self._meta_path(cache_key), meta)

    async def _evict_disk(self) -> None:
        """磁盘总量超限时按 mtime 从最旧开始清理（低频触发，不阻塞写入）。"""
        if not await asyncio.to_thread(self._cache_dir.exists):
            return
        files = [
            p
            for p in await asyncio.to_thread(lambda: list(self._cache_dir.rglob("*")))
            if await asyncio.to_thread(p.is_file) and p.suffix != ".meta"
        ]
        if not files:
            return
        sizes = await asyncio.to_thread(lambda: {p: p.stat().st_size for p in files})
        total = sum(sizes.values())
        if total <= self._max_disk_bytes:
            return
        target = self._max_disk_bytes * _DISK_EVICT_TARGET_RATIO
        for p in sorted(files, key=lambda p: sizes[p]):
            if total <= target:
                break
            meta = p.with_suffix(".meta")
            await asyncio.to_thread(p.unlink, missing_ok=True)
            await asyncio.to_thread(meta.unlink, missing_ok=True)
            total -= sizes[p]

    @staticmethod
    def _read_meta(meta_path: Path) -> dict[str, str] | None:
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("content_type"):
                return data
            return None
        except (OSError, ValueError):
            return None

    @staticmethod
    def _write_meta(meta_path: Path, meta: dict[str, str]) -> None:
        meta_path.write_text(json.dumps(meta), encoding="utf-8")

    # ---- 对外接口 ----

    async def get(
        self,
        entity_code: str,
        record_id: str,
        file_token: str,
        key_suffix: str = "",
        *,
        disk_only: bool = False,
        max_disk_read_bytes: int | None = None,
    ) -> tuple[bytes, str, str] | None:
        """返回 (content, content_type, filename) 或 None（未命中/过期/异常）。"""
        if not self._enabled:
            return None
        cache_key = self._cache_key(entity_code, record_id, file_token, key_suffix)
        entry = None if disk_only else self._memory_get(cache_key)
        if entry is not None:
            self._hits += 1
            return entry.content, entry.content_type, entry.filename
        disk = None
        if time.monotonic() >= self._disk_retry_at:
            disk = await self._disk_read(cache_key, max_disk_read_bytes)
        if disk is not None:
            content, content_type, filename = disk
            if not disk_only:
                self._memory_put(
                    cache_key,
                    _MemoryEntry(
                        content, content_type, filename, time.time() + self._ttl_seconds
                    ),
                )
            self._hits += 1
            return disk
        self._misses += 1
        return None

    async def set(
        self,
        entity_code: str,
        record_id: str,
        file_token: str,
        content: bytes,
        content_type: str,
        filename: str,
        key_suffix: str = "",
        *,
        disk_only: bool = False,
    ) -> None:
        if not self._enabled or not content:
            return
        cache_key = self._cache_key(entity_code, record_id, file_token, key_suffix)
        if not disk_only:
            self._memory_put(
                cache_key,
                _MemoryEntry(
                    content, content_type, filename, time.time() + self._ttl_seconds
                ),
            )
        if time.monotonic() < self._disk_retry_at:
            if disk_only:
                raise AttachmentCacheDiskError("飞书附件磁盘缓存暂不可用")
            return
        try:
            await self._disk_write(cache_key, content, content_type, filename)
            self._disk_writes_since_evict += 1
            if self._disk_writes_since_evict >= _DISK_EVICT_EVERY:
                self._disk_writes_since_evict = 0
                await self._evict_disk()
        except OSError as exc:
            self._disk_failed(exc)
            if disk_only:
                raise AttachmentCacheDiskError("飞书附件磁盘缓存写入失败") from exc

    async def get_or_fetch(
        self,
        entity_code: str,
        record_id: str,
        file_token: str,
        fetcher: Fetcher,
        key_suffix: str = "",
        *,
        disk_only: bool = False,
        max_disk_read_bytes: int | None = None,
    ) -> tuple[bytes, str, str] | None:
        """未命中时持锁回源并写缓存；并发请求同一附件只回源一次。"""
        if not self._enabled:
            return await fetcher()

        async def lookup() -> tuple[bytes, str, str] | None:
            return await self.get(
                entity_code,
                record_id,
                file_token,
                key_suffix,
                disk_only=disk_only,
                max_disk_read_bytes=max_disk_read_bytes,
            )

        cached = await lookup()
        if cached is not None:
            return cached
        cache_key = self._cache_key(entity_code, record_id, file_token, key_suffix)
        lock = self._lock_for(cache_key)
        async with lock:
            cached = await lookup()
            if cached is not None:
                return cached
            if disk_only and time.monotonic() < self._disk_retry_at:
                raise AttachmentCacheDiskError("飞书附件磁盘缓存暂不可用")
            result = await fetcher()
            if result is not None:
                await self.set(
                    entity_code,
                    record_id,
                    file_token,
                    *result,
                    key_suffix=key_suffix,
                    disk_only=disk_only,
                )
            return result

    def _lock_for(self, cache_key: str) -> asyncio.Lock:
        lock = self._locks.get(cache_key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[cache_key] = lock
        return lock

    def stats(self) -> dict[str, int | bool]:
        return {
            "enabled": self._enabled,
            "memory_entries": len(self._memory),
            "memory_bytes": self._memory_bytes,
            "hits": self._hits,
            "misses": self._misses,
        }


_attachment_cache: AttachmentCache | None = None


def get_attachment_cache() -> AttachmentCache:
    """应用级共享单例（配置变更需重启生效）。"""
    global _attachment_cache
    if _attachment_cache is None:
        settings = get_settings()
        _attachment_cache = AttachmentCache(
            enabled=settings.QUALITY_ATTACHMENT_CACHE_ENABLED,
            cache_dir=settings.QUALITY_ATTACHMENT_CACHE_DIR,
            max_memory_mb=settings.QUALITY_ATTACHMENT_CACHE_MAX_MEMORY_MB,
            max_disk_mb=settings.QUALITY_ATTACHMENT_CACHE_MAX_DISK_MB,
            ttl_seconds=settings.QUALITY_ATTACHMENT_CACHE_TTL_SECONDS,
        )
    return _attachment_cache


#: 缩略图缓存变体名（key_suffix），表格缩略图与原图分开缓存
THUMB_SUFFIX = "thumb"
#: 表格缩略图长边上限（px）——页面 96px 显示尺寸的 2 倍余量
THUMB_MAX_EDGE = 256


def guess_mime(content: bytes) -> str:
    """按文件头推断附件 MIME（缓存命中时响应头仍需正确）。"""
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    if content.startswith(b"%PDF"):
        return "application/pdf"
    return "application/octet-stream"


def shrink_image(content: bytes, max_edge: int = THUMB_MAX_EDGE) -> bytes | None:
    """把图片压成长边 max_edge 的 JPEG；非图片或压图失败返回 None。

    同步 CPU 操作，调用方用 to_thread 包裹避免阻塞事件循环。
    """
    try:
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(content)) as image:
            image.thumbnail((max_edge, max_edge))
            buffer = BytesIO()
            image.convert("RGB").save(buffer, format="JPEG", quality=75)
            return buffer.getvalue()
    except Exception:
        return None
