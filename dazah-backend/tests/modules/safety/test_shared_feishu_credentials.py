from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.modules.safety.public_api import shared_feishu_credentials


@pytest.mark.asyncio
async def test_missing_safety_app_does_not_invent_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def missing(_db: object) -> None:
        return None

    monkeypatch.setattr(
        "app.modules.safety.service.feishu_settings._get_settings_model",
        missing,
    )
    assert await shared_feishu_credentials(None) is None  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_blank_secret_is_withheld(monkeypatch: pytest.MonkeyPatch) -> None:
    async def model(_db: object) -> SimpleNamespace:
        return SimpleNamespace(app_id="cli_app", app_secret="cipher")

    monkeypatch.setattr(
        "app.modules.safety.service.feishu_settings._get_settings_model",
        model,
    )
    monkeypatch.setattr(
        "app.modules.safety.service.feishu_settings._decrypt_for_settings_page",
        lambda _secret: "",
    )
    assert await shared_feishu_credentials(None) is None  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_saved_safety_app_is_returned_to_the_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def model(_db: object) -> SimpleNamespace:
        return SimpleNamespace(app_id=" cli_app ", app_secret="cipher")

    monkeypatch.setattr(
        "app.modules.safety.service.feishu_settings._get_settings_model",
        model,
    )
    monkeypatch.setattr(
        "app.modules.safety.service.feishu_settings._decrypt_for_settings_page",
        lambda _secret: "plain-secret",
    )
    assert await shared_feishu_credentials(None) == ("cli_app", "plain-secret")  # type: ignore[arg-type]
