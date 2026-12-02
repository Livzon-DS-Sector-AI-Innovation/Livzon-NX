from unittest.mock import AsyncMock, call

import pytest

from app.modules.hr import feishu_settings_service, public_api
from app.platform.integrations.feishu import contact


@pytest.mark.asyncio
async def test_hr_union_lookup_uses_only_the_configured_contact_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    credentials = AsyncMock(return_value=("hr_contact_app", "test_secret"))
    lookup = AsyncMock(side_effect=[RuntimeError("unavailable"), None, "on_found"])
    monkeypatch.setattr(
        feishu_settings_service, "get_hr_feishu_app_credentials", credentials
    )
    monkeypatch.setattr(contact, "get_user_union_id", lookup)
    session = AsyncMock()

    result = await public_api.lookup_feishu_contact_union_ids(
        session, ["ou_error", "ou_unknown", "ou_found"]
    )

    assert result == {"ou_found": "on_found"}
    credentials.assert_awaited_once_with(session, purpose="contact")
    assert lookup.await_args_list == [
        call(open_id, app_id="hr_contact_app", app_secret="test_secret")
        for open_id in ("ou_error", "ou_unknown", "ou_found")
    ]


@pytest.mark.asyncio
async def test_hr_union_lookup_skips_provider_when_unconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    credentials = AsyncMock(side_effect=feishu_settings_service.HrFeishuNotConfigured())
    lookup = AsyncMock()
    monkeypatch.setattr(
        feishu_settings_service, "get_hr_feishu_app_credentials", credentials
    )
    monkeypatch.setattr(contact, "get_user_union_id", lookup)

    assert await public_api.lookup_feishu_contact_union_ids(AsyncMock(), []) == {}
    credentials.assert_not_called()
    assert (
        await public_api.lookup_feishu_contact_union_ids(AsyncMock(), ["ou_x"]) is None
    )
    lookup.assert_not_called()
