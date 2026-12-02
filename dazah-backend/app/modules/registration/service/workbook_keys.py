"""Stable identifiers shared by registration workbooks."""

import hashlib
import re


def build_workbook_key(text: str) -> str:
    ascii_text = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    if ascii_text:
        return ascii_text
    return hashlib.md5(text.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]


def build_unique_column_key(label: str, used_keys: set[str]) -> str:
    base_key = build_workbook_key(label)
    candidate = base_key
    suffix = 2
    while candidate in used_keys:
        candidate = f"{base_key}_{suffix}"
        suffix += 1
    used_keys.add(candidate)
    return candidate
