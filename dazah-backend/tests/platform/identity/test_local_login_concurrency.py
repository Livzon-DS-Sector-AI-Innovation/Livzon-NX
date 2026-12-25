import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.platform.identity import service


@pytest.mark.parametrize(
    ("valid", "status", "error"),
    [(True, "active", None), (False, "active", 401), (True, "disabled", 403)],
)
async def test_login_checks_password_off_loop_and_flushes_only_on_success(
    monkeypatch, valid, status, error
):
    user = SimpleNamespace(password_hash="synthetic", status=status, last_login_at=None)
    lookup = AsyncMock(return_value=user)
    monkeypatch.setattr(service._repo, "get_by_login_identifier", lookup)
    loop_thread = threading.get_ident()
    checks = []

    def verify(password, stored):
        checks.append(threading.get_ident())
        return valid

    def issue(account):
        assert account is user
        assert threading.get_ident() == loop_thread
        return "synthetic"

    monkeypatch.setattr(service, "verify_password", verify)
    monkeypatch.setattr(service, "generate_jwt", issue)
    db = AsyncMock()
    login = service.authenticate_local_user(db, username="example", password="test")
    if error:
        with pytest.raises(HTTPException) as exc:
            await login
        assert exc.value.status_code == error
        assert user.last_login_at is None
        db.flush.assert_not_awaited()
    else:
        assert await login == (user, "synthetic")
        assert user.last_login_at is not None
        db.flush.assert_awaited_once()
    assert len(checks) == 1 and checks[0] != loop_thread
