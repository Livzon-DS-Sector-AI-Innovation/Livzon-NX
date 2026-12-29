"""Read only the reporting bot's explicitly authorized Feishu contacts."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import dataclass
from itertools import batched
from typing import Annotated
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.exceptions import AppException
from app.platform.integrations.feishu.client import FeishuApiError, FeishuClient

from .applications import ReportingApp

_TIMEOUT = 25.0
_BATCH = 4
_MAX_PAGES = 100
_MAX_DEPARTMENTS = 250
_MAX_USERS = 5000
_COMPANY = "丽珠集团（宁夏）制药有限公司"
_SCOPE_ERROR = f"请仅授权{_COMPANY}及其下属部门"
_NAME_ERROR = "无法核实授权公司，请为专属应用开通获取部门基本信息权限"
_NAME_DETAIL = {"error_code": "HAZARD_DEPARTMENT_NAME_UNAVAILABLE"}
_LIMIT = "飞书通讯录范围过大，请缩小专属应用的通讯录授权范围"
_INVALID = "飞书通讯录数据不完整，请核对人员基本信息和用户 ID 权限"
_Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[\w-]+$")]


@dataclass(frozen=True, repr=False)
class DirectoryPerson:
    user_id: str
    union_id: str
    name: str
    department: str
    employee_no: str
    preview_only: bool = False


class _Record(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)


class _Page(_Record):
    has_more: bool = False
    page_token: str | None = None


class _Scope(_Page):
    department_ids: list[_Identifier] | None = None
    user_ids: list[_Identifier] | None = None
    group_ids: list[str] | None = None


class _Department(_Record):
    open_department_id: _Identifier
    name: str | None = None
    status: dict[str, bool] | None = None


class _Children(_Page):
    items: list[_Department] | None = None


class _User(_Record):
    user_id: _Identifier
    union_id: _Identifier
    name: str
    employee_no: str | None = None
    status: dict[str, bool] | None = None
    is_frozen: bool | None = None

    def inactive(self) -> bool:
        if self.is_frozen:
            return True
        flags = self.status or {}
        return flags.get("is_activated") is False or any(
            flags.get(k) for k in ("is_resigned", "is_frozen", "is_exited", "is_unjoin")
        )


class _Members(_Page):
    items: list[_User] | None = None


async def _get(
    client: FeishuClient, path: str, **params: str | int
) -> dict[str, object]:
    return await client.request(
        "GET",
        "/contact/v3/" + path,
        params={
            "department_id_type": "open_department_id",
            "user_id_type": "user_id",
            **params,
        },
        timeout=8.0,
        retry=False,
    )


async def _pages[T: _Page](
    client: FeishuClient, path: str, schema: type[T], **filters: str
) -> AsyncIterator[T]:
    seen: set[str] = set()
    for _ in range(_MAX_PAGES):
        raw = await _get(client, path, page_size=50, **filters)
        if not raw:
            raise AppException(502, _INVALID)
        page = schema.model_validate(raw)
        if not page.model_fields_set - {"page_token"}:
            raise AppException(502, _INVALID)
        yield page
        if not page.has_more:
            return
        if not page.page_token or page.page_token in seen:
            raise AppException(502, "飞书通讯录分页异常，请稍后重试")
        seen.add(page.page_token)
        filters["page_token"] = page.page_token
    raise AppException(422, _LIMIT)


async def _scope(client: FeishuClient) -> tuple[str | None, str | None]:
    departments: set[str] = set()
    users: set[str] = set()
    async for page in _pages(client, "scopes", _Scope):
        departments.update(page.department_ids or [])
        users.update(page.user_ids or [])
        # All-member access may be represented by multiple first-level
        # departments rather than the root ID. Never default to department 0.
        if "0" in departments or len(departments) > 1 or page.group_ids:
            raise AppException(422, _SCOPE_ERROR)
        if len(users) > _MAX_USERS:
            raise AppException(422, _LIMIT)
    # Explicit users can be returned before the first department. Check the
    # entire scope before falling back to the original single-member preview.
    if departments:
        return next(iter(departments)), None
    if len(users) > 1:
        raise AppException(422, _SCOPE_ERROR)
    return None, next(iter(users), None)


async def _departments(client: FeishuClient, root: str) -> dict[str, str]:
    path = "departments/" + quote(root, safe="")
    # Verify the authorized root before requesting any child or member data.
    try:
        data = (await _get(client, path)).get("department")
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 403:
            raise
        raise AppException(422, _NAME_ERROR, _NAME_DETAIL) from None
    except FeishuApiError as exc:
        if exc.code not in (40004, 40014, 99991672):
            raise
        raise AppException(422, _NAME_ERROR, _NAME_DETAIL) from None
    name = data.get("name") if isinstance(data, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise AppException(422, _NAME_ERROR, _NAME_DETAIL)
    department = _Department.model_validate(data)
    if department.open_department_id != root:
        raise AppException(502, _INVALID)
    if (department.status or {}).get("is_deleted"):
        raise AppException(422, "授权部门已删除，请重新配置飞书通讯录范围")
    if name.strip() != _COMPANY:
        raise AppException(422, _SCOPE_ERROR)
    result = {root: _COMPANY}

    async for page in _pages(client, path + "/children", _Children, fetch_child="true"):
        for child in page.items or []:
            if child.open_department_id in ("0", root):
                raise AppException(422, _SCOPE_ERROR)
            if not (child.status or {}).get("is_deleted"):
                result[child.open_department_id] = (child.name or "").strip()
            if len(result) > _MAX_DEPARTMENTS:
                raise AppException(422, _LIMIT)
    return result


async def _batched[T](
    ids: Iterable[str], fetch: Callable[[str], Awaitable[T]]
) -> AsyncIterator[tuple[str, T]]:
    for batch in batched(ids, _BATCH):
        results = await asyncio.gather(
            *(fetch(i) for i in batch), return_exceptions=True
        )
        for key, item in zip(batch, results, strict=True):
            if isinstance(item, BaseException):
                raise item
            yield key, item


async def _load(client: FeishuClient) -> list[DirectoryPerson]:
    root, direct = await _scope(client)
    departments = await _departments(client, root) if root else {}
    by_user: dict[str, DirectoryPerson] = {}
    by_union: dict[str, str] = {}
    inactive: set[str] = set()

    def include(user: _User, department: str) -> None:
        uid = user.user_id
        if user.inactive():
            inactive.add(uid)
            by_user.pop(uid, None)
            return
        if uid in inactive:
            return
        existing = by_user.get(uid)
        if (
            not user.name.strip()
            or (existing and existing.union_id != user.union_id)
            or by_union.setdefault(user.union_id, uid) != uid
        ):
            raise AppException(502, _INVALID)
        if not existing or not existing.department:
            by_user[uid] = DirectoryPerson(
                uid,
                user.union_id,
                user.name.strip(),
                department,
                (user.employee_no or "").strip(),
                preview_only=root is None,
            )
        if len(by_user) > _MAX_USERS:
            raise AppException(422, _LIMIT)

    async def members(department: str) -> list[_User]:
        users = []
        async for page in _pages(
            client, "users/find_by_department", _Members, department_id=department
        ):
            users.extend(page.items or [])
        return users

    async for dep, rows in _batched(departments, members):
        for user in rows:
            include(user, departments[dep])
    if direct:
        data = await _get(client, "users/" + quote(direct, safe=""))
        user = _User.model_validate(data.get("user"))
        if user.user_id != direct:
            raise AppException(502, _INVALID)
        include(user, "")
    return sorted(by_user.values(), key=lambda p: (p.name, p.department, p.user_id))


async def load_directory(app: ReportingApp) -> list[DirectoryPerson]:
    """Fetch one complete snapshot. Never return an incomplete page on failure."""
    client = FeishuClient(app_id=app.app_id, app_secret=app.app_secret)
    try:
        async with asyncio.timeout(_TIMEOUT):
            return await _load(client)
    except (TimeoutError, httpx.TimeoutException):
        raise AppException(504, "读取飞书通讯录超时，请稍后重试") from None
    except ValidationError:
        raise AppException(502, _INVALID) from None
    except (httpx.HTTPError, RuntimeError, ValueError, TypeError, AttributeError):
        raise AppException(502, "请检查隐患专属应用的通讯录权限和网络") from None
