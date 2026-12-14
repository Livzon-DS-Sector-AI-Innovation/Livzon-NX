import re
from datetime import date
from uuid import uuid4

from httpx import ASGITransport, AsyncClient
from pytest import MonkeyPatch
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.production import fa450_feishu as workbook
from app.modules.production.api import router
from app.modules.production.fa_stage_access import (
    FA_EXTRACTION_PAGE,
    FA_FERMENTATION_PAGE,
)
from app.modules.production.fermentation_models import FermentationRecord
from tests.modules.production.test_page_permission_acceptance import acceptance_app

_PATH = "/api/v1/production/fa/450-fermentation/source"


def _sheet(key: str) -> list[list[object]]:
    rows: list[list[object]] = [[None] * 58 for _ in range(3)]
    columns = {workbook._column(index): index for index in range(58)}
    for cell, label in workbook._HEADERS[key].items():
        column, row = re.fullmatch(r"([A-Z]+)(\d+)", cell).groups()
        rows[int(row) - 1][columns[column]] = label
    return rows


async def test_fa450_snapshot_versions_and_failed_refresh(
    monkeypatch: MonkeyPatch,
    db_session: AsyncSession,
) -> None:
    monkeypatch.setattr(workbook, "_SETTING", f"fa450_test_{uuid4().hex}")
    monkeypatch.setattr(workbook, "encrypt_secret", lambda _: "test-only-encrypted")
    monkeypatch.setattr(workbook, "decrypt_secret", lambda _: "test-only-secret")
    sheet_ids = {f"s{index}": key for index, key in enumerate(workbook._LAYOUT_HEADERS)}
    current_value = 0
    changed_header = False
    changed_while_reading = False
    token = f"synthetic{uuid4().hex}"

    async def request(client, method, path, **kwargs):
        assert method == "GET"
        if path.endswith("/sheets/query"):
            return {
                "sheets": [
                    {"sheet_id": sid, "title": workbook._LAYOUT_HEADERS[key][0]}
                    for sid, key in sheet_ids.items()
                ]
            }
        key = sheet_ids[path.split("/")[-1].split("!")[0]]
        rows = _sheet(key)
        if key == "summary":
            if changed_header:
                rows[1][54] = "错误表头"
            data = [None] * 58
            data[14] = "304A-1"
            data[54] = (
                "=0"
                if kwargs["params"]["valueRenderOption"] == "Formula"
                else current_value
            )
            rows.append(data)
        revision = (
            2
            if changed_while_reading
            and kwargs["params"]["valueRenderOption"] == "Formula"
            else 1
        )
        return {"revision": revision, "valueRange": {"values": rows}}

    monkeypatch.setattr(workbook.FeishuClient, "request", request)
    app, _ = acceptance_app(
        router, monkeypatch, FA_FERMENTATION_PAGE, actions=("sync_config",)
    )
    connection = await db_session.connection()
    async with AsyncSession(
        bind=connection, join_transaction_mode="create_savepoint"
    ) as writable:
        app.dependency_overrides[get_db] = lambda: writable
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Dazah-Page-Key": FA_FERMENTATION_PAGE},
        ) as client:
            configured = await client.put(
                _PATH,
                json={
                    "url": f"https://example.feishu.cn/sheets/{token}?sheet=s0",
                    "app_id": "cli_test450",
                    "app_secret": "dummy",
                },
            )
            assert configured.status_code == 200
            assert configured.json()["data"]["url"].endswith(token)
            assert "app_secret" not in configured.json()["data"]

            first = await client.post(f"{_PATH}/sync")
            assert first.status_code == 200
            data = first.json()["data"]
            version = data["version"]
            assert data["rows"] == [
                {
                    "section": "summary",
                    "row": 4,
                    "batch": "304A-1",
                    "values": {"O": "304A-1", "BC": "0"},
                    "formulas": {"BC": "=0"},
                }
            ]
            unchanged = await client.post(f"{_PATH}/sync")
            assert unchanged.json()["data"]["version"] == version

            current_value = 3
            second = await client.post(f"{_PATH}/sync")
            assert second.json()["data"]["version"] != version
            assert len(second.json()["data"]["versions"]) == 2
            historic = await client.get(_PATH, params={"version": version})
            assert historic.json()["data"]["rows"][0]["values"]["BC"] == "0"

            system_batch = f"TEST-{uuid4().hex[:8]}"
            writable.add(
                FermentationRecord(
                    batch_no=system_batch,
                    product_name="L-苯丙氨酸",
                    fermenter="302A",
                    entry_date=date(2026, 12, 11),
                )
            )
            await writable.flush()
            link = await client.put(
                f"{_PATH}/batch-link",
                json={
                    "system_batch": system_batch,
                    "source_batch": "304A-1",
                },
            )
            assert link.status_code == 200
            assert link.json()["data"]["links"] == {system_batch.upper(): "304A-1"}
            unlink = await client.put(
                f"{_PATH}/batch-link",
                json={
                    "system_batch": system_batch,
                    "source_batch": None,
                },
            )
            assert unlink.json()["data"]["links"] == {}

            changed_while_reading = True
            raced = await client.post(f"{_PATH}/sync")
            assert raced.status_code == 409
            changed_while_reading = False

            changed_header = True
            bad = await client.post(f"{_PATH}/sync")
            assert bad.status_code == 422
            current = await client.get(_PATH)
            assert current.json()["data"]["rows"][0]["values"]["BC"] == "3"
            assert len(current.json()["data"]["versions"]) == 2


async def test_fa450_source_requires_103_and_sync_action(
    monkeypatch: MonkeyPatch,
) -> None:
    wrong_stage, _ = acceptance_app(router, monkeypatch, FA_EXTRACTION_PAGE)
    async with AsyncClient(
        transport=ASGITransport(app=wrong_stage), base_url="http://test"
    ) as client:
        assert (
            await client.get(_PATH, headers={"X-Dazah-Page-Key": FA_EXTRACTION_PAGE})
        ).status_code == 403

    read_only, _ = acceptance_app(router, monkeypatch, FA_FERMENTATION_PAGE)
    async with AsyncClient(
        transport=ASGITransport(app=read_only), base_url="http://test"
    ) as client:
        denied = await client.post(
            f"{_PATH}/sync", headers={"X-Dazah-Page-Key": FA_FERMENTATION_PAGE}
        )
        assert denied.status_code == 403
