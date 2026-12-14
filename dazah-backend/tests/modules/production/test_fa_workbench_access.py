from datetime import date
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
from pytest import MonkeyPatch
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.production.api import router
from app.modules.production.fa_models import FaAcidificationRecord
from app.modules.production.fa_stage_access import (
    FA_EXTRACTION_PAGE,
    FA_FERMENTATION_PAGE,
)
from app.modules.production.fermentation_models import FermentationRecord
from app.platform.identity.page_permissions import PagePermissionService
from tests.modules.production.test_page_permission_acceptance import acceptance_app


async def test_extraction_role_cannot_read_legacy_fa_cross_stage_data(
    monkeypatch: MonkeyPatch,
) -> None:
    app, _ = acceptance_app(router, monkeypatch, FA_EXTRACTION_PAGE)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": FA_EXTRACTION_PAGE},
    ) as client:
        for path in (
            "/fa/fermentation/flat-list",
            "/fa/intermediate/list",
            "/fa/monthly-averages?table=fermentation_batches",
            "/fa/dashboard/summary",
            "/fa/lineage/trace?stage=fermentation&batch_no=FA-TEST",
        ):
            response = await client.get(f"/api/v1/production{path}")
            assert response.status_code == 403


async def test_pilot_stage_details_follow_the_existing_page_grants(
    monkeypatch: MonkeyPatch, db_session: AsyncSession
) -> None:
    batch_no = f"FA-{uuid4().hex}"
    record = FermentationRecord(
        batch_no=batch_no,
        product_name="L-苯丙氨酸",
        fermenter="验收罐",
        entry_date=date(2026, 12, 11),
        tank_yield=123,
    )
    db_session.add_all(
        [
            record,
            FaAcidificationRecord(
                批号=batch_no,
                日期=date(2026, 12, 11),
                发酵液罐产_kg=123,
                酸化液体积_kl=42,
            ),
        ]
    )
    await db_session.flush()

    app, _ = acceptance_app(router, monkeypatch, FA_EXTRACTION_PAGE)
    app.dependency_overrides[get_db] = lambda: db_session
    base = "/api/v1/production"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        headers = {"X-Dazah-Page-Key": FA_EXTRACTION_PAGE}
        extraction_path = f"{base}/fa/acidification/flat-list"
        received = await client.get(
            extraction_path, params={"batch_no": batch_no}, headers=headers
        )
        assert received.status_code == 200
        row = received.json()["data"]["items"][0]
        assert row["批号"] == batch_no
        assert row["酸化液体积（kl)"] == 42
        assert "发酵液罐产（kg）" not in row
        assert (
            await client.get(f"{base}/fermentation/{record.id}", headers=headers)
        ).status_code == 404
        assert (
            await client.get(f"{base}/batch-profile/{batch_no}", headers=headers)
        ).status_code == 404

        grants = PagePermissionService.effective_grants
        extraction = grants.return_value[0]
        fermentation = extraction.model_copy(update={"page_key": FA_FERMENTATION_PAGE})
        grants.return_value = [fermentation]
        fermentation_headers = {"X-Dazah-Page-Key": FA_FERMENTATION_PAGE}
        fermentation_detail = await client.get(
            f"{base}/fermentation/{record.id}", headers=fermentation_headers
        )
        assert fermentation_detail.json()["data"]["tank_yield"] == 123
        assert (await client.get(extraction_path, headers=headers)).status_code == 403

        grants.return_value = [fermentation, extraction]
        combined = await client.get(
            extraction_path, params={"batch_no": batch_no}, headers=headers
        )
        assert combined.json()["data"]["items"][0]["发酵液罐产（kg）"] == 123
