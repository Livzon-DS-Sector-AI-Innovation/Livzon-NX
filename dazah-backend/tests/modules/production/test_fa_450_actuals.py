from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from httpx import ASGITransport, AsyncClient
from pytest import MonkeyPatch

from app.modules.production import fermentation_board_api as actual_api
from app.modules.production.api import router
from app.modules.production.fa_stage_access import (
    FA_EXTRACTION_PAGE,
    FA_FERMENTATION_PAGE,
)
from tests.modules.production.test_page_permission_acceptance import acceptance_app


async def test_450_actuals_accept_only_103_fermentation_and_only_known_tanks(
    monkeypatch: MonkeyPatch,
) -> None:
    archive = SimpleNamespace(rows=[])
    monkeypatch.setattr(
        actual_api.board, "load_latest_archive", AsyncMock(return_value=archive)
    )
    monkeypatch.setattr(
        actual_api.board,
        "collect_dump_tanks",
        lambda *_: {"A-1": "302A", "B-2": "300A", "D-4": "304A"},
    )
    observed = SimpleNamespace(
        batch_no="A-1",
        dump_date=date(2026, 3, 2),
        inoculated_at=None,
        dumped_at=datetime(2026, 3, 2, 9, 15),
        yield_kg=0,
        extract_kg=20,
    )
    source = AsyncMock(
        return_value=[
            observed,
            SimpleNamespace(batch_no="B-2"),
            SimpleNamespace(batch_no="C-3"),
            SimpleNamespace(
                batch_no="D-4",
                dump_date=None,
                inoculated_at=None,
                dumped_at=None,
                yield_kg=None,
            ),
        ],
    )
    monkeypatch.setattr(actual_api.board, "list_batch_actuals", source)
    path = "/api/v1/production/fa/450-fermentation/actuals"

    authorized, _ = acceptance_app(router, monkeypatch, FA_FERMENTATION_PAGE)
    async with AsyncClient(
        transport=ASGITransport(app=authorized), base_url="http://test"
    ) as client:
        response = await client.get(
            path, headers={"X-Dazah-Page-Key": FA_FERMENTATION_PAGE}
        )
    assert response.status_code == 200
    assert response.json()["data"] == [
        {
            "batch_no": "A-1",
            "discharge_tank": "302A",
            "dump_date": "2026-03-02",
            "inoculated_at": None,
            "dumped_at": "2026-03-02T09:15:00",
            "yield_kg": 0,
        }
    ]
    assert source.await_args.kwargs["product_code"] == "FA"

    unauthorized, _ = acceptance_app(router, monkeypatch, FA_EXTRACTION_PAGE)
    async with AsyncClient(
        transport=ASGITransport(app=unauthorized), base_url="http://test"
    ) as client:
        denied = await client.get(
            path, headers={"X-Dazah-Page-Key": FA_EXTRACTION_PAGE}
        )
    assert denied.status_code == 403
