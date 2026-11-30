"""A service token alone must never authorize a caller-selected user."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.platform.identity.agent_delegation import (
    issue_agent_delegation,
    require_agent_delegation,
)
from app.platform.identity.models import User


def _identity():
    return User(
        id=uuid4(),
        name="audit",
        tenant_key="factory",
        status="active",
        is_deleted=False,
        session_version=7,
    )


@pytest.mark.parametrize(
    "alteration", ["user", "tenant", "source", "signature", "none"]
)
async def test_signed_identity_cannot_be_substituted(alteration):
    user = _identity()
    settings = SimpleNamespace(SECRET_KEY="x" * 40)
    token = issue_agent_delegation(settings, user, source="web")
    user_id, tenant, source = user.id, "factory", "web"
    if alteration == "user":
        user_id = uuid4()
    if alteration == "tenant":
        tenant = "another-factory"
    if alteration == "source":
        source = "automation"
    if alteration == "signature":
        token = token[:-8] + "tampered"
    if alteration == "none":
        token = None
    db = SimpleNamespace(get=AsyncMock(return_value=user))
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as error:
        await require_agent_delegation(
            db, settings, token, user_id=user_id, tenant_id=tenant, source=source
        )
    assert error.value.status_code == 401
    db.get.assert_not_awaited()


@pytest.mark.parametrize("revocation", ["logout", "disabled", "deleted"])
async def test_delegation_rechecks_current_user_state(revocation):
    user = _identity()
    settings = SimpleNamespace(SECRET_KEY="x" * 40)
    token = issue_agent_delegation(settings, user, source="web")
    if revocation == "logout":
        user.session_version += 1
    if revocation == "disabled":
        user.status = "disabled"
    if revocation == "deleted":
        user.is_deleted = True
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as error:
        await require_agent_delegation(
            SimpleNamespace(get=AsyncMock(return_value=user)),
            settings,
            token,
            user_id=user.id,
            tenant_id="factory",
            source="web",
        )
    assert error.value.status_code == 403
