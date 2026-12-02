import asyncio
import json
from datetime import UTC, date, datetime, timedelta, tzinfo
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from itertools import pairwise
from types import SimpleNamespace as _SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from openpyxl import load_workbook
from sqlalchemy import delete, event, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.database import get_db
from app.main import app
from app.modules.procurement import api as procurement_api
from app.modules.procurement import service as procurement_service
from app.modules.procurement.error_contract import (
    ProcurementErrorCode,
    ProcurementOperationError,
)
from app.modules.procurement.models import (
    PurchaseRequest,
    PurchaseRequestApproval,
    PurchaseRequestItem,
)
from app.modules.procurement.repository import PurchaseRequestRepository
from app.modules.procurement.schemas import (
    PurchaseApprovalRequest,
    PurchaseApprovalResult,
    PurchaseApprovalRole,
    PurchaseRequestCategory,
    PurchaseRequestItemResponse,
    PurchaseRequestResponse,
    PurchaseRequestStatus,
)
from app.platform.identity.data_scope import current_page_actor
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import Department, User
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_policy import api_binding_for_route
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput
from tests.modules.procurement.test_purchase_request_import import (
    HARDWARE_HEADERS,
    _build_xlsx,
    _hardware_row,
)

SimpleNamespace: Any = _SimpleNamespace


@pytest.fixture
async def authenticated_client(client: AsyncClient) -> Any:
    async def _override_current_user() -> Any:
        return SimpleNamespace(role="admin", status="active", name="何学斌")

    app.dependency_overrides[get_current_user] = _override_current_user
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def _response() -> PurchaseRequestResponse:
    return PurchaseRequestResponse(
        id=uuid4(),
        category=PurchaseRequestCategory.fire,
        request_department="安全环保部",
        request_date=date(2026, 8, 12),
        attachment_note="消防器材技术参数附件",
        status=PurchaseRequestStatus.draft,
        total_amount=Decimal("100.00"),
        items=[
            PurchaseRequestItemResponse(
                id=uuid4(),
                sequence=1,
                product_name="",
                specification="",
                material_code="FIRE-001",
                material_description="灭火器",
                rule_model="4kg",
                purpose="消防设施补充",
                material="",
                brand="",
                quantity=Decimal("2"),
                unit="具",
                unit_price=Decimal("50"),
                total_amount=Decimal("100.00"),
                remarks="",
            )
        ],
        approvals=[],
    )


@pytest.fixture
def fixed_purchase_clock(monkeypatch: pytest.MonkeyPatch) -> datetime:
    fixed_time = datetime(2026, 8, 12, 8, tzinfo=UTC)

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            assert tz is UTC
            return fixed_time

    monkeypatch.setattr(procurement_service, "datetime", FixedClock)
    return fixed_time


