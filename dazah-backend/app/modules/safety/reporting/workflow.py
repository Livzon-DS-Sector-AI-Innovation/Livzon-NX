"""Transitions run under a single case lock. Outgoing cards commit with the state."""

import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from app.core.exceptions import AppException, ForbiddenException
from app.modules.safety.models import HazardCase, HazardDispatch

from .catalog import NODES
from .schemas import HazardActivity, HazardFlowConfig, HazardState

TASKS = {
    "草稿": {"start"},
    "待核查": {"01.06"},
    "待派单": {"02.06"},
    "待整改": {"03.06", "05.07", "05.11"},
    "待复核": {"04.09"},
    "待核奖": {"05.16", "05.21"},
}


def steps(stage: int, start: int, end: int) -> list[str]:
    return [f"{stage:02}.{i:02}" for i in range(start, end + 1)]


def required(value: str, limit: int = 1000) -> str:
    value = value.strip()
    if not value or len(value) > limit:
        raise AppException(422, f"请填写必填项，每项最多 {limit} 字")
    return value


class Workflow:
    def __init__(self, row: HazardCase, flow: HazardFlowConfig):
        self.row = row
        self.state = HazardState.model_validate(row.state)
        self.flow = flow
        self.outbox: list[HazardDispatch] = []
        if flow.mode == "停用" or flow.mode != row.mode:
            raise AppException(409, "该单所属流程已暂停")

    def save(self) -> None:
        self.row.state = self.state.model_dump(mode="json")

    def queue(
        self,
        key: str,
        people: list[UUID],
        *,
        task: bool = False,
        title: str = "",
        message: str = "",
    ) -> None:
        cfg = self.flow.settings.get(key)
        if key == "start":
            initial = self.flow.settings.get("01.01")
            title = initial.title if initial else "隐患台账上报"
            message = initial.message if initial else ""
        elif key in NODES:
            title = cfg.title if cfg else NODES[key].title
            message = cfg.message if cfg else ""
        targets = self.flow.testers if self.row.mode == "测试" else people
        if self.row.mode == "测试" and key in {
            "start",
            "initial_rejection",
            "04.09",
            "04.11",
            "03.06",
            "05.07",
            "05.11",
            "06.06",
            "06.12",
        }:
            targets = [p for p in people if p in self.flow.testers]
        for uid in dict.fromkeys(targets):
            self.outbox.append(
                HazardDispatch(
                    id=uuid4(),
                    case_id=self.row.id,
                    recipient=uid,
                    node=key,
                    title=title,
                    content=message,
                    task=self.state.task if task else None,
                    status="待发送",
                    error="",
                    created_at=datetime.now(UTC),
                    created_by=self.row.updated_by,
                )
            )

    def log(
        self,
        action: str,
        path: list[str],
        *,
        actor: UUID | None = None,
        remark: str = "",
        measures: str = "",
        control: str = "",
        photos: list[UUID] | None = None,
        receipt: UUID | None = None,
        task_id: UUID | None = None,
        receipt_id: UUID | None = None,
        round_no: int | None = None,
        audit_only: bool = False,
    ) -> None:
        state = self.state
        state.activity.append(
            HazardActivity(
                at=datetime.now(UTC),
                actor=state.names[actor] if actor else "系统",
                action=action,
                round_no=state.round_no if round_no is None else round_no,
                steps=path,
                remark=remark,
                measures=measures,
                control=control,
                photos=photos or [],
                receipt=receipt,
                task_id=task_id,
                receipt_id=receipt_id,
            )
        )
        if audit_only:
            self.save()
            return
        # Dispatch in traversal order, including multiple notifications at a given step.
        # The database worker uses created_at to restore this order after commit.
        ordered: list[HazardDispatch] = []
        for key in path:
            ordered.extend(d for d in self.outbox if d.node == key)
            before = len(self.outbox)
            setting = self.flow.settings.get(key)
            if setting and setting.copy_to:
                self.queue(
                    "copy:" + key,
                    setting.copy_to,
                    title=setting.title,
                    message=setting.message,
                )
            for extra in self.flow.additions:
                if extra.after == key and extra.when in ("全部", state.level):
                    self.queue(
                        str(extra.id),
                        extra.copy_to,
                        title=extra.title,
                        message=extra.message,
                    )
            ordered.extend(self.outbox[before:])
        if ordered:
            self.outbox = [d for d in self.outbox if d not in ordered] + ordered
            now = datetime.now(UTC)
            for index, dispatch in enumerate(self.outbox):
                dispatch.created_at = now + timedelta(microseconds=index)
        self.save()

    def assign(
        self, phase: str, node: str, people: list[UUID], code: UUID | None = None
    ) -> None:
        self.row.phase = phase
        self.state.task = code or uuid4()
        self.queue(node, people, task=True)
        self.state.assignees = [
            d.recipient for d in self.outbox if d.task == self.state.task
        ]

    def stop(self, phase: str) -> None:
        self.row.phase = phase
        self.state.task = None
        self.state.assignees = []

    def check(self, delivery: HazardDispatch, actor: UUID) -> None:
        if (
            delivery.case_id != self.row.id
            or delivery.recipient != actor
            or not delivery.task
        ):
            raise ForbiddenException("仅限本人办理")
        if (
            delivery.task != self.state.task
            or delivery.node not in TASKS.get(self.row.phase, set())
            or actor not in self.state.assignees
        ):
            raise AppException(409, "任务已处理或回执已失效，请查看最新卡片")
        if self.row.phase == "待复核" and (
            self.state.checker != actor or self.state.receipt != delivery.task
        ):
            raise ForbiddenException("仅原核查人可复核本轮回执")
        if self.row.phase == "待核奖" and (
            self.state.award != delivery.task
            or delivery.node != ("05.16" if self.state.level == "一般" else "05.21")
        ):
            raise AppException(409, "核定码或隐患等级不匹配")

    def route(self, *, inspection: bool) -> list[str]:
        matches = [w for w in self.flow.workshops if w.name == self.row.workshop]
        s = self.state
        if inspection:
            s.initial = matches[0].checkers if len(matches) == 1 else []
            if not s.initial:
                self.stop("待配置核查")
                self.queue("01.07", self.flow.exceptions)
                return ["01.03", "01.04", "01.07"]
            self.assign("待核查", "01.06", s.initial)
            s.initial_code = s.task
            return steps(1, 3, 6)
        s.leaders = matches[0].leaders if len(matches) == 1 else []
        if not s.leaders:
            self.stop("待分配")
            self.queue("02.08", self.flow.exceptions)
            return ["02.03", "02.04", "02.08"]
        self.assign("待派单", "02.06", s.leaders)
        return steps(2, 3, 6)

    def reject(self, delivery: HazardDispatch, actor: UUID, reason: str) -> None:
        """Audit a verified recipient's refused receipt without advancing the order."""
        if (
            delivery.recipient != actor
            or delivery.case_id != self.row.id
            or not delivery.task
        ):
            raise ForbiddenException()
        if delivery.node in TASKS["待派单"]:
            node = "03.03"
        elif delivery.node in TASKS["待整改"]:
            if self.state.task == delivery.task:
                node = "04.14"
            elif self.row.phase == "待复核":
                node = "04.13"
            else:
                node = "04.12"
        elif delivery.node == "04.09":
            node = "05.22"
        elif delivery.node in TASKS["待核奖"]:
            node = "06.16"
        else:
            return
        # A late response belongs to the round of the card, even if the case
        # has meanwhile moved on. A legacy card with no known round stays unnumbered.
        number = self.state.round_no
        if delivery.task != self.state.task:
            number = next(
                (
                    event.round_no
                    for event in self.state.activity
                    if event.task_id == delivery.task or event.receipt == delivery.task
                ),
                0,
            )
        self.log(
            "回执不采纳",
            [node],
            actor=actor,
            remark=reason,
            receipt=delivery.task,
            task_id=delivery.task,
            receipt_id=uuid4(),
            round_no=number,
            # A failed assignment must never fire successful dispatch notifications.
            audit_only=node == "03.03",
        )

    def submit(
        self,
        delivery: HazardDispatch,
        actor: UUID,
        form: dict[str, str],
        photos: list[UUID],
        workers: list[UUID],
    ) -> None:
        self.check(delivery, actor)
        phase = self.row.phase
        s = self.state
        decision = form.get("decision", "")
        reason = form.get("reason", "").strip()
        if (
            phase == "待核查"
            and decision == "不符合要求"
            and self.flow.notify_on_rejection
            and not 1 <= len(reason) <= 1000
        ):
            raise AppException(422, "请填写初核未通过原因，最多 1000 字")
        self.row.updated_by = actor
        if phase == "草稿":
            shop = required(form.get("workshop", ""), 80)
            level = form.get("level")
            if shop not in {w.name for w in self.flow.workshops} or level not in (
                "一般",
                "重大",
            ):
                raise AppException(422, "车间或等级无效")
            s.description = required(form.get("description", ""))
            s.place = required(form.get("place", ""), 120)
            s.level = "一般" if level == "一般" else "重大"
            s.before = photos
            self.row.workshop = shop
            self.queue("01.02", self.flow.alerts)
            self.log(
                "提交隐患",
                ["01.01", "01.02", *self.route(inspection=True)],
                actor=actor,
                photos=photos,
            )
        elif phase == "待核查":
            if (
                decision not in ("符合要求", "不符合要求")
                or s.order
                or not s.description
            ):
                raise AppException(409, "核查结论无效或已建单")
            s.checker = actor
            s.initial_code = delivery.task
            if decision == "不符合要求":
                self.stop("未通过")
                if self.flow.notify_on_rejection:
                    note = self.flow.rejection_message
                    self.queue(
                        "initial_rejection",
                        [s.reporter],
                        title="隐患初核未通过",
                        message=f"{note}\n未通过原因  {reason}".strip(),
                    )
                self.log(
                    "核查未通过",
                    [],
                    actor=actor,
                    remark=reason[:1000],
                    receipt=delivery.task,
                )
                return
            s.order = uuid4()
            self.log(
                "核查通过并建单",
                ["02.01", "02.02", *self.route(inspection=False)],
                actor=actor,
            )
        elif phase == "待派单":
            if not workers or len(workers) > 50 or not s.order or s.workers:
                raise AppException(422, "请在待派单的原单上选择 1 至 50 名整改人员")
            if self.row.mode == "测试" and not set(workers).issubset(self.flow.testers):
                raise AppException(422, "测试派单仅能选择已配置的测试人")
            try:
                s.due = date.fromisoformat(form["due"]) if form.get("due") else None
            except ValueError as exc:
                raise AppException(422, "预计整改日期无效") from exc
            s.round_no = 1
            s.workers = list(dict.fromkeys(workers))
            self.assign("待整改", "03.06", s.workers)
            self.log(
                "车间派单",
                steps(3, 1, 6),
                actor=actor,
                remark="、".join(s.names[w] for w in s.workers),
                receipt=s.task,
                task_id=delivery.task,
                receipt_id=uuid4(),
            )
        elif phase == "待整改":
            if actor not in s.workers or not photos or not s.checker:
                raise AppException(422, "请由原名单人员回复本轮卡片上传整改照片")
            measures = required(form.get("measures", ""))
            control = required(form.get("control", ""))
            s.receipt = uuid4()
            self.assign("待复核", "04.09", [s.checker], s.receipt)
            self.log(
                "整改回执已采纳",
                steps(4, 1, 9),
                actor=actor,
                measures=measures,
                control=control,
                photos=photos,
                receipt=s.receipt,
                task_id=delivery.task,
                receipt_id=s.receipt,
            )
        elif phase == "待复核":
            path = steps(5, 1, 3)
            if decision in ("退回补充", "不符合要求"):
                reason = required(reason)
                start = 4 if decision == "退回补充" else 8
                self.assign("待整改", f"05.{start + 3:02}", s.workers)
                self.log(
                    decision,
                    path + steps(5, start, start + 3),
                    actor=actor,
                    remark=reason,
                    receipt=s.receipt,
                    task_id=delivery.task,
                    receipt_id=uuid4(),
                )
                s.round_no += 1
                s.receipt = None
                self.save()
            elif decision == "符合要求":
                general = s.level == "一般"
                start = 12 if general else 17
                s.award = uuid4()
                self.assign(
                    "待核奖",
                    f"05.{start + 4}",
                    self.flow.general if general else self.flow.major,
                    s.award,
                )
                self.log(
                    "复核通过",
                    path + steps(5, start, start + 4),
                    actor=actor,
                    receipt=s.receipt,
                    task_id=delivery.task,
                    receipt_id=uuid4(),
                )
            else:
                raise AppException(422, "请选择复核结论")
        elif phase == "待核奖":
            amount = form.get("amount", "").strip()
            if (
                not re.fullmatch(r"[0-9]{1,10}(?:[.][0-9]{1,2})?", amount)
                or s.amount is not None
            ):
                raise AppException(422, "请输入非负金额，最多两位小数")
            s.amount = f"{Decimal(amount):.2f}"
            start = 4 if s.level == "一般" else 10
            self.stop("待通知")
            self.queue(f"06.{start + 2:02}", [s.reporter])
            self.log(
                "核定奖励",
                steps(6, 1, 3) + steps(6, start, start + 1),
                actor=actor,
                remark=s.amount + " 元",
                receipt=s.award,
                task_id=delivery.task,
                receipt_id=uuid4(),
            )

    def delivered(self, dispatch: HazardDispatch) -> None:
        s = self.state
        node = dispatch.node
        if dispatch.task and s.task == dispatch.task and node in ("02.06", "04.09"):
            key = "02.07" if node == "02.06" else "04.10"
            if any(key in a.steps and a.round_no == s.round_no for a in s.activity):
                return
            if node == "04.09":
                self.queue("04.11", s.workers)
                self.log("已发送复核通知", ["04.10", "04.11"])
            else:
                self.log("已通知车间派单", ["02.07"])
        elif (
            self.row.phase == "待通知"
            and node in ("06.06", "06.12")
            and dispatch.recipient == s.reporter
        ):
            self.stop("已闭环")
            start = 6 if node == "06.06" else 12
            self.log("已通知上报人并闭环", steps(6, start, start + 3), receipt=s.award)
