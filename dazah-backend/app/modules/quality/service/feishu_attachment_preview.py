"""质量飞书附件预览的文本规则与业务错误。"""

from __future__ import annotations

import os

from app.core.exceptions import AppException
from app.platform.storage import preview

PREVIEW_TEXT_EXTS = frozenset({".txt", ".log", ".md", ".json", ".xml", ".yaml", ".yml"})
PREVIEWABLE_EXTS = preview.PREVIEWABLE_EXTS | PREVIEW_TEXT_EXTS

# 文本预览体积上限（超出提示下载，避免把大文件塞进 iframe）
_TEXT_PREVIEW_MAX_BYTES = 2 * 1024 * 1024
_TEXT_DECODE_ENCODINGS = ("utf-8", "gb18030", "utf-16")

__all__ = [
    "PREVIEWABLE_EXTS",
    "decode_text_preview",
    "resolve_preview_content",
]


def decode_text_preview(content: bytes) -> str:
    """把文本附件字节解码为可显示的字符串（UTF-8/GB18030/UTF-16 依次尝试）。"""
    for encoding in _TEXT_DECODE_ENCODINGS:
        try:
            return content.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return content.decode("utf-8", errors="replace")


def resolve_preview_content(
    content: bytes, content_type: str, filename: str
) -> tuple[bytes, str, str]:
    """按扩展名把附件字节转换为浏览器可呈现内容。

    返回 (content, content_type, filename)。
    office 文档转 PDF（文件名同步改为 .pdf）；转换失败抛 502；
    不支持的扩展名抛 400 提示下载。
    """
    ext = os.path.splitext(filename)[1].lower()
    if ext not in PREVIEWABLE_EXTS:
        raise AppException(
            message="该格式暂不支持在线预览，请下载后查看", status_code=400
        )
    if ext in PREVIEW_TEXT_EXTS:
        if len(content) > _TEXT_PREVIEW_MAX_BYTES:
            raise AppException(
                message="文本内容过大，请下载后查看", status_code=400
            )
        text = decode_text_preview(content)
        return text.encode("utf-8"), "text/plain; charset=utf-8", filename
    try:
        return preview.resolve_preview_content(
            content,
            filename,
            image_content_type=content_type,
            preserve_file_name=True,
        )
    except preview.OfficePreviewConversionError:
        raise AppException(
            message="文档转换失败，请下载后查看", status_code=502
        ) from None
