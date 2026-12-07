from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace as _SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.exceptions import NotFoundException
from app.modules.product import service as product_service

SimpleNamespace: Any = _SimpleNamespace


class Dump:
    def __init__(self: Any, **values: Any) -> None:
        self.values = values
        for key, value in values.items():
            setattr(self, key, value)

    def model_dump(self: Any, **_kwargs: Any) -> Any:
        return dict(self.values)


def _product_service() -> Any:
    service = product_service.ProductService.__new__(product_service.ProductService)
    service.repo = AsyncMock()
    service.bitable = AsyncMock()
    return service


def test_product_feishu_value_parsing_covers_supported_shapes() -> Any:
    assert product_service._extract_text([{"text": "A"}, "B", {"text": ""}]) == "A, B"
    assert product_service._extract_text([]) is None
    assert product_service._extract_text({"text": "A"}) == "A"
    assert product_service._extract_text({"text": ""}) is None
    assert product_service._extract_text({"value": [{"text": "B"}]}) == "B"
    assert product_service._extract_text({"value": []}) == "{'value': []}"
    assert product_service._extract_text(None) is None
    assert product_service._extract_text(12) == "12"

    parsed = product_service._parse_feishu_record(
        {
            "record_id": "rec-1",
            "updated_time": "2026-01-01T00:00:00Z",
            "fields": {
                "产品名称": [{"text": "原料药"}],
                "产品代码": "P-1",
                "制剂代码": "F-1",
                "产品剂型": "粉针",
                "生产规格": "1g",
                "生产批量": "100",
                "单位": "kg",
                "适应症": "test",
            },
        }
    )
    assert parsed["name"] == "原料药"
    assert parsed["feishu_synced_at"].isoformat() == "2026-01-01"
    assert (
        product_service._parse_feishu_record(
            {"record_id": "rec-2", "updated_time": "bad"}
        )["feishu_synced_at"]
        is not None
    )
    assert (
        product_service._parse_feishu_record({"record_id": "rec-3"})["feishu_synced_at"]
        is not None
    )


@pytest.mark.asyncio
async def test_product_crud_boundaries_and_non_blocking_feishu(monkeypatch: Any) -> Any:
    service = _product_service()
    product_id = uuid4()
    service.repo.get_by_id.return_value = None
    with pytest.raises(NotFoundException):
        await service.get_product(product_id)

    created: Any = SimpleNamespace(
        id=product_id,
        name="P",
        major_category=None,
        formulation_code=None,
        product_type=None,
        spec=None,
        capacity_range=None,
        unit=None,
        indication=None,
        feishu_record_id=None,
    )
    service.repo.create.return_value = created
    monkeypatch.setattr(service, "_sync_to_feishu", AsyncMock(return_value="rec-1"))
    result = await service.create_product(cast(Any, Dump)(name="P"))
    assert result.feishu_record_id == "rec-1"
    service.repo.update.assert_awaited()

    service._sync_to_feishu.side_effect = RuntimeError("offline")
    service.repo.create.return_value = created
    assert await service.create_product(cast(Any, Dump)(name="P")) is created

    service.repo.get_by_id.return_value = created
    service.repo.update.return_value = created
    assert (
        await service.update_product(product_id, cast(Any, Dump)(name="P2")) is created
    )
    assert created.name == "P2"

    created.feishu_record_id = "rec-delete"
    service.bitable.delete.side_effect = RuntimeError("offline")
    await service.delete_product(product_id)
    service.repo.soft_delete.assert_awaited_once_with(created)

    service.repo.list_products.return_value = ([created], 1)
    assert await service.list_products(
        name="P",
        category="C",
        product_type="T",
        keyword="K",
        page=2,
        page_size=5,
    ) == ([created], 1)


@pytest.mark.asyncio
async def test_product_sync_created_updated_invalid_and_failed(monkeypatch: Any) -> Any:
    service = _product_service()
    now = datetime.utcnow()
    service.bitable.query.return_value = [
        {"record_id": "new", "fields": {"产品名称": "A"}},
        {"record_id": "old", "fields": {"产品名称": "B"}},
        {"record_id": "blank", "fields": {}},
        {"record_id": "broken", "fields": {"产品名称": "C"}},
    ]
    service.repo.get_by_feishu_record_id.side_effect = [
        SimpleNamespace(created_at=now),
        SimpleNamespace(created_at=now - timedelta(days=1)),
        RuntimeError("db"),
    ]
    stats = await service.sync_from_feishu()
    assert stats == {"created": 1, "updated": 1, "failed": 2, "total": 4}

    product: Any = SimpleNamespace(
        name="A",
        major_category="M",
        formulation_code="F",
        product_type="T",
        spec="S",
        capacity_range="C",
        unit="U",
        indication="I",
        feishu_record_id="rec-1",
    )
    service.repo.get_by_id.return_value = product
    assert await service.sync_to_feishu(uuid4()) == "rec-1"
    service.bitable.update.assert_awaited_once()

    product.feishu_record_id = None
    service.bitable.create.return_value = "rec-2"
    assert await service._sync_to_feishu(product) == "rec-2"
    service.repo.update.assert_awaited()

    service.repo.count_total.return_value = 5
    service.repo.count_synced.return_value = 3
    service.bitable.query.return_value = [{}, {}]
    status = await service.get_sync_status()
    assert (status.local_total, status.feishu_total, status.unsynced_count) == (5, 2, 2)
    service.bitable.query.side_effect = RuntimeError("offline")
    assert (await service.get_sync_status()).feishu_total == 0
