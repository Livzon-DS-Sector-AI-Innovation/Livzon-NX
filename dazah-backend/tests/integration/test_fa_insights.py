"""Exercise the real routes, role bounds, SQL scopes and model boundary."""

from datetime import datetime, timedelta
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import AsyncClient
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.llm import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.main import app
from app.modules.production import inquiry_model, insight_llm
from app.modules.production.fa_stage_access import (
    FA_EXTRACTION_PAGE,
    FA_FERMENTATION_PAGE,
)
from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.insight_models import ProductionInsight
from app.modules.production.insight_schemas import Signal
from app.modules.production.insight_service import PAGE, fingerprint
from app.modules.production.insight_signals import BEIJING
from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import (
    EffectivePageGrantOut,
    PageDataScopeInput,
    PagePermissionRoleSourceOut,
)

URL = "/api/v1/production/insights/103/FA"
OVERVIEW = "production:overview"
TODAY = datetime.now(BEIJING).date()
ANSWER = {"assessment": "待核实", "check": "核对原始凭证", "citations": [1]}
REVIEW = {"reason": "人工核查", "outcome": "确认异常", "action": "=1+1"}


def grant(key, stage="all", products=None, write=True, actions=None):
    return EffectivePageGrantOut(
        page_key=key,
        module_code=key.split(":")[0],
        source="user",
        permissions=["access", "query", "operate"] if write else ["access", "query"],
        visible_sections=products,
        sensitive_actions=actions or [],
        data_scope=PageDataScopeInput(scope_type=stage),
    )


async def test_fa_model_double_is_scoped_to_production(context):
    from app.core.llm import llm_client

    assert insight_llm.llm_client is not llm_client
    assert inquiry_model.llm_client is not llm_client
    assert inquiry_model.llm_client.chat_json is insight_llm.llm_client.chat_json


@pytest.fixture
async def context(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
):
    user = User(
        id=uuid4(),
        name="核查员",
        username=uuid4().hex,
        role="user",
        auth_source="local",
        status="active",
        grant_version=0,
    )
    db_session.add(user)
    await db_session.flush()
    grants = [
        grant(PAGE, actions=["approve", "sensitive_export"]),
        grant(OVERVIEW, "production_fermentation", ["FA"]),
        grant(FA_FERMENTATION_PAGE),
    ]
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=grants)
    )
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    monkeypatch.setattr(
        "app.modules.production.insight_service.production_model_status",
        AsyncMock(return_value="bound"),
    )
    model = AsyncMock(return_value=ANSWER)
    # Patch the module references, leaving the shared client's class methods intact.
    client_double = SimpleNamespace(chat_json=model)
    monkeypatch.setattr(insight_llm, "llm_client", client_double)
    monkeypatch.setattr(inquiry_model, "llm_client", client_double)
    batch = "FA" + str(uuid4().int % 90000000 + 10000000)
    actual = FermentationBatchActual(
        product_code="FA",
        batch_no=batch,
        dump_date=TODAY,
        yield_kg=0,
        extract_kg=712347.88,
        remark="不外发人员信息",
    )
    db_session.add_all(
        [
            actual,
            FermentationBatchActual(
                product_code="LV", batch_no="LV" + batch, dump_date=TODAY, yield_kg=0
            ),
            ScheduleAnomalyRecord(
                product_code="FA",
                batch_no=batch,
                event_date=TODAY,
                anomaly_type="other",
                stage="ferment",
                reason="受控异常原因",
            ),
        ]
    )
    await db_session.flush()
    return grants, model, actual


async def live_ref(client, batch):
    r = await client.get(URL)
    assert r.status_code == 200, r.text[:200]
    item = next(
        x
        for x in r.json()["data"]["current"]
        if x["signal"]["target"] == batch and x["signal"]["kind"] == "数据核对"
    )
    return {"digest": item["digest"], "revision": item["revision"]}


