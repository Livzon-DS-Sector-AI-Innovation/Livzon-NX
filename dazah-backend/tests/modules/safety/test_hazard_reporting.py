import json
from datetime import UTC, datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from PIL import Image
from pydantic import ValidationError

from app.core.database import get_db
from app.core.deps import require_current_user
from app.core.exceptions import AppException
from app.core.redaction import redact_sensitive
from app.modules.safety.models import HazardCase
from app.modules.safety.reporting import api, feishu, service
from app.modules.safety.reporting.cards import build_card
from app.modules.safety.reporting.catalog import NODES
from app.modules.safety.reporting.repository import ReportingRepository
from app.modules.safety.reporting.schemas import (
    HazardFlowConfig,
    HazardState,
    HazardWorkshop,
)
from app.modules.safety.reporting.workflow import Workflow
from app.platform.identity.data_scope import DepartmentScope

REPORTER, CHECKER, LEADER, WORKER, OTHER, GENERAL, MAJOR = [uuid4() for _ in range(7)]
NAMES = {
    REPORTER: "上报人",
    CHECKER: "核查",
    LEADER: "负责人",
    WORKER: "一号",
    OTHER: "二号",
    GENERAL: "一般",
    MAJOR: "重大",
}


def workflow(mode="正式"):
    flow = HazardFlowConfig(
        version=1,
        mode=mode,
        testers=[REPORTER],
        workshops=[HazardWorkshop(name="一车间", checkers=[CHECKER], leaders=[LEADER])],
        alerts=[LEADER],
        exceptions=[CHECKER],
        general=[GENERAL],
        major=[MAJOR],
        settings={},
        additions=[],
    )
    row = HazardCase(
        id=uuid4(),
        phase="草稿",
        mode=mode,
        workshop="",
        created_at=datetime.now(UTC),
        version=1,
        state=HazardState(reporter=REPORTER, names=NAMES).model_dump(mode="json"),
    )
    w = Workflow(row, flow)
    w.assign("草稿", "start", [REPORTER])
    w.save()
    return w


def submit(w, form, photos=None, workers=None, actor=None):
    d = next(
        d
        for d in reversed(w.outbox)
        if d.task and d.task == w.state.task and (not actor or d.recipient == actor)
    )
    w.delivered(d)
    w.submit(d, d.recipient, form, photos or [], workers or [])
    return d


def report(w, level="一般"):
    submit(
        w,
        {
            "workshop": "一车间",
            "description": "地面油污",
            "level": level,
            "place": "东门",
        },
        [uuid4()],
    )


def test_catalog_and_configuration():
    assert [sum(k.startswith(f"{i:02}.") for k in NODES) for i in range(1, 7)] == [
        7,
        8,
        6,
        14,
        22,
        16,
    ]
    assert all(
        target in NODES
        for n in NODES.values()
        for target in n.paths.values()
        if "." in target
    )
    data = workflow().flow.model_dump()
    assert data.pop("notify_on_rejection") is False
    assert HazardFlowConfig.model_validate(data).notify_on_rejection is False
    data["workshops"] *= 2
    with pytest.raises(ValidationError):
        HazardFlowConfig.model_validate(data)
    with pytest.raises(ValidationError):
        HazardFlowConfig.model_validate(
            {**workflow().flow.model_dump(), "testers": [], "mode": "测试"}
        )


def test_initial_card_and_rejection_use_separate_configured_messages():
    w = workflow()
    w.flow = HazardFlowConfig.model_validate(
        {
            **w.flow.model_dump(),
            "notify_on_rejection": True,
            "rejection_message": "请核实后重新上报",
            "settings": {
                "01.01": {"title": "上报入口", "message": "选择发生车间", "copy_to": []}
            },
        }
    )
    w.assign("草稿", "start", [REPORTER])
    assert w.outbox[-1].content == "选择发生车间"
    assert w.outbox[-1].title == "上报入口"
    report(w)
    submit(w, {"decision": "不符合要求", "reason": "位置缺失"})
    assert w.outbox[-1].node == "initial_rejection"
    assert w.outbox[-1].recipient == REPORTER
    assert w.outbox[-1].content == "请核实后重新上报\n未通过原因  位置缺失"


