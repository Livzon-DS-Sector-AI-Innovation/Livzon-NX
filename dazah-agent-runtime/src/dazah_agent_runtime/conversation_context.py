"""Bounded history selection independent of the application's storage and model."""

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Literal

HISTORY_LOOKBACK = 96
HISTORY_ENTRY_CHARS = 2000
RECENT_BUDGET_CHARS = 12000
SUMMARY_CHARS = 2400
SUMMARY_INPUT_ENTRY_CHARS = 240
SUMMARY_BATCH = 8
REFERENCE_PATTERN = re.compile(
    r'(代号|编号|批号|工单号|单号|参考号|标识)\s*(?:为|是|[:：])\s*'
    r'[`"“]?([A-Za-z0-9][A-Za-z0-9_./-]{2,31})(?![A-Za-z0-9_./-])'
)


@dataclass(frozen=True)
class HistoryEntry:
    id: str
    role: Literal["user", "assistant"]
    content: str


def split_history(
    history: list[HistoryEntry],
) -> tuple[list[HistoryEntry], list[HistoryEntry]]:
    # Keep the prefix stable across new turns until another batch is complete.
    cutoff = max(0, (len(history) - SUMMARY_BATCH) // SUMMARY_BATCH) * SUMMARY_BATCH
    if cutoff == 0 and sum(len(entry.content) for entry in history) > (
        RECENT_BUDGET_CHARS
    ):
        cutoff = max(0, len(history) - SUMMARY_BATCH // 2)
    return history[:cutoff], history[cutoff:]


def history_fingerprint(history: list[HistoryEntry]) -> str:
    material = [(entry.id, entry.role, entry.content) for entry in history]
    return hashlib.sha256(json.dumps(material, ensure_ascii=False).encode()).hexdigest()


def exact_references(history: list[HistoryEntry]) -> list[str]:
    """Copy labeled reference values without asking the model to transcribe them."""
    found: dict[str, None] = {}
    for entry in reversed(history):
        if entry.role == "user":
            for label, value in REFERENCE_PATTERN.findall(entry.content):
                found.setdefault(f"{label}：{value}", None)
                if len(found) >= 8:
                    return list(found)
    return list(found)


def context_messages(
    history: list[HistoryEntry], max_entry_chars: int
) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = []
    for entry in history:
        text = entry.content
        if len(text) > max_entry_chars:
            head = max_entry_chars * 2 // 3
            tail = max_entry_chars - head - 1
            text = text[:head] + "…" + text[-tail:]
        messages.append({"role": entry.role, "content": text})
    return messages
