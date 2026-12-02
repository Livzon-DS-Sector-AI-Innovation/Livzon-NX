from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException

from app.core.exceptions import AppException
from app.modules.quality.api import feishu_capa as api

# CAPA 台账已本地化，飞书原生路由仅保留 CAPA 计划跟踪。


def _page() -> dict[str, object]:
    return {"items": [], "page": 1, "page_size": 50, "total": 0}


@pytest.mark.anyio
async def test_feishu_capa_plan_track_api_success_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = SimpleNamespace(id="user-1")
    db = SimpleNamespace()
    monkeypatch.setattr(api, "_require_user", Mock(return_value="user-1"))
    monkeypatch.setattr(api, "list_capa_plan_tracks", AsyncMock(return_value=_page()))
    monkeypatch.setattr(
        api,
        "get_capa_plan_track_record",
        AsyncMock(return_value={"record_id": "track-1"}),
    )
    assert (
        await api.api_list_capa_plan_tracks(
            keyword="计划", page=2, page_size=10, current_user=user, db=db
        )
    ).status_code == 200
    assert (
        await api.api_get_capa_plan_track_record("track-1", current_user=user, db=db)
    ).status_code == 200


@pytest.mark.anyio
async def test_feishu_capa_plan_track_api_maps_provider_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = SimpleNamespace(id="user-1")
    db = SimpleNamespace()
    monkeypatch.setattr(api, "_require_user", Mock(return_value="user-1"))
    cases = [
        (api.api_list_capa_plan_tracks, "list_capa_plan_tracks", {}),
        (
            api.api_get_capa_plan_track_record,
            "get_capa_plan_track_record",
            {"record_id": "t1"},
        ),
    ]
    for endpoint, service_name, kwargs in cases:
        monkeypatch.setattr(
            api, service_name, AsyncMock(side_effect=RuntimeError("provider"))
        )
        with pytest.raises(AppException) as exc_info:
            await endpoint(current_user=user, db=db, **kwargs)
        assert exc_info.value.status_code == 500

        monkeypatch.setattr(
            api,
            service_name,
            AsyncMock(side_effect=AppException(status_code=409, message="conflict")),
        )
        with pytest.raises(AppException) as exc_info:
            await endpoint(current_user=user, db=db, **kwargs)
        assert exc_info.value.status_code == 409

        monkeypatch.setattr(
            api, service_name, AsyncMock(side_effect=HTTPException(403, "scope"))
        )
        with pytest.raises(HTTPException) as denied:
            await endpoint(current_user=user, db=db, **kwargs)
        assert denied.value.status_code == 403
