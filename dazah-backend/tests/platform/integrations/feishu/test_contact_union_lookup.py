from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.platform.integrations.feishu import contact


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"user": {"union_id": "on_example"}}, "on_example"),
        ({"user": {"union_id": 42}}, None),
        ({"user": {}}, None),
        ({}, None),
    ],
)
async def test_contact_union_lookup_uses_explicit_app_and_checks_payload(
    monkeypatch: pytest.MonkeyPatch, payload: dict[str, object], expected: str | None
) -> None:
    request = AsyncMock(return_value=payload)
    client = Mock(return_value=SimpleNamespace(request=request))
    monkeypatch.setattr(contact, "FeishuClient", client)

    assert (
        await contact.get_user_union_id(
            "ou_example", app_id="issued_by", app_secret="test_secret"
        )
        == expected
    )
    client.assert_called_once_with(app_id="issued_by", app_secret="test_secret")
    request.assert_awaited_once_with(
        "GET",
        "/contact/v3/users/ou_example",
        params={"user_id_type": "open_id", "department_id_type": "open_department_id"},
    )
