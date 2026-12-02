from datetime import date
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.modules.hr.agent_tools import EmployeeRecordInput, list_offboarding
from app.modules.hr.feishu.bitable import BitableClient, feishu_table_key
from app.modules.hr.legacy_models import DepartureRecord
from app.modules.hr.models import Employee, OffboardingRecord
from app.platform.audit.models import AuditLog
from app.platform.identity.data_scope import current_page_data_scope
from app.platform.identity.models import Department, User
from app.platform.identity.schemas import PageDataScopeInput
from tests.modules.hr.test_employee_page_permissions import (
    _app,
    _grant,
    _publish_fixture,
)

PAGE_KEY = "hr:offboarding"
BASE = "/api/v1/hr"


@pytest.fixture
async def ledger(db_session, monkeypatch):
    suffix = uuid4().hex[:10]
    own_id = "leave-own-" + suffix
    own_name = "离职本部门-" + suffix
    other_name = "离职其他部门-" + suffix
    db_session.add_all([
        Department(feishu_department_id=own_id, name=own_name),
        Department(feishu_department_id="leave-other-" + suffix, name=other_name),
    ])
    actor = User(
        name="离职经办人", username="leave-" + suffix, role="user",
        status="active", auth_source="local",
    )
    employee = Employee(
        name="其他部门员工", employee_number="leave-" + suffix,
        department=own_name, sub_department=other_name, position="操作员",
        hire_date=date(2024, 1, 1), status="在职",
    )
    db_session.add_all([actor, employee])
    await db_session.flush()
    own = OffboardingRecord(
        name="本部历史台账", employee_id=employee.id, department=own_name,
        offboarding_date=date(2025, 3, 5), status="在职",
    )
    other = OffboardingRecord(
        name="其他部门台账", department=own_name, sub_department=other_name,
        offboarding_date=date(2025, 3, 5),
    )
    legacy = DepartureRecord(name="旧台账", department=other_name, position="操作员")
    db_session.add_all([own, other, legacy])
    await db_session.flush()
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    grant = _grant([own_id]).model_copy(update={"page_key": PAGE_KEY})
    _publish_fixture(monkeypatch, grant)
    async with AsyncClient(
        transport=ASGITransport(app=_app(db_session, actor, None)),
        base_url="http://test",
        headers={"X-Dazah-Page-Key": PAGE_KEY},
    ) as client:
        yield client, own, other, legacy, employee, own_name, other_name, grant


@pytest.mark.asyncio
async def test_offboarding_list_and_detail_protect_department_and_live_employee(ledger):
    client, own, other, *_ = ledger
    path = f"{BASE}/offboarding-records"
    response = await client.get(path)
    assert response.status_code == 200
    assert [(row["id"], row["employee"]) for row in response.json()["data"]] == [
        (str(own.id), None)
    ]
    detail = await client.get(f"{path}/{own.id}")
    assert detail.status_code == 200
    assert detail.json()["data"]["employee"] is None
    assert (await client.get(f"{path}/{other.id}")).status_code == 403
    query = await client.get(path, params={"keyword": own.name})
    assert [row["id"] for row in query.json()["data"]] == [str(own.id)]
    query = await client.get(path, params={"keyword": "其他部门员工"})
    assert query.json()["data"] == []


@pytest.mark.asyncio
async def test_offboarding_sync_status_is_scoped_and_excludes_queue_details(
    ledger, db_session, monkeypatch,
):
    client, own, other, *_ = ledger
    read = AsyncMock()
    monkeypatch.setattr(BitableClient, "get_record", read)
    own.feishu_record_id = "rec_owned"
    own.feishu_write_source_key = "1" * 64
    own.feishu_write_pending = True
    other.feishu_write_pending = True
    await db_session.flush()

    path = f"{BASE}/offboarding-records"
    result = await client.get(path)
    assert result.status_code == 200
    assert [(row["id"], row["feishu_sync_state"]) for row in result.json()["data"]] == [
        (str(own.id), "review_required"),
    ]
    detail = (await client.get(f"{path}/{own.id}")).json()["data"]
    assert detail["feishu_sync_reason"] == "legacy_intent"
    internal = {
        "feishu_update_fields", "feishu_update_baseline", "feishu_write_source_key",
    }
    assert not internal & detail.keys()
    assert (await client.get(f"{path}/{other.id}")).status_code == 403

    own.feishu_update_fields = {"备注": "本地更改"}
    own.feishu_update_baseline = {"备注": "1" * 64}
    own.feishu_write_issue = "field_changed"
    await db_session.flush()
    detail = (await client.get(f"{path}/{own.id}")).json()["data"]
    assert detail["feishu_sync_state"] == "review_required"
    assert detail["feishu_sync_reason"] == "field_changed"
    assert not (internal | {"feishu_write_issue"}) & detail.keys()
    read.assert_not_awaited()


