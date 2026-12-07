"""Preserve source and coverage for business-tool results across turns."""

import json
import re
from collections import Counter
from hashlib import sha256
from typing import Literal

from dazah_agent_runtime.workflow import MAX_PRIMARY_STEPS, MAX_SUPPLEMENTAL_STEPS
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from .tools import ResultKind

MAX_QUERY_EVIDENCE_CHARS = 10_000
MAX_QUERY_SOURCES = MAX_PRIMARY_STEPS + MAX_SUPPLEMENTAL_STEPS
MAX_GROUP_LABEL_CHARS = 120
_RECORD_LIST_KEYS = ("rows", "records", "items", "data")
_PAGE_KEYS = {"page", "page_size", "total", "has_more", "offset", "next_offset"}
_IDENTIFIER = re.compile(
    r"(?<![A-Za-z0-9_./-])[A-Za-z0-9][A-Za-z0-9_./-]{2,63}"
    r"(?![A-Za-z0-9_./-])"
)


ScanStatus = Literal[
    "complete", "budget_exhausted", "timeout", "inconsistent", "unavailable",
]


class QueryCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    pages_read: int = Field(ge=1)
    rows_read: int = Field(ge=0)
    status: ScanStatus
    next_page: int | None = Field(default=None, ge=2)


class QuerySource(BaseModel):
    """Source and coverage of a successful tool call."""

    model_config = ConfigDict(extra="forbid", strict=True)

    operation: str = Field(min_length=1, max_length=120)
    result_kind: ResultKind
    page_key: str | None = Field(default=None, min_length=1, max_length=160)
    rows_returned: int | None = Field(default=None, ge=0)
    rows_presented: int | None = Field(default=None, ge=0)
    total: int | None = Field(default=None, ge=0)
    page: int | None = Field(default=None, ge=1)
    page_size: int | None = Field(default=None, ge=1)
    offset: int | None = Field(default=None, ge=0)
    next_offset: int | None = Field(default=None, ge=0)
    total_characters: int | None = Field(default=None, ge=0)
    has_more: bool | None = None
    filtered_by: list[str] | None = Field(default=None, max_length=30)
    coverage: QueryCoverage | None = None

    def prompt_data(self) -> dict[str, JsonValue]:
        return self.model_dump(mode="json", exclude_none=True)

    @property
    def confirms_no_matching_records(self) -> bool:
        if (
            self.rows_returned != 0 or self.total not in (None, 0)
            or self.has_more or self.next_offset is not None
        ):
            return False
        if self.coverage is not None:
            return self.coverage.status == "complete" and self.coverage.rows_read == 0
        if self.total == 0:
            return True
        if self.page not in (None, 1) or self.offset not in (None, 0):
            return False
        return self.has_more is False or (
            self.result_kind == "records"
            and self.page is None and self.page_size is None and self.offset is None
        )


def parse_query_sources(value: object) -> list[QuerySource]:
    if not isinstance(value, list):
        return []
    sources = []
    for item in value[:MAX_QUERY_SOURCES]:
        try:
            sources.append(QuerySource.model_validate(item))
        except ValidationError:
            continue
    return sources


def _record_list(data: dict[str, JsonValue]) -> tuple[str, list[JsonValue]] | None:
    for key in _RECORD_LIST_KEYS:
        if isinstance(rows := data.get(key), list):
            return key, rows
    return None


def _count(value: JsonValue, *, minimum: int = 0) -> int | None:
    if type(value) is int and value >= minimum:
        return value
    return None


def describe_query_result(
    operation: str,
    result_kind: ResultKind,
    page_key: str | None,
    data: JsonValue,
    window: dict[str, JsonValue] | None,
    *,
    filtered_by: list[str] | None = None,
) -> QuerySource:
    envelope = data if isinstance(data, dict) else {}
    collection = _record_list(envelope)
    rows = data if isinstance(data, list) else (collection[1] if collection else None)
    returned = len(rows) if rows is not None else None
    metadata = envelope.get("meta")
    if not isinstance(metadata, dict):
        metadata = envelope.get("pagination")
    pagination = {**envelope, **metadata} if isinstance(metadata, dict) else envelope
    # A standalone aggregate may contain "total" for measures other than row count.
    page = _count(pagination.get("page"), minimum=1)
    page_size = _count(pagination.get("page_size"), minimum=1)
    offset = _count(pagination.get("offset"))
    paginated = page is not None or page_size is not None or offset is not None
    total = (
        _count(pagination.get("total")) if returned is not None and paginated else None
    )
    if total is not None and returned is not None and total < returned:
        total = None
    has_more = pagination.get("has_more")
    return QuerySource(
        operation=operation, result_kind=result_kind, page_key=page_key,
        rows_returned=returned,
        rows_presented=_count(window.get("included_rows")) if window else returned,
        total=total,
        page=page,
        page_size=page_size,
        offset=offset,
        next_offset=_count(pagination.get("next_offset")),
        total_characters=_count(pagination.get("total_characters")),
        has_more=has_more if isinstance(has_more, bool) else None,
        filtered_by=filtered_by,
    )


