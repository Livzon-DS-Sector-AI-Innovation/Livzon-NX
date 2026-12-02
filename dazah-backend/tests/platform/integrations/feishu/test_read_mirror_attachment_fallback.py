"""镜像附件回退通道的纯逻辑测试（tmp_url 定位与合法性判定）。

应用无云盘下载权限时 medias/download 返回无体 400，read_mirror 需从记录
原始字段定位该附件项自带的 tmp_url 换签名直链；这里覆盖定位与边界。
"""

import uuid
from types import SimpleNamespace
from typing import Any

from app.platform.integrations.feishu import read_mirror as rm
from app.platform.integrations.feishu.read_mirror import ModuleFeishuReadMirrorService

ATTACHMENT = {
    "url": "https://open.feishu.cn/open-apis/drive/v1/medias/tok1/download",
    "name": "photo.JPEG",
    "type": "image/jpeg",
    "file_token": "tok1",
    "tmp_url": (
        "https://open.feishu.cn/open-apis/drive/v1/medias/"
        "batch_get_tmp_download_url?file_tokens=tok1&extra=%7B%7D"
    ),
}


def test_attachment_tmp_url_finds_matching_item() -> None:
    value = [ATTACHMENT]
    assert (
        ModuleFeishuReadMirrorService._attachment_tmp_url(value, "tok1")
        == ATTACHMENT["tmp_url"]
    )


def test_attachment_tmp_url_rejects_mismatched_token() -> None:
    locate = ModuleFeishuReadMirrorService._attachment_tmp_url
    assert locate([ATTACHMENT], "tok2") is None


def test_attachment_tmp_url_rejects_non_open_api_url() -> None:
    forged = {
        **ATTACHMENT,
        "tmp_url": "https://evil.example.com/download?file_tokens=tok1",
    }
    assert ModuleFeishuReadMirrorService._attachment_tmp_url([forged], "tok1") is None


def test_attachment_tmp_url_handles_nested_structures() -> None:
    nested = {"分段": [{"子表": [[ATTACHMENT]]}]}
    assert (
        ModuleFeishuReadMirrorService._attachment_tmp_url(nested, "tok1")
        == ATTACHMENT["tmp_url"]
    )


def test_attachment_tmp_url_missing_returns_none() -> None:
    locate = ModuleFeishuReadMirrorService._attachment_tmp_url
    without_tmp = {k: v for k, v in ATTACHMENT.items() if k != "tmp_url"}
    assert locate([without_tmp], "tok1") is None
    assert locate(None, "tok1") is None


def _fake_record_columns() -> Any:
    """真实 JSONB 列：record_model.raw_fields[...] 需要列集合语义。"""
    import sqlalchemy as sa
    from sqlalchemy.dialects.postgresql import JSONB

    metadata = sa.MetaData()
    table = sa.Table("mirror_record", metadata, sa.Column("raw_fields", JSONB))
    return table.c


def test_record_order_expression_numeric_desc_nulls_last() -> None:
    """日期/数值字段按数值倒序，空值排最后（镜像日期是毫秒时间戳）。"""
    from app.platform.integrations.feishu.read_mirror import (
        _record_order_expression,
    )

    columns = _fake_record_columns()
    expr = _record_order_expression(columns, "用印日期", 5, "desc")
    compiled = str(expr).upper()
    assert "DESC" in compiled
    assert "NULLS LAST" in compiled
    assert "NUMERIC" in compiled


def test_record_order_expression_text_asc_nulls_last() -> None:
    """升序同样空值垫底（镜像存在 raw_fields 全空的记录，nulls_first 会顶满整页）。"""
    from app.platform.integrations.feishu.read_mirror import (
        _record_order_expression,
    )

    columns = _fake_record_columns()
    expr = _record_order_expression(columns, "申请人", 1, "asc")
    compiled = str(expr).upper()
    assert "ASC" in compiled
    assert "NULLS LAST" in compiled
    assert "NUMERIC" not in compiled


