from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
from pytest import MonkeyPatch
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.production import seed_culture_api
from app.modules.production.dr_models import DrFermentationBatch
from app.modules.production.seed_culture_models import SeedCulture
from app.modules.production.seed_material_trace import DR_WORKSHOP_PAGE
from tests.modules.production.test_page_permission_acceptance import acceptance_app

SEED_WORKSHOP_PAGE = "production:batches:workshop-101-1"


async def test_material_trace_matches_whole_lots_and_keeps_date_conflicts(
    db_session: AsyncSession, monkeypatch: MonkeyPatch
) -> None:
    lot = f"TEST-{uuid4().hex}/01"
    ok, conflict, missing, duplicate, partial, other_product, undated, deleted = [
        f"TEST-{uuid4().hex}" for _ in range(8)
    ]
    for batch, raw, product in (
        (ok, f"OTHER； {lot.lower()}  ", "多拉菌素"),
        (conflict, lot, "多拉菌素"),
        (missing, lot, "多拉菌素"),
        (duplicate, lot, "多拉菌素"),
        (partial, lot + "1", "多拉菌素"),
        (other_product, lot, "盐酸林可霉素"),
        (undated, lot, "多拉菌素"),
        (deleted, lot, "多拉菌素"),
    ):
        db_session.add(
            SeedCulture(
                batch_no=batch,
                prepare_date=date(2026, 12, 3),
                product_name=product,
                glucose_batch=raw,
                is_deleted=batch == deleted,
            )
        )
    db_session.add_all(
        [
            DrFermentationBatch(batch_no=ok, tank_date="2026.12.07"),
            DrFermentationBatch(batch_no=conflict, tank_date="2026/12/2"),
            DrFermentationBatch(batch_no=duplicate, tank_date="2026-12-06"),
            DrFermentationBatch(batch_no=duplicate, tank_date="2026-12-07"),
            DrFermentationBatch(batch_no=undated, tank_date="invalid"),
            DrFermentationBatch(
                batch_no=missing, tank_date="2026-12-07", is_deleted=True
            ),
            DrFermentationBatch(
                batch_no=missing, tank_date="2026-12-07", workshop="201-2"
            ),
        ]
    )
    await db_session.flush()
    app, _ = acceptance_app(seed_culture_api.router, monkeypatch, SEED_WORKSHOP_PAGE)
    app.dependency_overrides[get_db] = lambda: db_session
    downstream = AsyncMock(return_value=SimpleNamespace())
    monkeypatch.setattr(
        seed_culture_api, "active_user_with_page_permission", downstream
    )
    path = "/api/v1/production/seed-cultures/material-trace"
    headers = {"X-Dazah-Page-Key": SEED_WORKSHOP_PAGE}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        result = await client.get(path, params={"lot_no": lot}, headers=headers)
        assert result.status_code == 200, result.text
        assert result.json()["meta"]["total"] == 5
        rows = {row["seed_batch_no"]: row for row in result.json()["data"]}
        assert {batch: row["status"] for batch, row in rows.items()} == {
            ok: "linked",
            conflict: "date_conflict",
            missing: "unlinked",
            duplicate: "ambiguous",
            undated: "date_unknown",
        }
        assert rows[ok]["materials"] == ["葡萄糖"]
        assert rows[ok]["fermentation_batch_no"] == ok
        assert rows[conflict]["received_date"] == "2026-12-02"
        assert rows[duplicate]["fermentation_batch_no"] is None
        assert downstream.await_args is not None
        assert downstream.await_args.args[2:] == (DR_WORKSHOP_PAGE, "query")

        downstream.return_value = None
        restricted = await client.get(
            path, params={"lot_no": lot, "page_size": 1, "page": 2}, headers=headers
        )
        assert restricted.status_code == 200
        assert restricted.json()["meta"]["total"] == 5
        restricted_rows = restricted.json()["data"]
        assert len(restricted_rows) == 1
        assert restricted_rows[0]["status"] == "restricted"
        assert restricted_rows[0]["fermentation_batch_no"] is None
        assert restricted_rows[0]["received_date"] is None

        invalid = await client.get(path, params={"lot_no": "   "}, headers=headers)
        assert invalid.status_code == 422
        wrong_page = await client.get(
            path,
            params={"lot_no": lot},
            headers={"X-Dazah-Page-Key": "production:overview"},
        )
        assert wrong_page.status_code == 403
