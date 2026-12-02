"""镜像台账导出服务测试（工作簿构建与文本格式化，不依赖数据库）。"""

import io
import threading
import uuid
import zipfile
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from openpyxl import load_workbook

from app.core.exceptions import AppException
from app.modules.administration import pdf_export_service
from app.modules.administration.export_service import (
    _build_workbook,
    _format_display_text,
    export_binding_records,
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


@pytest.mark.asyncio
@pytest.mark.parametrize("pdf", [b"%PDF-converted", b""])
async def test_pdf_export_runs_outside_event_loop_and_checks_output(
    monkeypatch: pytest.MonkeyPatch, pdf: bytes
) -> None:
    page = {
        "dataset": {"tab_label": "行政台账"},
        "fields": [{"field_id": "field-1", "field_name": "事项"}],
        "records": [{"record_id": "record-1", "fields": {"事项": "示例记录"}}],
    }
    service = SimpleNamespace(
        page_records=AsyncMock(return_value=page),
        client_for_resource=lambda _app_token: object(),
    )
    event_loop_thread = threading.get_ident()
    renders: list[str] = []

    def render(**data: Any) -> bytes:
        assert threading.get_ident() != event_loop_thread
        assert data["records"] == page["records"]
        renders.append(data["title"])
        return pdf

    monkeypatch.setattr(pdf_export_service, "build_records_pdf", render)
    options = {
        "page_key": "administration:mirror",
        "binding_id": uuid.uuid4(),
        "file_format": "pdf",
        "columns": ["field-1"],
        "filters": [],
        "sort_field": None,
        "sort_direction": "asc",
    }
    session: Any = object()
    if pdf:
        assert await export_binding_records(session, service, **options) == (
            pdf,
            "mirror-export.pdf",
            "application/pdf",
        )
    else:
        with pytest.raises(AppException) as error:
            await export_binding_records(session, service, **options)
        assert error.value.status_code == 502
        assert error.value.message == "PDF 转换失败，请改用 Excel 导出"
    assert renders == ["行政台账"]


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
# 附件镜像缓存（平台层统一：页面预览/导出/同步预热共用一份）
# ---------------------------------------------------------------------------


def _use_tmp_cache(monkeypatch, tmp_path):
    from app.platform.integrations.feishu import read_mirror as rm
    from app.platform.integrations.feishu.attachment_cache import AttachmentCache

    cache = AttachmentCache(
        enabled=True,
        cache_dir=str(tmp_path / "mirror-attachments"),
        max_memory_mb=1,
        max_disk_mb=10,
        ttl_seconds=3600,
    )
    monkeypatch.setattr(rm, "_mirror_cache", cache)
    return cache


async def test_cache_roundtrip_across_instances(tmp_path) -> None:
    """写缓存后用新实例（模拟容器重启）仍能从磁盘命中。"""
    from app.platform.integrations.feishu.attachment_cache import AttachmentCache

    cache_dir = str(tmp_path / "mirror-attachments")
    first = AttachmentCache(
        enabled=True,
        cache_dir=cache_dir,
        max_memory_mb=1,
        max_disk_mb=10,
        ttl_seconds=3600,
    )
    await first.set(
        "ent-1", "rec-1", "tok-round01", b"persisted", "image/png", "tok-round01"
    )
    second = AttachmentCache(
        enabled=True,
        cache_dir=cache_dir,
        max_memory_mb=1,
        max_disk_mb=10,
        ttl_seconds=3600,
    )
    hit = await second.get("ent-1", "rec-1", "tok-round01")
    assert hit is not None
    assert hit[0] == b"persisted"
    assert hit[1] == "image/png"


async def test_download_attachment_bytes_uses_shared_cache(
    tmp_path, monkeypatch
) -> None:
    """首次回源写缓存；第二次调用（模拟页面/导出）完全不出网。"""
    from app.modules.administration import export_service as es

    _use_tmp_cache(monkeypatch, tmp_path)
    calls: list[str] = []

    class _Client:
        async def download_media_via_tmp_url(self, tmp_url: str):
            calls.append("tmp")
            return (b"fresh-bytes", "image/png", None)

    item = {
        "file_token": "tok-share01",
        "tmp_url": "https://open.feishu.cn/open-apis/x",
    }
    first = await es._download_attachment_bytes(
        _Client(), item, entity_code="ent", record_id="rec-1"
    )
    assert first == b"fresh-bytes"
    assert calls == ["tmp"]
    second = await es._download_attachment_bytes(
        _Client(), item, entity_code="ent", record_id="rec-1"
    )
    assert second == b"fresh-bytes"
    assert calls == ["tmp"]  # 第二次命中缓存不出网


async def test_download_attachment_bytes_network_failure_raises(
    tmp_path, monkeypatch
) -> None:
    """带缓存上下文时回源失败异常穿透（由导出 gather 捕获记日志）。"""
    import pytest

    from app.modules.administration import export_service as es

    _use_tmp_cache(monkeypatch, tmp_path)

    class _DeadClient:
        async def download_media_via_tmp_url(self, tmp_url: str):
            raise RuntimeError("tmp down")

        async def download_media(self, file_token: str):
            raise RuntimeError("direct down")

    item = {
        "file_token": "tok-dead01",
        "tmp_url": "https://open.feishu.cn/open-apis/bad",
    }
    with pytest.raises(RuntimeError):
        await es._download_attachment_bytes(
            _DeadClient(), item, entity_code="ent", record_id="rec-1"
        )


async def test_export_attachment_cache_key_matches_page_side(
    tmp_path, monkeypatch
) -> None:
    """导出写入的缓存键与页面预览（resource id + record id）完全一致。"""
    from app.modules.administration import export_service as es

    cache = _use_tmp_cache(monkeypatch, tmp_path)

    class _Client:
        async def download_media_via_tmp_url(self, tmp_url: str):
            return (b"shared", "image/png", None)

    await es._download_attachment_bytes(
        _Client(),
        {"file_token": "tok-same001", "tmp_url": "https://open.feishu.cn/open-apis/x"},
        entity_code="resource-1",
        record_id="rec-9",
    )
    hit = await cache.get("resource-1", "rec-9", "tok-same001")
    assert hit is not None and hit[0] == b"shared"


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
