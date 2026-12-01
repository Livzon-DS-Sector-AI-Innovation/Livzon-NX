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


# ---------------------------------------------------------------------------
# 纯函数分支
# ---------------------------------------------------------------------------


def test_person_entries_variants() -> None:
    from app.modules.administration.pdf_export_service import _person_entries

    assert _person_entries("not-a-list") == []
    assert _person_entries([]) == []
    assert _person_entries([{"name": "缺邮箱"}, "裸文本"]) == []
    assert _person_entries(
        [{"email": "a@x.cn", "name": "甲"}, {"email": "b@x.cn"}]
    ) == [("a@x.cn", "甲"), ("b@x.cn", "")]


def test_image_names_variants() -> None:
    from app.modules.administration.pdf_export_service import _image_names

    assert _image_names("x") == []
    assert _image_names([{"file_token": "t1", "type": "image/png"}]) == ["t1"]
    assert _image_names([{"file_token": "t2", "name": "报告.pdf"}]) == []
    assert _image_names([{"file_token": "t3", "name": "扫描件.JPG"}]) == ["t3"]
    assert _image_names([{"name": "缺token.jpg"}]) == []


def test_format_cell_branches() -> None:
    from app.modules.administration.pdf_export_service import _format_cell

    assert _format_cell(None) == ""
    assert _format_cell(True) == "是"
    assert _format_cell(False) == "否"
    assert _format_cell(1.5) == "1.5"
    assert _format_cell(42) == "42"
    assert _format_cell("纯文本") == "纯文本"
    # 13 位毫秒 → 东八区时间文本；整日时刻去掉 00:00:00 尾巴
    midnight = 1750684800000  # 2025-06-24 00:00 UTC+8 前，无尾删
    formatted = _format_cell(midnight)
    assert formatted.startswith("2025-06-")
    assert _format_cell(1782230400000).startswith("2026-06-24")
    # 人员列：邮箱记录 → 姓名顿号连接
    assert _format_cell([{"email": "a"}], persons=[("a", "甲"), ("b", "乙")]) == (
        "甲、乙"
    )
    # 多选/文本片段列表
    assert _format_cell([{"name": "选项A"}]) == "选项A"
    assert _format_cell([{"text": "片段"}]) == "片段"
    assert _format_cell([{"text": [{"text": "关"}, {"text": "于"}]}]) == "关于"
    assert _format_cell(["裸字符串", 3, None]) == "裸字符串、3"
    assert _format_cell([{"其他": 1}]) == ""
    # 字典回退键序 text/name/value，再退 str()
    assert _format_cell({"text": "甲"}) == "甲"
    assert _format_cell({"name": "乙"}) == "乙"
    assert _format_cell({"value": 7}) == "7"
    assert _format_cell({"无": "匹配"}) == str({"无": "匹配"})


def test_field_kind_inference() -> None:
    from app.modules.administration.pdf_export_service import _field_kind

    def records(fields: Any) -> list[dict[str, Any]]:
        return [{"fields": fields}]

    assert _field_kind("序号", records({"序号": 1})) == "index"
    assert (
        _field_kind(
            "照片", records({"照片": [{"file_token": "t", "type": "image/jpeg"}]})
        )
        == "image"
    )
    assert _field_kind("人员", records({"人员": [{"email": "a@x.cn"}]})) == "person"
    assert _field_kind("日期", records({"日期": 1782230400000})) == "date"
    assert _field_kind("数量", records({"数量": 12})) == "number"
    assert _field_kind("是否", records({"是否": "是"})) == "bool"
    assert _field_kind("备注", records({"备注": "一句话"})) == "text"
    assert _field_kind("备注", records({"备注": "很长的" * 30})) == "long"


def test_pick_font_ascii_vs_cjk() -> None:
    from app.modules.administration.pdf_export_service import _pick_font

    assert _pick_font("abc-123") == "tiro"
    assert _pick_font("中文字段") == "china-ss"
    assert _pick_font("") == "china-ss"


# ---------------------------------------------------------------------------
# 端到端排版分支
# ---------------------------------------------------------------------------


def test_pdf_multipage_truncates_extra_persons_and_images() -> None:
    """多行翻页、人员>2 与图片>3 的 +N 截断、头像与姓名同绘。"""
    columns = [
        ("放置日期", "放置日期"),
        ("责任人", "责任人"),
        ("物资照片", "物资照片"),
        ("处理说明", "处理说明"),
    ]
    records: list[dict[str, Any]] = []
    payloads: dict[tuple[str, str, str], bytes] = {}
    for index in range(60):
        people = [
            {"email": f"user{j}@x.cn", "name": f"员{j}"} for j in range(3)
        ]
        photos = [
            {
                "file_token": f"token-{index}-{j}",
                "type": "image/jpeg",
                "name": f"p{j}.jpeg",
            }
            for j in range(5)
        ]
        records.append(
            {
                "record_id": f"rec-{index}",
                "fields": {
                    "放置日期": 1782230400000 + index * 86_400_000,
                    "责任人": people,
                    "物资照片": photos,
                    "处理说明": "处理说明" * 40,
                },
            }
        )
        for j in range(5):
            payloads[(f"rec-{index}", "物资照片", f"token-{index}-{j}")] = (
                _png_bytes()
            )
    avatar = _png_bytes()
    content = build_records_pdf(
        title="废旧物资",
        columns=columns,
        records=records,
        avatar_objects={f"user{j}@x.cn": (avatar, 24, 24) for j in range(3)},
        attachment_payloads=payloads,
    )
    assert content[:5] == b"%PDF-"
    opened = pymupdf.open(stream=content, filetype="pdf")
    assert opened.page_count >= 2
    text = "".join(page.get_text() for page in opened)
    assert "+1" in text  # 人员 3 > 2 → 截断提示
    assert "+2" in text  # 图片 5 > 3 → 截断提示
    assert "员0" in text and "员1" in text  # 头像旁姓名


def test_pdf_squeezes_long_column_when_rigid_columns_crowd() -> None:
    """刚性列(多图)挤占页宽时，长文本列压到保底宽度而不是溢出。"""
    image_columns = [(f"照片{j}", f"照片{j}") for j in range(8)]
    columns = image_columns + [("处理说明", "处理说明")]
    photos = [
        {"file_token": f"token-{j}", "type": "image/jpeg", "name": f"p{j}.jpeg"}
        for j in range(8)
    ]
    payloads = {
        ("rec-0", f"照片{j}", f"token-{j}"): _png_bytes() for j in range(8)
    }
    records = [
        {
            "record_id": "rec-0",
            "fields": {"处理说明": "挤压试验说明文本" * 10, **{
                f"照片{j}": photos[j] for j in range(8)
            }},
        }
    ]
    content = build_records_pdf(
        title="废旧物资",
        columns=columns,
        records=records,
        avatar_objects={},
        attachment_payloads=payloads,
    )
    opened = pymupdf.open(stream=content, filetype="pdf")
    assert opened.page_count == 1
    assert "处理说明" in opened[0].get_text().replace("\n", "")
