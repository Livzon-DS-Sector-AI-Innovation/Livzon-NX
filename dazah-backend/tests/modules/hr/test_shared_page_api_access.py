from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import AppException
from app.main import app_exception_handler
from app.modules.hr import api, contract_settings_api
from app.modules.hr.models import TrainingLedger, TrainingSession
from app.modules.hr.recruitment_service import OnboardingService
from app.modules.hr.schemas import TrainingLedgerResponse, TrainingSessionOut
from app.platform.identity import deps, page_policy, rbac
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput
from app.shared import config_reader


@pytest.fixture
def hr_app(monkeypatch):
    app = FastAPI(exception_handlers={AppException: app_exception_handler})
    app.include_router(
        api.router,
        prefix="/api/v1/hr",
        dependencies=[Depends(deps.require_module_view("hr"))],
    )
    db = AsyncMock(spec=AsyncSession)
    db.execute.return_value = MagicMock()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[deps.get_current_user] = lambda: SimpleNamespace(
        id=uuid4(), role="user"
    )
    app.dependency_overrides[deps.get_settings] = lambda: SimpleNamespace(
        effective_module_access_mode="all"
    )
    monkeypatch.setattr(
        page_policy,
        "_api_catalog_provider",
        lambda: page_policy.collect_http_route_catalog(app.routes),
    )
    grants = AsyncMock()
    monkeypatch.setattr(PagePermissionService, "effective_grants", grants)
    scope = AsyncMock(return_value={"QA"})
    monkeypatch.setattr(api, "_resolve_visible_scope", scope)
    return app, db, grants, scope


def allow(grants, page, *, operate=True, actions=()):
    grants.return_value = [
        EffectivePageGrantOut(
            page_key=page_policy.page_key_for_route(page),
            module_code="hr",
            permissions=["access", "query", "operate"]
            if operate
            else ["access", "query"],
            sensitive_actions=list(actions),
            data_scope=PageDataScopeInput(
                scope_type="departments", department_ids=["qa-dept"]
            ),
            source="user",
        )
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("documents", "linked", "actions", "expected"),
    [
        (False, True, (), 200),
        (False, False, (), 404),
        (True, True, ("sensitive_export",), 200),
        (True, False, ("sensitive_export",), 404),
        (True, True, (), 403),
    ],
)
async def test_ledger_opens_only_authorized_session_materials(
    hr_app, monkeypatch, documents, linked, actions, expected
):
    app, db, grants, _ = hr_app
    page = "/hr/training/ledger"
    allow(grants, page, operate=documents, actions=actions)
    session_id = uuid4()
    ledger_lookup = AsyncMock(return_value=([object()] if linked else [], int(linked)))
    monkeypatch.setattr(api.TrainingLedgerService, "list_records", ledger_lookup)
    db.get.return_value = TrainingSession(id=session_id, department="QA")
    db.execute.return_value.scalars.return_value.all.return_value = []
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            f"/api/v1/hr/training-sessions/{session_id}"
            + ("/documents" if documents else ""),
            headers={"X-Dazah-Page-Path": page},
        )

    assert response.status_code == expected
    if expected == 403:
        ledger_lookup.assert_not_awaited()
    else:
        ledger_lookup.assert_awaited_once_with(
            session_id=session_id, page_size=1, dept_alias_set={"QA"}
        )
    if expected != 200:
        db.get.assert_not_awaited()
        db.execute.assert_not_awaited()
    elif documents:
        assert response.json()["data"] == []
    else:
        assert (
            TrainingSessionOut.model_validate(response.json()["data"]).id == session_id
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("department", "child_exists", "payload", "expected"),
    [
        ("QA", True, {"second_level_status": "done"}, 200),
        ("QA", False, {"second_level_status": "done"}, 409),
        ("QC", True, {"second_level_status": "done"}, 403),
        ("QA", True, {"second_level_status": "done", "training_subject": "其他"}, 403),
    ],
)
async def test_sign_in_only_completes_a_recorded_second_level_training(
    hr_app, department, child_exists, payload, expected
):
    app, db, grants, _ = hr_app
    page = "/hr/training/sign-in"
    allow(grants, page)
    record = TrainingLedger(
        id=uuid4(),
        session_id=uuid4(),
        ledger_department=department,
        second_level_status="pending",
        source_type="notification",
        is_presented=True,
    )
    db.scalar.return_value = uuid4() if child_exists else None
    service = api.TrainingLedgerService(db)
    service.repo.get_by_id = AsyncMock(return_value=record)
    service.repo.update = AsyncMock()
    app.dependency_overrides[api.get_training_ledger_service] = lambda: service

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.put(
            f"/api/v1/hr/training-ledgers/{record.id}",
            headers={"X-Dazah-Page-Path": page},
            json=payload,
        )

    assert response.status_code == expected
    if expected == 200:
        updated = TrainingLedgerResponse.model_validate(response.json()["data"])
        assert updated.id == record.id and updated.second_level_status == "done"
        service.repo.update.assert_awaited_once_with(record)
        query_parameters = db.scalar.call_args.args[0].compile().params
        assert record.session_id in query_parameters.values()
        assert department in query_parameters.values()
    else:
        service.repo.update.assert_not_awaited()
        assert record.second_level_status == "pending"
        if expected == 403:
            db.scalar.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("department", "expected"), [("QA", 200), ("QC", 403)])