@pytest.mark.parametrize(
    ("level", "approver", "key"), [("一般", GENERAL, "06.06"), ("重大", MAJOR, "06.12")]
)
def test_rounds_and_awards(level, approver, key):
    w = workflow()
    w.flow.notify_on_rejection = True
    fields = build_card(w, w.outbox[0], {})["body"]["elements"][-1]["elements"]
    level_field = next(f for f in fields if f["name"] == "level")
    assert (
        level_field["required"] and level_field["placeholder"]["content"] == "隐患等级"
    )
    report(w, level)
    other_level = "重大" if level == "一般" else "一般"
    initial = submit(w, {"decision": "符合要求", "level": other_level})
    assert w.state.level == level
    order = w.state.order
    assert w.state.checker == CHECKER and w.row.phase == "待派单"
    with pytest.raises(AppException):
        w.submit(initial, CHECKER, {"decision": "符合要求"}, [], [])
    submit(w, {}, workers=[WORKER, OTHER])
    assert w.state.workers == [WORKER, OTHER] and w.state.due is None
    first = next(d for d in w.outbox if d.node == "03.06")
    with pytest.raises(AppException):
        w.submit(first, REPORTER, {}, [], [])
    with pytest.raises(AppException):
        submit(w, {"measures": "修复", "control": "警戒"})
    receipts = []
    for decision in ("退回补充", "不符合要求", "符合要求"):
        submit(w, {"measures": "修复", "control": "警戒"}, [uuid4()], actor=OTHER)
        receipts.append(w.state.receipt)
        assert w.state.assignees == [CHECKER]
        with pytest.raises(AppException):
            w.submit(
                first, WORKER, {"measures": "重复", "control": "警戒"}, [uuid4()], []
            )
        if decision != "符合要求":
            with pytest.raises(AppException):
                submit(w, {"decision": decision, "reason": "  "})
        review = submit(w, {"decision": decision, "reason": "请核对材料"})
        with pytest.raises(AppException):
            w.submit(review, CHECKER, {"decision": "符合要求"}, [], [])
        assert w.state.order == order
        if decision != "符合要求":
            assert w.row.phase == "待整改" and w.state.assignees == [WORKER, OTHER]
            task = w.outbox[-1]
            card = build_card(
                w,
                task,
                {p: "img" for ids in feishu.photos(w, task).values() for p in ids},
            )
            form = next(e for e in card["body"]["elements"] if e["tag"] == "form")
            assert bool(form["elements"][0]["default_value"]) == (
                decision == "退回补充"
            )
    assert len(set(receipts)) == 3 and w.state.round_no == 3
    assert w.state.assignees == [approver] and w.row.phase == "待核奖"
    for amount in ("-1", "", "NaN", "  ", "1.001"):
        with pytest.raises(AppException):
            submit(w, {"amount": amount})
    reward = submit(w, {"amount": "0"})
    assert w.state.amount == "0.00" and w.row.phase == "待通知"
    with pytest.raises(AppException):
        w.submit(reward, approver, {"amount": "120"}, [], [])
    result = w.outbox[-1]
    assert result.recipient == REPORTER and result.node == key
    w.delivered(result)
    assert w.row.phase == "已闭环" and w.state.activity[-1].receipt == w.state.award
    assert HazardState.model_validate(w.row.state) == w.state


def test_pause_recover_reject_and_test_mode():
    w = workflow()
    shop = w.flow.workshops[0]
    shop.checkers = []
    report(w)
    assert w.row.phase == "待配置核查" and w.outbox[-1].node == "01.07"
    shop.checkers = [CHECKER]
    w.route(inspection=True)
    shop.leaders = []
    submit(w, {"decision": "符合要求"})
    order = w.state.order
    assert order and w.row.phase == "待分配"
    shop.leaders = [LEADER]
    w.route(inspection=False)
    assert w.row.phase == "待派单" and w.state.order == order
    w = workflow()
    report(w)
    assert "核查备注（选填）" in str(
        build_card(w, w.outbox[-1], {w.state.before[0]: "img"})
    )
    pending = len(w.outbox)
    submit(w, {"decision": "不符合要求"})
    assert not w.state.order and w.row.phase == "未通过"
    assert len(w.outbox) == pending
    w = workflow("测试")
    report(w)
    submit(w, {"decision": "符合要求"})
    assert w.state.initial == [CHECKER] and w.state.checker == REPORTER
    with pytest.raises(AppException):
        submit(w, {}, workers=[WORKER])
    submit(w, {}, workers=[REPORTER])
    assert all(d.recipient == REPORTER for d in w.outbox)


