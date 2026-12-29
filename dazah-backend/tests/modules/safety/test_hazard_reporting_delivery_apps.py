import asyncio
import json
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, Mock, call
from uuid import uuid4

import httpx
import pytest
from PIL import Image

from app.core.exceptions import AppException, ForbiddenException
from app.modules.safety.reporting import feishu
from app.modules.safety.reporting.applications import ReportingApp
from app.modules.safety.reporting.schemas import HazardFlowConfig, HazardState
from app.platform.identity.public_api import BoundEmployee
from tests.modules.safety.test_hazard_reporting import (
    LEADER,
    NAMES,
    REPORTER,
    WORKER,
    report,
    submit,
    workflow,
)


def application():
    return ReportingApp(app_id="cli_" + uuid4().hex, app_secret=uuid4().hex)


def jpeg():
    output = BytesIO()
    Image.new("RGB", (10, 8)).save(output, "JPEG")
    return output.getvalue()


@pytest.fixture
def routing(monkeypatch):
    w = workflow()
    other, dedicated = application(), application()
    w.flow = HazardFlowConfig.model_validate(
        {
            **w.flow.model_dump(),
            "apps": [{"app_id": dedicated.app_id, "name": "隐患台账"}],
        }
    )
    live = w.flow.model_copy(update={"version": 2})
    factory = MagicMock()
    db = Mock(commit=AsyncMock(), rollback=AsyncMock())
    factory.return_value.__aenter__.return_value = db
    repo = Mock(
        db=db,
        config=AsyncMock(
            side_effect=lambda version=None: live if version is None else w.flow
        ),
        create_once=AsyncMock(return_value=True),
        get=AsyncMock(return_value=w.row),
        by_message=AsyncMock(return_value=w.outbox[0]),
        add_image=AsyncMock(),
        images=AsyncMock(return_value=[]),
        photo=AsyncMock(return_value=jpeg()),
    )
    monkeypatch.setattr(feishu, "async_session_factory", factory)
    monkeypatch.setattr(feishu, "ReportingRepository", lambda session: repo)
    monkeypatch.setattr(
        feishu, "user_display_names", AsyncMock(return_value=NAMES.copy())
    )
    monkeypatch.setattr(
        feishu,
        "bound_employee_options",
        AsyncMock(return_value=[BoundEmployee(REPORTER, NAMES[REPORTER], "", "")]),
    )
    lookup = AsyncMock(return_value={"user": {"user_id": "user", "union_id": "union"}})
    monkeypatch.setattr(feishu, "FeishuClient", Mock(return_value=Mock(request=lookup)))
    monkeypatch.setattr(
        feishu,
        "active_feishu_recipient",
        AsyncMock(return_value=Mock(feishu_user_id="user")),
    )
    monkeypatch.setattr(
        feishu,
        "require_safety_feishu_runtime_config",
        AsyncMock(side_effect=AssertionError("台账专属应用不能回退到安全应用")),
    )
    monkeypatch.setattr(
        feishu.FeishuAuth,
        "get_tenant_access_token",
        AsyncMock(side_effect=lambda app_id, app_secret: app_id),
    )
    monkeypatch.setattr(
        feishu, "upload_image_to_feishu", AsyncMock(return_value="image")
    )
    monkeypatch.setattr(
        feishu, "get_feishu_message_resource", AsyncMock(return_value=jpeg())
    )
    monkeypatch.setattr(
        feishu,
        "send_feishu_message",
        AsyncMock(return_value=Mock(ok=True, message_id="sent")),
    )
    return w, other, dedicated, repo


def inbound(kind):
    content = {"text": "隐患台账上报"} if kind == "text" else {"image_key": "attached"}
    return {
        "sender": {"sender_type": "user", "sender_id": {"open_id": "ou_sender"}},
        "message": {
            "chat_type": "p2p",
            "message_type": kind,
            "message_id": "message",
            "parent_id": "card",
            "content": json.dumps(content),
        },
    }


async def test_only_current_start_app_can_open_report(routing):
    _, other, dedicated, repo = routing
    event = inbound("text")
    await feishu.on_message(event)
    await feishu.on_message(event, other)
    feishu.FeishuClient.assert_not_called()
    repo.create_once.assert_not_awaited()
    await feishu.on_message(event, dedicated)
    feishu.FeishuClient.assert_called_once_with(
        app_id=dedicated.app_id, app_secret=dedicated.app_secret
    )
    feishu.FeishuClient.return_value.request.assert_awaited_once_with(
        "GET",
        "/contact/v3/users/ou_sender",
        params={"user_id_type": "open_id", "department_id_type": "open_department_id"},
        retry=False,
    )
    feishu.bound_employee_options.assert_awaited_once_with(
        repo.db, user_id="user", union_id="union", allow_missing_union=True
    )
    [draft] = repo.create_once.await_args.args
    assert draft.version == 2 and draft.phase == "草稿"
    repo.db.commit.assert_awaited_once()


