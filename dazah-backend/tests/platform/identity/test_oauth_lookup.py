from unittest.mock import AsyncMock

import pytest

from app.platform.identity import service
from app.platform.integrations.feishu import contact, oauth


@pytest.mark.parametrize("error", [TimeoutError, ValueError])
async def test_directory_error_falls_back(monkeypatch, error):
    lookup = AsyncMock(side_effect=error)
    monkeypatch.setattr(contact, "get_user_with_departments", lookup)
    client = oauth.FeishuOAuthClient("app", "fake", "", "")
    result = await service._get_oauth_directory_profile(
        client, user_id=None, open_id="o"
    )
    assert result == {}
    assert lookup.await_args.kwargs["user_id_type"] == "open_id"
