import pytest

from app.modules.registration.service.workbook_keys import (
    build_unique_column_key,
    build_workbook_key,
)


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Certificate Number", "certificate_number"),
        ("条目 2026", "2026"),
        ("项目", "31ecc0e65b4c"),
        ("证书编号", "3d4bcaccf761"),
        ("", "d41d8cd98f00"),
    ],
)
def test_workbook_keys_keep_existing_identifiers(label: str, expected: str) -> None:
    assert build_workbook_key(label) == expected


def test_unique_columns_skip_reserved_keys_and_reserve_each_new_key() -> None:
    used_keys: set[str] = set()

    assert build_unique_column_key("Name", used_keys) == "name"
    assert build_unique_column_key("Name", used_keys) == "name_2"
    assert build_unique_column_key("Name", used_keys) == "name_3"
    assert build_unique_column_key("NAME", used_keys) == "name_4"
    assert build_unique_column_key("Name 2", used_keys) == "name_2_2"
    assert used_keys == {"name", "name_2", "name_3", "name_4", "name_2_2"}
