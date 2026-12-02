"""hr.public_api.get_avatar_urls_by_emails 单测（跨模块头像关联）。

open_id 是应用维度标识、跨应用不可关联；邮箱在全租户稳定，作为
人员目录 → 其他模块头像回填的桥接键。
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.hr.models import HrFeishuMember
from app.modules.hr.public_api import (
    get_avatar_urls_by_emails,
    get_cached_feishu_avatars_by_name,
)


def _member(
    email: str | None,
    avatar_url: str | None,
    name: str = "张三",
    status: str = "1",
) -> Any:
    return HrFeishuMember(
        open_id=f"ou_{uuid.uuid4().hex[:12]}",
        name=name,
        department="质量部",
        email=email,
        avatar_url=avatar_url,
        status=status,
    )


async def _seed(db: AsyncSession, *members: Any) -> None:
    db.add_all(list(members))
    await db.commit()


@pytest.mark.anyio
async def test_returns_avatar_map_by_normalized_email(db_session: AsyncSession) -> None:
    await _seed(
        db_session,
        _member("Zhang.San@livzon.cn", "https://avatar/z1"),
        _member("li.si@livzon.cn", None),
    )
    result = await get_avatar_urls_by_emails(
        db_session, ["  zhang.san@livzon.cn ", "", "unknown@livzon.cn"]
    )
    assert result == {"zhang.san@livzon.cn": "https://avatar/z1"}


@pytest.mark.anyio
async def test_empty_input_short_circuits_without_query(
    db_session: AsyncSession,
) -> None:
    assert await get_avatar_urls_by_emails(db_session, []) == {}
    assert await get_avatar_urls_by_emails(db_session, ["  ", None]) == {}  # type: ignore[list-item]


@pytest.mark.anyio
async def test_active_avatar_map_groups_by_name(db_session: AsyncSession) -> None:
    """get_active_avatar_map_by_name：按姓名取头像，无头像/多部门不重复。"""
    await _seed(
        db_session,
        _member("zhang@livzon.cn", "https://avatar/z1", name="张三"),
        _member("zhang2@livzon.cn", "https://avatar/z2", name="张三"),
        _member("li@livzon.cn", None, name="李四"),
    )
    from app.modules.hr.public_api import get_active_avatar_map_by_name

    result = await get_active_avatar_map_by_name(db_session)
    assert result == {"张三": "https://avatar/z1"}
    assert "李四" not in result


@pytest.mark.asyncio
async def test_saved_record_avatar_lookup_limits_fields_and_names() -> None:
    rows = [
        SimpleNamespace(name="张三", avatar_url="  "),
        SimpleNamespace(name=" 张三 ", avatar_url=" https://avatar/first "),
        SimpleNamespace(name="张三", avatar_url="https://avatar/duplicate"),
        SimpleNamespace(name="李四", avatar_url="https://avatar/other"),
    ]
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = SimpleNamespace(all=lambda: rows)

    assert await get_cached_feishu_avatars_by_name(session, set()) == {}
    session.execute.assert_not_called()
    assert await get_cached_feishu_avatars_by_name(session, {"张三"}) == {
        "张三": "https://avatar/first"
    }
    query = session.execute.await_args.args[0]
    assert list(query.selected_columns.keys()) == ["name", "avatar_url"]