def test_ledger_tracks_latest_accepted_round_and_preserves_individual_receipts():
    w = workflow()
    w.row.created_at = datetime(2025, 1, 1, tzinfo=UTC)
    w.state.reporter_department = "二车间"
    w.state.reporter_position = "巡检员"
    report(w)
    row = service.summary(w.row, 0)
    assert row.reported_at == w.state.activity[0].at != row.created_at
    assert row.reporter_department == "二车间" and row.workshop == "一车间"
    assert row.reporter_position == "巡检员" and row.initial_result is None
    assert row.receipt_row is None and row.submission is None
    submit(w, {"decision": "符合要求"})
    submit(w, {"due": "2027-01-01"}, workers=[WORKER, OTHER])
    original = uuid4()
    old_delivery = submit(
        w, {"measures": "初次处理", "control": "设置警示"}, [original], actor=WORKER
    )
    old_index = len(w.state.activity) - 1
    submit(w, {"decision": "退回补充", "reason": "补照片"})
    row = service.summary(w.row, 0)
    assert row.initial_result == "符合要求" and row.review_result == "退回补充"
    assert row.dispatched_at and row.leaders == ["负责人"]
    assert row.workers == ["一号", "二号"] and row.checker == "核查"
    assert row.submission and row.submission.photos == [original]
    assert row.submission.round_no == 1 and row.round_no == 2
    new = uuid4()
    submit(w, {"measures": "补充材料", "control": "设置围挡"}, [new], actor=OTHER)
    w.reject(old_delivery, WORKER, "旧卡")
    assert w.state.activity[-1].round_no == 1 and w.state.round_no == 2
    row = service.summary(w.row, 0, old_index)
    assert row.receipt_row and row.receipt_row.measures == "初次处理"
    assert row.submission and row.submission.photos == [new]
    assert row.submission.actor == "二号" and row.review_result is None
    assert row.return_reason == "补照片" and row.reviewed_at is not None
    submit(w, {"decision": "符合要求"})
    submit(w, {"amount": "0"})
    row = service.summary(w.row, 1)
    assert row.awarded_by == "一般" and row.amount == "0.00"
    assert row.review_result == "符合要求" and row.return_reason == "补照片"
    assert row.award_receipt and row.awarded_at
    assert not row.notified_at and not row.closed_at
    w.delivered(w.outbox[-1])
    row = service.summary(w.row, 0)
    assert row.notified_at == row.closed_at == w.state.activity[-1].at


def test_dispatch_refusal_keeps_the_original_assignment_and_creates_no_task():
    w = workflow()
    report(w)
    submit(w, {"decision": "符合要求"})
    card = submit(w, {}, workers=[WORKER])
    current = w.state.task
    count = len(w.outbox)
    w.reject(card, LEADER, "重复派单")
    row = service.summary(w.row, 0, len(w.state.activity) - 1)
    assert row.workers == ["一号"] and row.phase == "待整改"
    assert w.state.task == current and len(w.outbox) == count
    assert row.receipt_row and row.receipt_row.action == "回执不采纳"
    assert row.receipt_row.steps == ["03.03"] and row.receipt_row.task_id == card.task
    assert row.receipt_row.receipt_id and row.receipt_row.round_no == 1


@pytest.mark.parametrize("mode", ["正式", "测试"])
def test_rejection_feedback_requires_reason_and_only_goes_to_reporter(mode):
    w = workflow(mode)
    w.flow.testers = [REPORTER, CHECKER, OTHER]
    w.flow.notify_on_rejection = True
    report(w, "重大")
    task = next(d for d in w.outbox if d.node == "01.06" and d.recipient == CHECKER)
    fields = build_card(w, task, {w.state.before[0]: "img"})["body"]["elements"][-1]
    assert not any(f["name"] == "level" for f in fields["elements"])
    field = next(f for f in fields["elements"] if f["name"] == "reason")
    assert not field["required"] and "反馈给上报人" in field["label"]["content"]
    pending = len(w.outbox)
    for reason in ("", "   ", "长" * 1001):
        with pytest.raises(AppException, match="未通过原因") as exc:
            submit(w, {"decision": "不符合要求", "reason": reason}, actor=CHECKER)
        assert exc.value.status_code == 422
        assert w.state.task == task.task and w.row.phase == "待核查"
        assert w.state.checker is None and len(w.outbox) == pending
    form = {"decision": "不符合要求", "reason": "  已有同一隐患上报  "}
    submit(w, form, actor=CHECKER)
    assert w.row.phase == "未通过" and not w.state.order and not w.state.assignees
    assert w.state.checker == CHECKER and w.state.level == "重大"
    record = HazardState.model_validate(w.row.state).activity[-1]
    assert record.remark == "已有同一隐患上报" and record.receipt == task.task
    assert record.actor == NAMES[CHECKER]
    row = service.summary(w.row, 0)
    assert row.initial_result == "不符合要求" and row.check_reason == record.remark
    assert row.review_result is None and row.award is None
    with pytest.raises(AppException) as repeat:
        w.submit(task, CHECKER, form, [], [])
    assert repeat.value.status_code == 409
    [notice] = w.outbox[pending:]
    assert notice.recipient == REPORTER and not notice.task
    card = build_card(w, notice, {})
    assert "初核未通过" in card["header"]["title"]["content"]
    assert record.remark in card["body"]["elements"][0]["text"]["content"]
    assert not any(e["tag"] == "form" for e in card["body"]["elements"])


