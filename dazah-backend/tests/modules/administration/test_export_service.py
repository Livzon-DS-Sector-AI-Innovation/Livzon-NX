"""镜像台账导出服务测试（工作簿构建与文本格式化，不依赖数据库）。"""

import io
import zipfile
from typing import Any

from openpyxl import load_workbook

from app.modules.administration.export_service import (
    _build_workbook,
    _format_display_text,
)


def test_format_display_text_cases() -> None:
    assert _format_display_text(True) == "是"
    assert _format_display_text(False) == "否"
    assert _format_display_text(1782230400000) == "2026/06/24"
    assert _format_display_text(1.5) == "1.5"
    assert _format_display_text([{"name": "常晶晶"}]) == "常晶晶"
    rich = [{"text": [{"text": "关于"}, {"text": "换行"}]}]
    assert _format_display_text(rich) == "关于换行"
    assert _format_display_text({"text": "合同章"}) == "合同章"
    assert _format_display_text(None) == ""


def _png_bytes() -> bytes:
    """最小合法 PNG（1x1 像素），供 openpyxl 嵌入。"""
    import struct
    import zlib

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data))
        )

    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    idat = chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
    return b"\x89PNG\r\n\x1a\n" + ihdr + idat + chunk(b"IEND", b"")


def test_build_workbook_embeds_images_avatars_and_formats_values() -> None:
    fields_meta_columns = [
        ("放置日期", "放置日期"),
        ("申请人", "申请人"),
        ("废旧物资照片", "废旧物资照片"),
    ]
    records: list[dict[str, Any]] = [
        {
            "record_id": "rec-1",
            "fields": {
                "放置日期": 1782230400000,
                "申请人": [
                    {"id": "ou_abc", "name": "常晶晶", "email": "chang@livzon.cn"}
                ],
                "废旧物资照片": [
                    {
                        "name": "photo.jpeg",
                        "file_token": "tok1",
                        "type": "image/jpeg",
                        "tmp_url": "",
                    }
                ],
            },
        }
    ]
    avatar_png = _png_bytes()
    content = _build_workbook(
        sheet_title="放置申请",
        columns=fields_meta_columns,
        records=records,
        avatar_objects={"chang@livzon.cn": (avatar_png, 24, 24)},
        attachment_payloads={("rec-1", "废旧物资照片", "tok1"): _png_bytes()},
    )
    assert zipfile.is_zipfile(io.BytesIO(content))
    workbook = load_workbook(io.BytesIO(content))
    sheet = workbook.active
    assert sheet.title == "放置申请"
    assert [cell.value for cell in sheet[1]] == ["放置日期", "申请人", "废旧物资照片"]
    assert sheet.cell(row=2, column=1).value == "2026/06/24"
    assert sheet.cell(row=2, column=2).value == "常晶晶"
    # 图片嵌入：1 张附件缩略图 + 1 张人员头像
    assert len(sheet._images) == 2


async def test_download_attachment_bytes_prefers_tmp_url(monkeypatch) -> None:
    """有 tmp_url 走 tmp 通道；失败回退 file_token 直下；全失败返回 None。"""
    from app.modules.administration import export_service as es

    calls: list[str] = []

    class _Client:
        async def download_media_via_tmp_url(self, tmp_url: str):
            calls.append("tmp:" + tmp_url)
            if "bad" in tmp_url:
                raise RuntimeError("tmp channel down")
            return (b"png-bytes", "image/png", None)

        async def download_media(self, token: str):
            calls.append("direct:" + token)
            return (b"direct-bytes", "image/png", None)

    # 1) tmp_url 成功
    item = {
        "tmp_url": "https://open.feishu.cn/open-apis/drive/v1/medias/x/download",
        "file_token": "tok-1",
    }
    result = await es._download_attachment_bytes(_Client(), item)
    assert result == b"png-bytes"
    assert calls == ["tmp:https://open.feishu.cn/open-apis/drive/v1/medias/x/download"]

    # 2) tmp 失败 → 回退直下
    calls.clear()
    item["tmp_url"] = "https://open.feishu.cn/open-apis/drive/v1/medias/bad"
    result = await es._download_attachment_bytes(_Client(), item)
    assert result == b"direct-bytes"
    assert calls[-1] == "direct:tok-1"

    # 3) 非 open.feishu 前缀 → 直接走直下
    calls.clear()
    item["tmp_url"] = "https://other.example.com/x"
    result = await es._download_attachment_bytes(_Client(), item)
    assert result == b"direct-bytes"

    # 4) 无 file_token 且 tmp 失败 → None
    calls.clear()
    item["tmp_url"] = "https://open.feishu.cn/open-apis/drive/v1/medias/bad"
    item["file_token"] = ""
    assert await es._download_attachment_bytes(_Client(), item) is None