def _identifiers(message: str) -> set[str]:
    identifiers: set[str] = set()
    for match in _IDENTIFIER.finditer(message):
        value = match.group()
        if any(char.isdigit() for char in value) and any(
            char.isalpha() for char in value
        ):
            identifiers.add(value.casefold())
        if len(identifiers) == 12:
            break
    return identifiers


def _contains_identifier(value: JsonValue, identifiers: set[str]) -> bool:
    if isinstance(value, str):
        return value.strip().casefold() in identifiers
    if isinstance(value, dict):
        return any(_contains_identifier(item, identifiers) for item in value.values())
    if isinstance(value, list):
        return any(_contains_identifier(item, identifiers) for item in value)
    return False


def _compact(value: JsonValue) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class QueryScan:
    """Read one verified page at a time and keep bounded detail evidence."""

    def __init__(
        self, source: QuerySource, *, message: str, task: str, group_by: str | None,
    ) -> None:
        self.source = source
        self.group_by = group_by
        self.pages_read = 0
        self.rows_read = 0
        self.ungrouped = 0
        self.groups: Counter[str] = Counter()
        self.preview: list[JsonValue] = []
        self.matches: list[JsonValue] = []
        self.preview_remaining = MAX_QUERY_EVIDENCE_CHARS - 2
        self.matches_remaining = MAX_QUERY_EVIDENCE_CHARS - 2
        self.signatures: set[bytes] = set()
        self.record_ids: set[str] = set()
        self.identifiers = (
            (_identifiers(message) or _identifiers(task))
            if source.result_kind == "records" and group_by is None else set()
        )

    def add_page(self, data: JsonValue, source: QuerySource) -> bool:
        records = _record_list(data) if isinstance(data, dict) else None
        total = self.source.total
        page_size = self.source.page_size
        if (
            records is None or total is None or page_size is None
            or source.total != total or source.page_size != page_size
            or source.page != self.pages_read + 1
            or source.page_key != self.source.page_key
        ):
            return False
        _, rows = records
        expected_count = min(page_size, total - self.rows_read)
        has_more = self.rows_read + len(rows) < total
        if len(rows) != expected_count or (
            source.has_more is not None and source.has_more != has_more
        ):
            return False
        serialized_rows = _compact(rows).encode("utf-8", errors="surrogatepass")
        signature = sha256(serialized_rows).digest()
        record_ids = {
            _compact(value) for row in rows if isinstance(row, dict)
            and type(value := row.get("id")) in (str, int)
            and (not isinstance(value, str) or 0 < len(value) <= MAX_GROUP_LABEL_CHARS)
        }
        if signature in self.signatures or record_ids & self.record_ids:
            return False
        self.signatures.add(signature)
        self.record_ids.update(record_ids)

        for row in rows:
            if self.group_by is not None:
                value = row.get(self.group_by) if isinstance(row, dict) else None
                label = value.strip() if isinstance(value, str) else ""
                if label and len(label) <= MAX_GROUP_LABEL_CHARS:
                    self.groups[label] += 1
                else:
                    self.ungrouped += 1
                continue
            matched = bool(self.identifiers) and _contains_identifier(
                row, self.identifiers,
            )
            if self.preview_remaining > 1 or (matched and self.matches_remaining > 1):
                size = len(_compact(row))
                needed = size + bool(self.preview)
                if needed <= self.preview_remaining:
                    self.preview.append(row)
                    self.preview_remaining -= needed
                needed = size + bool(self.matches)
                if matched and needed <= self.matches_remaining:
                    self.matches.append(row)
                    self.matches_remaining -= needed
        self.pages_read += 1
        self.rows_read += len(rows)
        return True

    @property
    def next_page(self) -> int | None:
        if self.source.total is not None and self.rows_read < self.source.total:
            return self.pages_read + 1
        return None

    def finish(
        self, status: ScanStatus, first_data: JsonValue,
    ) -> tuple[str, dict[str, JsonValue] | None, QuerySource]:
        if self.group_by is not None:
            data: JsonValue = {
                "group_by": self.group_by, "ungrouped_rows": self.ungrouped,
                "data": [
                    {"value": label, "record_count": count}
                    for label, count in self.groups.items()
                ],
            }
            facts, window = fit_query_evidence(data, "", result_kind="statistics")
            presented = 0
        else:
            sample = self.matches or self.preview
            data = sample
            if isinstance(first_data, dict) and (records := _record_list(first_data)):
                envelope = {
                    key: value for key, value in first_data.items()
                    if key not in _PAGE_KEYS
                }
                for key in ("meta", "pagination"):
                    if isinstance(meta := envelope.get(key), dict):
                        envelope[key] = {
                            field: value for field, value in meta.items()
                            if field not in _PAGE_KEYS
                        }
                data = {**envelope, records[0]: sample}
            facts, window = fit_query_evidence(data, "", result_kind="statistics")
            presented = (
                (_count(window.get("included_rows")) or 0)
                if window is not None else len(sample)
            )
            if presented < self.rows_read:
                window = {
                    **(window or {}),
                    "source_rows": self.rows_read,
                    "included_rows": presented,
                    "selection": "exact_identifiers" if self.matches else "preview",
                }
        coverage = QueryCoverage(
            pages_read=self.pages_read, rows_read=self.rows_read, status=status,
            next_page=None if status == "inconsistent" else self.next_page,
        )
        return facts, window, self.source.model_copy(update={
            "rows_returned": self.rows_read,
            "rows_presented": presented,
            "has_more": status != "complete",
            "coverage": coverage,
        })


