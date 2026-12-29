"""No live directory requests or platform identity writes in these tests."""

import asyncio
from collections.abc import Iterator
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from app.core.exceptions import AppException
from app.modules.safety.reporting import directory
from app.modules.safety.reporting.applications import ReportingApp
from app.platform.integrations.feishu.client import FeishuApiError

APP = ReportingApp("reporting-test", "mock-only")
SCOPES = "/contact/v3/scopes"
DEPARTMENT = "/contact/v3/departments/od_branch"
MEMBERS = "/contact/v3/users/find_by_department"
COMPANY = "丽珠集团（宁夏）制药有限公司"
APPROVED = {"department": {"open_department_id": "od_branch", "name": COMPANY}}


@pytest.fixture
def request_api(monkeypatch: pytest.MonkeyPatch) -> Iterator[AsyncMock]:
    request = AsyncMock()
    client = Mock()
    client.return_value.request = request
    monkeypatch.setattr(directory, "FeishuClient", client)
    yield request
    client.assert_called_once_with(app_id=APP.app_id, app_secret=APP.app_secret)
    for call in request.await_args_list:
        assert call.args[0] == "GET"
        assert call.kwargs["retry"] is False
        assert call.kwargs["timeout"] > 0
        assert call.kwargs["params"]["user_id_type"] == "user_id"
        assert call.kwargs["params"]["department_id_type"] == "open_department_id"


def user(uid: str, **extra: object) -> dict[str, object]:
    return {"user_id": uid, "union_id": "on_" + uid, "name": "同名", **extra}


async def test_direct_member_only_never_reads_root(request_api: AsyncMock) -> None:
    request_api.side_effect = [
        {"user_ids": ["one"], "department_ids": []},
        {"user": user("one", department_ids=["od_outside"])},
    ]
    people = await directory.load_directory(APP)
    assert people == [
        directory.DirectoryPerson("one", "on_one", "同名", "", "", preview_only=True)
    ]
    assert "on_one" not in repr(people)
    assert [c.args[1] for c in request_api.await_args_list] == [
        SCOPES,
        "/contact/v3/users/one",
    ]


async def test_paginated_scope_recursive_children_and_people(
    request_api: AsyncMock,
) -> None:
    request_api.side_effect = [
        {"user_ids": ["one", "two"], "has_more": True, "page_token": "next"},
        {"department_ids": ["od_branch"]},
        APPROVED,
        {
            "items": [{"open_department_id": "od_x", "name": "车间"}],
            "has_more": True,
            "page_token": "children",
        },
        {
            "items": [
                {"open_department_id": "od_deleted", "status": {"is_deleted": True}}
            ]
        },
        {
            "items": [user("one", employee_no="01")],
            "has_more": True,
            "page_token": "more",
        },
        {"items": [user("three", status={"is_frozen": True})]},
        {"items": [user("one"), user("four")]},
    ]
    people = await directory.load_directory(APP)
    assert {p.user_id: (p.department, p.employee_no) for p in people} == {
        "one": (COMPANY, "01"),
        "four": ("车间", ""),
    }
    calls = request_api.await_args_list
    assert [c.args[1] for c in calls] == [
        SCOPES,
        SCOPES,
        DEPARTMENT,
        DEPARTMENT + "/children",
        DEPARTMENT + "/children",
        MEMBERS,
        MEMBERS,
        MEMBERS,
    ]
    assert not any(p.preview_only for p in people)
    params = [c.kwargs["params"] for c in calls]
    assert [p.get("page_token") for p in params if "page_token" in p] == [
        "next",
        "children",
        "more",
    ]
    assert params[3]["fetch_child"] == "true"
    assert [p["department_id"] for p in params[5:8]] == [
        "od_branch",
        "od_branch",
        "od_x",
    ]


async def test_filter_inactive_accounts(
    request_api: AsyncMock,
) -> None:
    request_api.side_effect = [
        {"department_ids": ["od_branch"]},
        APPROVED,
        {"items": []},
        {
            "items": [
                user("one", status={"is_activated": True}),
                user("two", status={"is_activated": False}),
                user("three", status={"is_exited": True}),
                user("four", status={"is_resigned": True}),
                user("five", status={"is_unjoin": True}),
                user("six", is_frozen=True),
            ]
        },
    ]
    assert await directory.load_directory(APP) == [
        directory.DirectoryPerson("one", "on_one", "同名", COMPANY, "")
    ]


