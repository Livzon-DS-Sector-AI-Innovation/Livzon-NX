"""Local quality rules for regulatory display summaries."""

import re

_PLACEHOLDER_SUMMARY_MARKERS = (
    "系统已完成抓取整理",
    "概述gmp实施要求",
    "检查重点及生产企业质量体系要求",
    "inspection focus and quality system expectations",
    "this guideline explains gmp implementation",
)


def looks_like_placeholder_summary(text: str | None) -> bool:
    normalized = re.sub(r"\s+", " ", text or "").strip().lower()
    return any(marker in normalized for marker in _PLACEHOLDER_SUMMARY_MARKERS)


def has_summary_content(text: str | None) -> bool:
    return bool(text and text.strip() and not looks_like_placeholder_summary(text))