def test_record_filter_contains_escapes_like_wildcards() -> None:
    import sqlalchemy as sa
    from sqlalchemy.dialects.postgresql import JSONB

    from app.platform.integrations.feishu.read_mirror import (
        _record_filter_expression,
    )

    metadata = sa.MetaData()
    table = sa.Table("mirror_record", metadata, sa.Column("raw_fields", JSONB))
    expr = _record_filter_expression(table.c, "报废物资名称", 1, "contains", "废铁%_")
    compiled = str(expr).lower()
    assert " like " in compiled
    # LIKE 通配符必须被转义（转义后的值是绑定参数，不出现在 SQL 文本里）
    right_value = getattr(expr.right, "value", None)
    assert right_value == r"%废铁\%\_%"


def test_record_filter_numeric_eq_casts_to_numeric() -> None:
    import sqlalchemy as sa
    from sqlalchemy.dialects.postgresql import JSONB

    from app.platform.integrations.feishu.read_mirror import (
        _record_filter_expression,
    )

    metadata = sa.MetaData()
    table = sa.Table("mirror_record", metadata, sa.Column("raw_fields", JSONB))
    expr = _record_filter_expression(table.c, "数量", 2, "gte", "12")
    compiled = str(expr).upper()
    assert "NUMERIC" in compiled
    assert ">=" in compiled


def test_record_filter_numeric_rejects_non_numeric_value() -> None:
    import sqlalchemy as sa
    from sqlalchemy.dialects.postgresql import JSONB

    from app.core.exceptions import AppException
    from app.platform.integrations.feishu.read_mirror import (
        _record_filter_expression,
    )

    metadata = sa.MetaData()
    table = sa.Table("mirror_record", metadata, sa.Column("raw_fields", JSONB))
    try:
        _record_filter_expression(table.c, "用印日期", 5, "gte", "abc")
    except AppException as exc:
        assert exc.status_code == 400
    else:
        raise AssertionError("expected AppException for non-numeric value")


def test_record_filter_rejects_unknown_operator() -> None:
    import sqlalchemy as sa
    from sqlalchemy.dialects.postgresql import JSONB

    from app.core.exceptions import AppException
    from app.platform.integrations.feishu.read_mirror import (
        _record_filter_expression,
    )

    metadata = sa.MetaData()
    table = sa.Table("mirror_record", metadata, sa.Column("raw_fields", JSONB))
    try:
        _record_filter_expression(table.c, "申请人", 1, "regex", "x")
    except AppException as exc:
        assert exc.status_code == 400
    else:
        raise AssertionError("expected AppException for unknown operator")


def test_record_filter_date_input_builds_day_range() -> None:
    """日期字段筛选：人类日期按东八区当天区间（≥当天0点 且 <次日0点）。"""
    import sqlalchemy as sa
    from sqlalchemy.dialects.postgresql import JSONB

    from app.platform.integrations.feishu.read_mirror import (
        _record_filter_expression,
    )

    metadata = sa.MetaData()
    table = sa.Table("mirror_record", metadata, sa.Column("raw_fields", JSONB))
    for text_input in ("2026-11-20", "2026/11/20", "20261120", "2026年11月20日"):
        expr = _record_filter_expression(table.c, "用印日期", 5, "eq", text_input)
        compiled = str(expr).upper()
        assert compiled.count(">=") == 1 and compiled.count("<") == 1, compiled
        assert "NUMERIC" in compiled


def test_record_filter_date_input_after_operator_covers_whole_day() -> None:
    """gt 当天 = 次日0点起（含当天全部时刻之后）。"""
    import sqlalchemy as sa
    from sqlalchemy.dialects.postgresql import JSONB

    from app.platform.integrations.feishu.read_mirror import (
        _record_filter_expression,
    )

    metadata = sa.MetaData()
    table = sa.Table("mirror_record", metadata, sa.Column("raw_fields", JSONB))
    expr = _record_filter_expression(table.c, "用印日期", 5, "gt", "2026-11-20")
    compiled = str(expr).upper()
    assert ">=" in compiled and "<" not in compiled


def test_record_filter_date_invalid_input_rejected() -> None:
    import sqlalchemy as sa
    from sqlalchemy.dialects.postgresql import JSONB

    from app.core.exceptions import AppException
    from app.platform.integrations.feishu.read_mirror import (
        _record_filter_expression,
    )

    metadata = sa.MetaData()
    table = sa.Table("mirror_record", metadata, sa.Column("raw_fields", JSONB))
    try:
        _record_filter_expression(table.c, "用印日期", 5, "contains", "昨天")
    except AppException as exc:
        assert exc.status_code == 400
        assert "日期" in exc.message
    else:
        raise AssertionError("expected AppException for non-date input")