def test_added_notification_only_on_matched_branch():
    for level in ("一般", "重大"):
        w = workflow()
        uid = uuid4()
        w.flow = HazardFlowConfig.model_validate(
            {
                **w.flow.model_dump(),
                "additions": [
                    dict(
                        id=uid,
                        after="01.04",
                        title="通知值班员",
                        copy_to=[OTHER],
                        message="请跟踪",
                        when="重大",
                    )
                ],
            }
        )
        report(w, level)
        assert [d.recipient for d in w.outbox if d.node == str(uid)] == (
            [OTHER] if level == "重大" else []
        )


def test_callback_formats_and_inserted_delivery_order():
    w = workflow()
    d = w.outbox[0]
    card = build_card(w, d, {})
    button = card["body"]["elements"][-1]["elements"][-1]
    payload = button["behaviors"][0]["value"]
    assert feishu.parse_action({"value": json.dumps(payload)}) == payload
    assert feishu.parse_action({"name": button["name"]}) == payload
    assert feishu.parse_action({"name": "another_submit"}) is None
    notifications = [uuid4(), uuid4()]
    w.flow = HazardFlowConfig.model_validate(
        {
            **w.flow.model_dump(),
            "additions": [
                dict(
                    id=i,
                    after="01.04",
                    title="跟踪",
                    copy_to=[OTHER],
                    message="请跟踪",
                    when="全部",
                )
                for i in notifications
            ],
        }
    )
    report(w)
    assert [d.node for d in sorted(w.outbox, key=lambda d: d.created_at)] == [
        "start",
        "01.02",
        *map(str, notifications),
        "01.06",
    ]


def test_rejected_receipt_runs_exception_node_without_changing_order():
    w = workflow()
    report(w)
    submit(w, {"decision": "符合要求"})
    submit(w, {}, workers=[WORKER])
    d = w.outbox[-1]
    w.reject(d, WORKER, "缺少材料")
    assert w.state.activity[-1].steps == ["04.14"]
    assert w.row.phase == "待整改" and w.state.task == d.task
    submit(w, {"measures": "处理", "control": "围挡"}, [uuid4()])
    receipt = w.state.receipt
    w.reject(d, WORKER, "重复")
    assert w.state.activity[-1].steps == ["04.13"] and w.state.receipt == receipt
    review = w.outbox[-1]
    w.reject(review, CHECKER, "缺原因")
    assert w.state.activity[-1].steps == ["05.22"] and w.state.receipt == receipt
    submit(w, {"decision": "符合要求"})
    w.reject(w.outbox[-1], GENERAL, "金额错误")
    assert w.state.activity[-1].steps == ["06.16"] and w.state.amount is None
    w.reject(d, WORKER, "旧任务")
    assert w.state.activity[-1].steps == ["04.12"] and w.row.phase == "待核奖"


def test_result_always_requires_actual_reporter():
    w = workflow("测试")
    w.flow.testers = [REPORTER, OTHER]
    report(w)
    submit(w, {"decision": "符合要求"}, actor=OTHER)
    submit(w, {}, workers=[REPORTER])
    submit(w, {"measures": "处理", "control": "围挡"}, [uuid4()])
    assert w.state.assignees == [OTHER]
    submit(w, {"decision": "符合要求"})
    submit(w, {"amount": "10"})
    results = [d for d in w.outbox if d.node == "06.06"]
    assert [d.recipient for d in results] == [REPORTER]
    results[0].recipient = OTHER
    w.delivered(results[0])
    assert w.row.phase == "待通知"


def test_photo_validation():
    data = BytesIO()
    Image.new("RGBA", (5, 6)).save(data, "PNG")
    assert feishu.normalize_photo(data.getvalue()).startswith(bytes.fromhex("ffd8"))
    with pytest.raises(AppException):
        feishu.normalize_photo(b"not an image")


