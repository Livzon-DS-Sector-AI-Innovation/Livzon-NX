from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.exceptions import ForbiddenException
from app.modules.safety.reporting import api, directory, service
from app.modules.safety.reporting.repository import ReportingRepository
from app.modules.safety.reporting.schemas import HazardFlowConfig, HazardWorkshop
from app.platform.identity import public_api, rbac
from app.platform.identity.data_scope import DepartmentScope
from app.platform.identity.public_api import BoundEmployee, FeishuDirectoryEntry

BASE = "/api/v1/safety/hazard-reporting"
DIRECTORY = BASE + "/directory"
SYNC = DIRECTORY + "/sync"
BOUND = BoundEmployee(uuid4(), "核查人", "一车间", "E1")
NEW = BoundEmployee(uuid4(), "负责人", "一车间", "E2")
ENTRIES = [
    FeishuDirectoryEntry("user1", "union1", BOUND.name, BOUND.department, "E1"),
    FeishuDirectoryEntry("user2", "union2", NEW.name, NEW.department, "E2"),
    FeishuDirectoryEntry("user3", "union3", "冲突账号", "二车间", "E3"),
]


@pytest.fixture
async def env(monkeypatch):
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1/safety")
    db = AsyncMock(spec=AsyncSession)
    actor = SimpleNamespace(id=uuid4(), role="admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: actor
    flow = HazardFlowConfig.model_validate(
        HazardFlowConfig.empty().model_dump()
        | {"version": 3, "apps": [{"app_id": "cli_report", "name": "隐患上报"}]}
    )
    remote = [
        directory.DirectoryPerson(
            e.user_id, e.union_id, e.name, e.department, e.employee_no
        )
        for e in ENTRIES
    ]
    state = SimpleNamespace(
        actor=actor,
        db=db,
        flow=flow,
        ordinary=AsyncMock(return_value=False),
        scope=AsyncMock(return_value=DepartmentScope(is_all=True)),
        resolve=AsyncMock(return_value=SimpleNamespace(app_id=flow.apps[0].app_id)),
        load=AsyncMock(return_value=remote),
        match=AsyncMock(return_value=([BOUND], [ENTRIES[1]])),
        create=AsyncMock(return_value=1),
        local=AsyncMock(return_value=[BOUND, NEW]),
        save=AsyncMock(),
        publish=AsyncMock(return_value=flow),
    )
    monkeypatch.setattr(rbac, "is_ordinary_admin", state.ordinary)
    monkeypatch.setattr(ReportingRepository, "config", AsyncMock(return_value=flow))
    monkeypatch.setattr(ReportingRepository, "publish", state.publish)
    monkeypatch.setattr(service, "save_apps", state.save)
    monkeypatch.setattr(service, "ledger_department_scope", state.scope)
    monkeypatch.setattr(service, "resolve_app", state.resolve)
    monkeypatch.setattr(service, "bound_employee_options", state.local)
    monkeypatch.setattr(directory, "load_directory", state.load)
    monkeypatch.setattr(public_api, "match_directory_employees", state.match)
    monkeypatch.setattr(public_api, "import_directory_employees", state.create)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        state.client = c
        yield state


async def test_single_direct_user_can_be_selected_but_cannot_be_imported(env):
    env.load.return_value = [
        directory.DirectoryPerson(
            "user1", "union1", BOUND.name, "", "", preview_only=True
        )
    ]
    env.match.return_value = ([BOUND], [])
    preview = (await env.client.get(DIRECTORY)).json()["data"]
    assert len(preview["people"]) == 1 and not preview["can_import"]
    env.match.return_value = ([], [ENTRIES[0]])
    preview = (await env.client.get(DIRECTORY)).json()["data"]
    assert preview["importable"] == 0 and preview["people"] == []
    result = await env.client.post(SYNC, json={"revision": preview["revision"]})
    assert result.status_code == 403
    env.create.assert_not_awaited()


async def test_preview_only_shows_matched_people_without_mutations(env):
    response = await env.client.get(DIRECTORY)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["visible"] == 3 and data["importable"] == 1
    assert data["can_import"] is True and len(data["revision"]) == 64
    assert [p["id"] for p in data["people"]] == [str(BOUND.id)]
    assert all(e.union_id not in response.text for e in ENTRIES)
    assert NEW.name not in response.text and ENTRIES[2].name not in response.text
    env.load.assert_awaited_once_with(env.resolve.return_value)
    env.match.assert_awaited_once_with(env.db, ENTRIES)
    env.local.assert_not_awaited()
    env.create.assert_not_awaited()
    env.db.add.assert_not_called()
    env.db.flush.assert_not_awaited()
    env.db.commit.assert_not_awaited()


async def test_system_admin_confirms_only_missing_people_and_audits_counts(env):
    preview = (await env.client.get(DIRECTORY)).json()["data"]
    env.match.side_effect = [([BOUND], [ENTRIES[1]]), ([BOUND, NEW], [])]
    response = await env.client.post(SYNC, json={"revision": preview["revision"]})
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["importable"] == 0 and data["revision"] != preview["revision"]
    assert {p["id"] for p in data["people"]} == {str(BOUND.id), str(NEW.id)}
    env.create.assert_awaited_once_with(env.db, [ENTRIES[1]], env.actor.id)
    env.db.add.assert_called_once()
    log = env.db.add.call_args.args[0]
    assert log.user_id == env.actor.id and log.path == SYNC
    assert log.action == "sync_hazard_reporting_directory"
    assert log.extra == {"version": env.flow.version, "visible": 3, "created": 1}
    env.db.flush.assert_awaited_once()
    env.db.commit.assert_not_awaited()
    env.publish.assert_not_awaited()


@pytest.mark.parametrize("role", ["user", "admin"])
async def test_non_system_admin_can_only_preview_even_with_fresh_revision(env, role):
    env.actor.role = role
    env.ordinary.return_value = True
    preview = (await env.client.get(DIRECTORY)).json()["data"]
    assert preview["can_import"] is False
    response = await env.client.post(SYNC, json={"revision": preview["revision"]})
    assert response.status_code == 403
    env.load.assert_awaited_once()
    env.create.assert_not_awaited()
    env.db.add.assert_not_called()


async def test_department_limited_admin_cannot_preview_or_sync(env):
    env.scope.return_value = DepartmentScope(is_all=False)
    assert (await env.client.get(DIRECTORY)).status_code == 403
    response = await env.client.post(SYNC, json={"revision": "a" * 64})
    assert response.status_code == 403
    env.load.assert_not_awaited()
    env.create.assert_not_awaited()


async def test_service_rejects_missing_actor_or_privilege_before_loading_contacts(env):
    reporting = service.ReportingService(env.db)
    for allowed, actor in [(True, None), (False, env.actor.id)]:
        with pytest.raises(ForbiddenException):
            await reporting.directory(
                can_import=allowed, actor=actor, revision="a" * 64
            )
    env.load.assert_not_awaited()
    env.create.assert_not_awaited()


@pytest.mark.parametrize("change", ["bot", "scope", "candidate", "bound"])
async def test_expired_preview_does_not_import_even_if_counts_match(env, change):
    preview = (await env.client.get(DIRECTORY)).json()["data"]
    if change == "bot":
        env.resolve.return_value = SimpleNamespace(app_id="cli_replaced")
    elif change == "scope":
        env.load.return_value = env.load.return_value[:2] + [
            directory.DirectoryPerson("user4", "union4", "新成员", "一车间", "E4")
        ]
    elif change == "candidate":
        env.match.return_value = ([BOUND], [ENTRIES[2]])
    else:
        env.match.return_value = ([NEW], [ENTRIES[1]])
    response = await env.client.post(SYNC, json={"revision": preview["revision"]})
    assert response.status_code == 409
    env.create.assert_not_awaited()
    env.db.add.assert_not_called()


async def test_no_bot_and_forged_request_fail_closed(env):
    env.resolve.return_value = None
    assert (await env.client.get(DIRECTORY)).status_code == 409
    response = await env.client.post(
        SYNC, json={"revision": "b" * 64, "user_id": "unverified"}
    )
    assert response.status_code == 422
    env.load.assert_not_awaited()
    env.local.assert_not_awaited()
    env.create.assert_not_awaited()


async def test_concurrent_change_does_not_report_partial_success(env):
    preview = (await env.client.get(DIRECTORY)).json()["data"]
    env.create.return_value = 0
    response = await env.client.post(SYNC, json={"revision": preview["revision"]})
    assert response.status_code == 409
    env.db.add.assert_not_called()
    env.db.commit.assert_not_awaited()


@pytest.mark.parametrize("mode", ["测试", "正式"])
async def test_activation_rejects_local_employee_outside_bot_scope(env, mode):
    uid = str(BOUND.id)
    payload = env.flow.model_dump(mode="json") | {
        "mode": mode,
        "testers": [uid],
        "workshops": [{"name": "一车间", "checkers": [uid], "leaders": [str(NEW.id)]}],
        "general": [uid],
        "major": [uid],
        "exceptions": [uid],
        "alerts": [uid],
    }
    response = await env.client.put(BASE + "/config", json=payload)
    assert response.status_code == 422
    env.load.assert_awaited_once()
    env.local.assert_not_awaited()
    env.save.assert_not_awaited()
    env.publish.assert_not_awaited()
    env.create.assert_not_awaited()


async def test_first_time_binding_cannot_enable_flow_before_directory_check(env):
    payload = env.flow.model_dump(mode="json") | {
        "mode": "测试",
        "testers": [str(BOUND.id)],
        "workshops": [{"name": "一车间", "checkers": [], "leaders": []}],
        "app_secret": uuid4().hex,
    }
    env.flow.apps = []
    response = await env.client.put(BASE + "/config", json=payload)
    assert response.status_code == 422
    env.local.assert_not_awaited()
    env.save.assert_not_awaited()
    env.publish.assert_not_awaited()


async def test_activation_allows_confirmed_people_without_auto_import(env):
    uid = str(BOUND.id)
    payload = env.flow.model_dump(mode="json") | {
        "mode": "测试",
        "testers": [uid],
        "workshops": [{"name": "一车间", "checkers": [uid], "leaders": [uid]}],
    }
    env.publish.return_value = HazardFlowConfig.model_validate(payload)
    response = await env.client.put(BASE + "/config", json=payload)
    assert response.status_code == 200
    env.load.assert_awaited_once()
    env.publish.assert_awaited_once()
    env.create.assert_not_awaited()


async def test_emergency_stop_can_keep_existing_people_without_contact_lookup(env):
    env.flow.mode = "测试"
    env.flow.testers = [BOUND.id]
    env.flow.workshops = [HazardWorkshop(name="一车间", checkers=[], leaders=[])]
    payload = env.flow.model_dump(mode="json") | {"mode": "停用"}
    env.publish.return_value = HazardFlowConfig.model_validate(payload)
    response = await env.client.put(BASE + "/config", json=payload)
    assert response.status_code == 200
    env.load.assert_not_awaited()
    env.publish.assert_awaited_once()
    assert env.publish.await_args.args[0].mode == "停用"