def test_record_filter_date_accepts_13_digit_timestamp() -> None:
    """13 位毫秒时间戳按精确时刻处理（eq 为 60 秒窗口，非整天区间）。"""
    import sqlalchemy as sa
    from sqlalchemy.dialects.postgresql import JSONB

    from app.platform.integrations.feishu.read_mirror import (
        _parse_date_filter_value,
        _record_filter_expression,
    )

    metadata = sa.MetaData()
    table = sa.Table("mirror_record", metadata, sa.Column("raw_fields", JSONB))
    stamp, date_only = _parse_date_filter_value("1782230400000")
    assert date_only is False
    expr = _record_filter_expression(table.c, "用印日期", 5, "eq", "1782230400000")
    compiled = str(expr.compile(compile_kwargs={"literal_binds": True}))
    assert "60000" in compiled  # 分钟窗口而非整天区间
    assert "86400000" not in compiled


def test_record_filter_date_comparison_operators() -> None:
    """gte/gt/lt/lte/ne 各操作符按日界语义生成区间表达式。"""
    import sqlalchemy as sa
    from sqlalchemy.dialects.postgresql import JSONB

    from app.platform.integrations.feishu.read_mirror import (
        _parse_date_filter_value,
        _record_filter_expression,
    )

    metadata = sa.MetaData()
    table = sa.Table("mirror_record", metadata, sa.Column("raw_fields", JSONB))

    def _sql(operator: str, value: str) -> str:
        expr = _record_filter_expression(table.c, "用印日期", 5, operator, value)
        return str(expr.compile(compile_kwargs={"literal_binds": True}))

    gte = _sql("gte", "2026-11-20")
    assert gte.upper().count(">=") == 1 and "<" not in gte.upper()

    # 带时刻的 gt：精确时刻 +1 毫秒起，不含整天偏移
    gt_time = _sql("gt", "2026-11-20 10:30")
    assert ">=" in gt_time.upper() and "<" not in gt_time.upper()
    assert "86400000" not in gt_time

    lt = _sql("lt", "2026-11-20")
    assert lt.upper().count("<") == 1 and ">=" not in lt.upper()

    # 不晚于当天 = < 次日 0 点（字面量为 当天0点 + 86400000）
    stamp, _date_only = _parse_date_filter_value("2026-11-20")
    lte = _sql("lte", "2026-11-20")
    assert str(stamp + 86_400_000) in lte

    ne = _sql("ne", "2026-11-20")
    assert "!=" in ne


def test_record_filter_numeric_field_rejects_non_number() -> None:
    """数值字段（非日期）填非数字 → 400，提示口径为数值类型。"""
    import sqlalchemy as sa
    from sqlalchemy.dialects.postgresql import JSONB

    from app.core.exceptions import AppException
    from app.platform.integrations.feishu.read_mirror import (
        _record_filter_expression,
    )

    metadata = sa.MetaData()
    table = sa.Table("mirror_record", metadata, sa.Column("raw_fields", JSONB))
    try:
        _record_filter_expression(table.c, "数量", 2, "eq", "很多")
    except AppException as exc:
        assert exc.status_code == 400
        assert "数值" in exc.message
    else:
        raise AssertionError("expected AppException for non-number on numeric field")


# ---------------------------------------------------------------------------
# 镜像附件缓存（页面/导出/同步预热共用）与缩略图派生
# ---------------------------------------------------------------------------


def _png_bytes(width: int = 64) -> bytes:
    """最小合法 PNG（纯色方图），供缩略图派生测试。"""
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


def test_image_attachment_entries_collects_and_dedups() -> None:
    from app.platform.integrations.feishu.read_mirror import (
        _image_attachment_entries,
    )

    records = [
        {
            "record_id": "rec-1",
            "fields": {
                "照片": [
                    ATTACHMENT,
                    {
                        "name": "doc.pdf",
                        "type": "application/pdf",
                        "file_token": "tokdoc",
                    },
                ],
                "备注": "纯文本",
            },
        },
        {
            "record_id": "rec-2",
            "fields": {"照片": [ATTACHMENT]},  # 同 token 跨记录去重
        },
    ]
    entries = _image_attachment_entries(records)
    assert len(entries) == 1
    assert entries[0]["file_token"] == "tok1"
    assert entries[0]["record_id"] == "rec-1"
    assert entries[0]["tmp_url"].startswith("https://open.feishu.cn/open-apis/")


