"""申购单预审 API：权限、来源二选一、响应结构（不写真实数据库）。"""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook

from app.core.database import get_db
from app.modules.procurement import api as procurement_api
from app.platform.identity.deps import require_admin


def build_workbook() -> bytes:
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "五金"
    worksheet.append(["物料编码", "物料名称", "规格型号", "单位"])
    # 阀门行：预审进结果
    worksheet.append(["51012345", "不锈钢球阀", "Q11F DN25 PN16 RF 304 HG", "个"])
    # 普通五金行：预审范围外，不进结果
    worksheet.append(["", "六角螺栓", "M16x60 304", "个"])
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


class FakeExecuteResult:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


def fake_db() -> AsyncMock:
    db = AsyncMock()
    db.execute = AsyncMock(return_value=FakeExecuteResult([]))
    db.commit = AsyncMock()
    return db


@pytest.fixture
def review_client():
    test_app = FastAPI()
    test_app.include_router(procurement_api.router, prefix="/api/v1/procurement")
    admin = SimpleNamespace(id=uuid4(), username="admin", role="admin")
    test_app.dependency_overrides[require_admin] = lambda: admin
    test_app.dependency_overrides[get_db] = lambda: fake_db()
    transport = ASGITransport(app=test_app)
    return AsyncClient(transport=transport, base_url="http://test")


@pytest.mark.anyio
async def test_preview_returns_row_conclusions(review_client):
    files = {"file": ("申购单.xlsx", build_workbook())}
    async with review_client as client:
        response = await client.post(
            "/api/v1/procurement/material-prices/plan-review/preview",
            files=files,
        )
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 200
    rows = body["data"]["rows"]
    # 两行数据只返回阀门行；普通五金行（六角螺栓）被预审范围过滤
    assert len(rows) == 1
    assert rows[0]["material_code"] == "51012345"
    assert rows[0]["material_name"] == "不锈钢球阀"
    # 编码不在库 → 不再提示编码问题，直接按分类审核结论
    assert rows[0]["conclusion"] == "ok"
    assert rows[0]["issues"] == []
    assert body["data"]["counts"]["warn"] == 0


@pytest.mark.anyio
async def test_preview_requires_file_or_sheet_url(review_client):
    async with review_client as client:
        response = await client.post(
            "/api/v1/procurement/material-prices/plan-review/preview"
        )
    assert response.status_code == 422


@pytest.mark.anyio
async def test_preview_requires_admin():
    from fastapi import HTTPException

    test_app = FastAPI()
    test_app.include_router(procurement_api.router, prefix="/api/v1/procurement")

    def _forbidden():
        raise HTTPException(status_code=403, detail="需要管理员权限")

    test_app.dependency_overrides[require_admin] = _forbidden
    test_app.dependency_overrides[get_db] = lambda: fake_db()
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/procurement/material-prices/plan-review/preview",
            files={"file": ("a.xlsx", build_workbook())},
        )
    assert response.status_code == 403


@pytest.mark.anyio
async def test_download_returns_filled_workbook(review_client, monkeypatch):
    files = {"file": ("申购单.xlsx", build_workbook())}
    async with review_client as client:
        response = await client.post(
            "/api/v1/procurement/material-prices/plan-review/download",
            files=files,
        )
    assert response.status_code == 200
    assert "spreadsheetml" in response.headers.get("content-type", "")
    assert response.headers.get("x-review-total") == "1"
    from urllib.parse import unquote
    assert "预审回填" in unquote(response.headers.get("content-disposition", ""))


@pytest.mark.anyio
async def test_fill_review_combined_returns_single_workbook(review_client, monkeypatch):
    """合并下载：单价回填与预审结论落在同一个工作簿，只回一个文件。"""
    import hashlib
    import json

    from openpyxl import load_workbook

    from app.modules.procurement import price_table_fill

    async def empty_live_prices(db, *, material_codes=None, keyword=None, limit=None):
        return []

    # fake db 没有 warehouse 快照表；补价的实时半边直接留空
    monkeypatch.setattr(price_table_fill, "list_live_prices", empty_live_prices)

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "五金"
    worksheet.append(["物料编码", "物料名称", "规格型号", "单位", "单价"])
    worksheet.append(["51012345", "不锈钢球阀", "Q11F DN25 PN16 HG", "个", None])
    buffer = BytesIO()
    workbook.save(buffer)
    content = buffer.getvalue()

    mapping = {
        "sheet_name": "五金",
        "header_row": 1,
        "code_column": 1,
        "name_column": 2,
        "unit_column": 4,
        "price_column": 5,
        "workbook_digest": hashlib.sha256(content).hexdigest(),
    }
    async with review_client as client:
        response = await client.post(
            "/api/v1/procurement/material-prices/fill-review",
            files={"file": ("申购单.xlsx", content)},
            data={"mapping": json.dumps(mapping), "only_blank": "true"},
        )
    assert response.status_code == 200
    assert "spreadsheetml" in response.headers.get("content-type", "")
    from urllib.parse import unquote

    assert "补价预审_" in unquote(response.headers.get("content-disposition", ""))

    # 空编码库下无价可填；只追加「缺项/问题」单列（页面口径，无结论列）
    out = load_workbook(BytesIO(response.content))
    sheet = out["五金"]
    assert sheet.cell(row=1, column=6).value == "缺项/问题"
    assert sheet.cell(row=1, column=7).value is None
    # 该行为要素齐全的阀门 → 通过：缺项留空、绿色底
    assert sheet.cell(row=2, column=6).value in (None, "")
    assert str(sheet.cell(row=2, column=6).fill.start_color.rgb).endswith("C6EFCE")
    assert "匹配说明" in out.sheetnames


@pytest.mark.anyio
async def test_fill_review_requires_preview_mapping(review_client):
    workbook = Workbook()
    workbook.active.title = "五金"
    workbook.active.append(["物料编码", "物料名称"])
    buffer = BytesIO()
    workbook.save(buffer)

    async with review_client as client:
        response = await client.post(
            "/api/v1/procurement/material-prices/fill-review",
            files={"file": ("申购单.xlsx", buffer.getvalue())},
        )
    assert response.status_code == 422
