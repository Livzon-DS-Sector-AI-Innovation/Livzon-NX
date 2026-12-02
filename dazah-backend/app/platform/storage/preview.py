"""通用附件在线预览内容解析（平台共享，无业务归属）。

把附件字节转换为浏览器可直接呈现的内容：
- 图片（jpg/png/gif/webp/bmp）原样返回（inline）；
- PDF 原样返回；
- doc/docx/wps 等 office 文档用 LibreOffice headless 转 PDF 后返回；
- 其余扩展名不支持在线预览，由调用方返回 4xx 提示下载。

权限、缓存、审计和 HTTP 错误由调用方负责。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

PREVIEW_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"})
PREVIEW_PDF_EXTS = frozenset({".pdf"})
PREVIEW_OFFICE_EXTS = frozenset(
    {".doc", ".docx", ".wps", ".xls", ".xlsx", ".csv", ".ppt", ".pptx"}
)
PREVIEWABLE_EXTS = PREVIEW_IMAGE_EXTS | PREVIEW_PDF_EXTS | PREVIEW_OFFICE_EXTS

# soffice 子进程超时（秒）；转换失败换新 profile 重试一次
_SOFFICE_TIMEOUT = 60
_SOFFICE_RETRIES = 1
_DOC_CONVERTER_BIN = os.environ.get("DOC_CONVERTER_BIN", "")

_IMAGE_MIME_BY_EXT = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}

__all__ = [
    "PREVIEWABLE_EXTS",
    "OfficePreviewConversionError",
    "convert_office_to_pdf",
    "resolve_preview_content",
]


class OfficePreviewConversionError(ValueError):
    """An Office document could not be rendered as PDF."""


def _find_soffice() -> str | None:
    if _DOC_CONVERTER_BIN and os.path.exists(_DOC_CONVERTER_BIN):
        return _DOC_CONVERTER_BIN
    for name in ("soffice", "libreoffice"):
        path = shutil.which(name)
        if path:
            return path
    return None


def _flatten_file_name(file_name: str) -> str:
    """附件名压平为纯文件名：来自外部元数据，禁止携带路径分隔符。"""
    flat = os.path.basename(str(file_name).replace("\\", "/")).strip()
    return flat or "attachment.doc"


def convert_office_to_pdf(content: bytes, file_name: str) -> bytes:
    """LibreOffice headless office 文档 → PDF 字节；失败返回空字节。

    每次调用使用独立的 profile 和会话。失败或超时后换新 profile 重试一次。
    """
    soffice = _find_soffice()
    if not soffice:
        return b""
    flat_name = _flatten_file_name(file_name)
    for _attempt in range(_SOFFICE_RETRIES + 1):
        with tempfile.TemporaryDirectory() as tmp_dir:
            src_path = os.path.join(tmp_dir, flat_name)
            out_dir = os.path.join(tmp_dir, "out")
            os.makedirs(out_dir, exist_ok=True)
            with open(src_path, "wb") as f:
                f.write(content)
            try:
                result = subprocess.run(
                    [
                        soffice,
                        "--headless",
                        f"-env:UserInstallation={Path(tmp_dir).joinpath('lo_profile').as_uri()}",
                        "--convert-to",
                        "pdf",
                        "--outdir",
                        out_dir,
                        src_path,
                    ],
                    capture_output=True,
                    timeout=_SOFFICE_TIMEOUT,
                    check=False,
                    start_new_session=True,
                )
            except (subprocess.SubprocessError, OSError):
                continue
            if result.returncode != 0:
                continue
            base = os.path.splitext(flat_name)[0] or "attachment"
            pdf_path = os.path.join(out_dir, f"{base}.pdf")
            if os.path.exists(pdf_path):
                with open(pdf_path, "rb") as f:
                    return f.read()
    return b""


def resolve_preview_content(
    content: bytes,
    file_name: str,
    *,
    image_content_type: str = "",
    preserve_file_name: bool = False,
) -> tuple[bytes, str, str]:
    """按扩展名把附件字节转换为浏览器可呈现内容。

    返回 (content, content_type, filename)。Office 转换失败抛出
    OfficePreviewConversionError。不支持的扩展名抛出 ValueError。
    调用方可保留响应文件名和已有图片 MIME 类型。写入转换临时目录前始终压平文件名。
    """
    name = file_name if preserve_file_name else _flatten_file_name(file_name)
    stem, suffix = os.path.splitext(name)
    ext = suffix.lower()
    if ext in PREVIEW_IMAGE_EXTS:
        mime = (
            image_content_type
            if image_content_type.startswith("image/")
            else _IMAGE_MIME_BY_EXT[ext]
        )
        return content, mime, name
    if ext in PREVIEW_PDF_EXTS:
        return content, "application/pdf", name
    if ext in PREVIEW_OFFICE_EXTS:
        pdf_bytes = convert_office_to_pdf(content, name)
        if not pdf_bytes:
            raise OfficePreviewConversionError(
                f"「{name}」转 PDF 失败，暂不支持在线预览"
            )
        return pdf_bytes, "application/pdf", f"{stem or 'attachment'}.pdf"
    raise ValueError(f"「{name}」格式暂不支持在线预览，请下载后查看")
