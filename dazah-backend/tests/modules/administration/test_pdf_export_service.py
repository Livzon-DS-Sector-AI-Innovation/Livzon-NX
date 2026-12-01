"""镜像台账 PDF 导出排版测试（每记录一页/网格/图片嵌入，不依赖数据库）。"""

from typing import Any

import pymupdf

from app.modules.administration.pdf_export_service import build_records_pdf


def _png_bytes() -> bytes:
    """最小合法 PNG（1x1 像素）。"""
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


def _columns() -> list[tuple[str, str]]:
    return [
        ("放置日期", "放置日期"),
        ("部门", "部门"),
        ("废旧物资照片", "废旧物资照片"),
    ]


def _records(count: int = 2) -> list[dict[str, Any]]:
    records = []
    for index in range(count):
        records.append(
            {
                "record_id": f"rec-{index}",
                "fields": {
                    "放置日期": 1782230400000 + index * 86_400_000,
                    "部门": f"201-{index + 1}车间",
                    "废旧物资照片": [
                        {
                            "name": f"photo-{index}.jpeg",
                            "file_token": f"tok-{index}",
                            "type": "image/jpeg",
                        }
                    ],
                },
            }
        )
    return records


def test_pdf_compact_table_fits_records_in_few_pages() -> None:
    content = build_records_pdf(
        title="废旧物资",
        columns=_columns(),
        records=_records(2),
        avatar_objects={},
        attachment_payloads={
            ("rec-0", "废旧物资照片", "tok-0"): _png_bytes(),
            ("rec-1", "废旧物资照片", "tok-1"): _png_bytes(),
        },
    )
    assert content[:5] == b"%PDF-"
    opened = pymupdf.open(stream=content, filetype="pdf")
    # 紧凑表格：多条记录连续排（不再每条记录一页）
    assert opened.page_count == 1
    # 照片缩略图完整嵌入（每条记录一张）
    assert sum(len(page.get_images()) for page in opened) == 2
    # 页眉与字段名中文不乱码
    assert "废旧物资" in opened[0].get_text()
    assert "放置日期" in opened[0].get_text()
    assert "201-1车间" in opened[0].get_text()
    assert "201-2车间" in opened[0].get_text()


def test_pdf_empty_records_rejected() -> None:

    from app.core.exceptions import AppException
    from app.modules.administration.pdf_export_service import build_records_pdf

    try:
        build_records_pdf(
            title="废旧物资",
            columns=_columns(),
            records=[],
            avatar_objects={},
            attachment_payloads={},
        )
    except AppException as exc:
        assert exc.status_code == 400
    else:
        raise AssertionError("expected AppException when no records")


def test_pdf_missing_attachment_payload_is_skipped() -> None:
    """附件下载失败的记录仍导出文本，不中断整个 PDF。"""
    content = build_records_pdf(
        title="废旧物资",
        columns=_columns(),
        records=_records(1),
        avatar_objects={},
        attachment_payloads={},  # 全部缺失
    )
    opened = pymupdf.open(stream=content, filetype="pdf")
    assert opened.page_count == 1
    assert "放置日期" in opened[0].get_text()


def test_pdf_header_wraps_and_fonts_uniform() -> None:
    """长表头折行后仍完整可见；字体统一为宋体+Times(无全角混排)。"""
    columns = [
        ("是否为固定资产", "是否为固定资产"),
        ("放置日期", "放置日期"),
    ]
    records = [
        {
            "record_id": "rec-0",
            "fields": {"是否为固定资产": "否", "放置日期": 1782230400000},
        }
    ]
    content = build_records_pdf(
        title="废旧物资",
        columns=columns,
        records=records,
        avatar_objects={},
        attachment_payloads={},
    )
    opened = pymupdf.open(stream=content, filetype="pdf")
    # 表头折行成多行文本,去换行后应完整
    flat_text = opened[0].get_text().replace("\n", "")
    assert "是否为固定资产" in flat_text
    fonts = set()
    for block in opened[0].get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                fonts.add(span["font"])
    assert fonts <= {"Song", "Times-Roman"}


def test_pdf_thumbnails_stay_in_cell() -> None:
    """多图列缩略图按列宽均分方图，单图宽度不超上限(不出格)。"""
    tokens = [
        {"name": f"p{i}.jpeg", "file_token": f"tok-{i}", "type": "image/jpeg"}
        for i in range(3)
    ]
    records = [{"record_id": "rec-0", "fields": {"废旧物资照片": tokens}}]
    payloads = {
        ("rec-0", "废旧物资照片", f"tok-{i}"): _png_bytes() for i in range(3)
    }
    content = build_records_pdf(
        title="废旧物资",
        columns=[("废旧物资照片", "废旧物资照片")],
        records=records,
        avatar_objects={},
        attachment_payloads=payloads,
    )
    opened = pymupdf.open(stream=content, filetype="pdf")
    # 三张 PNG 字节相同会被 pymupdf 去重成同一 xref,按位置去重
    seen: set[tuple[float, float, float, float]] = set()
    for image in opened[0].get_images(full=True):
        for rect in opened[0].get_image_rects(image[0]):
            seen.add(tuple(rect))
    assert len(seen) == 3
    assert all(width_height[2] - width_height[0] <= 44.1 for width_height in seen)
