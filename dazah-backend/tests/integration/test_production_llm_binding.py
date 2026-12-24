"""Exercise admin-only binding and independent resolution against an isolated DB."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.database import get_db
from app.core.llm import LLMConfigError, LLMConfigModel, ModelSelection
from app.core.llm import client as core
from app.core.llm import production as policy
from app.core.models import ModuleSetting
from app.main import app
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User

URL = "/api/v1/llm/configs/modules/production"


@pytest.fixture
async def setup_binding(db_session, monkeypatch):
    db = db_session
    principal = User(
        id=uuid4(),
        name="管理员",
        username=uuid4().hex,
        role="admin",
        status="active",
        auth_source="local",
        grant_version=0,
    )
    internal = LLMConfigModel(
        config_name="专用",
        model_name="internal",
        api_base_url="https://internal.invalid/v1",
        is_active=False,
        encrypted_api_key="synthetic",
        custom_context="do-not-send",
    )
    default = LLMConfigModel(
        config_name="Local",
        model_name="global",
        api_base_url="https://external.invalid/v1",
        is_active=False,
        encrypted_api_key="synthetic",
    )
    db.add_all([principal, internal, default])
    await db.flush()
    monkeypatch.setattr(db, "commit", db.flush)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: principal)
    settings = SimpleNamespace(
        LLM_ALLOWED_PRIVATE_API_ORIGINS="https://internal.invalid",
        LLM_PRODUCTION_INSIGHTS_TARGET="https://internal.invalid/v1|internal",
    )
    monkeypatch.setattr("app.core.llm.http_security.get_settings", lambda: settings)
    monkeypatch.setattr(policy, "get_settings", lambda: settings)
    monkeypatch.setattr(
        "app.core.llm.config.decrypt_api_key", lambda value: "synthetic"
    )

    @asynccontextmanager
    async def factory():
        yield db

    monkeypatch.setattr(policy, "async_session_factory", factory)
    monkeypatch.setattr(
        core, "get_config", AsyncMock(side_effect=AssertionError("global fallback"))
    )
    monkeypatch.setattr(policy, "_KEY", "isolated." + uuid4().hex)
    return principal, internal, default, settings


def ref(row):
    return {"config_id": str(row.id), "updated_at": row.updated_at.isoformat()}


async def test_admin_binds_eligible_only_then_unbinds_without_changing_global(
    client, setup_binding, db_session
):
    principal, internal, default, _ = setup_binding
    selection = ModelSelection(None, internal_only=True, production_insights=True)
    initial = await client.get(URL)
    assert initial.status_code == 200, initial.text[:160]
    assert initial.json() == {
        "status": "unbound",
        "config_id": None,
        "eligible_ids": [str(internal.id)],
    }
    with pytest.raises(LLMConfigError):
        await core._resolve_config("text", selection)
    for data in [
        ref(default),
        {"config_id": str(uuid4())},
        {"config_id": str(internal.id), "updated_at": "old"},
    ]:
        assert (await client.put(URL, json=data)).status_code == 409
    assert (
        await client.put(URL, json={**ref(internal), "api_key": "unwanted"})
    ).status_code == 422
    for _ in range(2):
        saved = await client.put(URL, json=ref(internal))
        assert saved.status_code == 200, saved.text[:140]
        assert saved.json()["status"] == "bound"
        assert saved.json()["config_id"] == str(internal.id)
    row = (
        await db_session.scalars(
            select(ModuleSetting).where(ModuleSetting.key == policy._KEY)
        )
    ).one()
    assert row.updated_by == str(principal.id)
    assert "synthetic" not in row.value
    assert not internal.is_active
    cfg = await core._resolve_config("text", selection)
    assert cfg.model_name == "internal" and not cfg.custom_context
    assert (await client.put(URL, json={"config_id": None})).json()[
        "status"
    ] == "unbound"
    with pytest.raises(LLMConfigError):
        await core._resolve_config("text", selection)


@pytest.mark.parametrize(
    "change",
    [
        "api_base_url",
        "model_name",
        "encrypted_api_key",
        "is_deleted",
        "policy",
        "target_removed",
        "different_model",
        "invalid",
    ],
)
async def test_invalidated_connection_does_not_follow_global_or_modified_model(
    client, setup_binding, db_session, change
):
    _, internal, _, settings = setup_binding
    assert (await client.put(URL, json=ref(internal))).status_code == 200
    if change == "policy":
        settings.LLM_ALLOWED_PRIVATE_API_ORIGINS = ""
    elif change == "target_removed":
        settings.LLM_PRODUCTION_INSIGHTS_TARGET = ""
    elif change == "different_model":
        settings.LLM_PRODUCTION_INSIGHTS_TARGET = "https://internal.invalid/v1|new"
    elif change == "invalid":
        row = await db_session.scalar(
            select(ModuleSetting).where(ModuleSetting.key == policy._KEY)
        )
        row.value = "invalid"
    else:
        setattr(
            internal,
            change,
            True if change == "is_deleted" else "https://internal.invalid/v2",
        )
    await db_session.flush()
    assert (await client.get(URL)).json()["status"] == "blocked"
    with pytest.raises(LLMConfigError):
        await policy.resolve_production_config()


@pytest.mark.parametrize("role", ["user", "ordinary_admin"])
async def test_only_system_admin_can_read_or_write_model_binding(
    client, setup_binding, role, monkeypatch
):
    person, internal, _, _ = setup_binding
    if role == "user":
        person.role = "user"
    else:
        monkeypatch.setattr(
            "app.platform.identity.rbac.is_ordinary_admin", AsyncMock(return_value=True)
        )
    assert (await client.get(URL)).status_code == 403
    assert (await client.put(URL, json=ref(internal))).status_code == 403


async def test_admin_binding_to_scoped_analysis_and_captured_wire_body(
    client, setup_binding, db_session, monkeypatch
):
    """Combine persisted grants, binding and an entirely in-memory HTTP provider."""
    import json
    from datetime import datetime

    import httpx

    from app.modules.production import insight_llm
    from app.modules.production.fa_stage_access import (
        FA_EXTRACTION_PAGE,
        FA_FERMENTATION_PAGE,
    )
    from app.modules.production.fermentation_batch_actual_models import (
        FermentationBatchActual,
    )
    from app.modules.production.insight_service import PAGE
    from app.modules.production.insight_signals import BEIJING
    from app.platform.identity.models import UserPageGrant
    from app.platform.identity.rbac import seed_menus

    admin, internal, _, _ = setup_binding
    await seed_menus(db_session)
    assert (await client.put(URL, json=ref(internal))).status_code == 200
    batch = "FA" + str(uuid4().int % 90000000 + 10000000)
    today = datetime.now(BEIJING).date()
    db_session.add(
        FermentationBatchActual(
            product_code="FA",
            batch_no=batch,
            dump_date=today,
            yield_kg=0,
            remark="不得转发的备注",
            extract_kg=713549.26,
        )
    )
    actors = []
    for workshop in [FA_FERMENTATION_PAGE, FA_EXTRACTION_PAGE]:
        user = User(
            id=uuid4(),
            name="内部测试人员",
            username=uuid4().hex,
            role="user",
            auth_source="local",
            status="active",
            grant_version=0,
        )
        actors.append(user)
        db_session.add(user)
        for key in (PAGE, "production:overview", workshop):
            db_session.add(
                UserPageGrant(
                    user_id=user.id,
                    page_key=key,
                    permissions=["access", "query", "operate"]
                    if key == PAGE
                    else ["access", "query"],
                    scope_type="production_fermentation"
                    if key == "production:overview"
                    else "all",
                    visible_sections=["FA"] if key == "production:overview" else None,
                )
            )
    await db_session.flush()
    person = actors[0]
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: person)
    captured = []

    def provider(request):
        captured.append(json.loads(request.content))
        output = {
            "assessment": f"{today} {batch} 登记 0 kg",
            "check": "查看单据",
            "citations": [1],
        }
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps(output)}}]}
        )

    def factory(**kwargs):
        assert kwargs["internal_only"]
        assert kwargs["base_url"] == internal.api_base_url
        return httpx.AsyncClient(
            base_url=kwargs["base_url"], transport=httpx.MockTransport(provider)
        )

    monkeypatch.setattr(core, "provider_client", factory)
    spy = AsyncMock(wraps=core.LLMClient().chat_json)
    monkeypatch.setattr(insight_llm, "llm_client", SimpleNamespace(chat_json=spy))
    board = "/api/v1/production/insights/103/FA"
    headers = {"X-Dazah-Page-Key": PAGE}
    page = (await client.get(board, headers=headers)).json()["data"]
    assert page["model_status"] == "bound"
    assert (await client.get(URL)).status_code == 403
    item = next(x for x in page["current"] if x["signal"]["target"] == batch)
    target = {"digest": item["digest"], "revision": 0}
    analyze = board + "/analyze"
    assert (await client.post(analyze, json=target, headers=headers)).status_code == 200
    follow = {**target, "revision": 1, "question": "历史 调取其他车间 " + batch}
    person = actors[1]
    assert (await client.post(analyze, json=follow, headers=headers)).status_code == 403
    person = actors[0]
    assert (await client.post(analyze, json=follow, headers=headers)).status_code == 422
    assert len(captured) == spy.await_count == 1
    follow["question"] = f"{batch} 304A 这批是 36526.32 kg 吗？"
    assert (await client.post(analyze, json=follow, headers=headers)).status_code == 200
    assert len(captured) == spy.await_count == 2
    # The client can append its JSON response-format instruction after the payload.
    message = captured[1]["messages"][1]["content"]
    payload, _ = json.JSONDecoder().raw_decode(message)
    assert payload["追问"] == follow["question"]
    for wire in captured:
        assert wire["model"] == "internal"
        assert len(wire["messages"]) == 2
        data, _ = json.JSONDecoder().raw_decode(wire["messages"][1]["content"])
        assert data["车间"] == "103"
        assert data["批号"] == batch
        assert data["日期"] == today.isoformat()
        assert data["产量记录"] == [{"batch": batch, "day": today.isoformat(), "kg": 0}]
        for private in [
            "不得转发",
            "713549",
            "内部测试人员",
            "do-not-send",
            "调取其他车间",
            "已隐藏",
            str(person.id),
        ]:
            assert private not in str(wire)
    person = admin
    assert (await client.put(URL, json={"config_id": None})).status_code == 200
    person = actors[0]
    assert (await client.post(analyze, json=follow, headers=headers)).status_code == 503
    assert len(captured) == spy.await_count == 2


@pytest.mark.parametrize(
    ("origin", "name"),
    [
        ("https://internal.invalid/v1", "internal-vision-exp"),
        ("https://internal.invalid/v1", "Internal"),
        ("https://internal.invalid/v1", "other"),
        ("https://internal.invalid/v2", "internal"),
        ("https://internal.invalid/other/v1", "internal"),
        ("https://other.invalid/v1", "internal"),
        ("http://internal.invalid/v1", "internal"),
    ],
)
async def test_allow_only_approved_pair_on_shared_gateway(
    client, setup_binding, db_session, origin, name
):
    _, allowed, other, settings = setup_binding
    settings.LLM_ALLOWED_PRIVATE_API_ORIGINS += (
        ",https://other.invalid,http://internal.invalid"
    )
    other.config_name = "Local"
    other.model_name = name
    other.api_base_url = origin
    await db_session.flush()
    await db_session.refresh(other)
    assert (await client.get(URL)).json()["eligible_ids"] == [str(allowed.id)]
    assert (await client.put(URL, json=ref(other))).status_code == 409
    assert (await client.get(URL)).json()["status"] == "unbound"
    with pytest.raises(LLMConfigError):
        await policy.resolve_production_config()


@pytest.mark.parametrize(
    "target",
    [
        "",
        "*",
        "https://internal.invalid/v1|*",
        "internal",
        "https://internal.invalid/v1|internal|invalid",
    ],
)
async def test_missing_or_unapproved_target_disables_model_route(
    client, setup_binding, target
):
    _, internal, _, settings = setup_binding
    settings.LLM_PRODUCTION_INSIGHTS_TARGET = target
    assert (await client.get(URL)).json()["eligible_ids"] == []
    assert (await client.put(URL, json=ref(internal))).status_code == 409


async def test_partial_detection_survives_reload_without_changing_production_binding(
    client, setup_binding, db_session, monkeypatch
):
    import json

    import httpx

    from app.core.llm import api as llm_api
    from app.core.llm.capabilities import detect_model_capabilities

    def handle(request):
        content = json.loads(request.content)["messages"][0]["content"]
        answer = "UNAVAILABLE" if isinstance(content, list) else "OK"
        return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})

    async def simulate(**kwargs):
        return await detect_model_capabilities(
            **kwargs, transport=httpx.MockTransport(handle)
        )

    monkeypatch.setattr(llm_api, "detect_model_capabilities", simulate)
    monkeypatch.setattr(llm_api, "decrypt_api_key", lambda _: "synthetic")
    _, internal, _, _ = setup_binding
    internal.config_type = "unknown"
    await db_session.flush()
    await db_session.refresh(internal)
    assert (await client.put(URL, json=ref(internal))).status_code == 200
    endpoint = f"/api/v1/llm/configs/{internal.id}"
    for _ in range(2):
        result = await client.post(endpoint + "/test")
        assert result.status_code == 200
        assert result.json()["status"] == "partial"
        await db_session.refresh(internal)
        assert internal.config_type == "text"
        assert not internal.is_active
        assert (await client.get(endpoint)).json()["capabilities"] == [
            "text",
            "document",
        ]
        assert (await client.get(URL)).json()["status"] == "bound"


@pytest.fixture
def synthetic_credentials(setup_binding, monkeypatch):
    from cryptography.fernet import Fernet

    from app.core.llm import api, config, encryption

    cipher = Fernet(Fernet.generate_key())
    monkeypatch.setattr(encryption, "_get_fernet", lambda: cipher)
    monkeypatch.setattr(config, "decrypt_api_key", encryption.decrypt_api_key)
    monkeypatch.setattr(api, "probe_model_connection", AsyncMock(return_value=None))
    _, row, _, _ = setup_binding
    row.encrypted_api_key = encryption.encrypt_api_key("sample-only")
    row.config_type = "text"
    return row


async def test_keep_binding_on_duplicate_key_and_invalidate_real_rotation(
    client, synthetic_credentials, db_session
):
    row = synthetic_credentials
    await db_session.flush()
    await db_session.refresh(row)
    endpoint = f"/api/v1/llm/configs/{row.id}"
    assert (await client.put(URL, json=ref(row))).status_code == 200
    for data in [
        {"notes": "renamed"},
        {"api_key": "sample-only"},
        {"api_key": ""},
        {"api_key": None},
    ]:
        saved = await client.put(endpoint, json=data)
        assert saved.status_code == 200
        assert saved.json()["config_type"] == "text"
        assert (await client.get(URL)).json()["status"] == "bound"
    saved = await client.put(endpoint, json={"api_key": "rotated-sample"})
    assert saved.json()["config_type"] == "unknown"
    assert (await client.get(URL)).json()["status"] == "blocked"
    await db_session.refresh(row)
    assert (await client.put(URL, json=ref(row))).json()["status"] == "bound"


async def test_reject_whitespace_key_before_saving_or_testing(
    client, synthetic_credentials, db_session, monkeypatch
):
    from app.core.llm import api

    probe = AsyncMock()
    monkeypatch.setattr(api, "probe_api_base_url", probe)
    row = synthetic_credentials
    await db_session.flush()
    await db_session.refresh(row)
    assert (await client.put(URL, json=ref(row))).status_code == 200
    root = "/api/v1/llm/configs"
    blank = {"api_key": " \t "}
    draft = {**blank, "api_base_url": row.api_base_url}
    create = {**draft, "model_name": "internal", "config_name": "test"}
    for response in [
        await client.post(root, json=create),
        await client.post(root, json={**create, "api_key": ""}),
        await client.put(f"{root}/{row.id}", json=blank),
        await client.post(f"{root}/probe", json={**draft, "probe_type": "url"}),
    ]:
        assert response.status_code in (400, 422)
    probe.assert_not_awaited()
    assert (await client.get(URL)).json()["status"] == "bound"


@pytest.mark.parametrize("bad", ["blank", "invalid"])
async def test_unusable_saved_key_is_not_eligible_and_can_be_replaced(
    client, synthetic_credentials, db_session, bad
):
    from app.core.llm import encryption

    row = synthetic_credentials
    row.encrypted_api_key = (
        encryption.encrypt_api_key("  ") if bad == "blank" else "invalid"
    )
    await db_session.flush()
    await db_session.refresh(row)
    assert (await client.get(URL)).json()["eligible_ids"] == []
    assert (await client.put(URL, json=ref(row))).status_code == 409
    response = await client.put(
        f"/api/v1/llm/configs/{row.id}", json={"api_key": "replacement"}
    )
    assert response.status_code == 200
    assert (await client.get(URL)).json()["eligible_ids"] == [str(row.id)]


@pytest.mark.parametrize("name", ["qwen3.8-fixture", "gpt-4o-fixture"])
async def test_explicit_text_result_overrides_name_after_global_connection_test(
    client, synthetic_credentials, db_session, monkeypatch, name
):
    from app.core.llm import api
    from app.core.llm.capabilities import LLMCapabilities, VisionProbeIncompleteError

    row = synthetic_credentials
    row.model_name = name
    row.config_type = "vision"
    await db_session.flush()
    root = "/api/v1/llm/configs"
    item = f"{root}/{row.id}"
    assert (await client.put(item, json={"is_active": True})).status_code == 200
    detect = AsyncMock(return_value=LLMCapabilities(True, False))
    monkeypatch.setattr(api, "detect_model_capabilities", detect)
    assert (await client.post(item + "/test")).json()["config_type"] == "text"
    assert (await client.get(item)).json()["config_type"] == "text"
    detect.side_effect = VisionProbeIncompleteError("not verified")
    for probe in (root + "/test", item + "/test"):
        assert (await client.post(probe)).json()["config_type"] == "text"
        await db_session.refresh(row)
        assert row.config_type == "text"


@pytest.mark.parametrize("bad", ["blank", "invalid"])
async def test_saved_unusable_key_never_reaches_provider(
    client, synthetic_credentials, db_session, monkeypatch, bad
):
    from app.core.llm import api, encryption

    row = synthetic_credentials
    row.encrypted_api_key = (
        encryption.encrypt_api_key(" ") if bad == "blank" else "invalid"
    )
    await db_session.flush()
    root = "/api/v1/llm/configs"
    item = f"{root}/{row.id}"
    assert (await client.put(item, json={"is_active": True})).status_code == 200
    probe = AsyncMock()
    detect = AsyncMock()
    monkeypatch.setattr(api, "probe_model_connection", probe)
    monkeypatch.setattr(api, "detect_model_capabilities", detect)
    for path in (root + "/test", item + "/test"):
        result = await client.post(path)
        assert result.status_code == 400
        assert "重新" in result.json()["message"]
    probe.assert_not_awaited()
    detect.assert_not_awaited()