@pytest.mark.parametrize(
    "profile",
    [
        {},
        {"user": None},
        {"user": {"union_id": "union"}},
        {"user": {"user_id": " ", "union_id": "union"}},
        {"user": {"user_id": "user", "union_id": 5}},
        {"user": {"user_id": "user", "union_id": "union", "open_id": "ou_other"}},
    ],
)
async def test_open_id_lookup_rejects_invalid_profile(routing, profile):
    _, _, app, repo = routing
    feishu.FeishuClient.return_value.request.return_value = profile
    await feishu.on_message(inbound("text"), app)
    feishu.bound_employee_options.assert_not_awaited()
    repo.create_once.assert_not_awaited()
    repo.db.commit.assert_not_awaited()


async def test_reject_inconsistent_union_id_before_matching(routing):
    _, _, app, repo = routing
    with pytest.raises(ForbiddenException):
        await feishu.employee(repo.db, {"open_id": "ou_a/b", "union_id": "other"}, app)
    lookup = feishu.FeishuClient.return_value.request
    assert lookup.await_args.args[1] == "/contact/v3/users/ou_a%2Fb"
    feishu.bound_employee_options.assert_not_awaited()


@pytest.mark.parametrize("ids", [None, {}, {"union_id": "on_only"}, {"open_id": 5}])
async def test_unresolvable_sender_cannot_start_report(routing, ids):
    _, _, app, repo = routing
    event = inbound("text")
    event["sender"]["sender_id"] = ids
    await feishu.on_message(event, app)
    feishu.FeishuClient.assert_not_called()
    feishu.bound_employee_options.assert_not_awaited()
    repo.create_once.assert_not_awaited()
    repo.db.commit.assert_not_awaited()


@pytest.mark.parametrize("count", [0, 2])
async def test_no_retry_by_one_id_if_pair_does_not_match_uniquely(routing, count):
    _, _, app, repo = routing
    feishu.bound_employee_options.return_value = [
        BoundEmployee(uuid4(), "同名员工", "", "") for _ in range(count)
    ]
    ids = {"user_id": "employee", "union_id": "different"}
    with pytest.raises(ForbiddenException):
        await feishu.employee(repo.db, ids, app)
    feishu.FeishuClient.assert_not_called()
    feishu.bound_employee_options.assert_awaited_once_with(
        repo.db, user_id="employee", union_id="different", allow_missing_union=True
    )


@pytest.mark.parametrize(
    "error",
    [httpx.ReadTimeout("timeout"), httpx.ConnectError("failed"), RuntimeError("bad")],
)
async def test_failed_worker_lookup_never_dispatches(routing, error):
    w, _, app, repo = routing
    report(w)
    submit(w, {"decision": "符合要求"})
    card = w.outbox[-1]
    repo.by_message.return_value = card
    feishu.bound_employee_options.return_value = [
        BoundEmployee(LEADER, NAMES[LEADER], "", "")
    ]
    feishu.FeishuClient.return_value.request.side_effect = error
    event = {
        "operator": {"user_id": "leader"},
        "context": {"open_message_id": "card"},
        "action": {"form_value": {"workers": ["ou_worker"]}},
    }
    await feishu.handle(event, {"dispatch": str(card.id), "action": "submit"}, app)
    feishu.bound_employee_options.assert_awaited_once_with(
        repo.db, user_id="leader", union_id=None, allow_missing_union=False
    )
    assert w.row.phase == "待派单"
    repo.db.commit.assert_not_awaited()
    repo.db.rollback.assert_awaited_once()
    reply = feishu.send_feishu_message.await_args.kwargs
    assert reply["msg_type"] == "text" and "办理失败，请重试" in reply["content"]
    assert str(error) not in reply["content"]


@pytest.mark.parametrize("legacy", [False, True])
async def test_photo_download_and_receipt_use_original_card_app(
    routing, legacy, monkeypatch
):
    w, other, dedicated, repo = routing
    source = dedicated
    if legacy:
        # Switch on the dedicated app while a draft from the old app is open.
        w.flow = workflow().flow
        source = application()
        monkeypatch.setattr(
            feishu,
            "require_safety_feishu_runtime_config",
            AsyncMock(return_value=source),
        )
    event = inbound("image")
    await feishu.on_message(event, other)
    await feishu.on_message(event, dedicated if legacy else None)
    feishu.get_feishu_message_resource.assert_not_awaited()
    feishu.send_feishu_message.assert_not_awaited()
    await feishu.on_message(event, None if legacy else dedicated)
    feishu.FeishuClient.assert_called_once_with(
        app_id=source.app_id, app_secret=source.app_secret
    )
    download = feishu.get_feishu_message_resource.await_args.kwargs
    assert download["use_feishu_proxy"] is True
    assert download["tenant_access_token"] == source.app_id
    assert (
        download["message_id"] == "message" and download["resource_key"] == "attached"
    )
    assert repo.add_image.await_args.args[:2] == (w.outbox[0], "message")
    reply = feishu.send_feishu_message.await_args.kwargs
    assert reply["tenant_access_token"] == source.app_id and reply["msg_type"] == "text"
    assert "已收到照片" in reply["content"]
    repo.add_image.return_value = False
    await feishu.on_message(event, None if legacy else dedicated)
    feishu.send_feishu_message.assert_awaited_once()


