from unittest.mock import AsyncMock, MagicMock, Mock
from uuid import uuid4

from app.modules.safety.reporting import feishu
from app.modules.safety.reporting.schemas import HazardState
from app.modules.safety.reporting.workflow import Workflow
from app.platform.identity.public_api import BoundEmployee
from tests.modules.safety.test_hazard_reporting import (
    CHECKER,
    NAMES,
    REPORTER,
    WORKER,
    report,
    submit,
    workflow,
)


async def test_reporting_captures_bound_employee_at_submission(monkeypatch):
    flow = workflow().flow
    db = Mock(commit=AsyncMock())
    repo = Mock(
        db=db,
        create_once=AsyncMock(return_value=True),
        config=AsyncMock(return_value=flow),
        images=AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(
        feishu, "user_display_names", AsyncMock(return_value=NAMES.copy())
    )
    reporter = BoundEmployee(REPORTER, "上报人", "原部门", "", "原岗位")
    await feishu.start(repo, reporter, "source", flow)
    row = repo.create_once.await_args.args[0]
    draft = HazardState.model_validate(row.state)
    assert (draft.reporter_department, draft.reporter_position) == ("原部门", "原岗位")
    assert draft.initial_code is None

    factory = MagicMock()
    factory.return_value.__aenter__.return_value = db
    monkeypatch.setattr(feishu, "async_session_factory", factory)
    monkeypatch.setattr(feishu, "ReportingRepository", lambda session: repo)
    monkeypatch.setattr(feishu, "reply", AsyncMock())
    repo.get = AsyncMock(return_value=row)

    async def send_form(actor, form):
        cards = db.add_all.call_args.args[0]
        card = next(c for c in cards if c.task and c.recipient == actor.id)
        repo.by_message = AsyncMock(return_value=card)
        monkeypatch.setattr(feishu, "employee", AsyncMock(return_value=actor))
        await feishu.handle(
            {"context": {"open_message_id": "message"}, "action": {"form_value": form}},
            {"action": "submit", "dispatch": str(card.id)},
        )
        return card.task

    await send_form(
        BoundEmployee(REPORTER, "上报人", "设备部", "", "维修工"),
        {
            "workshop": "一车间",
            "description": "管道泄漏",
            "level": "一般",
            "place": "东侧",
            "reporter_department": "伪造部门",
            "reporter_position": "伪造岗位",
        },
    )
    reported = HazardState.model_validate(row.state)
    assert reported.initial_code == reported.task and reported.task
    assert reported.reporter_department == "设备部" and row.workshop == "一车间"
    assert reported.reporter_position == "维修工"
    task = await send_form(
        BoundEmployee(CHECKER, "核查", "安全部", "", "安全员"),
        {"decision": "符合要求"},
    )
    checked = HazardState.model_validate(row.state)
    assert task == reported.initial_code == checked.initial_code
    assert (
        checked.reporter_department == "设备部"
        and checked.reporter_position == "维修工"
    )
    assert checked.task != task and row.phase == "待派单"


def test_legacy_pending_inspection_uses_its_original_card_code():
    w = workflow()
    report(w)
    code = w.state.task
    for field in ("reporter_department", "reporter_position", "initial_code"):
        w.row.state.pop(field)
    for entry in w.row.state["activity"]:
        entry.pop("task_id")
        entry.pop("receipt_id")
    old = Workflow(w.row, w.flow)
    old.outbox = w.outbox
    assert old.state.initial_code is None
    assert not old.state.reporter_department and not old.state.reporter_position
    submit(old, {"decision": "不符合要求"})
    assert old.state.initial_code == code and old.state.task is None
    assert all(a.task_id is None and a.receipt_id is None for a in old.state.activity)


def test_receipts_keep_source_task_and_unique_receipt_through_multiple_rounds():
    w = workflow()
    report(w, "重大")
    initial = submit(w, {"decision": "符合要求"})
    seen = set()

    def check_receipt(card, legacy_receipt, *, material=False):
        saved = HazardState.model_validate(w.row.state)
        assert saved.initial_code == initial.task
        entry = saved.activity[-1]
        assert entry.task_id == card.task and entry.task_id
        assert entry.receipt == legacy_receipt
        assert entry.receipt_id and entry.receipt_id not in seen
        assert (entry.receipt_id == entry.receipt) == material
        seen.add(entry.receipt_id)

    assigned = submit(w, {}, workers=[WORKER])
    check_receipt(assigned, w.state.task)
    for decision in ("退回补充", "不符合要求", "符合要求"):
        submitted = submit(w, {"measures": "修复", "control": "监护"}, [uuid4()])
        effective = w.state.receipt
        check_receipt(submitted, effective, material=True)
        w.reject(submitted, WORKER, "同轮重复")
        check_receipt(submitted, submitted.task)
        review = submit(w, {"decision": decision, "reason": "检查意见"})
        assert review.task == effective
        check_receipt(review, effective)
        reviewed_round = w.state.activity[-1].round_no
        w.reject(review, CHECKER, "旧卡片")
        check_receipt(review, review.task)
        assert w.state.activity[-1].round_no == reviewed_round
    award = submit(w, {"amount": "0"})
    check_receipt(award, w.state.award)
    w.reject(award, award.recipient, "重复核奖")
    check_receipt(award, award.task)
    assert len(seen) == 15 and w.row.phase == "待通知"
    w.delivered(w.outbox[-1])
    assert w.row.phase == "已闭环"
    assert sum(a.receipt_id is not None for a in w.state.activity) == len(seen)