def test_guess_attachment_mime_headers() -> None:
    from app.platform.integrations.feishu.attachment_cache import guess_mime

    assert guess_mime(b"\xff\xd8\xffabc") == "image/jpeg"
    assert guess_mime(b"\x89PNG\r\n\x1a\nxx") == "image/png"
    assert guess_mime(b"GIF89a...") == "image/gif"
    assert guess_mime(b"RIFFxxxxWEBP") == "image/webp"
    assert guess_mime(b"%PDF-1.7") == "application/pdf"
    assert guess_mime(b"what-is-this") == "application/octet-stream"


def test_shrink_image_downscales_to_jpeg() -> None:
    from io import BytesIO

    from PIL import Image

    from app.platform.integrations.feishu.attachment_cache import shrink_image

    thumb = shrink_image(_png_bytes(200), 64)
    assert thumb is not None
    assert thumb.startswith(b"\xff\xd8\xff")  # JPEG
    with Image.open(BytesIO(thumb)) as shrunk:
        assert max(shrunk.size) <= 64
    assert shrink_image(b"garbage", 64) is None


async def test_warm_fetch_prefers_tmp_url_then_direct() -> None:
    from app.platform.integrations.feishu.read_mirror import (
        _warm_fetch_attachment,
    )

    calls: list[str] = []

    class _Client:
        async def download_media_via_tmp_url(self, tmp_url: str):
            calls.append("tmp")
            if "bad" in tmp_url:
                raise RuntimeError("tmp down")
            return (b"tmp-bytes", "image/png", None)

        async def download_media(self, token: str):
            calls.append("direct")
            return (b"direct-bytes", "image/png", None)

    entry = {
        "file_token": "tok1",
        "tmp_url": "https://open.feishu.cn/open-apis/drive/v1/medias/x",
    }
    result = await _warm_fetch_attachment(_Client(), entry)
    assert result is not None and result[0] == b"tmp-bytes"

    entry["tmp_url"] = "https://open.feishu.cn/open-apis/bad"
    result = await _warm_fetch_attachment(_Client(), entry)
    assert result is not None and result[0] == b"direct-bytes"
    assert calls == ["tmp", "tmp", "direct"]


async def test_download_attachment_thumbnail_caches_variant(
    tmp_path, monkeypatch
) -> None:
    """缩略图独立缓存变体；命中后不再回源；原图字节不被缩略图覆盖。"""
    import uuid
    from types import SimpleNamespace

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
    service = rm.ModuleFeishuReadMirrorService.__new__(
        rm.ModuleFeishuReadMirrorService
    )
    resource = SimpleNamespace(id=uuid.uuid4())
    network_calls: list[str] = []

    class _Client:
        async def download_media(self, file_token: str):
            network_calls.append(file_token)
            return (_png_bytes(200), "image/png", None)

    async def fake_context(**_kwargs):
        return resource, [ATTACHMENT], _Client()

    monkeypatch.setattr(service, "_attachment_context", fake_context)

    kwargs = {
        "page_key": "admin:scrap-materials",
        "binding_id": uuid.uuid4(),
        "record_id": "rec-1",
        "field_id": "fldPhoto",
        "file_token": "tok1",
    }
    thumb, thumb_type = await service.download_attachment_thumbnail(**kwargs)
    assert thumb.startswith(b"\xff\xd8\xff") and thumb_type == "image/jpeg"
    assert network_calls == ["tok1"]

    # 第二次请求命中缩略图缓存，不回源
    again, _type = await service.download_attachment_thumbnail(**kwargs)
    assert again == thumb
    assert network_calls == ["tok1"]

    # 原图缓存与缩略图变体互不覆盖
    full = await cache.get(str(resource.id), "rec-1", "tok1")
    assert full is not None and full[0].startswith(b"\x89PNG")
    variant = await cache.get(
        str(resource.id), "rec-1", "tok1", key_suffix="thumb"
    )
    assert variant is not None and variant[0].startswith(b"\xff\xd8\xff")


