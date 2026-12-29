from dataclasses import replace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from app.platform.identity.public_api import (
    BoundEmployee,
    FeishuDirectoryEntry,
    bound_employee_options,
    import_directory_employees,
    match_directory_employees,
)

ENTRY = FeishuDirectoryEntry("u1", "union1", "同名员工", "一车间", "A1")


async def test_preview_uses_bound_id_and_fills_only_missing_display_fields():
    db = AsyncMock()
    first, second = uuid4(), uuid4()
    db.execute.return_value = [
        (first, "本地", None, None, "主管", "u1", None, "active", False),
        (second, "", "二车间", "A2", None, "u2", "union2", "active", False),
    ]
    people, candidates = await match_directory_employees(
        db,
        [
            ENTRY,
            replace(ENTRY, user_id="u2", union_id="union2", employee_no=""),
            replace(ENTRY, user_id="u3", union_id="union3", employee_no="A3"),
        ],
    )
    assert people == [
        BoundEmployee(first, "本地", "一车间", "A1", "主管"),
        BoundEmployee(second, "同名员工", "二车间", "A2"),
    ]
    assert candidates == [
        replace(ENTRY, user_id="u3", union_id="union3", employee_no="A3")
    ]
    db.execute.assert_awaited_once()
    db.scalars.assert_not_awaited()
    sql = str(db.execute.await_args.args[0])
    assert sql.startswith("SELECT") and "password_hash" not in sql
    assert "status =" not in sql and "is_deleted IS false" not in sql
    assert "feishu_user_id IN" in sql and "feishu_union_id IN" in sql
    assert "employee_no IN" in sql


@pytest.mark.parametrize(
    "local",
    [
        [("A1", "u1", "union1", "inactive", False)],
        [("A1", "u1", "union1", "active", True)],
        [("A1", "u1", "another", "active", False)],
        [("A2", "u1", "union1", "active", False)],
        [(None, "u2", "union1", "active", False)],
        [("A1", None, None, "inactive", True)],
        [(None, "u1", "", "active", False), (None, "u2", "union1", "active", False)],
        [(None, "u1", "union1", "active", False), ("A1", None, None, "active", True)],
        [(None, "u1", "union1", "active", False)] * 2,
    ],
)
async def test_blocked_or_conflicting_bindings_cannot_be_selected_or_imported(local):
    db = AsyncMock()
    db.execute.return_value = [
        (uuid4(), ENTRY.name, None, number, None, uid, union, status, deleted)
        for number, uid, union, status, deleted in local
    ]
    assert await match_directory_employees(db, [ENTRY]) == ([], [])
    assert await import_directory_employees(db, [ENTRY], uuid4()) == 0
    db.scalars.assert_not_awaited()


async def test_invalid_records_and_conflicting_directory_ids_are_not_importable():
    db = AsyncMock()
    db.execute.return_value = []
    entries = [
        ENTRY,
        replace(ENTRY, user_id="u2", employee_no="B"),
        replace(ENTRY, user_id="u3", union_id="union3"),
        replace(ENTRY, user_id="u3", union_id="union4", employee_no=""),
        FeishuDirectoryEntry("u4", "union5", "员工", "", "C"),
        FeishuDirectoryEntry("u5", "union6", "员工", "", "C"),
        FeishuDirectoryEntry("", "union7", "员工", "", ""),
        FeishuDirectoryEntry("u7", "", "员工", "", ""),
        FeishuDirectoryEntry("u8", "union8", "  ", "", ""),
        FeishuDirectoryEntry("u9", "union9", "员工", "x" * 201, ""),
        FeishuDirectoryEntry("u10", "union10", "员工", "", "A\x00B"),
    ]
    assert await match_directory_employees(db, entries) == ([], [])
    assert await import_directory_employees(db, entries, uuid4()) == 0
    db.scalars.assert_not_awaited()


async def test_import_is_insert_only_audited_and_repeatable_in_outer_transaction():
    actor = uuid4()
    db = AsyncMock()
    db.execute.return_value = []
    db.scalars.return_value = Mock(all=Mock(return_value=[uuid4()]))
    assert await import_directory_employees(db, [ENTRY], actor) == 1
    statement, params = db.scalars.await_args.args
    assert "ON CONFLICT" in str(statement) and "DO NOTHING" in str(statement)
    assert params == [
        {
            "name": ENTRY.name,
            "department": ENTRY.department,
            "feishu_user_id": ENTRY.user_id,
            "feishu_union_id": ENTRY.union_id,
            "created_by": actor,
            "updated_by": actor,
            "role": "user",
        }
    ]
    db.execute.return_value = [
        (uuid4(), ENTRY.name, None, None, None, "u1", "union1", "active", False)
    ]
    assert await import_directory_employees(db, [ENTRY], actor) == 0
    db.scalars.assert_awaited_once()
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


async def test_missing_local_union_requires_both_ids_and_explicit_opt_in():
    db = AsyncMock()
    db.execute.return_value = []
    for args in [
        {"union_id": "union1", "user_id": "u1"},
        {"union_id": "union1", "allow_missing_union": True},
        {"union_id": "union1", "user_id": "", "allow_missing_union": True},
        {"union_id": " ", "user_id": "u1", "allow_missing_union": True},
    ]:
        await bound_employee_options(db, **args)
        assert " OR " not in str(db.execute.await_args.args[0])
    await bound_employee_options(
        db, union_id="union1", user_id="u1", allow_missing_union=True
    )
    sql = str(db.execute.await_args.args[0])
    assert "feishu_user_id =" in sql and "feishu_union_id IS NULL" in sql
    assert "NOT (EXISTS" in sql and "feishu_user_id IS DISTINCT FROM" in sql
