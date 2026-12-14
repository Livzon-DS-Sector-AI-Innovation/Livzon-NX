"""检验进度 API 端点契约测试（overview / ai-analysis / 详情附加字段）。"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.main import app
from app.modules.warehouse import inspection_progress_ai as ai_module
from app.modules.warehouse.inspection_progress import (
    clear_inspection_overview_cache,
)
from tests.modules.warehouse.test_inspection_progress_stats import (
    _seed_zero_stock_cases,
)


@pytest.fixture(autouse=True)
async def _ensure_transition_table() -> None:
    """API 测试走 client 会话，需在测试库引擎级建表（幂等提交）。

    CI 数据库由迁移建表；本地 dazah_test 状态不全，这里补齐。
    """
    from app.modules.warehouse.models import MaterialStatusTransition
    from tests.conftest import _test_engine

    async with _test_engine.begin() as conn:
        await conn.run_sync(
            lambda sync_db: MaterialStatusTransition.__table__.create(
                sync_db, checkfirst=True
            )
        )


async def test_overview_endpoint_contract(client: AsyncClient) -> None:
    response = await client.get(
        "/api/v1/warehouse/inspection-progress/overview",
        params={"scope": "raw", "days": 7},
        headers={"X-Dazah-Page-Key": "warehouse:materials:raw-summary"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 200
    data = body["data"]
    assert data["scope"] == "raw"
    assert data["scope_label"] == "原辅料及包材"
    assert data["start_date"] == "2026-09-09"
    assert "pending_count" in data["current"]
    assert "completed_count" in data["window"]
    assert isinstance(data["daily"], list)
    assert len(data["daily"]) == 7
    # 待验下钻契约：全量列表存在，且待验项 schema 携带记录定位字段
    assert isinstance(data.get("pending_items"), list)
    assert all(
        {"record_id", "page_key", "batch", "name"} <= set(item)
        for item in data["pending_items"]
    )


async def test_overview_endpoint_rejects_invalid_scope(
    client: AsyncClient,
) -> None:
    response = await client.get(
        "/api/v1/warehouse/inspection-progress/overview",
        params={"scope": "hardware"},
        headers={"X-Dazah-Page-Key": "warehouse:materials:raw-summary"},
    )
    assert response.status_code == 422


async def test_overview_product_endpoint_skips_zero_stock_pending(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """成品口径经真实路由返回：库存清零的待验批次不进入待验统计。"""
    await _seed_zero_stock_cases(db_session)
    # client 默认会话看不到本用例未提交的造数，改用同一会话
    app.dependency_overrides[get_db] = lambda: db_session
    clear_inspection_overview_cache()
    try:
        response = await client.get(
            "/api/v1/warehouse/inspection-progress/overview",
            params={"scope": "product", "days": 30},
            headers={
                "X-Dazah-Page-Key": "warehouse:product-inventory:product-summary"
            },
        )
    finally:
        clear_inspection_overview_cache()

    assert response.status_code == 200
    assert response.json()["code"] == 200
    data = response.json()["data"]
    assert data["scope"] == "product"
    assert data["scope_label"] == "成品"
    # 待验仅剩在库/库存未知的批次，库存清零的 pd-cleared* 不出现
    assert data["current"]["pending_count"] == 3
    assert {item["record_id"] for item in data["pending_items"]} == {
        "pd-pending",
        "pd-front",
        "pd-blank-stock",
    }
    assert {
        item["page_key"] for item in data["pending_items"]
    } == {"product-detail-lovastatin"}
    # 产品拆分：已出结果的零库存批次 pd-shipped 仍计入完成数
    breakdown = {item["label"]: item for item in data["breakdown"]}
    assert set(breakdown) == {"洛伐他汀"}
    assert breakdown["洛伐他汀"]["completed_count"] == 2
    assert breakdown["洛伐他汀"]["pending_count"] == 3
    # 分段均值不受清零批次的入库→待验时长影响
    assert data["stages"]["inbound_to_pending_avg_hours"] == 8.0
    assert data["stages"]["pending_to_result_avg_hours"] == 36.0


async def test_ai_analysis_endpoint_contract(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ai_module.llm_client,
        "chat_json",
        AsyncMock(
            return_value={
                "overall_status": "正常",
                "risk_level": "低",
                "key_findings": [],
                "suggestions": [],
                "summary_text": "ok",
            }
        ),
    )
    response = await client.get(
        "/api/v1/warehouse/inspection-progress/ai-analysis",
        params={"scope": "product", "days": 7, "force": True},
        headers={
            "X-Dazah-Page-Key": "warehouse:product-inventory:product-summary"
        },
    )
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["status"] == "completed"
    assert data["scope_label"] == "成品"
