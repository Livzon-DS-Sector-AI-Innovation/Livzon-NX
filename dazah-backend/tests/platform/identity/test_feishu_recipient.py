from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.identity.models import User
from app.platform.identity.public_api import active_feishu_recipient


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
