"""镜像台账 PDF 导出（紧凑表格：全部列横向铺满一页，多行连续省纸）。

页面为 A4 横向台账表格：表头每页重复（长表头自动换行）、全网格线、
按筛选/排序逐行连续排列；照片列嵌按列宽均分的方图缩略图（每格最多
3 张，超出以 +N 计，严格限制在格内），人员列嵌头像+姓名；日期只显示
日期。同页放不下的行自动翻页并重复表头。
"""

import io
import logging
import math
import re
from typing import Any

from app.core.exceptions import AppException
from app.modules.administration.export_service import _downscale_image

logger = logging.getLogger("dazah.administration.pdf")

PAGE_W = 842
PAGE_H = 595
MARGIN = 16
HEADER_MIN_H = 22
_BOTTOM = PAGE_H - MARGIN
_TABLE_W = PAGE_W - 2 * MARGIN
_FONT = "china-ss"
_AVATAR = 16
#: PDF 内图片显示尺寸上限（pt）
_PDF_IMG_W = 300
_PDF_IMG_H = 210


def _person_entries(value: Any) -> list[tuple[str, str]]:
    if not isinstance(value, list):
        return []
    entries = []
    for item in value:
        if isinstance(item, dict) and item.get("email"):
            entries.append((str(item["email"]), str(item.get("name") or "")))
    return entries


def _image_names(value: Any) -> list[str]:

    if not isinstance(value, list):
        return []
    pattern = re.compile(r"\.(jpe?g|png|gif|webp|bmp)$", re.IGNORECASE)
    names = []
    for item in value:
        if not isinstance(item, dict) or not item.get("file_token"):
            continue
        if str(item.get("type", "")).startswith("image/") or pattern.search(
            str(item.get("name", ""))
        ):
            names.append(str(item.get("file_token")))
    return names


def _format_cell(value: Any, persons: list[tuple[str, str]] | None = None) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, int | float):
        number = float(value)
        if 1e12 <= number < 1e14:
            from datetime import datetime, timedelta, timezone

            local = datetime.fromtimestamp(
                number / 1000, tz=timezone(timedelta(hours=8))
            )
            text = local.strftime("%Y-%m-%d %H:%M:%S")
            return text.removesuffix(" 00:00:00")
        return f"{number:g}" if isinstance(value, float) else str(value)
    if isinstance(value, str):
        return value
    if persons is not None:
        return "、".join(name for _email, name in persons)
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):
                text = item.get("name") or item.get("text") or ""
                if isinstance(text, list):
                    text = "".join(
                        str(part.get("text") or "")
                        if isinstance(part, dict)
                        else str(part)
                        for part in text
                    )
                if text:
                    parts.append(str(text))
            elif item is not None:
                parts.append(str(item))
        return "、".join(parts)
    if isinstance(value, dict):
        for key in ("text", "name", "value"):
            if key in value:
                return _format_cell(value[key])
        return str(value)
    return str(value)


def _pick_font(text: str) -> str:
    """中文统一内置宋体(china-ss)；纯 ASCII 的日期/数字用内置衬线
    Times(tiro)——半角宽度只约为宋体全角的一半，且与宋体同为衬线
    风格；两者均为 PDF 标准内置字体，无版权与字体文件部署问题。"""
    return "tiro" if text and all(ord(char) < 128 for char in text) else _FONT


def _visual_len(text: str) -> int:
    return sum(2 if ord(char) > 0x2E80 else 1 for char in text)


def _field_kind(field_name: str, records: list[dict[str, Any]]) -> str:
    """按当页数据推断列类型：date/image/person/bool/number/long/text。"""
    values = [record.get("fields", {}).get(field_name) for record in records]
    if field_name == "序号":
        return "index"
    if any(_image_names(value) for value in values):
        return "image"
    if any(
        isinstance(value, list)
        and value
        and all(isinstance(item, dict) and item.get("email") for item in value)
        for value in values
    ):
        return "person"
    numbers = [
        value
        for value in values
        if isinstance(value, int | float) and not isinstance(value, bool)
    ]
    non_empty = [value for value in values if value not in (None, "", [])]
    if non_empty and len(numbers) == len(non_empty):
        if all(1e12 <= float(number) < 1e14 for number in numbers):
            return "date"
        return "number"
    if all(
        isinstance(value, str) and value in ("是", "否", "")
        for value in values
    ):
        return "bool"
    longest = max((_visual_len(str(value)) for value in values if value), default=0)
    return "long" if longest > 24 else "text"



