"""仓储页面附件缩略图测试（缓存变体隔离，不依赖数据库）。"""

import uuid

import pytest

from app.modules.warehouse import service as warehouse_service_module
from app.modules.warehouse.service import WarehouseService
from app.platform.integrations.feishu.attachment_cache import AttachmentCache


def _png_bytes(width: int = 100) -> bytes:
    import struct
    import zlib

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data))
        )

    header = struct.pack(">IIBBBBB", width, width, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(width))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


@pytest.mark.asyncio
async def test_thumbnail_caches_variant_and_falls_back(monkeypatch, tmp_path):
    """首次回源生成缩略图并落缓存；命中不出网；非图片回退原图。"""
    cache = AttachmentCache(
        enabled=True,
        cache_dir=str(tmp_path / "mirror-attachments"),
        max_memory_mb=1,
        max_disk_mb=10,
        ttl_seconds=3600,
    )
    monkeypatch.setattr(
        warehouse_service_module, "mirror_attachment_cache", lambda: cache
    )
    service = WarehouseService.__new__(WarehouseService)
    network_calls: list[str] = []

    async def fake_download(*_args, **_kwargs):
        network_calls.append("full")
        return _png_bytes(200), "image/png", None

    monkeypatch.setattr(service, "download_page_attachment", fake_download)

    binding_id = uuid.uuid4()
    kwargs = {
        "page_key": "warehouse:stock",
        "binding_id": binding_id,
        "record_id": "rec-1",
        "field_id": "fldPhoto",
        "file_token": "tok1",
    }
    thumb, thumb_type = await service.download_page_attachment_thumbnail(**kwargs)
    assert thumb.startswith(b"\xff\xd8\xff")
    assert thumb_type == "image/jpeg"
    assert network_calls == ["full"]

    # 第二次命中缩略图缓存，不回源
    again, _type = await service.download_page_attachment_thumbnail(**kwargs)
    assert again == thumb
    assert network_calls == ["full"]

    # 缩略图变体与原图键互不覆盖（原图侧未写入）
    entity = f"warehouse:{binding_id}"
    assert await cache.get(entity, "rec-1", "tok1") is None
    variant = await cache.get(entity, "rec-1", "tok1", key_suffix="thumb")
    assert variant is not None and variant[0] == thumb


@pytest.mark.asyncio
async def test_thumbnail_falls_back_to_original_for_non_image(
    monkeypatch, tmp_path
):
    """压图失败（非图片字节）时返回原图与原 MIME，不落缩略图缓存。"""
    cache = AttachmentCache(
        enabled=True,
        cache_dir=str(tmp_path / "mirror-attachments"),
        max_memory_mb=1,
        max_disk_mb=10,
        ttl_seconds=3600,
    )
    monkeypatch.setattr(
        warehouse_service_module, "mirror_attachment_cache", lambda: cache
    )
    service = WarehouseService.__new__(WarehouseService)

    async def fake_download(*_args, **_kwargs):
        return b"%PDF-1.7 not-an-image", "application/pdf", None

    monkeypatch.setattr(service, "download_page_attachment", fake_download)
    content, media_type = await service.download_page_attachment_thumbnail(
        page_key="warehouse:stock",
        binding_id=uuid.uuid4(),
        record_id="rec-2",
        field_id="fldFile",
        file_token="tok2",
    )
    assert content == b"%PDF-1.7 not-an-image"
    assert media_type == "application/pdf"


async def test_warehouse_thumb_endpoint_returns_thumbnail():
    """路由薄壳：返回 service 小图并带不可变缓存头。"""
    import uuid as uuid_mod

    from app.modules.warehouse import api as warehouse_api

    class _FakeService:
        async def download_page_attachment_thumbnail(self, *args):
            return b"\xff\xd8\xffthumbnail", "image/jpeg"

    response = await warehouse_api.download_warehouse_attachment_thumbnail(
        page_key="warehouse:stock",
        binding_id=uuid_mod.uuid4(),
        record_id="rec-1",
        field_id="fldPhoto",
        file_token="tok1",
        service=_FakeService(),
    )
    assert response.status_code == 200
    assert response.body.startswith(b"\xff\xd8\xff")
    assert "immutable" in response.headers["cache-control"]