def test_downscale_helpers() -> None:
    """压图成功/坏内容跳过；头像居中裁方并缩放。"""
    import struct
    import zlib

    from app.modules.administration import export_service as es

    def _png(width: int, height: int) -> bytes:
        def chunk(tag: bytes, data: bytes) -> bytes:
            return (
                struct.pack(">I", len(data))
                + tag
                + data
                + struct.pack(">I", zlib.crc32(tag + data))
            )

        header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b"")
        )

    ok = es._downscale_image(_png(200, 100), 64, 64)
    assert ok is not None and ok[1] <= 64
    assert es._downscale_image(b"not-a-png", 64, 64) is None

    avatar = es._downscale_avatar(_png(80, 40))
    assert avatar is not None and avatar[1] == avatar[2]
    assert es._downscale_avatar(b"garbage") is None


async def test_collect_person_avatar_bytes_empty_emails(monkeypatch) -> None:
    """无邮箱记录 → 不发起下载，返回空映射。"""
    from app.modules.administration import export_service as es

    result = await es._collect_person_avatar_bytes(
        None, [{"fields": {"负责人": "纯文本无邮箱"}}]
    )
    assert result == {}


# ---------------------------------------------------------------------------
# 附件本地缓存（file_token 即字节内容键，缓存命中不再连飞书）
# ---------------------------------------------------------------------------


def _use_tmp_cache_dir(monkeypatch, tmp_path):
    from app.modules.administration import export_service as es

    cache_dir = tmp_path / "mirror-attachments"
    monkeypatch.setattr(es, "ATTACHMENT_CACHE_DIR", cache_dir)
    return cache_dir


def test_cached_attachment_path_rejects_bad_tokens() -> None:
    from app.modules.administration import export_service as es

    assert es._cached_attachment_path("ab") is None  # 不足 6 位
    assert es._cached_attachment_path("has/slash!!") is None  # 非法字符
    assert es._cached_attachment_path("tok-abcdef") is not None


def test_read_store_attachment_cache_roundtrip(tmp_path, monkeypatch) -> None:
    import os

    from app.modules.administration import export_service as es

    cache_dir = _use_tmp_cache_dir(monkeypatch, tmp_path)
    token = "tok-cache01"
    assert es._read_cached_attachment(token) is None  # 未写入前未命中

    es._store_attachment_cache(token, b"cached-bytes")
    assert (cache_dir / f"{token}.bin").read_bytes() == b"cached-bytes"
    assert not list(cache_dir.glob("*.tmp"))  # 原子替换后无残留
    assert es._read_cached_attachment(token) == b"cached-bytes"

    # 非法 token 静默跳过，不抛错不落盘
    es._store_attachment_cache("bad!!", b"x")
    assert not any(p.name.startswith("bad") for p in cache_dir.iterdir())

    # 读失败（如文件被删竞争）静默返回 None
    target = cache_dir / f"{token}.bin"
    os.replace(target, cache_dir / "moved.bin")
    assert es._read_cached_attachment(token) is None


def test_store_attachment_cache_write_failure_is_silent(
    tmp_path, monkeypatch
) -> None:
    from pathlib import Path

    from app.modules.administration import export_service as es

    _use_tmp_cache_dir(monkeypatch, tmp_path)

    def _raise(self: Path, data):
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_bytes", _raise)
    es._store_attachment_cache("tok-write01", b"x")  # 不抛异常即通过


async def test_download_attachment_bytes_uses_cache_first(
    tmp_path, monkeypatch
) -> None:

    from app.modules.administration import export_service as es

    _use_tmp_cache_dir(monkeypatch, tmp_path)
    token = "tok-hit001"
    es._store_attachment_cache(token, b"from-cache")

    calls: list[str] = []

    class _Client:
        async def download_media_via_tmp_url(self, tmp_url: str):
            calls.append("tmp")
            return (b"from-network", "image/png", None)

    item = {"file_token": token, "tmp_url": "https://open.feishu.cn/open-apis/x"}
    result = await es._download_attachment_bytes(_Client(), item)
    assert result == b"from-cache"
    assert calls == []  # 命中缓存完全不连飞书