@pytest.mark.parametrize(
    "scope",
    [
        {"has_more": False},
        {"user_ids": [], "department_ids": [], "group_ids": []},
        {"user_ids": None, "department_ids": None, "group_ids": None},
    ],
)
async def test_empty_scope_is_empty_not_all_users(
    request_api: AsyncMock, scope: dict[str, object]
) -> None:
    request_api.return_value = scope
    assert await directory.load_directory(APP) == []
    assert request_api.await_count == 1


@pytest.mark.parametrize("empty", [{"items": None}, {"items": []}, {"has_more": False}])
async def test_no_members_in_company_never_falls_back_to_direct_users(
    request_api: AsyncMock, empty: dict[str, object]
) -> None:
    request_api.side_effect = [
        {"user_ids": ["outside"], "department_ids": ["od_branch"]},
        APPROVED,
        empty,
        empty,
    ]
    assert await directory.load_directory(APP) == []
    assert [c.args[1] for c in request_api.await_args_list] == [
        SCOPES,
        DEPARTMENT,
        DEPARTMENT + "/children",
        MEMBERS,
    ]


@pytest.mark.parametrize(
    "response",
    [
        {"department": {"open_department_id": "od_branch", "name": "其他公司"}},
        {"department": {"open_department_id": "od_branch", "name": COMPANY + "分部"}},
        {"department": {"open_department_id": "od_branch"}},
        {"department": {"open_department_id": "od_branch", "name": " "}},
        {"department": None},
        FeishuApiError(99991672, "private"),
        httpx.HTTPStatusError(
            "private",
            request=httpx.Request("GET", "https://test.invalid"),
            response=httpx.Response(403),
        ),
    ],
)
async def test_fail_closed_when_company_cannot_be_verified(
    request_api: AsyncMock, response: object
) -> None:
    request_api.side_effect = [
        {"department_ids": ["od_branch"], "user_ids": ["one"]},
        response,
    ]
    with pytest.raises(AppException) as exc:
        await directory.load_directory(APP)
    assert exc.value.status_code == 422
    assert "private" not in str(exc.value)
    assert [c.args[1] for c in request_api.await_args_list] == [SCOPES, DEPARTMENT]
    if exc.value.message == directory._NAME_ERROR:
        assert exc.value.detail_msg == {
            "error_code": "HAZARD_DEPARTMENT_NAME_UNAVAILABLE"
        }


async def test_scope_limit_prevents_oversized_sync(
    request_api: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(directory, "_MAX_USERS", 1)
    request_api.return_value = {"user_ids": ["one", "two"]}
    with pytest.raises(AppException) as exc:
        await directory.load_directory(APP)
    assert exc.value.status_code == 422
    assert request_api.await_count == 1


@pytest.mark.parametrize(
    "extra",
    [
        {"department_ids": ["0"]},
        {"department_ids": ["od_branch", "od_other"]},
        {"user_ids": ["two"]},
        {"group_ids": ["group"]},
    ],
)
async def test_reject_broad_scope_before_contact_lookup(
    request_api: AsyncMock, extra: dict[str, object]
) -> None:
    request_api.side_effect = [
        {"user_ids": ["one"], "has_more": True, "page_token": "more"},
        extra,
    ]
    with pytest.raises(AppException) as exc:
        await directory.load_directory(APP)
    assert exc.value.status_code == 422
    assert all(c.args[1] == SCOPES for c in request_api.await_args_list)


@pytest.mark.parametrize(
    ("responses", "status"),
    [
        ([{"has_more": True}], 502),
        ([{"unknown": "private"}], 502),
        ([{"has_more": True, "page_token": "same"}] * 2, 502),
        ([{"user_ids": ["one"]}, {"user": user("other")}], 502),
        ([{"user_ids": ["one"]}, {"user": {"open_id": "private"}}], 502),
        (
            [
                {"department_ids": ["od_branch"]},
                APPROVED,
                {"items": []},
                {"items": [user("one"), user("two", union_id="on_one")]},
            ],
            502,
        ),
        ([FeishuApiError(99991672, "private")], 502),
        ([httpx.ReadTimeout("private")], 504),
        ([httpx.ConnectError("private")], 502),
    ],
)
async def test_malformed_or_failed_response_exposes_no_upstream_data(
    request_api: AsyncMock, responses: list[object], status: int
) -> None:
    request_api.side_effect = responses
    with pytest.raises(AppException) as exc:
        await directory.load_directory(APP)
    assert exc.value.status_code == status
    assert "private" not in str(exc.value)


async def test_timeout_includes_all_requests(
    request_api: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(directory, "_TIMEOUT", 0)

    async def slow(*args: object, **kwargs: object) -> None:
        await asyncio.sleep(10)

    request_api.side_effect = slow
    with pytest.raises(AppException) as exc:
        await directory.load_directory(APP)
    assert exc.value.status_code == 504
