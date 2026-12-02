from unittest.mock import AsyncMock, call

import pytest

from app.core.exceptions import AppException
from app.modules.hr import public_api as hr_public_api
from app.modules.quality.service import hr_identity


@pytest.fixture
def cache(monkeypatch: pytest.MonkeyPatch) -> tuple[AsyncMock, AsyncMock]:
    read, write = AsyncMock(return_value=None), AsyncMock()
    monkeypatch.setattr(hr_identity, "cache_get", read)
    monkeypatch.setattr(hr_identity, "cache_set", write)
    return read, write


@pytest.mark.asyncio
async def test_only_unresolved_ids_use_the_entity_app(
    monkeypatch: pytest.MonkeyPatch, cache: tuple[AsyncMock, AsyncMock]
) -> None:
    read, write = cache
    read.side_effect = ["on_cache", None, None, None]
    lookup_hr = AsyncMock(return_value={"ou_hr": "on_hr"})
    lookup_entity = AsyncMock(side_effect=["on_entity", RuntimeError("unavailable")])
    monkeypatch.setattr(hr_public_api, "lookup_feishu_contact_union_ids", lookup_hr)
    monkeypatch.setattr(hr_identity, "get_user_union_id", lookup_entity)
    db = object()

    result = await hr_identity.translate_hr_open_ids_to_union_ids(
        db,
        [" ou_cache ", "ou_hr", "ou_entity", "", "ou_entity", "ou_missing"],
        fallback_credentials=("entity_app", "entity_secret"),
    )

    assert result == {
        "ou_cache": "on_cache",
        "ou_hr": "on_hr",
        "ou_entity": "on_entity",
    }
    lookup_hr.assert_awaited_once_with(db, ["ou_hr", "ou_entity", "ou_missing"])
    assert lookup_entity.await_args_list == [
        call("ou_entity", app_id="entity_app", app_secret="entity_secret"),
        call("ou_missing", app_id="entity_app", app_secret="entity_secret"),
    ]
    assert write.await_args_list == [
        call("quality:hr_union_id:ou_hr", "on_hr", ex=30 * 24 * 3600),
        call("quality:hr_union_id:ou_entity", "on_entity", ex=30 * 24 * 3600),
    ]


@pytest.mark.asyncio
async def test_all_cached_ids_skip_both_app_lookups(
    monkeypatch: pytest.MonkeyPatch, cache: tuple[AsyncMock, AsyncMock]
) -> None:
    read, write = cache
    read.return_value = "on_cached"
    lookup_hr, lookup_entity = AsyncMock(), AsyncMock()
    monkeypatch.setattr(hr_public_api, "lookup_feishu_contact_union_ids", lookup_hr)
    monkeypatch.setattr(hr_identity, "get_user_union_id", lookup_entity)

    assert await hr_identity.translate_hr_open_ids_to_union_ids(
        object(), ["ou_cached"], fallback_credentials=("entity_app", "entity_secret")
    ) == {"ou_cached": "on_cached"}
    lookup_hr.assert_not_called()
    lookup_entity.assert_not_called()
    write.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("union_id", "expected"), [("on_entity", {"ou_entity": "on_entity"}), (None, {})]
)
async def test_unconfigured_hr_tries_entity_app_once(
    monkeypatch: pytest.MonkeyPatch,
    cache: tuple[AsyncMock, AsyncMock],
    union_id: str | None,
    expected: dict[str, str],
) -> None:
    monkeypatch.setattr(
        hr_public_api, "lookup_feishu_contact_union_ids", AsyncMock(return_value=None)
    )
    lookup_entity = AsyncMock(return_value=union_id)
    monkeypatch.setattr(hr_identity, "get_user_union_id", lookup_entity)

    assert (
        await hr_identity.translate_hr_open_ids_to_union_ids(
            object(),
            ["ou_entity"],
            fallback_credentials=("entity_app", "entity_secret"),
        )
        == expected
    )
    lookup_entity.assert_awaited_once_with(
        "ou_entity", app_id="entity_app", app_secret="entity_secret"
    )


@pytest.mark.asyncio
async def test_unconfigured_hr_without_fallback_raises(
    monkeypatch: pytest.MonkeyPatch, cache: tuple[AsyncMock, AsyncMock]
) -> None:
    monkeypatch.setattr(
        hr_public_api, "lookup_feishu_contact_union_ids", AsyncMock(return_value=None)
    )

    with pytest.raises(AppException, match="人事模块飞书应用未配置"):
        await hr_identity.translate_hr_open_ids_to_union_ids(object(), ["ou_x"])
