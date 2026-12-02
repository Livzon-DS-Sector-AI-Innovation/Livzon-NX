"""Quality's policy for previewing Feishu attachments."""

import pytest

from app.core.exceptions import AppException
from app.modules.quality.service.feishu_attachment_preview import (
    PREVIEWABLE_EXTS,
    resolve_preview_content,
)


@pytest.mark.parametrize(
    "suffix", [".txt", ".log", ".md", ".json", ".xml", ".yaml", ".yml"]
)
def test_text_formats_decode_to_utf8(suffix: str) -> None:
    filename = f"记录{suffix}"
    text = "中文校准记录\nline2"
    assert suffix in PREVIEWABLE_EXTS
    assert resolve_preview_content(text.encode("gb18030"), "", filename) == (
        text.encode("utf-8"),
        "text/plain; charset=utf-8",
        filename,
    )


def test_text_preview_size_boundary() -> None:
    sample = b"x" * (2 * 1024 * 1024)
    assert resolve_preview_content(sample, "", "记录.txt")[0] == sample

    with pytest.raises(AppException, match="下载") as error:
        resolve_preview_content(sample + b"x", "", "记录.txt")
    assert error.value.status_code == 400


@pytest.mark.parametrize(
    ("name", "provider_mime", "expected_mime"),
    [
        ("照片.jpg", "image/pjpeg", "image/pjpeg"),
        ("照片.jpg", "application/octet-stream", "image/jpeg"),
        ("报告.pdf", "application/octet-stream", "application/pdf"),
        (" .pdf", "application/octet-stream", "application/pdf"),
    ],
)
def test_binary_preview_retains_response_name_and_image_type(
    name: str, provider_mime: str, expected_mime: str
) -> None:
    assert resolve_preview_content(b"content", provider_mime, name) == (
        b"content",
        expected_mime,
        name,
    )