@pytest.mark.anyio
async def test_create_purchase_request_api_accepts_new_fields_and_attachment_note(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = _response()

    async def create(_db: Any, payload: Any) -> Any:
        assert payload.category == PurchaseRequestCategory.fire
        assert payload.attachment_note == "消防器材技术参数附件"
        assert payload.items[0].material_code == "FIRE-001"
        assert getattr(payload, "import_duplicate_key", None) is None
        return expected

    monkeypatch.setattr(procurement_api, "create_purchase_request", create)
    response = await authenticated_client.post(
        "/api/v1/procurement/purchase-requests",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-fire"},
        json={
            "category": "fire",
            "request_department": "安全环保部",
            "request_date": "2026-08-12",
            "attachment_note": "消防器材技术参数附件",
            "import_duplicate_key": "0" * 64,
            "items": [
                {
                    "material_code": "FIRE-001",
                    "material_description": "灭火器",
                    "rule_model": "4kg",
                    "purpose": "消防设施补充",
                    "material": "",
                    "brand": "",
                    "quantity": 2,
                    "unit": "具",
                    "unit_price": 50,
                    "remarks": "",
                }
            ],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["data"]["attachment_note"] == "消防器材技术参数附件"
    assert body["data"]["items"][0]["material_code"] == "FIRE-001"


@pytest.mark.anyio
async def test_create_purchase_request_api_maps_material_validation_to_400(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def create(_db: Any, _payload: Any) -> Any:
        raise ValueError("第1条明细缺少物料编码")

    monkeypatch.setattr(procurement_api, "create_purchase_request", create)
    response = await authenticated_client.post(
        "/api/v1/procurement/purchase-requests",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-fire"},
        json={
            "category": "fire",
            "request_department": "安全环保部",
            "request_date": "2026-08-12",
            "items": [
                {
                    "material_description": "灭火器",
                    "quantity": 2,
                    "unit_price": 50,
                }
            ],
        },
    )

    assert response.status_code == 400
    assert response.json()["message"] == "第1条明细缺少物料编码"


@pytest.mark.anyio
async def test_create_urgent_purchase_request_api_accepts_mixed_item_categories(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = _response()
    expected.category = PurchaseRequestCategory.urgent

    async def create(_db: Any, payload: Any) -> Any:
        assert payload.category == PurchaseRequestCategory.urgent
        assert [item.item_category for item in payload.items] == [
            PurchaseRequestCategory.hardware,
            PurchaseRequestCategory.office,
        ]
        return expected

    monkeypatch.setattr(procurement_api, "create_purchase_request", create)
    response = await authenticated_client.post(
        "/api/v1/procurement/purchase-requests",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-urgent"},
        json={
            "category": "urgent",
            "request_department": "采购部",
            "request_date": "2026-08-12",
            "attachment_note": "加急技术附件",
            "items": [
                {
                    "item_category": "hardware",
                    "material_code": "HW-001",
                    "material_description": "螺栓",
                    "quantity": 2,
                    "unit_price": 10,
                },
                {
                    "item_category": "office",
                    "product_name": "标签纸",
                    "specification": "A4",
                    "quantity": 1,
                    "unit_price": 5,
                },
            ],
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["category"] == "urgent"


@pytest.mark.anyio
async def test_create_urgent_purchase_request_api_maps_missing_item_category_to_400(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def create(_db: Any, _payload: Any) -> Any:
        raise ValueError("第1条明细缺少申请类型")

    monkeypatch.setattr(procurement_api, "create_purchase_request", create)
    response = await authenticated_client.post(
        "/api/v1/procurement/purchase-requests",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-urgent"},
        json={
            "category": "urgent",
            "request_department": "采购部",
            "request_date": "2026-08-12",
            "items": [
                {
                    "material_code": "HW-001",
                    "material_description": "螺栓",
                    "quantity": 2,
                    "unit_price": 10,
                }
            ],
        },
    )

    assert response.status_code == 400
    assert response.json()["message"] == "第1条明细缺少申请类型"


@pytest.mark.anyio
async def test_create_urgent_purchase_request_api_uses_test_database(
    authenticated_client: AsyncClient,
) -> None:
    response = await authenticated_client.post(
        "/api/v1/procurement/purchase-requests",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-urgent"},
        json={
            "category": "urgent",
            "request_department": "接口测试部",
            "request_date": "2026-08-12",
            "attachment_note": "测试附件说明",
            "items": [
                {
                    "item_category": "fire",
                    "material_code": "API-FIRE-001",
                    "material_description": "接口测试灭火器",
                    "quantity": 1,
                    "unit": "具",
                    "unit_price": 12.5,
                },
                {
                    "item_category": "office",
                    "product_name": "接口测试标签纸",
                    "specification": "A4",
                    "quantity": 2,
                    "unit": "包",
                    "unit_price": 3,
                },
            ],
        },
    )

    assert response.status_code == 200
    body = response.json()["data"]
    assert body["category"] == "urgent"
    assert body["attachment_note"] == "测试附件说明"
    assert [item["item_category"] for item in body["items"]] == [
        "fire",
        "office",
    ]


@pytest.mark.anyio
async def test_approve_purchase_request_api_accepts_new_approval_role(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = _response()
    expected.category = PurchaseRequestCategory.electrical
    expected.status = PurchaseRequestStatus.pending_equipment_power

    async def approve(
        _db: Any, request_id: Any, payload: PurchaseApprovalRequest
    ) -> Any:
        assert request_id
        assert payload.approval_role == PurchaseApprovalRole.equipment_power
        assert payload.approver_name == "何学斌"
        assert payload.result == PurchaseApprovalResult.approved
        return expected

    monkeypatch.setattr(procurement_api, "approve_purchase_request", approve)
    response = await authenticated_client.post(
        f"/api/v1/procurement/purchase-requests/{uuid4()}/approve",
        headers={
            "X-Dazah-Page-Key": (
                "purchasing:approval:approval-electrical:"
                "approval-electrical-equipment-power"
            )
        },
        json={
            "approval_role": "equipment_power",
            "approver_name": "何学斌",
            "opinion": "同意",
            "result": "approved",
            "expected_status_updated_at": None,
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["status"] == "pending_equipment_power"


@pytest.mark.anyio
@pytest.mark.parametrize("legacy_signature", [False, True])
async def test_purchase_request_cosign_requires_distinct_authenticated_accounts(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    fixed_purchase_clock: datetime,
    legacy_signature: bool,
) -> None:
    request = PurchaseRequest(
        category="electrical",
        request_department="会签测试部",
        request_date=fixed_purchase_clock.date(),
        status="pending_equipment_power",
        status_updated_at=None if legacy_signature else fixed_purchase_clock,
    )
    first = User(name="第一位签署人", role="admin")
    second = User(name="第一位签署人", role="admin")
    db_session.add_all([request, first, second])
    await db_session.flush()
    if legacy_signature:
        db_session.add(
            PurchaseRequestApproval(
                purchase_request_id=str(request.id),
                approval_role="equipment_power",
                result="approved",
                approver_name=first.name,
                approval_time=fixed_purchase_clock,
            )
        )
        await db_session.flush()

    actor = first
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    url = f"/api/v1/procurement/purchase-requests/{request.id}/approve"
    headers = {
        "X-Dazah-Page-Key": (
            "purchasing:approval:approval-electrical:approval-electrical-equipment-power"
        ),
    }
    expected_version = request.status_updated_at
    payload = {
        "approval_role": "equipment_power",
        "result": "approved",
        "expected_status_updated_at": expected_version.isoformat()
        if expected_version is not None
        else None,
    }

    signed = await client.post(
        url, headers=headers, json={**payload, "approver_name": "表单填写姓名"}
    )
    assert signed.status_code == 200
    assert signed.json()["data"]["status"] == "pending_equipment_power"
    assert request.status_updated_at == expected_version
    assert signed.json()["data"]["approvals"][-1]["approver_name"] == first.name

    first.name = "第一位签署人改名"
    duplicate = await client.post(url, headers=headers, json=payload)
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == {
        "error_code": "PROCUREMENT_APPROVAL_ALREADY_SIGNED",
    }
    assert request.status == "pending_equipment_power"

    actor = second
    completed = await client.post(url, headers=headers, json=payload)
    assert completed.status_code == 200
    assert completed.json()["data"]["status"] == "pending_department_head"
    assert request.status_updated_at != expected_version
    approvals = await PurchaseRequestRepository(db_session).list_approvals(request.id)
    expected_ids = [None] if legacy_signature else []
    assert [approval.created_by for approval in approvals] == [
        *expected_ids,
        first.id,
        second.id,
    ]
    assert approvals[-2].approver_name == approvals[-1].approver_name == second.name
    assert all(
        earlier.approval_time < later.approval_time
        for earlier, later in pairwise(approvals)
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("decision", "result"), [("approve", "approved"), ("reject", "rejected")]
)
async def test_approval_from_previous_submission_is_rejected(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    fixed_purchase_clock: datetime,
    decision: str,
    result: str,
) -> None:
    actor = User(name="采购审批测试人", role="admin")
    db_session.add(actor)
    await db_session.flush()
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    collection = "/api/v1/procurement/purchase-requests"
    request_page = {"X-Dazah-Page-Key": "purchasing:request:request-office"}
    approval_page = {
        "X-Dazah-Page-Key": (
            "purchasing:approval:approval-office:approval-office-department-head"
        ),
    }
    created = await client.post(
        collection,
        headers=request_page,
        json={
            "category": "office",
            "request_department": "采购审批测试部",
            "request_date": fixed_purchase_clock.date().isoformat(),
            "attachment_note": "旧版附件",
            "items": [{"product_name": "资料夹", "quantity": 1, "unit_price": 2}],
        },
    )
    assert created.status_code == 200
    url = f'{collection}/{created.json()["data"]["id"]}'

    first_submit = await client.post(f"{url}/submit", headers=request_page)
    assert first_submit.status_code == 200
    first_record = first_submit.json()["data"]
    assert first_record["status"] == "pending_department_head"
    review = {
        "approval_role": "department_head",
        "opinion": "需要修改附件",
        "expected_status_updated_at": first_record["status_updated_at"],
    }
    rejected = await client.post(
        f"{url}/reject", headers=approval_page, json={**review, "result": "rejected"}
    )
    assert rejected.status_code == 200
    edited = await client.put(
        url, headers=request_page, json={"attachment_note": "新版附件"}
    )
    assert edited.status_code == 200
    resubmitted = await client.post(f"{url}/submit", headers=request_page)
    assert resubmitted.status_code == 200
    second_record = resubmitted.json()["data"]
    assert second_record["status"] == first_record["status"]
    assert second_record["attachment_note"] == "新版附件"

    stale = await client.post(
        f"{url}/{decision}", headers=approval_page, json={**review, "result": result}
    )
    assert stale.status_code == 409
    assert stale.json()["detail"] == {"error_code": "PROCUREMENT_APPROVAL_STALE"}
    assert second_record["status_updated_at"] != first_record["status_updated_at"]

    missing = await client.post(
        f"{url}/{decision}",
        headers=approval_page,
        json={"approval_role": "department_head", "result": result},
    )
    assert missing.status_code == 422
    latest = await client.get(url, headers=approval_page)
    assert latest.status_code == 200
    assert latest.json()["data"] == second_record

    fresh = await client.post(
        f"{url}/{decision}",
        headers=approval_page,
        json={
            **review,
            "result": result,
            "expected_status_updated_at": second_record["status_updated_at"],
        },
    )
    assert fresh.status_code == 200
    updated = fresh.json()["data"]
    assert updated["status"] != second_record["status"]
    assert [entry["result"] for entry in updated["approvals"]] == ["rejected", result]


@pytest.mark.anyio
async def test_concurrent_purchase_request_cosign_by_one_account_saves_one_signature(
    mirror_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    request_id = uuid4()
    actor = User(id=uuid4(), name="并发会签测试人", role="admin")
    payload = PurchaseApprovalRequest(
        approval_role=PurchaseApprovalRole.equipment_power,
        result=PurchaseApprovalResult.approved,
        expected_status_updated_at=None,
    )
    ready: asyncio.Future[int] = asyncio.get_running_loop().create_future()

    async def retry_review() -> PurchaseRequestResponse:
        async with mirror_session_factory.begin() as session:
            pid = await session.scalar(text("SELECT pg_backend_pid()"))
            assert pid is not None
            ready.set_result(pid)
            return await procurement_service.approve_purchase_request(
                session, request_id, payload
            )

    async with mirror_session_factory.begin() as seed:
        seed.add_all(
            [
                actor,
                PurchaseRequest(
                    id=request_id,
                    category="electrical",
                    request_department="会签并发测试部",
                    request_date=date(2026, 8, 12),
                    status="pending_equipment_power",
                ),
            ]
        )
    token = current_page_actor.set(actor)
    try:
        async with mirror_session_factory() as session:
            await procurement_service.approve_purchase_request(
                session, request_id, payload
            )
            retry = asyncio.create_task(retry_review())
            try:
                pid = await asyncio.wait_for(ready, timeout=5)
                async with asyncio.timeout(10):
                    while not retry.done():
                        blocked = await session.scalar(
                            text(
                                "SELECT pg_backend_pid() = ANY(pg_blocking_pids(:pid))"
                            ),
                            {"pid": pid},
                        )
                        if blocked:
                            break
                        await asyncio.sleep(0.02)
                assert not retry.done()
                await session.commit()
                with pytest.raises(ProcurementOperationError) as error:
                    await asyncio.wait_for(retry, timeout=5)
                assert error.value.code is ProcurementErrorCode.APPROVAL_ALREADY_SIGNED
            finally:
                if not retry.done():
                    retry.cancel()
                    await asyncio.gather(retry, return_exceptions=True)

        async with mirror_session_factory() as verify:
            record = await verify.get(PurchaseRequest, request_id)
            assert record is not None
            assert record.status == "pending_equipment_power"
            entries = await PurchaseRequestRepository(verify).list_approvals(request_id)
            assert [entry.created_by for entry in entries] == [actor.id]
    finally:
        current_page_actor.reset(token)
        async with mirror_session_factory.begin() as cleanup:
            await cleanup.execute(
                delete(PurchaseRequestApproval).where(
                    PurchaseRequestApproval.purchase_request_id == str(request_id),
                )
            )
            await cleanup.execute(
                delete(PurchaseRequest).where(PurchaseRequest.id == request_id)
            )
            await cleanup.execute(delete(User).where(User.id == actor.id))


@pytest.mark.anyio
async def test_approve_purchase_request_api_returns_409_for_invalid_workflow_step(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def approve(_db: Any, _request_id: Any, _payload: Any) -> Any:
        raise procurement_api.ProcurementOperationError(
            409, "该采购类型不包含此审批步骤"
        )

    monkeypatch.setattr(procurement_api, "approve_purchase_request", approve)
    response = await authenticated_client.post(
        f"/api/v1/procurement/purchase-requests/{uuid4()}/approve",
        headers={
            "X-Dazah-Page-Key": (
                "purchasing:approval:approval-urgent:"
                "approval-urgent-general-manager"
            )
        },
        json={
            "approval_role": "general_manager",
            "approver_name": "总经理",
            "opinion": "同意",
            "result": "approved",
            "expected_status_updated_at": None,
        },
    )

    assert response.status_code == 409
    assert response.json()["message"] == "该采购类型不包含此审批步骤"


@pytest.mark.anyio
async def test_import_purchase_requests_api_accepts_table_file(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.procurement.schemas import (
        PurchaseRequestImportResult,
        PurchaseRequestImportSummary,
    )

    async def import_table(_db: Any, _file_bytes: Any, *, file_name: Any) -> Any:
        assert file_name == "采购申请.xlsx"
        return PurchaseRequestImportResult(
            file_name=file_name,
            total_sheets=2,
            imported_requests=[
                PurchaseRequestImportSummary(
                    request_id=uuid4(),
                    sheet_name="五金材料",
                    category=PurchaseRequestCategory.hardware,
                    category_label="五金材料",
                    request_department="102一车间",
                    request_date=date(2026, 8, 14),
                    items_count=2,
                )
            ],
            failed_rows=[],
        )

    monkeypatch.setattr(
        procurement_api,
        "import_purchase_request_table_file",
        import_table,
    )
    response = await authenticated_client.post(
        "/api/v1/procurement/purchase-requests/import",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-hardware"},
        files={
            "file": (
                "采购申请.xlsx",
                b"xlsx-bytes",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["data"]["total_sheets"] == 2
    assert body["data"]["imported_requests"][0]["category"] == "hardware"
    assert body["data"]["imported_requests"][0]["items_count"] == 2
    assert body["data"]["failed_rows"] == []


@pytest.mark.anyio
async def test_import_purchase_requests_api_rejects_unsupported_extension(
    authenticated_client: AsyncClient,
) -> None:
    response = await authenticated_client.post(
        "/api/v1/procurement/purchase-requests/import",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-hardware"},
        files={"file": ("采购申请.docx", b"docx-bytes", "application/octet-stream")},
    )

    assert response.status_code == 415
    assert "请上传 xlsx、xls 或 csv 文件" in response.json()["message"]


@pytest.mark.anyio
async def test_import_purchase_requests_api_maps_service_error_to_400(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def import_table(_db: Any, _file_bytes: Any, *, file_name: Any) -> Any:
        raise ValueError("上传文件为空")

    monkeypatch.setattr(
        procurement_api,
        "import_purchase_request_table_file",
        import_table,
    )
    response = await authenticated_client.post(
        "/api/v1/procurement/purchase-requests/import",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-hardware"},
        files={"file": ("采购申请.xlsx", b"", "application/octet-stream")},
    )

    assert response.status_code == 400
    assert response.json()["message"] == "上传文件为空"


@pytest.mark.anyio
@pytest.mark.parametrize("category", ["hardware", "office", "urgent", None])
async def test_order_export_keeps_business_strings_as_literal_cells(
    authenticated_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    category: str | None,
) -> None:
    request = PurchaseRequest(
        category=category or "hardware",
        request_department="导出文本测试",
        request_date=date(2098, 11, 12),
        status="approved",
    )
    db_session.add(request)
    await db_session.flush()
    item = PurchaseRequestItem(
        purchase_request_id=str(request.id),
        sequence=1,
        item_category="hardware",
        product_name="=商品文本",
        specification="#N/A",
        material_code="=物料编码",
        material_description="#N/A",
        rule_model="000123",
        purpose="+用途",
        material="-材质",
        brand="@品牌",
        quantity=Decimal("2.0000"),
        unit="=计量单位",
        unit_price=Decimal("1.0050"),
        total_amount=Decimal("2.01"),
        remarks="=备注原文\n第二行",
    )
    db_session.add(item)
    await db_session.flush()
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    params: dict[str, str | int] = {"year": 2098, "month": 11}
    if category is not None:
        params["category"] = category
    response = await authenticated_client.get(
        "/api/v1/procurement/purchase-orders/export",
        headers={"X-Dazah-Page-Key": "purchasing:order"},
        params=params,
    )
    assert response.status_code == 200

    if category == "office":
        expected = {
            "B6": item.product_name,
            "C6": item.specification,
            "D6": item.purpose,
            "E6": item.material,
            "F6": item.brand,
            "H6": item.unit,
            "K6": item.remarks,
        }
        amount_column = "J"
    elif category == "urgent":
        expected = {
            "C6": item.material_code,
            "D6": item.material_description,
            "E6": item.rule_model,
            "F6": item.purpose,
            "G6": item.material,
            "H6": item.brand,
            "J6": item.unit,
            "M6": item.remarks,
        }
        amount_column = "L"
    else:
        expected = {
            "B6": item.material_code,
            "C6": item.material_description,
            "D6": item.rule_model,
            "E6": item.purpose,
            "F6": item.material,
            "G6": item.brand,
            "I6": item.unit,
            "L6": item.remarks,
        }
        amount_column = "K"

    for data_only in (False, True):
        with BytesIO(response.content) as file:
            workbook = load_workbook(file, data_only=data_only)
            try:
                sheet = workbook.worksheets[0]
                assert workbook.sheetnames == ["Sheet1"]
                assert {
                    address: (sheet[address].data_type, sheet[address].value)
                    for address in expected
                } == {address: ("s", value) for address, value in expected.items()}
                assert sheet[f"{amount_column}6"].data_type == "n"
                assert sheet[f"{amount_column}6"].value == 2.01
                if not data_only:
                    assert {
                        cell.coordinate
                        for row in sheet.iter_rows()
                        for cell in row
                        if cell.data_type == "f"
                    } == {f"{amount_column}7", f"{amount_column}8"}
            finally:
                workbook.close()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("department", "remarks", "storage"),
    [
        ("导出边界测试", "中" * 32767, None),
        ("导出边界测试", "中" * 32767 + "=尾", "原文"),
        ("导出边界测试", "🙂" * 16384, "原文"),
        ("导出边界测试", "第一行\n" * 254, "原文"),
        ("部门\x01名称", "原文\x01\uffff\\u0001_x0001_\r\n", "JSON 字符串"),
        ("导出边界测试", "字面文本 _x005f_x0020_", "JSON 字符串"),
        ("导出边界测试", "第一行\r\n第二行", "JSON 字符串"),
    ],
    ids=[
        "exact-limit",
        "long-text",
        "emoji",
        "line-feeds",
        "xml-controls",
        "ooxml-escape",
        "carriage-return",
    ],
)
async def test_order_export_preserves_text_at_excel_limits(
    authenticated_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    department: str,
    remarks: str,
    storage: str | None,
) -> None:
    request = PurchaseRequest(
        category="hardware",
        request_department=department,
        request_date=date(2098, 10, 12),
        status="approved",
    )
    db_session.add(request)
    await db_session.flush()
    db_session.add(
        PurchaseRequestItem(
            purchase_request_id=str(request.id),
            sequence=1,
            item_category="hardware",
            product_name="文本边界产品",
            quantity=Decimal("1"),
            unit="个",
            unit_price=Decimal("2.01"),
            total_amount=Decimal("2.01"),
            remarks=remarks,
        )
    )
    await db_session.flush()
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    response = await authenticated_client.get(
        "/api/v1/procurement/purchase-orders/export",
        headers={"X-Dazah-Page-Key": "purchasing:order"},
        params={"year": 2098, "month": 10, "category": "hardware"},
    )
    assert response.status_code == 200

    workbook = load_workbook(BytesIO(response.content))
    try:
        sheet = workbook["Sheet1"]
        assert sheet["K6"].value == 2.01
        assert sheet["K7"].data_type == sheet["K8"].data_type == "f"
        if storage is None:
            assert workbook.sheetnames == ["Sheet1"]
            assert sheet["L6"].value == remarks
            return

        assert workbook.sheetnames == ["Sheet1", "原文附表"]
        original = workbook["原文附表"]
        expected = {"L6": ("备注", storage, remarks)}
        if "\x01" in department:
            expected["A4"] = ("申购部门", "JSON 字符串", department)
        else:
            assert sheet["A4"].value == f"申购部门：{department}"
        original_rows = list(original.iter_rows(min_row=2))
        assert {row[0].value for row in original_rows} == set(expected)

        for address, (field, encoding, value) in expected.items():
            rows = [row for row in original_rows if row[0].value == address]
            link = sheet[address].hyperlink
            first_row = rows[0][0].row
            assert link is not None and link.target is None
            assert link.location == f"'原文附表'!A{first_row}"
            assert sheet[address].value.endswith(f"见原文附表第 {first_row} 行")
            chunks = []
            for part, row in enumerate(rows, start=1):
                assert tuple(cell.value for cell in row[1:4]) == (field, part, encoding)
                chunk = row[4].value
                assert isinstance(chunk, str) and row[4].data_type == "s"
                assert len(chunk.encode("utf-16-le")) // 2 <= 32767
                assert chunk.count("\n") <= 253
                chunks.append(chunk)
            saved = "".join(chunks)
            assert (json.loads(saved) if encoding == "JSON 字符串" else saved) == value
    finally:
        workbook.close()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("unit_price", "amount", "subtotal", "grand_total", "detail_is_text"),
    [
        (
            "99999999999999.9999",
            "9999999999999999.99",
            "10000000000000000.01",
            "10000000000000000.04",
            True,
        ),
        (
            "99999999999.9999",
            "9999999999999.99",
            "10000000000000.01",
            "10000000000000.04",
            False,
        ),
    ],
)
async def test_order_export_keeps_exact_amounts_when_excel_cannot_sum_them(
    authenticated_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    unit_price: str,
    amount: str,
    subtotal: str,
    grand_total: str,
    detail_is_text: bool,
) -> None:
    first, second = [
        PurchaseRequest(
            category="office",
            request_department=department,
            request_date=date(2098, 10, 12),
            status="approved",
        )
        for department in ("A-精度测试", "B-精度测试")
    ]
    db_session.add_all([first, second])
    await db_session.flush()
    db_session.add_all(
        PurchaseRequestItem(
            sequence=index,
            purchase_request_id=str(request.id),
            product_name=f"精度测试明细{index}",
            quantity=Decimal(quantity),
            unit_price=Decimal(price),
            total_amount=Decimal(total),
        )
        for index, request, quantity, price, total in (
            (1, first, "100", unit_price, amount),
            (2, first, "200", "0.0001", "0.02"),
            (1, second, "300", "0.0001", "0.03"),
        )
    )
    await db_session.flush()
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    response = await authenticated_client.get(
        "/api/v1/procurement/purchase-orders/export",
        headers={"X-Dazah-Page-Key": "purchasing:order"},
        params={"year": 2098, "month": 10, "category": "office"},
    )
    assert response.status_code == 200
    with BytesIO(response.content) as file:
        workbook = load_workbook(file, data_only=True)
        try:
            sheet = workbook.worksheets[0]
            assert Decimal(str(sheet["I6"].value)) == Decimal(unit_price)
            assert Decimal(str(sheet["J6"].value)) == Decimal(amount)
            expected_type = "s" if detail_is_text else "n"
            assert sheet["I6"].data_type == sheet["J6"].data_type == expected_type
            assert sheet["I7"].value == 0.0001
            assert sheet["I7"].number_format == "0.00##"
            assert sheet["J7"].value == 0.02
            assert sheet["J8"].value == subtotal
            assert sheet["J12"].value == 0.03
            assert sheet["J13"].value == grand_total
            assert sheet["J13"].comment is not None
            assert sheet.column_dimensions["J"].width >= len(grand_total)
        finally:
            workbook.close()


@pytest.mark.anyio
async def test_monthly_purchase_order_pages_match_scoped_export_with_ties(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    suffix = uuid4().hex
    first_department = Department(name=f"B-{suffix}", feishu_department_id=uuid4().hex)
    second_department = Department(name=f"a-{suffix}", feishu_department_id=uuid4().hex)
    db_session.add_all([first_department, second_department])
    first_request_id, second_request_id = sorted((uuid4(), uuid4()))
    early_item_id, late_item_id = sorted((uuid4(), uuid4()))
    tied_date = date(2098, 9, 12)
    first = PurchaseRequest(
        id=first_request_id,
        category="office",
        request_department=first_department.name,
        request_date=tied_date,
        status="approved",
    )
    second = PurchaseRequest(
        id=second_request_id,
        category="office",
        request_department=first_department.name,
        request_date=tied_date,
        status="approved",
    )
    earlier = PurchaseRequest(
        category="office",
        request_department=second_department.name,
        request_date=date(2098, 9, 1),
        status="approved",
    )
    draft = PurchaseRequest(
        category="office",
        request_department=first_department.name,
        request_date=tied_date,
        status="draft",
    )
    outside_scope = PurchaseRequest(
        category="office",
        request_department=f"未授权-{suffix}",
        request_date=tied_date,
        status="approved",
    )
    outside_month = PurchaseRequest(
        category="office",
        request_department=first_department.name,
        request_date=date(2098, 10, 1),
        status="approved",
    )
    db_session.add_all([second, first, earlier, draft, outside_scope, outside_month])
    await db_session.flush()

    item_specs = [
        (second, 1, uuid4(), "第二申请第一项", False),
        (first, 1, late_item_id, "第一申请历史重复序号", False),
        (first, 2, uuid4(), "第一申请第二项", False),
        (first, 1, early_item_id, "第一申请第一项", False),
        (earlier, 1, uuid4(), "下一部门较早申请", False),
        (first, 3, uuid4(), "已删除明细", True),
        (draft, 1, uuid4(), "未通过申请", False),
        (outside_scope, 1, uuid4(), "不可见部门", False),
        (outside_month, 1, uuid4(), "下月申请", False),
    ]
    db_session.add_all(
        PurchaseRequestItem(
            id=item_id,
            purchase_request_id=str(request.id),
            sequence=sequence,
            product_name=name,
            quantity=Decimal("2.0000"),
            unit_price=Decimal("1.2500"),
            total_amount=Decimal("2.50"),
            is_deleted=deleted,
        )
        for request, sequence, item_id, name, deleted in item_specs
    )
    await db_session.flush()
    key = "purchasing:order"
    grant = EffectivePageGrantOut(
        page_key=key,
        module_code="procurement",
        permissions=["access", "query", "operate"],
        sensitive_actions=[],
        data_scope=PageDataScopeInput(
            scope_type="departments",
            department_ids=[
                first_department.feishu_department_id,
                second_department.feishu_department_id,
            ],
        ),
        source="user",
    )
    actor = SimpleNamespace(role="user", status="active", id=uuid4())
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    path = "/api/v1/procurement/purchase-orders"
    headers = {"X-Dazah-Page-Key": key}
    filters = {"category": "office", "year": 2098, "month": 9}
    denied = await client.get(f"{path}/export", headers=headers, params=filters)
    assert denied.status_code == 403
    grant.sensitive_actions = ["sensitive_export"]

    paged: dict[int, list[tuple[str, str]]] = {}
    for page_size in (1, 2):
        entries = []
        for page in range(1, (5 + page_size - 1) // page_size + 1):
            response = await client.get(
                path,
                headers=headers,
                params={**filters, "page": page, "page_size": page_size},
            )
            assert response.status_code == 200
            body = response.json()
            assert body["meta"]["total"] == 5
            entries.extend(
                (row["item_id"], row["product_name"]) for row in body["data"]
            )
        paged[page_size] = entries

    connection = await db_session.connection()
    order_queries: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        if "procurement.purchase_request_items" in statement:
            order_queries.append(statement)

    event.listen(connection.sync_connection, "before_cursor_execute", capture)
    try:
        exported = await client.get(f"{path}/export", headers=headers, params=filters)
    finally:
        event.remove(connection.sync_connection, "before_cursor_execute", capture)
    assert exported.status_code == 200
    assert "application/vnd.openxmlformats" in exported.headers["content-type"]
    with BytesIO(exported.content) as file:
        workbook = load_workbook(file)
        try:
            rows = list(workbook.worksheets[0].values)
        finally:
            workbook.close()
    names = [row[1] for row in rows if isinstance(row[0], int)]
    subtotals = [row[9] for row in rows if row[0] in ("合计", "总计")]
    expected = [
        (str(item_specs[index][2]), item_specs[index][3])
        for index in (3, 1, 2, 0, 4)
    ]
    assert (paged[1], paged[2], names) == (
        expected,
        expected,
        [name for _, name in expected],
    )
    assert subtotals == [
        "=SUMPRODUCT(ROUND(IF(ISNUMBER(J6:J9),J6:J9,0)*100,0))/100",
        "=SUMPRODUCT(ROUND(IF(ISNUMBER(J13:J13),J13:J13,0)*100,0))/100",
        '=SUMPRODUCT(--(A4:A14="合计"),ROUND(IF(ISNUMBER(J4:J14),J4:J14,0)*100,0))/100',
    ]
    assert len(order_queries) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("view", ["requests", "pending", "completed", "rejected"])
async def test_purchase_list_reads_a_scoped_page_with_constant_statements(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    view: str,
) -> None:
    prefix = f"采购分页-{uuid4()}"
    department = Department(name=prefix, feishu_department_id=uuid4().hex)
    db_session.add(department)
    now = datetime(2026, 8, 12, tzinfo=UTC)
    requests = [
        PurchaseRequest(
            category=category,
            request_department=owner,
            request_date=now.date(),
            status="pending_hardware_warehouse",
            created_at=now + timedelta(minutes=3 if index == 4 else index),
            is_deleted=deleted,
        )
        for index, (category, owner, deleted) in enumerate(
            [("hardware", prefix, False)] * 8
            + [
                ("hardware", f"{prefix}-范围外", False),
                ("electrical", prefix, False),
                ("hardware", prefix, True),
            ]
        )
    ]
    db_session.add_all(requests)
    await db_session.flush()
    for request in requests:
        for sequence in (2, 1, 3):
            db_session.add(
                PurchaseRequestItem(
                    purchase_request_id=str(request.id),
                    sequence=sequence,
                    item_category="fire" if sequence == 2 else "",
                    product_name=f"{request.id}-{sequence}",
                    quantity=Decimal("12345678901234.1234"),
                    unit_price=Decimal("0.0001"),
                    total_amount=Decimal("1234567890.12"),
                    is_deleted=sequence == 3,
                )
            )
        for index, result in [(2, "rejected"), (1, "approved"), (3, "approved")]:
            db_session.add(
                PurchaseRequestApproval(
                    purchase_request_id=str(request.id),
                    approval_role="hardware_warehouse",
                    result=result,
                    approver_name=f"{request.id}-{index}",
                    approval_time=request.created_at + timedelta(seconds=index),
                    is_deleted=index == 3,
                )
            )
    await db_session.flush()

    key = (
        "purchasing:request:request-hardware"
        if view == "requests"
        else (
            "purchasing:approval:approval-hardware:"
            "approval-hardware-hardware-warehouse"
        )
    )
    grant = EffectivePageGrantOut(
        page_key=key,
        module_code="procurement",
        permissions=["access", "query"],
        sensitive_actions=[],
        data_scope=PageDataScopeInput(
            scope_type="departments", department_ids=[department.feishu_department_id]
        ),
        source="user",
    )
    actor = SimpleNamespace(role="user", status="active", id=uuid4())
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    path = "/api/v1/procurement/purchase-requests"
    headers = {"X-Dazah-Page-Key": key}
    params = {"keyword": prefix}
    if view != "requests":
        params.update(approval_role="hardware_warehouse", approval_view=view)

    connection = await db_session.connection()
    statements: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().startswith(("SELECT", "WITH")):
            if "procurement.purchase_request" in statement:
                statements.append("purchase")
            elif "identity.departments" in statement:
                statements.append("scope")

    counts: list[tuple[int, int]] = []
    visible = sorted(
        requests[:8], key=lambda request: (request.created_at, request.id), reverse=True
    )
    event.listen(connection.sync_connection, "before_cursor_execute", capture)
    try:
        for page, page_size, expected in (
            (1, 1, visible[:1]),
            (2, 3, visible[3:6]),
            (4, 3, []),
        ):
            statements.clear()
            response = await client.get(
                path,
                headers=headers,
                params={**params, "page": page, "page_size": page_size},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["meta"]["total"] == 8
            assert [row["id"] for row in data["data"]] == [
                str(row.id) for row in expected
            ]
            for row in data["data"]:
                assert row["request_department"] == prefix
                assert [item["item_category"] for item in row["items"]] == [
                    "hardware",
                    "fire",
                ]
                assert [item["product_name"] for item in row["items"]] == [
                    f'{row["id"]}-1',
                    f'{row["id"]}-2',
                ]
                assert Decimal(row["items"][0]["quantity"]) == Decimal(
                    "12345678901234.1234"
                )
                assert [approval["result"] for approval in row["approvals"]] == [
                    "approved",
                    "rejected",
                ]
            counts.append((statements.count("purchase"), statements.count("scope")))
    finally:
        event.remove(connection.sync_connection, "before_cursor_execute", capture)

    assert counts == [(4, 1), (4, 1), (2, 1)]


@pytest.mark.anyio
async def test_purchase_page_children_recheck_request_ownership(
    db_session: AsyncSession,
) -> None:
    requests = [
        PurchaseRequest(
            category="hardware",
            request_department="分页归属测试",
            request_date=date(2026, 8, 12),
        )
        for _ in range(4)
    ]
    db_session.add_all(requests)
    await db_session.flush()
    for request in requests:
        db_session.add_all(
            [
                PurchaseRequestItem(
                    purchase_request_id=str(request.id),
                    sequence=1,
                    product_name="测试物料",
                    quantity=1,
                    unit_price=1,
                    total_amount=1,
                ),
                PurchaseRequestApproval(
                    purchase_request_id=str(request.id),
                    approval_role="hardware_warehouse",
                    result="approved",
                    approver_name="测试审批人",
                    approval_time=datetime(2026, 8, 12, tzinfo=UTC),
                ),
            ]
        )
    await db_session.flush()

    # Keep the parent objects as originally selected by the page.
    for request, changed in zip(
        requests[:3],
        [
            {"category": "fire"},
            {"request_department": "其他部门"},
            {"is_deleted": True},
        ],
        strict=True,
    ):
        await db_session.execute(
            update(PurchaseRequest)
            .where(PurchaseRequest.id == request.id)
            .values(**changed)
            .execution_options(synchronize_session=False)
        )
    items, approvals = await PurchaseRequestRepository(db_session).list_page_children(
        requests
    )

    assert set(items) == set(approvals) == {str(requests[3].id)}


@pytest.mark.anyio
async def test_import_reports_unauthorized_sheets_without_disclosing_duplicate(
    authenticated_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    department = Department(
        name=f"测试五金-{uuid4()}", feishu_department_id=uuid4().hex
    )
    db_session.add(department)
    other = f"范围外部门-{uuid4()}"
    imported_sheet = "已有导入"
    moved_sheet = "申请已移出授权范围"
    content = _build_xlsx(
        [
            ("授权明细", [HARDWARE_HEADERS, _hardware_row(department=department.name)]),
            (imported_sheet, [HARDWARE_HEADERS, _hardware_row(department=other)]),
            ("未导入的明细", [HARDWARE_HEADERS, _hardware_row(department=other)]),
            (
                moved_sheet,
                [HARDWARE_HEADERS, _hardware_row(department=department.name)],
            ),
        ]
    )
    db_session.add_all(
        [
            PurchaseRequest(
                category="hardware",
                request_department=other,
                request_date=date(2026, 8, 14),
                import_duplicate_key=sha256(content + f"|{sheet}".encode()).hexdigest(),
            )
            for sheet in (imported_sheet, moved_sheet)
        ]
    )
    await db_session.flush()
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    monkeypatch.setitem(
        app.dependency_overrides,
        get_current_user,
        lambda: SimpleNamespace(role="user", status="active", id=uuid4()),
    )
    path = "/api/v1/procurement/purchase-requests/import"
    key = "purchasing:request:request-hardware"
    binding = api_binding_for_route("POST", path)
    assert binding is not None
    grant = EffectivePageGrantOut(
        page_key=key,
        module_code="procurement",
        permissions=["access", "query", "operate"],
        sensitive_actions=(
            [binding.sensitive_action] if binding.sensitive_action else []
        ),
        data_scope=PageDataScopeInput(
            scope_type="departments", department_ids=[department.feishu_department_id]
        ),
        source="user",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    files = {"file": ("五金申购.xlsx", content)}
    headers = {"X-Dazah-Page-Key": key}
    response = await authenticated_client.post(path, files=files, headers=headers)
    assert response.status_code == 200
    result = response.json()["data"]
    assert [row["sheet_name"] for row in result["imported_requests"]] == ["授权明细"]
    hidden = result["failed_rows"]
    assert [row["sheet_name"] for row in hidden] == [
        imported_sheet,
        "未导入的明细",
        moved_sheet,
    ]
    assert hidden[0]["message"] == hidden[1]["message"] == hidden[2]["message"]
    assert "已导入过" not in hidden[0]["message"]
    records = await db_session.scalars(
        select(PurchaseRequest.request_department).where(
            PurchaseRequest.request_department.in_([department.name, other])
        )
    )
    assert sorted(records.all()) == sorted([department.name, other, other])

    # 已存在的历史重复记录也应安全返回一次查重结果。
    department_name = department.name
    db_session.add(
        PurchaseRequest(
            category="hardware",
            request_department=department_name,
            request_date=date(2026, 8, 14),
            import_duplicate_key=sha256(content + "|授权明细".encode()).hexdigest(),
        )
    )
    await db_session.flush()
    retried = await authenticated_client.post(path, files=files, headers=headers)
    assert retried.status_code == 200
    assert "已导入过" in retried.json()["data"]["failed_rows"][0]["message"]


@pytest.mark.anyio
async def test_import_rolls_back_request_and_items_for_a_failed_sheet(
    authenticated_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failed_department = f"测试失败-{uuid4()}"
    valid_department = f"测试成功-{uuid4()}"
    content = _build_xlsx(
        [
            ("应回滚", [HARDWARE_HEADERS, _hardware_row(department=failed_department)]),
            ("应导入", [HARDWARE_HEADERS, _hardware_row(department=valid_department)]),
        ]
    )
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    create_purchase_request = procurement_service.create_purchase_request
    failed_request_ids = []

    async def create_then_fail(db, data, **kwargs):
        created = await create_purchase_request(db, data, **kwargs)
        if data.request_department == failed_department:
            failed_request_ids.append(str(created.id))
            raise ValueError("测试在写入后校验失败")
        return created

    monkeypatch.setattr(
        procurement_service, "create_purchase_request", create_then_fail
    )
    response = await authenticated_client.post(
        "/api/v1/procurement/purchase-requests/import",
        files={"file": ("申请.xlsx", content)},
    )
    assert response.status_code == 200
    result = response.json()["data"]
    assert [row["sheet_name"] for row in result["imported_requests"]] == ["应导入"]
    assert [row["sheet_name"] for row in result["failed_rows"]] == ["应回滚"]
    assert failed_request_ids
    records = await db_session.scalars(
        select(PurchaseRequest).where(
            PurchaseRequest.request_department.in_(
                [failed_department, valid_department]
            )
        )
    )
    assert [record.request_department for record in records] == [valid_department]
    orphan = await db_session.scalar(
        select(PurchaseRequestItem.id).where(
            PurchaseRequestItem.purchase_request_id.in_(failed_request_ids)
        )
    )
    assert orphan is None


@pytest.mark.anyio
async def test_import_reports_numeric_errors_by_source_row_and_keeps_valid_sheets(
    authenticated_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    headers = [*HARDWARE_HEADERS, "预估总价"]
    precision_row = _hardware_row(quantity="1.23454", unit_price="999.99999")
    price_overflow = _hardware_row(unit_price="99999999999999.99995")
    line_overflow = _hardware_row(quantity="99999999", unit_price="200000000")
    large_line = _hardware_row(quantity="50000000", unit_price="100000000")
    content = _build_xlsx(
        [
            ("合法精度", [headers, [*precision_row, "1,234.500"]]),
            (
                "非有限数量",
                [HARDWARE_HEADERS, _hardware_row(quantity="NaN"), _hardware_row()],
            ),
            ("千分位错误", [HARDWARE_HEADERS, _hardware_row(quantity="1,2")]),
            ("单价越界", [HARDWARE_HEADERS, price_overflow]),
            ("明细金额越界", [HARDWARE_HEADERS, line_overflow]),
            ("申请总额越界", [HARDWARE_HEADERS, large_line, large_line]),
            ("总价无效", [headers, [*_hardware_row(unit_price=""), "Infinity"]]),
        ]
    )
    response = await authenticated_client.post(
        "/api/v1/procurement/purchase-requests/import",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-hardware"},
        files={"file": ("五金申购.xlsx", content)},
    )

    assert response.status_code == 200
    result = response.json()["data"]
    (summary,) = result["imported_requests"]
    assert summary["sheet_name"] == "合法精度"
    failures = {
        row["sheet_name"]: (row["row"], row["message"]) for row in result["failed_rows"]
    }
    assert failures == {
        "非有限数量": (2, "数量无效"),
        "千分位错误": (2, "数量无效"),
        "单价越界": (2, "单价超出允许范围"),
        "明细金额越界": (2, "明细金额超出允许范围"),
        "申请总额越界": (3, "采购申请总额超出允许范围"),
        "总价无效": (2, "预估总价无效"),
    }
    request = await db_session.get(PurchaseRequest, UUID(summary["request_id"]))
    assert request is not None
    assert request.total_amount == Decimal("1234.50")
    item = await db_session.scalar(
        select(PurchaseRequestItem).where(
            PurchaseRequestItem.purchase_request_id == summary["request_id"]
        )
    )
    assert item is not None
    assert item.quantity == Decimal("1.2345")
    assert item.unit_price == Decimal("1000.0000")
    assert item.total_amount == Decimal("1234.50")


@pytest.mark.anyio
async def test_manual_purchase_calculates_with_persisted_precision_before_submission(
    authenticated_client: AsyncClient,
) -> None:
    path = "/api/v1/procurement/purchase-requests"
    page = {"X-Dazah-Page-Key": "purchasing:request:request-hardware"}
    item = {
        "material_code": "PRECISION-01",
        "material_description": "测试配件",
        "quantity": "1.23454",
        "unit_price": "999.99999",
    }
    response = await authenticated_client.post(
        path,
        headers=page,
        json={
            "category": "hardware",
            "request_department": "精度回归车间",
            "request_date": "2026-08-14",
            "items": [item],
        },
    )

    assert response.status_code == 200
    created = response.json()["data"]
    assert Decimal(created["total_amount"]) == Decimal("1234.50")
    assert Decimal(created["items"][0]["quantity"]) == Decimal("1.2345")
    assert Decimal(created["items"][0]["unit_price"]) == Decimal("1000")
    request_path = f"{path}/{created['id']}"
    updated = await authenticated_client.put(
        request_path,
        headers=page,
        json={"items": [item | {"quantity": "2.34564"}]},
    )
    assert updated.status_code == 200
    assert Decimal(updated.json()["data"]["total_amount"]) == Decimal("2345.60")
    submit = await authenticated_client.post(f"{request_path}/submit", headers=page)
    assert submit.status_code == 200


@pytest.mark.anyio
async def test_delete_purchase_request_api_deletes_draft(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request_id = uuid4()

    async def delete_request(_db: Any, delete_id: Any) -> Any:
        assert delete_id == request_id
        return True

    monkeypatch.setattr(procurement_api, "delete_purchase_request", delete_request)
    response = await authenticated_client.delete(
        f"/api/v1/procurement/purchase-requests/{request_id}",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-fire"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["message"] == "采购申请已删除"
    assert body["data"]["success_count"] == 1
    assert body["data"]["fail_count"] == 0


@pytest.mark.anyio
async def test_delete_purchase_request_api_maps_status_error_to_400(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def delete_request(_db: Any, _delete_id: Any) -> Any:
        raise ValueError("仅草稿状态的采购申请可以删除")

    monkeypatch.setattr(procurement_api, "delete_purchase_request", delete_request)
    response = await authenticated_client.delete(
        f"/api/v1/procurement/purchase-requests/{uuid4()}",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-fire"},
    )

    assert response.status_code == 400
    assert response.json()["message"] == "仅草稿状态的采购申请可以删除"


@pytest.mark.anyio
async def test_submit_purchase_request_api_maps_total_amount_error_to_400(
    authenticated_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def submit(_db: Any, _request_id: Any) -> Any:
        raise procurement_api.ProcurementOperationError(
            422,
            "第1条明细总额（0.00）与数量×单价（50.00）不一致，请修改后重新提交",
            procurement_api.ProcurementErrorCode.AMOUNT_MISMATCH,
        )

    monkeypatch.setattr(procurement_api, "submit_purchase_request", submit)
    response = await authenticated_client.post(
        f"/api/v1/procurement/purchase-requests/{uuid4()}/submit",
        headers={"X-Dazah-Page-Key": "purchasing:request:request-fire"},
    )

    assert response.status_code == 422
    assert "总额（0.00）与数量×单价（50.00）不一致" in response.json()["message"]