async def test_ledger_starts_second_level_only_from_an_authorized_copy(
    hr_app, monkeypatch, department, expected
):
    app, db, grants, _ = hr_app
    page = "/hr/training/ledger"
    allow(grants, page)
    ledger_id, parent_id = uuid4(), uuid4()
    record = TrainingLedger(
        id=ledger_id, session_id=parent_id, ledger_department=department
    )
    monkeypatch.setattr(
        api.TrainingLedgerService, "get_record", AsyncMock(return_value=record)
    )
    db.get.return_value = TrainingSession(id=parent_id, topic="GMP")
    db.execute.return_value.scalars.return_value.all.return_value = []

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/hr/training-sessions/from-ledger",
            headers={"X-Dazah-Page-Path": page},
            json={"record_id": str(ledger_id)},
        )

    assert response.status_code == expected
    if expected == 200:
        assert response.json()["data"]["parent_record_id"] == str(ledger_id)
        child = db.add.call_args.args[0]
        assert child.parent_session_id == parent_id and child.training_level == "部门级"
    else:
        db.get.assert_not_awaited()
        db.add.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("department", "expected"),
    [("QA", 201), ("QC", 403), ("", 403), (["QA"], 403)],
)
async def test_recruitment_converts_only_candidates_in_department_scope(
    hr_app, department, expected
):
    app, _, grants, _ = hr_app
    page = "/hr/recruitment"
    allow(grants, page)
    repo = SimpleNamespace(
        list_candidates=AsyncMock(
            return_value=(
                [{"id": "candidate", "name": "测试员工", "department": department}],
                1,
            )
        ),
        create_onboarding=AsyncMock(return_value={"id": "onboarding"}),
    )
    service = OnboardingService.__new__(OnboardingService)
    service.repo = repo
    app.dependency_overrides[api.get_recruitment_onboarding_service] = lambda: service

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/hr/onboarding/from-interview",
            headers={"X-Dazah-Page-Path": page},
            json={"candidate_id": "candidate"},
        )

    assert response.status_code == expected
    if expected == 201:
        assert response.json()["data"]["id"] == "onboarding"
        assert repo.create_onboarding.call_args.args[0]["department"] == "QA"
    else:
        repo.create_onboarding.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("actions", "expected"), [((), 403), (("sync_config",), 200)])