@pytest.mark.parametrize(
    "wrong",
    ["203", "MV", "extraction", "no_page", "mixed_roles", "no_workshop", "restricted"],
)
async def test_reject_wrong_scope_on_every_route(client, context, wrong):
    grants, model, actual = context
    ref = await live_ref(client, actual.batch_no)
    if wrong == "203":
        grants[2] = grant(FA_EXTRACTION_PAGE)
    if wrong == "MV":
        grants[1] = grant(OVERVIEW, "production_fermentation", ["MV"])
    if wrong == "extraction":
        grants[1] = grant(OVERVIEW, "production_extraction", ["FA"])
    if wrong == "no_page":
        grants.pop(0)
    if wrong == "no_workshop":
        grants.pop()
    if wrong in {"mixed_roles", "restricted"}:
        overview = grants[1]
        overview.source = "role"
        overview.role_sources = [
            PagePermissionRoleSourceOut(
                role_id=uuid4(),
                role_name="角色",
                permissions=["access", "query"],
                visible_sections=[product],
                data_scope=PageDataScopeInput(scope_type=stage),
            )
            for product, stage in [
                ("FA", "production_extraction"),
                ("MV", "production_fermentation"),
            ]
        ]
        if wrong == "restricted":
            overview.visible_sections = ["MV"]
            overview.role_sources[1].visible_sections = ["FA"]
    assert (await client.get(URL)).status_code == 403
    for route, payload in [
        ("analyze", ref),
        ("analyze", {**ref, "question": "继续"}),
        ("review", {**ref, "review": REVIEW}),
        ("approve", ref),
    ]:
        assert (await client.post(f"{URL}/{route}", json=payload)).status_code == 403
    assert (
        await client.get(URL + "/export", params={**ref, "revision": 1})
    ).status_code == 403
    model.assert_not_awaited()


async def test_header_readonly_and_input_scope(client, context):
    grants, model, actual = context
    ref = await live_ref(client, actual.batch_no)
    assert (
        await client.get(URL, headers={"X-Dazah-Page-Key": FA_EXTRACTION_PAGE})
    ).status_code == 403
    assert (await client.get(URL, params={"workshop": "203"})).status_code == 422
    assert (
        await client.post(URL + "/analyze", json={**ref, "product": "LV"})
    ).status_code == 422
    assert (
        await client.post(
            URL + "/review", json={**ref, "review": {**REVIEW, "action": " "}}
        )
    ).status_code == 422
    assert (
        await client.post(URL + "/analyze", json={**ref, "digest": "1" * 64})
    ).status_code == 404
    grants[0] = grant(PAGE, write=False)
    assert (await client.get(URL)).json()["data"]["can_operate"] is False
    assert (
        await client.post(URL + "/review", json={**ref, "review": REVIEW})
    ).status_code == 403
    assert (await client.post(URL + "/analyze", json=ref)).status_code == 403
    model.assert_not_awaited()


async def test_review_publish_history_cache_and_export(client, context):
    grants, model, actual = context
    ref = await live_ref(client, actual.batch_no)
    call = await client.post(URL + "/analyze", json=ref)
    assert call.status_code == 200, call.text[:300]
    assert call.json()["data"]["finding"] == ANSWER
    assert (await client.post(URL + "/analyze", json=ref)).status_code == 409
    ref["revision"] = 1
    assert (await client.post(URL + "/analyze", json=ref)).status_code == 200
    model.assert_awaited_once()
    prompt = str(model.await_args)
    assert actual.batch_no in prompt
    for hidden in (
        "712347.88",
        "不外发人员信息",
        "LV" + actual.batch_no,
        "受控异常原因",
    ):
        assert hidden not in prompt
    assert (
        await client.post(URL + "/analyze", json={**ref, "question": "依据是什么？"})
    ).status_code == 200
    assert model.await_count == 2
    pending = {**REVIEW, "action": "", "outcome": "暂时无法确认"}
    assert (await client.post(URL + "/review", json={**ref, "review": pending})).json()[
        "data"
    ]["state"] == "pending"
    ref["revision"] = 2
    result = await client.post(URL + "/review", json={**ref, "review": REVIEW})
    assert result.json()["data"]["state"] == "review"
    assert len(result.json()["data"]["reviews"]) == 2
    assert (
        await client.post(URL + "/review", json={**ref, "review": REVIEW})
    ).status_code == 409
    ref["revision"] = 3
    grants[0] = grant(PAGE)
    assert (await client.post(URL + "/approve", json=ref)).status_code == 403
    assert (await client.get(URL + "/export", params=ref)).status_code == 403
    grants[0] = grant(PAGE, actions=["approve", "sensitive_export"])
    assert (await client.post(URL + "/approve", json=ref)).json()["data"][
        "state"
    ] == "accepted"
    ref["revision"] = 4
    assert (await client.post(URL + "/approve", json=ref)).status_code == 409
    data = (await client.get(URL)).json()["data"]
    assert data["library"][0]["approver"] == "核查员"
    assert data["history"][0]["digest"] == ref["digest"]
    assert not any(x["digest"] == ref["digest"] for x in data["current"])
    out = await client.get(URL + "/export", params=ref)
    assert out.status_code == 200
    sheet = load_workbook(BytesIO(out.content)).active
    assert any(cell.value == "=1+1" and cell.data_type == "s" for cell in sheet["B"])
    grants[2] = grant(FA_EXTRACTION_PAGE)
    assert (await client.get(URL + "/export", params=ref)).status_code == 403
    assert (await client.get(URL)).status_code == 403