def _fit_object_fields(
    data: dict[str, JsonValue],
) -> tuple[str, dict[str, JsonValue]]:
    fields: list[str] = []
    available = MAX_QUERY_EVIDENCE_CHARS - 2  # Opening and closing braces.
    # Keep scalar facts ahead of bulky details. Include each field in full or omit it.
    ordered_fields = sorted(
        data.items(), key=lambda item: isinstance(item[1], (dict, list)),
    )
    for key, value in ordered_fields:
        field = f"{_compact(key)}:{_compact(value)}"
        size = len(field) + bool(fields)
        if size <= available:
            fields.append(field)
            available -= size
    if not fields:
        return "null", {"selection": "unavailable"}
    return "{" + ",".join(fields) + "}", {
        "selection": "partial_fields",
        "source_fields": len(data),
        "included_fields": len(fields),
    }


def fit_query_evidence(
    data: JsonValue,
    message: str,
    *,
    resolved_task: str = "",
    result_kind: ResultKind = "records",
) -> tuple[str, dict[str, JsonValue] | None]:
    facts = json.dumps(data, ensure_ascii=False)
    if len(facts) <= MAX_QUERY_EVIDENCE_CHARS:
        return facts, None
    compact_facts = _compact(data)
    if len(compact_facts) <= MAX_QUERY_EVIDENCE_CHARS:
        return compact_facts, None

    included: list[JsonValue] = []
    bounded: JsonValue = included
    metadata_omitted = False
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        records = _record_list(data)
        if records is None:
            return _fit_object_fields(data)
        key, rows = records
        bounded = {**data, key: included}
        if len(_compact(bounded)) > MAX_QUERY_EVIDENCE_CHARS // 2:
            bounded = {key: included}
            metadata_omitted = True
    else:
        return "null", {"selection": "unavailable"}

    identifiers = (
        set() if result_kind == "statistics"
        else _identifiers(message) or _identifiers(resolved_task)
    )
    available = MAX_QUERY_EVIDENCE_CHARS - len(_compact(bounded))
    for row in rows:
        if identifiers and not _contains_identifier(row, identifiers):
            continue
        size = len(_compact(row)) + bool(included)
        if size <= available:
            included.append(row)
            available -= size
        elif not identifiers and included:
            break
    window: dict[str, JsonValue] = {
        "source_rows": len(rows),
        "included_rows": len(included),
        "selection": "exact_identifiers" if identifiers else "preview",
    }
    if metadata_omitted:
        window["metadata_omitted"] = True
    return _compact(bounded), window