def build_records_pdf(
    *,
    title: str,
    columns: list[tuple[str, str]],
    records: list[dict[str, Any]],
    avatar_objects: dict[str, tuple[bytes, int, int]],
    attachment_payloads: dict[tuple[str, str, str], bytes | None],
) -> bytes:
    """紧凑表格式 PDF：全部列铺满页宽、一行一条记录、多行连续。"""
    import pymupdf

    if not records:
        raise AppException(message="当前筛选条件下没有可导出的记录", status_code=400)

    kinds = {
        field_name: _field_kind(field_name, records)
        for field_name, _header in columns
    }
    def _measure(text: str, fontsize: float = 8.5) -> float:
        if not text:
            return 0.0
        font = _pick_font(text)
        return pymupdf.get_text_length(text, fontname=font, fontsize=fontsize)

    widths: dict[str, float] = {}
    fixed_total = 0.0
    long_columns: list[str] = []
    for field_name, _header in columns:
        kind = kinds[field_name]
        if kind == "long":
            long_columns.append(field_name)
            continue
        if kind == "index":
            width = 30.0
        elif kind == "image":
            width = 88.0
        elif kind == "person":
            width = 62.0
        elif kind == "bool":
            width = max(_measure("否") + 12.0, 30.0)
        else:
            longest = 0.0
            for record in records:
                value = record.get("fields", {}).get(field_name)
                longest = max(longest, _measure(_format_cell(value)))
            width = min(max(longest + 10.0, 40.0), 190.0)
        widths[field_name] = width
        fixed_total += width

    # 日期/是/否等窄列按测量值固定不压缩；页宽富余或不足只由
    # 长文本列(text/long)吸收——窄列被压会重新折行。
    text_columns = [
        field_name for field_name, _header in columns
        if kinds[field_name] == "text"
    ]
    text_total = sum(widths[field_name] for field_name in text_columns)
    rigid_total = fixed_total - text_total

    long_width = 0.0
    if long_columns:
        spare = _TABLE_W - rigid_total - text_total
        long_width = max(110.0, spare / len(long_columns))
    flex_names = long_columns + text_columns
    for field_name in long_columns:
        widths[field_name] = long_width
    flex_plan = long_width * len(long_columns) + text_total
    avail_flex = _TABLE_W - rigid_total
    if flex_names and avail_flex < flex_plan:
        # 塞不下：仅压缩长文本列（保底宽度，避免无限压）
        ratio = max(avail_flex, 240.0) / flex_plan
        for field_name in flex_names:
            widths[field_name] *= ratio
    elif flex_names and avail_flex > flex_plan:
        # 有富余：均摊给长文本列，让表格铺满页宽
        bonus = (avail_flex - flex_plan) / len(flex_names)
        for field_name in flex_names:
            widths[field_name] += bonus

    # 表头自动换行：表头区高度按各列最深折行行数动态增高。
    # 行数按实际断行口径估算：每行容纳 floor(有效宽/全角字宽) 个字
    header_lines_max = 1
    for field_name, header in columns:
        effective_width = max(widths[field_name] - 8, 12.0)
        chars_per_line = max(1, int(effective_width // 9.0))
        char_count = max(1, round(_visual_len(header) / 2))
        lines = max(1, math.ceil(char_count / chars_per_line))
        header_lines_max = max(header_lines_max, lines)
    header_h = max(HEADER_MIN_H, header_lines_max * 11 + 9)
    top = MARGIN + header_h

    from PIL import Image as PILImage

    avatar_images: dict[str, tuple[bytes, int, int]] = {}
    for email, (content, width, height) in avatar_objects.items():
        buffer = io.BytesIO()
        try:
            PILImage.open(io.BytesIO(content)).save(buffer, format="PNG")
            avatar_images[email] = (buffer.getvalue(), width, height)
        except Exception:
            logger.info("export avatar image build failed: %s", email)

    doc = pymupdf.open()  # type: ignore[no-untyped-call]
    page_no = 0

    def _new_page() -> Any:
        nonlocal page_no
        page_no += 1
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        page.insert_text(
            (MARGIN, MARGIN + 12),
            f"{title} · 第 {page_no} 页",
            fontsize=10,
            fontname=_FONT,
            color=(0.25, 0.25, 0.25),
        )
        page.draw_rect(
            (MARGIN, MARGIN, PAGE_W - MARGIN, top),
            fill=(0.92, 0.92, 0.94),
            color=(0.4, 0.4, 0.4),
            width=0.7,
        )
        x: float = MARGIN
        for field_name, header in columns:
            header_rect = (x + 3, MARGIN + 3, x + widths[field_name] - 3, top - 2)
            leftover = page.insert_textbox(  # 表头自动换行(居中)
                header_rect,
                header,
                fontsize=8.5,
                fontname=_FONT,
                color=(0.1, 0.1, 0.1),
                align=pymupdf.TEXT_ALIGN_CENTER,
            )
            if leftover and leftover < 0:
                # 高度不够时缩小字号重试，不静默丢字
                page.insert_textbox(
                    header_rect,
                    header,
                    fontsize=7,
                    fontname=_FONT,
                    color=(0.1, 0.1, 0.1),
                    align=pymupdf.TEXT_ALIGN_CENTER,
                )
            x += widths[field_name]
            if x < PAGE_W - MARGIN - 1:
                page.draw_line(
                    (x, MARGIN), (x, top), color=(0.4, 0.4, 0.4), width=0.5
                )
        return page

    page = _new_page()
    y: float = top

    def _cell_text_height(text: str, width: float) -> float:
        ascii_only = all(ord(char) < 128 for char in text)
        per_line_units = max(1.0, width / (2.2 if ascii_only else 4.6))
        total_units = max(1, _visual_len(text))
        lines = max(1, math.ceil(total_units / per_line_units))
        return lines * 12 + 6

    for record in records:
        record_fields = record.get("fields") or {}
        record_id = str(record.get("record_id"))

        row_height: float = 44.0
        cell_texts: dict[str, str] = {}
        cell_fonts: dict[str, str] = {}
        cell_tokens: dict[str, list[str]] = {}
        cell_persons: dict[str, list[tuple[str, str]]] = {}
        for field_name, _header in columns:
            value = record_fields.get(field_name)
            kind = kinds[field_name]
            tokens = _image_names(value) if kind == "image" else []
            persons = _person_entries(value) if kind == "person" else []
            if kind == "image":
                # 照片列只画缩略图，文件名不进文本，避免撑高行
                text = ""
            elif persons:
                text = _format_cell(value, persons)
            else:
                text = _format_cell(value)
            cell_texts[field_name] = text
            cell_fonts[field_name] = _pick_font(text)
            cell_tokens[field_name] = tokens
            cell_persons[field_name] = persons
            needed_height: float = _cell_text_height(text, widths[field_name] - 8)
            if tokens:
                # 缩略图按列宽均分方图，行高上限随列宽（单行横排，超出 +N）
                n_shown = min(3, len(tokens))
                thumb_cap = min(
                    44.0,
                    (widths[field_name] - 6 - (n_shown - 1) * 4) / n_shown,
                )
                needed_height = max(needed_height, thumb_cap + 10)
            if persons:
                needed_height = max(needed_height, _AVATAR + 12)
            row_height = max(row_height, needed_height)

        if y + row_height > _BOTTOM:
            page = _new_page()
            y = top

        # 逐列内容
        x: float = MARGIN
        for field_name, _header in columns:
            kind = kinds[field_name]
            col_width = widths[field_name]
            text = cell_texts[field_name]
            cell_font = cell_fonts[field_name]
            if kind == "image":
                shown_tokens = cell_tokens[field_name][:3]
                # 缩略图严格限制在格内：按列宽均分方图，多图等宽并排
                n_shown = max(1, len(shown_tokens))
                thumb_w = min(
                    44.0, (col_width - 6 - (n_shown - 1) * 4) / n_shown
                )
                thumb_h = thumb_w
                for image_index, token in enumerate(shown_tokens):
                    payload = attachment_payloads.get(
                        (record_id, field_name, token)
                    )
                    if not payload:
                        continue
                    # 统一经 PIL 转 JPEG：飞书原图可能为 pymupdf 不识别的格式
                    prepared = _downscale_image(payload, _PDF_IMG_W, _PDF_IMG_H)
                    if not prepared:
                        continue
                    image_bytes, _image_w, _image_h = prepared
                    left = x + 3 + image_index * (thumb_w + 4)
                    rect = pymupdf.Rect(  # type: ignore[no-untyped-call]
                        left,
                        y + (row_height - thumb_h) / 2,
                        left + thumb_w,
                        y + (row_height + thumb_h) / 2,
                    )
                    page.insert_image(rect, stream=image_bytes)
                if len(cell_tokens[field_name]) > 3:
                    page.insert_text(
                        (x + 3 + 3 * (thumb_w + 4), y + row_height / 2 + 3),
                        f"+{len(cell_tokens[field_name]) - 3}",
                        fontsize=7,
                        fontname=_FONT,
                        color=(0.35, 0.35, 0.35),
                    )
            elif kind == "person" and cell_persons[field_name]:
                offset_x: float = 3
                shown = cell_persons[field_name][:2]
                for email, name in shown:
                    avatar_entry = (
                        avatar_images.get(email) if avatar_images else None
                    )
                    if avatar_entry:
                        rect = pymupdf.Rect(  # type: ignore[no-untyped-call]
                            x + offset_x,
                            y + (row_height - _AVATAR) / 2,
                            x + offset_x + _AVATAR,
                            y + (row_height + _AVATAR) / 2,
                        )
                        page.insert_image(rect, stream=avatar_entry[0])
                        offset_x += _AVATAR + 3
                    if name:
                        page.insert_text(
                            (x + offset_x, y + row_height / 2 + 3),
                            name,
                            fontsize=8.5,
                            fontname=_FONT,
                            color=(0.1, 0.1, 0.1),
                        )
                        offset_x += _visual_len(name) * 4.4 + 8
                if len(cell_persons[field_name]) > 2:
                    page.insert_text(
                        (x + offset_x, y + row_height / 2 + 3),
                        f"+{len(cell_persons[field_name]) - 2}",
                        fontsize=7.5,
                        fontname=_FONT,
                        color=(0.35, 0.35, 0.35),
                    )
            elif text:
                page.insert_textbox(
                    (x + 3, y + 3, x + col_width - 3, y + row_height - 2),
                    text,
                    fontsize=8.5,
                    fontname=cell_font,
                    color=(0.1, 0.1, 0.1),
                    lineheight=1.15,
                )
            x += col_width

        y += row_height

        # 行网格：横线 + 列竖线
        page.draw_line(
            (MARGIN, y), (PAGE_W - MARGIN, y), color=(0.6, 0.6, 0.6), width=0.5
        )
        x = MARGIN
        for field_name, _header in columns:
            x += widths[field_name]
            if x < PAGE_W - MARGIN:
                page.draw_line(
                    (x, top), (x, min(y, _BOTTOM)), color=(0.6, 0.6, 0.6), width=0.5
                )
        page.draw_line(
            (PAGE_W - MARGIN, top),
            (PAGE_W - MARGIN, min(y, _BOTTOM)),
            color=(0.6, 0.6, 0.6),
            width=0.5,
        )

    return doc.tobytes(garbage=3, deflate=True)  # type: ignore[no-untyped-call,no-any-return]