async def test_dispatch_callbacks_use_original_app_for_people_and_replies(routing):
    w, other, dedicated, repo = routing
    report(w)
    submit(w, {"decision": "符合要求"})
    card = w.outbox[-1]
    repo.by_message.return_value = card
    value = {"module": feishu.MODULE, "dispatch": str(card.id), "action": "submit"}
    event = {
        "operator": {"open_id": "ou_leader"},
        "context": {"open_message_id": "card"},
        "action": {"value": value, "form_value": {"workers": ["invalid"]}},
    }
    await feishu.handle(event, value, other)
    await feishu.handle(event, value)
    feishu.FeishuClient.assert_not_called()
    feishu.send_feishu_message.assert_not_awaited()
    repo.db.commit.assert_not_awaited()
    leader = BoundEmployee(LEADER, NAMES[LEADER], "", "")
    worker = BoundEmployee(WORKER, NAMES[WORKER], "", "")
    feishu.bound_employee_options.side_effect = [[leader], [leader], [worker]]
    lookup = feishu.FeishuClient.return_value.request
    lookup.side_effect = [
        {"user": {"open_id": f"ou_{role}", "user_id": role, "union_id": f"on_{role}"}}
        for role in ("leader", "leader", "worker")
    ]
    await feishu.handle(event, value, dedicated)
    assert w.row.phase == "待派单"
    event["action"]["form_value"]["workers"] = [{"open_id": "ou_worker"}]
    ack = await feishu.on_card(event, dedicated)
    assert ack["toast"]["type"] == "info"
    await asyncio.gather(*feishu._jobs)
    assert w.row.phase == "待整改" and HazardState.model_validate(
        w.row.state
    ).workers == [WORKER]
    assert (
        feishu.FeishuClient.call_args_list
        == [call(app_id=dedicated.app_id, app_secret=dedicated.app_secret)] * 3
    )
    assert [c.args[1] for c in lookup.await_args_list] == [
        "/contact/v3/users/ou_leader",
        "/contact/v3/users/ou_leader",
        "/contact/v3/users/ou_worker",
    ]
    feishu.bound_employee_options.assert_awaited_with(
        repo.db, user_id="worker", union_id="on_worker", allow_missing_union=True
    )
    failure, success = feishu.send_feishu_message.await_args_list
    assert "无法识别整改人员" in failure.kwargs["content"]
    assert "提交成功" in success.kwargs["content"]
    assert (
        failure.kwargs["tenant_access_token"]
        == success.kwargs["tenant_access_token"]
        == dedicated.app_id
    )


async def test_send_uses_dispatch_route_for_both_image_and_card(routing, monkeypatch):
    w, other, dedicated, repo = routing
    report(w)
    card = w.outbox[-1]
    resolve = AsyncMock(side_effect=[None, other, dedicated])
    monkeypatch.setattr(feishu, "resolve_app", resolve)
    for _ in range(2):
        with pytest.raises(AppException, match="飞书应用不可用"):
            await feishu.send(repo, w, card)
    feishu.upload_image_to_feishu.assert_not_awaited()
    feishu.send_feishu_message.assert_not_awaited()
    assert await feishu.send(repo, w, card) == "sent"
    resolve.assert_awaited_with(repo, w.flow, "01.06")
    upload = feishu.upload_image_to_feishu.await_args
    assert Image.open(BytesIO(upload.args[0])).format == "PNG"
    assert upload.kwargs["app_id"] == dedicated.app_id
    assert upload.kwargs["use_feishu_proxy"] is True
    assert upload.kwargs["app_secret"] == dedicated.app_secret
    feishu.FeishuAuth.get_tenant_access_token.assert_awaited_once_with(
        dedicated.app_id, dedicated.app_secret
    )
    sent = feishu.send_feishu_message.await_args.kwargs
    assert sent["msg_type"] == "interactive" and sent["uuid"] == str(card.id)
    assert sent["tenant_access_token"] == dedicated.app_id
    assert json.loads(sent["content"])["body"]["elements"][2]["img_key"] == "image"
    feishu.require_safety_feishu_runtime_config.assert_not_awaited()


async def test_legacy_app_only_handles_unassigned_routes(routing, monkeypatch):
    w, _, dedicated, repo = routing
    w.flow = workflow().flow
    monkeypatch.setattr(feishu, "resolve_app", AsyncMock(return_value=None))
    legacy = application()
    monkeypatch.setattr(
        feishu, "require_safety_feishu_runtime_config", AsyncMock(return_value=legacy)
    )
    assert not feishu.matches_app(w.flow, "start", dedicated)
    assert feishu.matches_app(w.flow, "start", None)
    await feishu.send(repo, w, w.outbox[0])
    feishu.FeishuAuth.get_tenant_access_token.assert_awaited_once_with(
        legacy.app_id, legacy.app_secret
    )