def _bare_service(
    monkeypatch, cache, network_calls, payload=b"\x89PNG\r\n\x1a\nrest"
):
    """构造绕过 __init__ 的 service：归属校验打桩、客户端计数。"""
    import uuid
    from types import SimpleNamespace

    service = rm.ModuleFeishuReadMirrorService.__new__(
        rm.ModuleFeishuReadMirrorService
    )
    resource = SimpleNamespace(id=uuid.uuid4())

    class _Client:
        async def download_media(self, file_token: str):
            network_calls.append(("direct", file_token))
            return (payload, "application/octet-stream", None)

        async def download_media_via_tmp_url(self, tmp_url: str):
            network_calls.append(("tmp", tmp_url[:24]))
            return (payload, "image/jpeg", None)

    async def fake_context(**_kwargs):
        return resource, [ATTACHMENT], _Client()

    monkeypatch.setattr(service, "_attachment_context", fake_context)
    monkeypatch.setattr(rm, "_mirror_cache", cache)
    return service, resource


async def _tmp_cache(monkeypatch, tmp_path):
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


async def test_download_attachment_direct_download_guesses_mime(
    monkeypatch, tmp_path
) -> None:
    """直下成功且 MIME 为 octet-stream 时按文件头修正并落缓存。"""
    cache = await _tmp_cache(monkeypatch, tmp_path)
    network_calls: list[tuple[str, str]] = []
    service, resource = _bare_service(monkeypatch, cache, network_calls)

    result = await service.download_attachment(
        page_key="admin:scrap-materials",
        binding_id=uuid.uuid4(),
        record_id="rec-1",
        field_id="fldPhoto",
        file_token="tok1",
    )
    assert result[0] == b"\x89PNG\r\n\x1a\nrest"
    assert result[1] == "image/png"  # octet-stream → 文件头修正
    assert network_calls == [("direct", "tok1")]
    cached = await cache.get(str(resource.id), "rec-1", "tok1")
    assert cached is not None and cached[0] == b"\x89PNG\r\n\x1a\nrest"


async def test_download_attachment_cache_hit_skips_network(
    monkeypatch, tmp_path
) -> None:
    """缓存命中时完全不连飞书。"""
    import uuid

    cache = await _tmp_cache(monkeypatch, tmp_path)
    await cache.set(
        "entity-x", "rec-1", "tok1", b"from-cache", "image/png", "tok1"
    )

    class _Resource:
        id = "entity-x"

    service = rm.ModuleFeishuReadMirrorService.__new__(
        rm.ModuleFeishuReadMirrorService
    )
    network_calls: list[tuple[str, str]] = []

    async def _fake_context(**_kwargs):
        return _Resource(), [ATTACHMENT], SimpleNamespace(
            download_media=network_calls.append
        )

    monkeypatch.setattr(service, "_attachment_context", _fake_context)
    monkeypatch.setattr(rm, "_mirror_cache", cache)
    result = await service.download_attachment(
        page_key="admin:scrap-materials",
        binding_id=uuid.uuid4(),
        record_id="rec-1",
        field_id="fldPhoto",
        file_token="tok1",
    )
    assert result[0] == b"from-cache"
    assert network_calls == []


async def test_download_attachment_falls_back_to_tmp_url_on_400(
    monkeypatch, tmp_path
) -> None:
    """medias/download 400（无云盘权限）→ tmp_url 通道。"""
    import httpx

    cache = await _tmp_cache(monkeypatch, tmp_path)
    network_calls: list[tuple[str, str]] = []
    service, resource = _bare_service(monkeypatch, cache, network_calls)

    class _Client400:
        async def download_media(self, file_token: str):
            request = httpx.Request("GET", "https://open.feishu.cn/x")
            response = httpx.Response(400, request=request)
            raise httpx.HTTPStatusError("no body", request=request, response=response)

        async def download_media_via_tmp_url(self, tmp_url: str):
            network_calls.append(("tmp", tmp_url[:24]))
            return (b"tmp-bytes", "image/jpeg", None)

    async def fake_context(**_kwargs):
        return resource, [ATTACHMENT], _Client400()

    monkeypatch.setattr(service, "_attachment_context", fake_context)
    result = await service.download_attachment(
        page_key="admin:scrap-materials",
        binding_id=uuid.uuid4(),
        record_id="rec-1",
        field_id="fldPhoto",
        file_token="tok1",
    )
    assert result[0] == b"tmp-bytes"
    assert network_calls[0][0] == "tmp"