async def test_never_serve_other_workshops_or_equipment_after_revoke(
    client, context, db_session
):
    grants, model, actual = context
    for workshop, product, stage, source in [
        ("203", "FA", "fermentation", "production"),
        ("103", "LV", "fermentation", "production"),
        ("103", "FA", "extraction", "production"),
        ("103", "FA", "fermentation", "equipment"),
    ]:
        sig = Signal(
            source=source,
            kind="计划风险",
            day=TODAY,
            target=uuid4().hex,
            title="无权查看",
            evidence=["隔离记录"],
        )
        db_session.add(
            ProductionInsight(
                workshop=workshop,
                product=product,
                stage=stage,
                source=source,
                digest=fingerprint(sig),
                revision=1,
                state="accepted",
                snapshot={"signal": sig.model_dump(mode="json")},
            )
        )
    await db_session.flush()
    data = await client.get(URL)
    assert "隔离记录" not in data.text
    grants.append(grant("equipment:summary", products=["203"]))
    assert "隔离记录" not in (await client.get(URL)).text
    grants[-1] = grant("equipment:summary", products=["103"])
    data = (await client.get(URL)).json()["data"]
    assert sum(x["signal"]["title"] == "无权查看" for x in data["library"]) == 1
    grants.pop()
    ref = {"digest": fingerprint(sig), "revision": 1}
    assert (await client.get(URL + "/export", params=ref)).status_code == 404
    assert (
        await client.post(URL + "/analyze", json={**ref, "question": "读取"})
    ).status_code == 404
    model.assert_not_awaited()
    grants.append(grant("production:anomalies", products=["FA"]))
    data = (await client.get(URL)).json()["data"]
    case = next(
        i
        for i in data["current"]
        if i["signal"]["target"] == actual.batch_no
        and i["signal"]["source"] == "anomaly"
    )
    grants[-1] = grant("production:anomalies", products=["MV"])
    assert (
        await client.post(
            URL + "/analyze", json={"digest": case["digest"], "revision": 0}
        )
    ).status_code == 404


@pytest.mark.parametrize(
    "error,code",
    [
        (LLMConfigError("private"), 503),
        (LLMRateLimitError("private"), 429),
        (LLMOutputError("private"), 502),
        (LLMProviderError("private", 504), 504),
        (LLMProviderError("private"), 502),
        (TimeoutError(), 504),
        ({"assessment": "private"}, 502),
        ({**ANSWER, "check": "https://private.invalid"}, 502),
        ({**ANSWER, "assessment": "private@example.invalid"}, 502),
        ({**ANSWER, "assessment": "电话 13800000000"}, 502),
        ({**ANSWER, "assessment": "private" * 40}, 502),
        ({**ANSWER, "citations": [1, 1]}, 502),
        ({**ANSWER, "citations": [99]}, 502),
    ],
)
async def test_invalid_model_does_not_persist_or_disclose(client, context, error, code):
    _, model, actual = context
    ref = await live_ref(client, actual.batch_no)
    if isinstance(error, dict):
        model.return_value = error
    else:
        model.side_effect = error
    failure = await client.post(URL + "/analyze", json=ref)
    assert failure.status_code == code
    assert "private" not in failure.text
    assert await live_ref(client, actual.batch_no) == ref


