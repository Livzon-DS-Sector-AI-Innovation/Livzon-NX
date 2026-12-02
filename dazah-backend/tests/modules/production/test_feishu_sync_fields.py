from datetime import date, datetime

import pytest

from app.modules.production.feishu_sync_fields import (
    extract_sync_number,
    extract_sync_text,
    parse_sync_date,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("   ", None),
        ("  record  ", "record"),
        ({"name": " label ", "text": "secondary"}, "label"),
        ({"name": "", "text": " fallback "}, "fallback"),
        ([" first ", "second"], "first"),
        ([{"text": " first "}, {"text": "second"}], "first"),
        ([{"text": " "}, {"text": "second"}], None),
        ([], "[]"),
        ({"value": [12]}, None),
        (12, "12"),
    ],
)
def test_text_uses_the_first_feishu_label(raw: object, expected: str | None) -> None:
    assert extract_sync_text(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        (7, 7.0),
        (7.5, 7.5),
        (" 2.5 ", 2.5),
        ([{"text": " -2.5 "}], -2.5),
        ({"value": [7]}, None),
        ("not a number", None),
    ],
)
def test_number_uses_the_imports_text_rule(raw: object, expected: float | None) -> None:
    actual = extract_sync_number(raw)
    assert actual == expected
    if expected is not None:
        assert type(actual) is float


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("2026-03-05", date(2026, 3, 5)),
        (" bad date ", None),
        ("1700000000000", None),
        (0, 0),
        (-1, -1),
        (10**15, 10**15),
    ],
)
def test_date_accepts_iso_text_and_preserves_legacy_non_text_values(
    raw: object, expected: object
) -> None:
    assert parse_sync_date(raw) == expected


def test_date_keeps_local_timestamp_and_existing_date_semantics() -> None:
    timestamp = 1_700_000_000_000
    value = date(2026, 3, 5)
    assert parse_sync_date(timestamp) == datetime.fromtimestamp(timestamp / 1000).date()
    assert parse_sync_date(value) is value
    raw = {"text": "2026-03-05"}
    assert parse_sync_date(raw) is raw
