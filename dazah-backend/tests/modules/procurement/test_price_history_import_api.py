"""历史价格导入接口：权限、参数校验与响应结构（不写真实数据库）。"""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook

from app.core.database import get_db
from app.main import app
from app.modules.procurement import api as procurement_api
from app.platform.identity.deps import require_admin


def build_workbook() -> bytes:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Sheet1"
    worksheet.append(["物料编码", "物料名称", "数量", "单价", "单位"])
    worksheet.append(["51019228", "机封,109-18", 8, 30.5, "套"])
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class FakeExecuteResult:
    def __init__(self, keys: list[str]) -> None:
        self._keys = keys

    def scalars(self):
        return self

    def all(self):
        return list(self._keys)


def fake_db() -> AsyncMock:
    db = AsyncMock()
    db.execute = AsyncMock(return_value=FakeExecuteResult([]))
    db.commit = AsyncMock()
    return db


@pytest.fixture
def admin_client():
    test_app = FastAPI()
    test_app.include_router(procurement_api.router, prefix="/api/v1/procurement")
    admin = SimpleNamespace(id=uuid4(), username="admin", role="admin")
    test_app.dependency_overrides[require_admin] = lambda: admin
    test_app.dependency_overrides[get_db] = lambda: fake_db()
    transport = ASGITransport(app=test_app)
    return AsyncClient(transport=transport, base_url="http://test")


@pytest.fixture
def admin_forbidden_client():
    test_app = FastAPI()
    test_app.include_router(procurement_api.router, prefix="/api/v1/procurement")

    def _forbidden():
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="需要管理员权限")

    test_app.dependency_overrides[require_admin] = _forbidden
    test_app.dependency_overrides[get_db] = lambda: fake_db()
    transport = ASGITransport(app=test_app)
    return AsyncClient(transport=transport, base_url="http://test")


@pytest.mark.anyio
async def test_preview_returns_sheet_layout(admin_client):
    files = {"file": ("2024年采购明细.xlsx", build_workbook())}
    async with admin_client as client:
        response = await client.post(
            "/api/v1/procurement/material-prices/history-import/preview",
            files=files,
        )
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 200
    sheet = body["data"]["sheets"][0]
    assert sheet["recognized_by"] == "rules"
    assert sheet["year"] == 2024
    assert sheet["columns"]["material_code"] == 1
    assert sheet["columns"]["unit_price"] == 4
    assert sheet["headers"][0] == "物料编码"
    assert body["data"]["total_records"] == 1


@pytest.mark.anyio
async def test_import_writes_and_audits(admin_client, monkeypatch):
    outcome = SimpleNamespace(
        total_records=1,
        inserted=1,
        updated=0,
        anomaly_flagged=True,
        ai_used=False,
        sheets=[],
        skipped_sheets=[],
        file_name="2024年采购明细.xlsx",
        model_dump=lambda mode="json": {"file_name": "2024年采购明细.xlsx"},
    )
    monkeypatch.setattr(
        procurement_api,
        "import_price_history",
        AsyncMock(return_value=outcome),
    )
    audit_mock = AsyncMock()
    monkeypatch.setattr(procurement_api, "record_audit_log", audit_mock)

    files = {"file": ("2024年采购明细.xlsx", build_workbook())}
    async with admin_client as client:
        response = await client.post(
            "/api/v1/procurement/material-prices/history-import",
            files=files,
            data={"sheet_plan": ""},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 200
    assert body["data"]["file_name"] == "2024年采购明细.xlsx"
    assert audit_mock.await_count == 1


@pytest.mark.anyio
async def test_import_rejects_bad_sheet_plan(admin_client):
    files = {"file": ("2024年采购明细.xlsx", build_workbook())}
    async with admin_client as client:
        response = await client.post(
            "/api/v1/procurement/material-prices/history-import",
            files=files,
            data={"sheet_plan": "not-json"},
        )
    assert response.status_code == 422


@pytest.mark.anyio
async def test_import_requires_admin(admin_forbidden_client):
    files = {"file": ("2024年采购明细.xlsx", build_workbook())}
    async with admin_forbidden_client as client:
        response = await client.post(
            "/api/v1/procurement/material-prices/history-import",
            files=files,
        )
    assert response.status_code == 403