async def test_stale_and_removed_actual(client, context, db_session):
    _, _, actual = context
    ref = await live_ref(client, actual.batch_no)
    actual.dump_date = TODAY - timedelta(days=2)
    await db_session.flush()
    assert (
        await client.post(URL + "/review", json={**ref, "review": REVIEW})
    ).status_code == 404
    ref = await live_ref(client, actual.batch_no)
    body = {**ref, "review": {**REVIEW, "outcome": "误报"}}
    assert (await client.post(URL + "/review", json=body)).json()["data"][
        "state"
    ] == "closed"
    actual.is_deleted = True
    await db_session.flush()
    assert not any(
        i["digest"] == ref["digest"]
        for i in (await client.get(URL)).json()["data"]["current"]
    )


async def test_real_page_grants_and_seeded_menu_after_upgrade(
    client, db_session, monkeypatch
):
    """Use persisted account grants, not a mock of the permission resolver."""
    from app.platform.identity.models import UserPageGrant
    from app.platform.identity.rbac import seed_menus

    monkeypatch.setattr(db_session, "commit", db_session.flush)
    await seed_menus(db_session)
    await seed_menus(db_session)
    users = [
        User(
            id=uuid4(),
            name="车间测试",
            username=uuid4().hex,
            role="user",
            auth_source="local",
            status="active",
            grant_version=0,
        )
        for _ in range(3)
    ]
    db_session.add_all(users)
    assignments = []
    for person, workshop, stage in zip(
        users,
        [FA_FERMENTATION_PAGE, FA_EXTRACTION_PAGE, FA_FERMENTATION_PAGE],
        ["production_fermentation", "production_extraction", "production_fermentation"],
        strict=True,
    ):
        for key in [PAGE, OVERVIEW, workshop]:
            assignment = UserPageGrant(
                user_id=person.id,
                page_key=key,
                permissions=["access", "query"],
                scope_type=stage if key == OVERVIEW else "all",
                visible_sections=(["MV"] if person is users[2] else ["FA"])
                if key == OVERVIEW
                else None,
            )
            assignments.append(assignment)
    db_session.add_all(assignments)
    await db_session.flush()
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    principal = users[0]
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: principal)
    headers = {"X-Dazah-Page-Key": PAGE}
    allowed = await client.get(URL, headers=headers)
    assert allowed.status_code == 200, allowed.text[:100]
    assert not allowed.json()["data"]["can_operate"]
    assert allowed.json()["data"]["source_access"] == ["production"]
    for principal in users[1:]:
        assert (await client.get(URL, headers=headers)).status_code == 403
    principal = users[0]
    assignments[0].permissions = []
    await db_session.flush()
    assert (await client.get(URL, headers=headers)).status_code == 403


async def test_fa_workbook_does_not_link_another_products_output(context, db_session):
    from datetime import date

    from app.modules.production.insight_signals import collect
    from app.modules.production.schedule_excel_models import ScheduleExcelArchive
    from tests.unit.test_fermentation_board_service import _mini_rows

    batch = "FA" + str(uuid4().int % 90000000 + 10000000)
    for product, number in [("FA", batch), ("LV", "FA999999999")]:
        rows = _mini_rows()
        rows[9][2] = number
        rows[9][5] = ""
        db_session.add(
            ScheduleExcelArchive(
                product_code=product,
                file_name="test.xlsx",
                sheet_name="放罐",
                original_path="test.xlsx",
                rows=rows,
                created_at=datetime.now(BEIJING)
                + timedelta(days=10 if product == "FA" else 11),
            )
        )
    db_session.add(
        FermentationBatchActual(
            product_code="LV",
            batch_no=batch,
            dump_date=date(2026, 8, 27),
            yield_kg=123.45,
        )
    )
    await db_session.flush()
    signals, plan, _ = await collect(
        db_session, None, ["production"], date(2026, 8, 31)
    )
    assert plan and any(s.kind == "产量漏报" and s.target == batch for s in signals)
    assert "FA999999999" not in str(signals)
    assert "旧备注不播" not in str(signals)