async def test_download_attachment_bytes_caches_network_results(
    tmp_path, monkeypatch
) -> None:
    from app.modules.administration import export_service as es

    cache_dir = _use_tmp_cache_dir(monkeypatch, tmp_path)
    token = "tok-net001"

    class _Client:
        async def download_media_via_tmp_url(self, tmp_url: str):
            raise RuntimeError("tmp down")

        async def download_media(self, file_token: str):
            return (b"fresh-bytes", "image/png", None)

    item = {
        "file_token": token,
        "tmp_url": "https://open.feishu.cn/open-apis/bad",
    }
    result = await es._download_attachment_bytes(_Client(), item)
    assert result == b"fresh-bytes"
    # 网络下载成功后落缓存，下一次调用直接命中
    assert (cache_dir / f"{token}.bin").read_bytes() == b"fresh-bytes"
    assert await es._download_attachment_bytes(_Client(), item) == b"fresh-bytes"

    # 直下也失败 → None
    class _DeadClient:
        async def download_media_via_tmp_url(self, tmp_url: str):
            raise RuntimeError("tmp down")

        async def download_media(self, file_token: str):
            raise RuntimeError("direct down")

    item2 = {
        "file_token": "tok-dead01",
        "tmp_url": "https://open.feishu.cn/open-apis/bad",
    }
    assert await es._download_attachment_bytes(_DeadClient(), item2) is None


def test_cleanup_attachment_cache_removes_only_expired(
    tmp_path, monkeypatch
) -> None:
    import os
    import time

    from app.modules.administration import export_service as es

    cache_dir = _use_tmp_cache_dir(monkeypatch, tmp_path)
    cache_dir.mkdir(parents=True, exist_ok=True)
    old_file = cache_dir / "old-file1.bin"
    fresh_file = cache_dir / "fresh0001.bin"
    keeper = cache_dir / "keep-me.txt"
    old_file.write_bytes(b"old")
    fresh_file.write_bytes(b"new")
    keeper.write_bytes(b"keep")
    expired_stamp = time.time() - (31 * 86400)
    os.utime(old_file, (expired_stamp, expired_stamp))

    removed = es.cleanup_attachment_cache(max_age_days=30)
    assert removed == 1
    assert not old_file.exists()
    assert fresh_file.exists() and keeper.exists()
    # 目录不存在 → 0
    import shutil

    shutil.rmtree(cache_dir)
    assert es.cleanup_attachment_cache() == 0


def test_export_binding_records_pdf_branch(monkeypatch) -> None:
    """PDF 格式走 pymupdf 独立排版分支，不再经 xlsx→LibreOffice。"""
    import asyncio
    import uuid as uuid_mod

    from app.modules.administration import export_service as es

    captured: dict[str, object] = {}

    def _fake_build(**kwargs):
        captured.update(kwargs)
        return b"%PDF-1.4 fake"

    monkeypatch.setattr(
        "app.modules.administration.pdf_export_service.build_records_pdf",
        _fake_build,
    )
    page = {
        "dataset": {"tab_label": "放置申请", "table": {"app_token": "app-x"}},
        "fields": [{"field_id": "c1", "field_name": "列1"}],
        "records": [{"record_id": "rec-1", "fields": {"列1": "纯文本值"}}],
    }

    class _FakeService:
        async def page_records(self, **_kwargs):
            return page

        def client_for_resource(self, _app_token):
            return None  # 无图片附件，不触达飞书

    pdf_bytes, filename, mime = asyncio.run(
        es.export_binding_records(
            None,
            _FakeService(),
            page_key="seals",
            binding_id=uuid_mod.uuid4(),
            file_format="pdf",
            columns=None,
            filters=None,
            sort_field=None,
            sort_direction="desc",
        )
    )
    assert pdf_bytes == b"%PDF-1.4 fake"
    assert filename == "mirror-export.pdf"
    assert mime == "application/pdf"
    assert captured["title"] == "放置申请"
    assert captured["records"] == page["records"]