async def test_download_attachment_thumbnail_falls_back_to_original(
    monkeypatch, tmp_path
) -> None:
    """压图失败（非图片）时缩略图端点回退原图与原 MIME。"""
    import uuid
    from types import SimpleNamespace

    cache = await _tmp_cache(monkeypatch, tmp_path)
    service = rm.ModuleFeishuReadMirrorService.__new__(
        rm.ModuleFeishuReadMirrorService
    )
    resource = SimpleNamespace(id=uuid.uuid4())

    async def fake_download(**_kwargs):
        return b"%PDF-1.7 doc", "application/pdf", None

    async def fake_context(**_kwargs):
        return resource, [ATTACHMENT], SimpleNamespace()

    monkeypatch.setattr(service, "_attachment_context", fake_context)
    monkeypatch.setattr(service, "download_attachment", fake_download)
    monkeypatch.setattr(rm, "_mirror_cache", cache)
    content, content_type = await service.download_attachment_thumbnail(
        page_key="admin:scrap-materials",
        binding_id=uuid.uuid4(),
        record_id="rec-1",
        field_id="fldFile",
        file_token="tok1",
    )
    assert content == b"%PDF-1.7 doc"
    assert content_type == "application/pdf"


async def test_schedule_attachment_warmup_populates_cache(
    monkeypatch, tmp_path
) -> None:
    """同步预热后台任务按页面同款键写入缓存。"""
    import asyncio
    import uuid
    from types import SimpleNamespace

    cache = await _tmp_cache(monkeypatch, tmp_path)
    service = rm.ModuleFeishuReadMirrorService.__new__(
        rm.ModuleFeishuReadMirrorService
    )
    resource = SimpleNamespace(id=uuid.uuid4(), app_token="app-x")
    downloads: list[str] = []

    class _Client:
        async def download_media_via_tmp_url(self, tmp_url: str):
            downloads.append(tmp_url[:20])
            return (b"warmed", "image/png", None)

    monkeypatch.setattr(service, "_client", lambda _token: _Client())
    monkeypatch.setattr(rm, "_mirror_cache", cache)
    records = [
        {
            "record_id": "rec-1",
            "fields": {"照片": [ATTACHMENT]},
        }
    ]
    service._schedule_attachment_warmup(resource, records)
    pending = [t for t in list(rm._attachment_warmup_tasks) if not t.done()]
    await asyncio.gather(*pending)
    hit = await cache.get(str(resource.id), "rec-1", "tok1")
    assert hit is not None and hit[0] == b"warmed"
    assert downloads  # tmp_url 通道被使用


async def test_schedule_attachment_warmup_swallows_download_failure(
    monkeypatch, tmp_path
) -> None:
    """预热单张失败静默，不影响任务完成。"""
    import asyncio
    import uuid
    from types import SimpleNamespace

    cache = await _tmp_cache(monkeypatch, tmp_path)
    service = rm.ModuleFeishuReadMirrorService.__new__(
        rm.ModuleFeishuReadMirrorService
    )
    resource = SimpleNamespace(id=uuid.uuid4(), app_token="app-x")

    class _DeadClient:
        async def download_media_via_tmp_url(self, tmp_url: str):
            raise RuntimeError("tmp down")

        async def download_media(self, file_token: str):
            raise RuntimeError("direct down")

    monkeypatch.setattr(service, "_client", lambda _token: _DeadClient())
    monkeypatch.setattr(rm, "_mirror_cache", cache)
    records = [
        {
            "record_id": "rec-1",
            "fields": {"照片": [ATTACHMENT]},
        }
    ]
    service._schedule_attachment_warmup(resource, records)
    pending = [t for t in list(rm._attachment_warmup_tasks) if not t.done()]
    await asyncio.gather(*pending)
    assert await cache.get(str(resource.id), "rec-1", "tok1") is None