async def test_feishu_page_keeps_separate_email_configuration_permission(
    hr_app, monkeypatch, actions, expected
):
    app, db, grants, _ = hr_app
    page = "/hr/settings/feishu"
    allow(grants, page, actions=actions)
    write_setting = AsyncMock()
    monkeypatch.setattr(config_reader, "set_module_setting", write_setting)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.put(
            "/api/v1/hr/email/config",
            headers={"X-Dazah-Page-Path": page},
            json={"fetch_interval_hours": 4},
        )

    assert response.status_code == expected
    if expected == 200:
        write_setting.assert_awaited_once_with(
            db, "hr", "HR_MAIL_FETCH_INTERVAL_HOURS", "4"
        )
        assert response.json()["code"] == 200
    else:
        write_setting.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("permissions", "expected"), [([], 403), (["hr:employee:read"], 200)]
)
async def test_offboarding_employee_lookup_still_requires_employee_access(
    hr_app, monkeypatch, permissions, expected
):
    app, _, grants, _ = hr_app
    page = "/hr/offboarding"
    allow(grants, page, operate=False)
    monkeypatch.setattr(
        rbac, "resolve_user_permissions", AsyncMock(return_value=permissions)
    )
    listing = AsyncMock(return_value=([], 0))
    app.dependency_overrides[api.get_employee_service] = lambda: SimpleNamespace(
        list_employees=listing
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/hr/employees", headers={"X-Dazah-Page-Path": page}
        )

    assert response.status_code == expected
    if expected == 200:
        assert response.json()["data"] == []
        assert listing.call_args.kwargs["dept_alias_set"] == {"QA"}
    else:
        listing.assert_not_awaited()


@pytest.mark.asyncio
async def test_reminder_member_lookup_does_not_trigger_global_sync(hr_app, monkeypatch):
    app, db, grants, _ = hr_app
    page = "/hr/settings/reminder/example"
    allow(grants, page, operate=False)
    db.execute.return_value.scalars.return_value.all.return_value = []
    sync = AsyncMock()
    monkeypatch.setattr(contract_settings_api, "_sync_feishu_members", sync)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/hr/hr-settings/hr-members",
            headers={"X-Dazah-Page-Path": page},
            params={"refresh": True},
        )

    assert response.status_code == 200
    assert response.json()["data"] == []
    assert ["QA"] in db.execute.call_args.args[0].compile().params.values()
    sync.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("page", "is_picker"),
    [
        ("/hr/position-transfer", True),
        ("/hr/settings/approval", True),
        ("/hr/settings/dept-scopes", True),
        ("/hr/feishu-contacts", False),
    ],
)
async def test_feishu_contact_picker_keeps_scope_and_hides_private_fields(
    hr_app, monkeypatch, page, is_picker
):
    app, db, grants, _ = hr_app
    allow(grants, page, operate=False)
    monkeypatch.setattr(
        contract_settings_api,
        "_department_display_map",
        AsyncMock(return_value=({}, {})),
    )
    member = SimpleNamespace(
        id=uuid4(),
        open_id="member-id",
        name="测试员工",
        department="QA",
        mobile="example-phone",
        email="member@example.test",
        enterprise_email="member@example.test",
        employee_no="example-id",
        job_title="检验员",
        gender=None,
        avatar_url=None,
        status="1",
        status_changed_at=None,
    )
    db.execute.return_value.scalar.return_value = 1
    db.execute.return_value.scalars.return_value.all.return_value = [member]

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/hr/hr-settings/feishu-members",
            headers={"X-Dazah-Page-Path": page},
        )

    assert response.status_code == 200
    row = response.json()["data"][0]
    assert (row["open_id"], row["name"], row["department"], row["job_title"]) == (
        member.open_id,
        member.name,
        member.department,
        member.job_title,
    )
    for field in ("mobile", "email", "enterprise_email", "employee_no"):
        assert row[field] == (None if is_picker else getattr(member, field))
    for call in db.execute.call_args_list:
        assert ["QA"] in call.args[0].compile().params.values()


@pytest.mark.asyncio
async def test_employee_form_department_list_applies_scope_to_count_and_rows(hr_app):
    app, db, grants, _ = hr_app
    page = "/hr/profile"
    allow(grants, page, operate=False)
    db.execute.return_value.scalar.return_value = 0
    db.execute.return_value.scalars.return_value.all.return_value = []

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/hr/departments", headers={"X-Dazah-Page-Path": page}
        )

    assert response.status_code == 200
    assert response.json()["data"] == [] and response.json()["meta"]["total"] == 0
    assert db.execute.await_count == 2
    for call in db.execute.call_args_list:
        assert ["QA"] in call.args[0].compile().params.values()