@pytest.mark.asyncio
async def test_offboarding_review_cancels_only_current_owned_write(
    ledger, db_session, monkeypatch,
):
    client, own, other, *_, grant = ledger
    remote = AsyncMock()
    monkeypatch.setattr(BitableClient, "get_record", remote)
    for record in (own, other):
        record.feishu_record_id = f"rec-{record.id.hex[:10]}"
        record.feishu_write_pending = True
        record.notes = "本地保留"
    own.feishu_write_source_key = "a" * 64
    own.feishu_synced_at = date(2025, 3, 5)
    await db_session.flush()
    path = f"{BASE}/offboarding-records"
    stamp = (await client.get(f"{path}/{own.id}")).json()["data"]["updated_at"]
    payload = {"decision": "cancel", "expected_updated_at": stamp}
    grant.sensitive_actions = []
    endpoint = f"{path}/{own.id}/feishu-write-review"
    assert (await client.post(endpoint, json=payload)).status_code == 403
    grant.sensitive_actions = ["sync_config"]
    denied = await client.post(f"{path}/{other.id}/feishu-write-review", json=payload)
    assert denied.status_code == 403
    stale = await client.post(f"{path}/{own.id}/feishu-write-review", json={
        **payload, "expected_updated_at": "2020-01-01T00:00:00Z",
    })
    assert stale.status_code == 409
    assert own.feishu_write_pending
    done = await client.post(f"{path}/{own.id}/feishu-write-review", json=payload)
    assert done.status_code == 200, done.text
    assert done.json()["data"]["feishu_sync_state"] == "linked"
    assert own.notes == "本地保留" and not own.feishu_write_pending
    assert other.feishu_write_pending
    repeated = await client.post(f"{path}/{own.id}/feishu-write-review", json=payload)
    assert repeated.status_code == 409
    audit = await db_session.scalar(
        select(AuditLog).where(AuditLog.resource_id == own.id)
    )
    assert audit is not None and audit.user_id is not None
    assert audit.extra == {"decision": "cancel", "reason": "legacy_intent"}
    remote.assert_not_awaited()


@pytest.mark.asyncio
async def test_offboarding_review_confirms_only_exact_remote_values(
    ledger, db_session, monkeypatch,
):
    from app.modules.hr.service import OffboardingRecordService

    client, own, *_ = ledger
    bitable = BitableClient(app_token="fixture-app")
    own.feishu_record_id = "rec_review"
    own.feishu_write_source_key = feishu_table_key("fixture-app", "tbl_review")
    own.feishu_write_pending = True
    own.feishu_update_fields = {"备注": "本地更改", "联系电话": None}
    own.feishu_write_issue = "field_changed"
    await db_session.flush()
    monkeypatch.setattr(
        OffboardingRecordService, "_get_offboarding_bitable",
        AsyncMock(return_value=(bitable, "tbl_other")),
    )
    reads = AsyncMock(return_value={
        "record_id": "rec_review", "fields": {"备注": "飞书更改"},
    })
    writes = AsyncMock()
    monkeypatch.setattr(BitableClient, "get_record", reads)
    monkeypatch.setattr(BitableClient, "update_record", writes)
    path = f"{BASE}/offboarding-records/{own.id}"
    status = (await client.get(path)).json()["data"]
    assert status["feishu_can_confirm_write"] is True
    payload = {
        "decision": "confirm_applied", "expected_updated_at": status["updated_at"],
    }
    endpoint = f"{path}/feishu-write-review"
    assert (await client.post(endpoint, json=payload)).status_code == 409
    reads.assert_not_awaited()
    monkeypatch.setattr(
        OffboardingRecordService, "_get_offboarding_bitable",
        AsyncMock(return_value=(bitable, "tbl_review")),
    )
    other = ledger[2]
    other.feishu_record_id = own.feishu_record_id
    await db_session.flush()
    overlapping = await client.post(endpoint, json=payload)
    assert overlapping.status_code == 409
    reads.assert_not_awaited()
    other.feishu_record_id = None
    await db_session.flush()
    mismatch = await client.post(endpoint, json=payload)
    assert mismatch.status_code == 409
    assert own.feishu_write_pending
    reads.return_value["fields"]["备注"] = [{"type": "text", "text": "本地更改"}]
    confirmed = await client.post(endpoint, json=payload)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["data"]["feishu_sync_state"] == "synced"
    assert not own.feishu_write_pending and own.feishu_update_fields is None
    writes.assert_not_awaited()


