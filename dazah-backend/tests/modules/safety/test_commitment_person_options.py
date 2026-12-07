"""安全承诺选人候选接口测试：只出已绑定飞书的在职人员，按姓名过滤。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.safety.api.commitment_workshops import (
    search_workshop_person_options,
)
from app.modules.safety.service.commitment_workshops import search_person_options
from app.platform.identity.models import User

_MARK = uuid4().hex[:8]


def _user(name: str, open_id: str | None, *, status: str = "active") -> User:
    return User(
        id=uuid4(),
        name=f"{_MARK}{name}",
        role="user",
        status=status,
        feishu_open_id=open_id,
    )


@pytest.fixture(autouse=True)
async def _clean_users(db_session: AsyncSession) -> AsyncIterator[None]:
    yield
    await db_session.execute(delete(User).where(User.name.like(f"{_MARK}%")))
    await db_session.commit()


async def _seed_users(db_session: AsyncSession) -> None:
    db_session.add_all(
        [
            _user("张三", "ou-zhang"),
            _user("李四", None),
            _user("王五", ""),
            _user("赵六", "ou-zhao", status="disabled"),
        ]
    )
    await db_session.commit()


async def test_search_person_options_only_bound_active(
    db_session: AsyncSession,
) -> None:
    """未绑定飞书/空 open_id/非在职的人员不进候选。"""
    await _seed_users(db_session)

    rows = await search_person_options(db_session, keyword=_MARK)
    assert [row["name"] for row in rows] == [f"{_MARK}张三"]
    assert rows[0]["feishu_open_id"] == "ou-zhang"

    # 关键字过滤 + 无匹配空列表
    rows_kw = await search_person_options(
        db_session, keyword=f"{_MARK}张", limit=50
    )
    assert [row["name"] for row in rows_kw] == [f"{_MARK}张三"]
    assert await search_person_options(db_session, keyword="不存在") == []


async def test_person_options_endpoint_envelope(db_session: AsyncSession) -> None:
    """端点返回 name/department/feishu_open_id 三字段候选。"""
    await _seed_users(db_session)

    resp = await search_workshop_person_options(
        keyword=f"{_MARK}张", limit=50, db=db_session, current_user=None
    )
    assert [item["feishu_open_id"] for item in resp.data] == ["ou-zhang"]
    assert set(resp.data[0].keys()) == {"name", "department", "feishu_open_id"}
    assert resp.data[0]["name"] == f"{_MARK}张三"
