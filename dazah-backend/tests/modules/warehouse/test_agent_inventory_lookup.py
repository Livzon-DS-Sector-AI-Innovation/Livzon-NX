from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.modules.warehouse.agent_tools import (
    RawMaterialLookupInput,
    get_raw_material_stock,
)
from app.modules.warehouse.models import RawMaterialInventory
from app.modules.warehouse.service import WarehouseService


@pytest.mark.asyncio
async def test_exact_lookup_filters_and_bounds_the_database_rows(db_session):
    code = f"LOOKUP-{uuid4()}"

    def inventory(item_code, available, *, deleted=False):
        return RawMaterialInventory(
            code=item_code, name="模拟物料", available=available, unit="件",
            import_key=uuid4().hex, is_deleted=deleted,
        )

    db_session.add_all([
        inventory("UNRELATED", 10),
        inventory(code, 99, deleted=True),
        inventory(code, 12),
    ])
    await db_session.flush()
    context = SimpleNamespace(db=db_session)
    data = RawMaterialLookupInput(code=code)
    matches = await get_raw_material_stock(context, data)
    assert [(item["code"], item["available"]) for item in matches] == [(code, 12)]

    db_session.add_all([inventory(code, 1) for _ in range(23)])
    await db_session.flush()
    bounded = await WarehouseService(db_session).find_raw_materials(code, limit=21)
    assert len(bounded) == 21 and all(item.code == code for item in bounded)
    with pytest.raises(HTTPException) as rejected:
        await get_raw_material_stock(context, data)
    assert rejected.value.status_code == 409
