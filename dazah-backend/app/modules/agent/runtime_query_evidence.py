"""Preserve source and coverage for business-tool results across turns."""

import json
import re

from dazah_agent_runtime.workflow import RecoverableAgentError
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from .tools import ResultKind

MAX_QUERY_EVIDENCE_CHARS = 10_000
_RECORD_LIST_KEYS = ("rows", "records", "items", "data")
_IDENTIFIER = re.compile(
    r"(?<![A-Za-z0-9_./-])[A-Za-z0-9][A-Za-z0-9_./-]{2,63}"
    r"(?![A-Za-z0-9_./-])"
)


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

    def prompt_data(self) -> dict[str, JsonValue]:
        return self.model_dump(mode="json", exclude_none=True)


def parse_query_sources(value: object) -> list[QuerySource]:
    if not isinstance(value, list):
        return []
    sources = []
    for item in value[:3]:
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


def fit_query_evidence(
    data: JsonValue, message: str, *, resolved_task: str = ""
) -> tuple[str, dict[str, JsonValue] | None]:
    facts = json.dumps(data, ensure_ascii=False)
    if len(facts) <= MAX_QUERY_EVIDENCE_CHARS:
        return facts, None

    included: list[JsonValue] = []
    bounded: JsonValue = included
    metadata_omitted = False
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        records = _record_list(data)
        if records is None:
            raise RecoverableAgentError("tool_result_too_large")
        key, rows = records
        bounded = {**data, key: included}
        if len(_compact(bounded)) > MAX_QUERY_EVIDENCE_CHARS // 2:
            bounded = {key: included}
            metadata_omitted = True
    else:
        raise RecoverableAgentError("tool_result_too_large")

    identifiers = _identifiers(message) or _identifiers(resolved_task)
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