async def test_ai_references_only_reviewed_same_scope_and_source(
    client, context, db_session
):
    grants, model, actual = context
    grants.append(grant("equipment:summary", products=["103"]))
    for workshop, source, state, kind, reason in [
        ("103", "production", "accepted", "数据核对", "本车间已确认"),
        ("203", "production", "accepted", "数据核对", "跨车间记录"),
        ("103", "production", "review", "数据核对", "未复核记录"),
        ("103", "equipment", "accepted", "数据核对", "其他来源记录"),
        ("103", "production", "accepted", "重复排产", "其他类型记录"),
    ]:
        sig = Signal(
            source=source,
            kind=kind,
            day=TODAY,
            target=uuid4().hex,
            title="样本",
            evidence=["旧证据"],
        )
        db_session.add(
            ProductionInsight(
                workshop=workshop,
                product="FA",
                stage="fermentation",
                source=source,
                digest=fingerprint(sig),
                revision=1,
                state=state,
                snapshot={
                    "signal": sig.model_dump(mode="json"),
                    "reviews": [
                        {
                            "outcome": "确认异常",
                            "reason": reason,
                            "action": "已核实",
                            "author": "不发送核查人",
                            "at": datetime.now(BEIJING).isoformat(),
                        }
                    ],
                },
            )
        )
    await db_session.flush()
    ref = await live_ref(client, actual.batch_no)
    response = await client.post(URL + "/analyze", json=ref)
    assert response.status_code == 200
    prompt = str(model.await_args)
    assert "本车间已确认" not in prompt
    assert prompt.count("确认异常") == 1
    for hidden in (
        "跨车间记录",
        "未复核记录",
        "其他来源记录",
        "其他类型记录",
        "不发送核查人",
    ):
        assert hidden not in prompt
    assert (
        await client.post(
            URL + "/analyze",
            json={
                **ref,
                "revision": 1,
                "question": "请核实 https://example.invalid/test",
            },
        )
    ).status_code == 422
    model.assert_awaited_once()
    assert "example.invalid" not in str(model.await_args)


async def test_free_question_is_ephemeral_and_checked_against_record(client, context):
    _, model, actual = context
    ref = await live_ref(client, actual.batch_no)
    question = "如果填报单位错了，会影响日报吗？"
    payload = {**ref, "question": question}
    # A fresh signal has no saved record to follow up on yet.
    assert (await client.post(URL + "/analyze", json=payload)).status_code == 404
    model.assert_not_awaited()
    assert (await client.post(URL + "/analyze", json=ref)).status_code == 200
    assert (await client.post(URL + "/analyze", json=payload)).status_code == 409
    payload["revision"] = 1
    result = await client.post(URL + "/analyze", json=payload)
    assert result.status_code == 200
    assert result.json()["data"]["revision"] == 1
    assert question in str(model.await_args)
    assert question not in (await client.get(URL)).text
    payload["question"] = "能再解释一下吗？" * 250
    assert len(payload["question"]) == 2000
    assert (await client.post(URL + "/analyze", json=payload)).status_code == 200
    assert payload["question"] in str(model.await_args)
    payload["question"] += "啊"
    assert (await client.post(URL + "/analyze", json=payload)).status_code == 422
    assert model.await_count == 3


@pytest.mark.parametrize("status", ["unbound", "blocked"])
async def test_fail_closed_without_losing_manual_review(
    monkeypatch, client, context, status
):
    _, model, actual = context
    monkeypatch.setattr(
        "app.modules.production.insight_service.production_model_status",
        AsyncMock(return_value=status),
    )
    ref = await live_ref(client, actual.batch_no)
    board = (await client.get(URL)).json()["data"]
    assert board["model_status"] == status
    assert not (
        {"eligible_ids", "config_id", "api_base_url", "model_name"} & board.keys()
    )
    assert (await client.post(URL + "/analyze", json=ref)).status_code == 503
    model.assert_not_awaited()
    result = await client.post(URL + "/review", json={**ref, "review": REVIEW})
    assert result.status_code == 200


async def test_revoked_model_stops_follow_up_without_removing_report(
    monkeypatch, client, context
):
    _, model, actual = context
    ref = await live_ref(client, actual.batch_no)
    assert (await client.post(URL + "/analyze", json=ref)).status_code == 200
    monkeypatch.setattr(
        "app.modules.production.insight_service.production_model_status",
        AsyncMock(return_value="blocked"),
    )
    result = await client.post(
        URL + "/analyze", json={**ref, "revision": 1, "question": "历史"}
    )
    assert result.status_code == 503
    assert model.await_count == 1
    page = (await client.get(URL)).json()["data"]
    assert any(x["analysis"] == ANSWER for x in page["history"])