@pytest.mark.asyncio
async def test_registered_offboarding_tool_obeys_same_scope_and_projection(
    ledger, db_session,
):
    _, own, _, _, _, _, _, grant = ledger
    context = SimpleNamespace(
        db=db_session, user=SimpleNamespace(id=uuid4(), role="user")
    )
    scope = current_page_data_scope.set(grant.data_scope.model_dump())
    try:
        result = await list_offboarding(context, EmployeeRecordInput())
    finally:
        current_page_data_scope.reset(scope)
    assert result["meta"]["total"] == 1
    assert result["data"][0]["id"] == str(own.id)
    assert result["data"][0]["employee"] is None


@pytest.mark.asyncio
async def test_offboarding_write_checks_stored_and_proposed_owners(ledger, db_session):
    client, own, other, _, employee, own_name, other_name, _ = ledger
    path = f"{BASE}/offboarding-records"
    for method, key, data in [
        ("put", str(other.id), {"notes": "不能更新"}),
        ("delete", str(other.id), None),
        ("put", str(own.id), {"sub_department": other_name}),
        ("put", str(own.id), {"department": None}),
        ("put", str(own.id), {"status": "离职"}),
        ("post", "", {
            "employee_id": str(employee.id), "department": own_name,
            "offboarding_date": "2025-03-05", "status": "离职",
        }),
    ]:
        response = await client.request(
            method, f"{path}/{key}" if key else path, json=data,
        )
        assert response.status_code == 403, response.text
    assert employee.status == "在职" and not employee.is_deleted
    assert own.sub_department is None and other.notes is None and not other.is_deleted
    notes = await client.put(f"{path}/{own.id}", json={"notes": "本部门历史记录"})
    assert notes.status_code == 200
    assert notes.json()["data"]["employee"] is None

    authorized = Employee(
        name="本部员工", employee_number=f"own-{uuid4().hex[:12]}",
        department=own_name, position="操作员", hire_date=date(2024, 1, 1),
        status="在职",
    )
    db_session.add(authorized)
    await db_session.flush()
    created = await client.post(path, json={
        "employee_id": str(authorized.id),
        "offboarding_date": "2025-03-05",
        "sub_department": other_name,
    })
    assert created.status_code == 201
    created_path = f"{path}/{created.json()['data']['id']}"
    detail = await client.get(created_path)
    assert detail.json()["data"]["department"] == own_name
    assert detail.json()["data"]["sub_department"] is None
    assert detail.json()["data"]["employee"]["id"] == str(authorized.id)
    relink = await client.put(created_path, json={"employee_id": str(employee.id)})
    assert relink.status_code == 403
    departed = await client.put(created_path, json={"status": "离职"})
    assert departed.status_code == 200
    assert authorized.is_deleted and authorized.status == "离职"


@pytest.mark.asyncio
async def test_offboarding_certificate_uses_authorized_snapshot(ledger, monkeypatch):
    client, own, other, *_ = ledger
    generator = Mock(return_value=BytesIO(b"certificate"))
    monkeypatch.setattr(
        "app.modules.hr.offboarding_document_generator.generate_termination_notice",
        generator,
    )
    monkeypatch.setattr("app.core.storage.is_enabled", lambda: False)
    path = f"{BASE}/offboarding-records"
    denied = await client.post(f"{path}/{other.id}/certificate")
    assert denied.status_code == 403
    generator.assert_not_called()
    allowed = await client.post(f"{path}/{own.id}/certificate")
    assert allowed.status_code == 200, allowed.text
    assert generator.call_args.args[0]["name"] == own.name


@pytest.mark.asyncio
async def test_legacy_departure_alias_obeys_owner_on_detail_and_write(ledger):
    client, _, _, legacy, _, own_name, _, _ = ledger
    path = f"{BASE}/departure-records/{legacy.id}"
    for method, data in [
        ("GET", None), ("PUT", {"department": own_name}), ("DELETE", None),
    ]:
        response = await client.request(method, path, json=data)
        assert response.status_code == 403


@pytest.mark.asyncio
async def test_departure_global_operations_require_full_scope(ledger, monkeypatch):
    client, _, _, legacy, _, own_name, other_name, grant = ledger
    search = AsyncMock()
    monkeypatch.setattr(BitableClient, "search_records", search)
    for table in ("departure-records", "offboarding-records"):
        response = await client.post(f"{BASE}/{table}/sync-from-feishu")
        assert response.status_code == 403
    denied = await client.get(f"{BASE}/departure-records/sync-status")
    assert denied.status_code == 403
    search.assert_not_awaited()

    grant.data_scope = PageDataScopeInput(scope_type="all")
    path = f"{BASE}/departure-records/{legacy.id}"
    response = await client.get(path)
    assert response.status_code == 200
    assert response.json()["data"]["department"] == other_name
    response = await client.put(path, json={"department": own_name})
    assert response.status_code == 200
    assert response.json()["data"]["department"] == own_name
    response = await client.get(f"{BASE}/departure-records/sync-status")
    assert response.status_code == 200