async def test_delivery_failure_does_not_close(monkeypatch):
    w = workflow()
    report(w)
    submit(w, {"decision": "符合要求"})
    submit(w, {}, workers=[WORKER])
    submit(w, {"measures": "处理", "control": "警戒"}, [uuid4()])
    submit(w, {"decision": "符合要求"})
    submit(w, {"amount": "12"})
    d = w.outbox[-1]
    db = Mock(commit=AsyncMock())
    for attr, value in (("config", w.flow), ("next_case", w.row), ("next_delivery", d)):
        monkeypatch.setattr(ReportingRepository, attr, AsyncMock(return_value=value))
    send = AsyncMock(side_effect=[TimeoutError(), "sent"])
    monkeypatch.setattr(feishu, "send", send)
    await feishu.deliver_one(db)
    assert w.row.phase == "待通知" and d.status == "失败"
    d.status = "待发送"
    await feishu.deliver_one(db)
    assert w.row.phase == "已闭环" and d.status == "已发送" and d.sent_at
    assert db.commit.await_count == 2


async def test_rejection_feedback_can_retry_without_reopening(monkeypatch):
    w = workflow()
    w.flow.notify_on_rejection = True
    report(w)
    submit(w, {"decision": "不符合要求", "reason": "重复上报"})
    d = w.outbox[-1]
    db = Mock(commit=AsyncMock(), flush=AsyncMock())
    for attr, value in (
        ("config", w.flow),
        ("get", w.row),
        ("deliveries", [d]),
        ("next_case", w.row),
        ("next_delivery", d),
    ):
        monkeypatch.setattr(ReportingRepository, attr, AsyncMock(return_value=value))
    monkeypatch.setattr(
        service,
        "ledger_department_scope",
        AsyncMock(return_value=DepartmentScope(is_all=True)),
    )
    monkeypatch.setattr(service, "user_display_names", AsyncMock(return_value=NAMES))
    send = AsyncMock(side_effect=[TimeoutError(), "sent"])
    monkeypatch.setattr(feishu, "send", send)
    await feishu.deliver_one(db)
    assert w.row.phase == "未通过" and d.status == "失败"
    detail = await service.ReportingService(db).retry(w.row.id, CHECKER)
    assert detail.phase == "未通过" and d.status == "待发送"
    await feishu.deliver_one(db)
    assert d.status == "已发送" and d.sent_at and w.row.phase == "未通过"
    assert [call.args[2].id for call in send.await_args_list] == [d.id, d.id]
    assert not HazardState.model_validate(w.row.state).order


