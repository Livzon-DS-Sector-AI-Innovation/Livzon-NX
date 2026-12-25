from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.identity.models import User
from app.platform.identity.public_api import (
    active_feishu_recipient,
    list_active_user_options,
)


async def test_recipient_options_keep_status_binding_and_order(db_session):
    users = [
        User(id=uuid4(), name="A", feishu_user_id=uuid4().hex, department="test"),
        User(id=uuid4(), name="B", feishu_user_id=uuid4().hex),
        User(id=uuid4(), name="C", feishu_user_id=None),
        User(id=uuid4(), name="D", status="inactive", feishu_user_id=uuid4().hex),
        User(id=uuid4(), name="E", is_deleted=True, feishu_user_id=uuid4().hex),
    ]
    db_session.add_all(users)
    await db_session.flush()
    ids = {user.id for user in users}
    options = await list_active_user_options(db_session, require_feishu_user_id=True)
    assert [(item.name, item.department) for item in options if item.id in ids] == [
        ("A", "test"),
        ("B", ""),
    ]
    all_active = await list_active_user_options(db_session)
    assert [item.name for item in all_active if item.id in ids] == ["A", "B", "C"]


@pytest.mark.asyncio
async def test_card_recipient_requires_live_account_and_feishu_binding(
    db_session: AsyncSession,
) -> None:
    user = User(id=uuid4(), name="卡片收件人", role="user", status="active")
    db_session.add(user)
    await db_session.flush()
    assert await active_feishu_recipient(db_session, user.id) is None
    user.feishu_user_id = uuid4().hex
    await db_session.flush()
    assert await active_feishu_recipient(db_session, user.id) is user
    user.status = "inactive"
    await db_session.flush()
    assert await active_feishu_recipient(db_session, user.id) is None
    user.status = "active"
    user.is_deleted = True
    await db_session.flush()
    assert await active_feishu_recipient(db_session, user.id) is None