async def test_reporting_asgi(monkeypatch):
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1/safety")
    db = Mock(scalar=AsyncMock(return_value=uuid4()))
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_current_user] = lambda: SimpleNamespace(id=CHECKER)
    w = workflow()
    report(w)
    monkeypatch.setattr(
        api, "has_current_page_permission", AsyncMock(return_value=True)
    )
    scope = AsyncMock(return_value=DepartmentScope(is_all=True))
    monkeypatch.setattr(service, "ledger_department_scope", scope)
    monkeypatch.setattr(service, "user_display_names", AsyncMock(return_value=NAMES))
    monkeypatch.setattr(
        service,
        "bound_employee_options",
        AsyncMock(
            return_value=[
                SimpleNamespace(id=i, name=name, department="部门", employee_no="")
                for i, name in NAMES.items()
            ]
        ),
    )
    for attr, value in (
        ("config", w.flow),
        ("page", ([(w.row, 0, None)], 1)),
        ("get", w.row),
        ("deliveries", w.outbox),
        ("photo", b"image"),
    ):
        monkeypatch.setattr(ReportingRepository, attr, AsyncMock(return_value=value))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        path = "/api/v1/safety/hazard-reporting"
        detail = f"{path}/records/{w.row.id}"
        result = await client.get(path)
        assert (
            result.status_code == 200
            and result.json()["data"]["items"][0]["phase"] == "待核查"
        )
        assert (await client.get(path + "?page=0")).status_code == 422
        assert (await client.get(path + "?sheet=unknown")).status_code == 422
        assert (await client.get(path + "?sheet=reports")).json()["data"]["items"][0][
            "before"
        ] == [str(w.state.before[0])]
        receipt_case = workflow()
        report(receipt_case)
        submit(receipt_case, {"decision": "符合要求"})
        submit(receipt_case, {}, workers=[WORKER])
        index = len(receipt_case.state.activity) - 1
        paged = AsyncMock(return_value=([(receipt_case.row, 0, index)], 1))
        monkeypatch.setattr(ReportingRepository, "page", paged)
        response = await client.get(path + "?sheet=dispatch&page=2&size=1")
        assert response.status_code == 200
        assert paged.await_args.args[-3:] == (2, 1, "dispatch")
        item = response.json()["data"]["items"][0]
        assert item["receipt_index"] == index
        assert item["receipt_row"]["actor"] == "负责人"
        assert item["receipt_row"]["remark"] == "一号"
        assert "names" not in item and "activity" not in item
        result = await client.get(path + "/config")
        assert result.status_code == 200 and len(result.json()["data"]["nodes"]) == 73
        assert result.json()["data"]["flow"]["notify_on_rejection"] is False
        payload = w.flow.model_dump(mode="json")
        payload["notify_on_rejection"] = True
        result = await client.put(path + "/config", json=payload)
        assert result.status_code == 200 and result.json()["code"] == 200
        assert result.json()["data"]["notify_on_rejection"] is True
        assert result.json()["data"]["version"] == w.flow.version + 1
        invalid = {**payload, "notify_on_rejection": "false"}
        assert (await client.put(path + "/config", json=invalid)).status_code == 422
        assert result.json()["data"]["apps"] == []
        extra = dict(
            id=str(uuid4()),
            after="01.06",
            when="全部",
            title="原通知",
            copy_to=[str(OTHER)],
            message="跟进",
        )
        legacy = {**payload, "additions": [extra]}
        new = await client.put(path + "/config", json=legacy)
        assert new.status_code == 422 and "不能新增" in new.json()["detail"]
        w.flow.additions = HazardFlowConfig.model_validate(legacy).additions
        moved = {**payload, "additions": [{**extra, "after": "02.06"}]}
        assert (await client.put(path + "/config", json=moved)).status_code == 422
        db.scalar.assert_awaited_once()
        extra["message"] = "更新内容"
        result = await client.put(path + "/config", json=legacy)
        assert result.status_code == 200
        assert result.json()["data"]["additions"][0]["message"] == "更新内容"
        result = await client.put(path + "/config", json=payload)
        assert result.status_code == 200 and not result.json()["data"]["additions"]
        app_id = "cli_" + uuid4().hex
        secret = uuid4().hex
        bind = {
            **payload,
            "apps": [{"name": "台账机器人", "app_id": app_id}],
            "app_secret": secret,
        }
        assert secret not in str(redact_sensitive(bind))
        save = AsyncMock()
        monkeypatch.setattr(service, "save_apps", save)
        w.flow.mode = "停用"
        assert (await client.put(path + "/config", json=payload)).status_code == 422
        other = {**bind, "apps": []}
        assert (await client.put(path + "/config", json=other)).status_code == 422
        save.assert_not_awaited()
        w.flow.mode = "正式"
        assert (await client.put(path + "/config", json=bind)).status_code == 422
        save.assert_not_awaited()
        bind["mode"] = "停用"
        linked = await client.put(path + "/config", json=bind)
        assert (
            linked.status_code == 200 and linked.json()["data"]["apps"] == bind["apps"]
        )
        assert "app_secret" not in linked.text and secret not in linked.text
        assert save.await_args.args[1].app_secret.get_secret_value() == secret
        assert "app_secret" not in str(db.scalar.await_args.args[0].compile().params)
        save.side_effect = AppException(422, "应用不可用")
        assert (await client.put(path + "/config", json=bind)).status_code == 422
        assert (await client.put(path + "/config", json={})).status_code == 422
        assert (await client.get(detail)).json()["data"]["initial"] == ["核查"]
        assert (await client.get(f"{detail}/photos/{uuid4()}")).status_code == 404
        photo = await client.get(f"{detail}/photos/{w.state.before[0]}")
        assert (
            photo.status_code == 200 and photo.headers["content-type"] == "image/jpeg"
        )
        assert (await client.post(detail + "/retry")).status_code == 409
        scope.return_value = DepartmentScope(department_names={"二车间"})
        assert (await client.get(path + "/config")).status_code == 403
        assert (await client.put(path + "/config", json=bind)).status_code == 403
        assert (await client.get(detail)).status_code == 403
        assert (
            await client.get(f"{detail}/photos/{w.state.before[0]}")
        ).status_code == 403
        assert (await client.post(detail + "/retry")).status_code == 403
