import hashlib
import json
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, ForbiddenException, NotFoundException
from app.modules.safety.models import HazardCase
from app.modules.safety.page_scope import (
    ledger_department_scope,
    require_ledger_department,
)
from app.platform.identity.public_api import bound_employee_options, user_display_names

from .applications import resolve_app, save_apps
from .catalog import NODES, STAGES
from .repository import ReportingRepository
from .schemas import (
    HazardDelivery,
    HazardDesigner,
    HazardDetail,
    HazardDirectory,
    HazardFlowConfig,
    HazardFlowUpdate,
    HazardPage,
    HazardPerson,
    HazardState,
    HazardSummary,
    Sheet,
)
from .workflow import Workflow


def summary(
    row: HazardCase, failed: int, receipt_index: int | None = None
) -> HazardSummary:
    s = HazardState.model_validate(row.state)
    # The original report and each accepted rectification are distinct events.
    # An unaccepted receipt or a retry must not replace the latest accepted data.
    last = {a.action: a for a in s.activity}
    report = last.get("提交隐患")
    check_failed = last.get("核查未通过")
    assignment = last.get("车间派单")
    submission = last.get("整改回执已采纳")
    reviews = [
        a for a in s.activity if a.action in ("复核通过", "退回补充", "不符合要求")
    ]
    review = next(
        (
            a
            for a in reversed(reviews)
            if submission
            and a.round_no == submission.round_no
            and a.receipt == submission.receipt
        ),
        None,
    )
    last_return = next((a for a in reversed(reviews) if a.action != "复核通过"), None)
    award = last.get("核定奖励")
    closed = last.get("已通知上报人并闭环")
    return HazardSummary(
        id=row.id,
        created_at=row.created_at,
        reported_at=report.at if report else row.created_at,
        workshop=row.workshop,
        phase=row.phase,
        mode=row.mode,
        level=s.level,
        place=s.place,
        description=s.description,
        reporter=s.names.get(s.reporter, "—"),
        reporter_department=s.reporter_department,
        reporter_position=s.reporter_position,
        before=s.before,
        initial=[s.names.get(uid, "—") for uid in s.initial],
        checker=s.names.get(s.checker, "") if s.checker else "",
        checker_id=s.checker,
        initial_code=s.initial_code,
        initial_result="不符合要求"
        if check_failed
        else "符合要求"
        if s.order
        else None,
        check_reason=check_failed.remark if check_failed else "",
        leaders=[s.names.get(uid, "—") for uid in s.leaders],
        workers=[s.names.get(uid, "—") for uid in s.workers],
        dispatched_at=assignment.at if assignment else None,
        submission=submission,
        reviewed_at=reviews[-1].at if reviews else None,
        review_result=(
            None
            if not review
            else "符合要求"
            if review.action == "复核通过"
            else "退回补充"
            if review.action == "退回补充"
            else "不符合要求"
        ),
        return_reason=last_return.remark if last_return else "",
        closed_at=closed.at if closed else None,
        award=s.award,
        awarded_at=award.at if award else None,
        awarded_by=award.actor if award else "",
        award_receipt=award.receipt_id if award else None,
        # This event is written only after delivery to the original reporter.
        notified_at=closed.at if closed else None,
        receipt_index=receipt_index,
        receipt_row=s.activity[receipt_index] if receipt_index is not None else None,
        pending=[s.names.get(i, "未绑定") for i in s.assignees],
        round_no=s.round_no,
        due=s.due,
        amount=s.amount,
        failed=failed,
    )


class ReportingService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = ReportingRepository(db)

    async def global_config(self) -> None:
        if not (await ledger_department_scope(self.db)).is_all:
            raise ForbiddenException("仅全厂范围的配置管理员可操作")

    async def designer(self) -> HazardDesigner:
        await self.global_config()
        from .listener import is_connected

        flow = await self.repo.config()
        return HazardDesigner(
            flow=flow,
            bot_connected=bool(flow.apps) and await is_connected(),
            nodes=list(NODES.values()),
            stages=STAGES,
            people=[]
            if flow.apps
            else [
                HazardPerson.model_validate(p, from_attributes=True)
                for p in await bound_employee_options(self.db)
            ],
        )

    async def directory(
        self,
        *,
        can_import: bool,
        revision: str | None = None,
        actor: UUID | None = None,
    ) -> HazardDirectory:
        """Preview the saved bot's scope. Only the explicit admin POST can import."""
        from app.platform.audit.models import AuditLog
        from app.platform.identity.public_api import (
            FeishuDirectoryEntry,
            import_directory_employees,
            match_directory_employees,
        )

        from .directory import load_directory

        await self.global_config()
        if revision is not None and (actor is None or not can_import):
            raise ForbiddenException("仅系统管理员可补齐飞书人员")
        flow = await self.repo.config()
        bot = await resolve_app(self.repo, flow, "start")
        if bot is None:
            raise AppException(409, "请先绑定并保存隐患台账专属应用")
        remote = await load_directory(bot)
        preview_only = any(p.preview_only for p in remote)
        if preview_only and revision is not None:
            raise ForbiddenException("仅授权个人时不能同步员工，请先核对公司范围")
        entries = [
            FeishuDirectoryEntry(
                p.user_id, p.union_id, p.name, p.department, p.employee_no
            )
            for p in remote
        ]
        bound, candidates = await match_directory_employees(self.db, entries)
        if preview_only:
            candidates = []

        def snapshot() -> str:
            # Require a new preview if either Feishu's scope or local bindings changed.
            body = [
                bot.app_id,
                sorted(
                    (e.user_id, e.union_id, e.name, e.department, e.employee_no)
                    for e in entries
                ),
                sorted(str(p.id) for p in bound),
                sorted(e.user_id for e in candidates),
            ]
            return hashlib.sha256(json.dumps(body).encode()).hexdigest()

        if revision is not None and actor is not None:
            if revision != snapshot() or not candidates:
                raise AppException(409, "可同步人员已变化，请刷新后核对")
            created = await import_directory_employees(self.db, candidates, actor)
            if created != len(candidates):
                raise AppException(409, "人员绑定已变化，请刷新后核对")
            self.db.add(
                AuditLog(
                    user_id=actor,
                    method="POST",
                    path="/api/v1/safety/hazard-reporting/directory/sync",
                    status_code=200,
                    resource_type="external_identity_binding",
                    action="sync_hazard_reporting_directory",
                    extra={
                        "version": flow.version,
                        "visible": len(entries),
                        "created": created,
                    },
                )
            )
            await self.db.flush()
            bound, candidates = await match_directory_employees(self.db, entries)
        return HazardDirectory(
            people=[
                HazardPerson.model_validate(p, from_attributes=True) for p in bound
            ],
            visible=len(entries),
            importable=len(candidates),
            can_import=can_import and not preview_only,
            revision=snapshot(),
        )

    async def publish(self, update: HazardFlowUpdate, actor: UUID) -> HazardFlowConfig:
        await self.global_config()
        current = await self.repo.config()
        if current.version != update.version:
            raise AppException(409, "配置已变更，请刷新")
        flow = HazardFlowConfig.model_validate(update.model_dump())
        if flow.apps and not current.apps and flow.mode != "停用":
            raise AppException(422, "请先在停用状态保存专属应用，核对飞书人员后再启用")
        if (
            flow.mode != "停用"
            and not flow.apps
            and (current.version == 0 or current.mode == "停用")
        ):
            raise AppException(422, "请先配置隐患台账专属应用")
        if flow.additions:
            # Legacy notices may be edited or removed, never inserted or moved.
            retained = {item.id for item in flow.additions}
            positions = [(a.id, a.after) for a in current.additions if a.id in retained]
            if positions != [(a.id, a.after) for a in flow.additions]:
                raise AppException(422, "不能新增或移动通知节点")
        selected = {uid for ids in flow.assignments() for uid in ids}
        if selected:
            previous = {uid for ids in current.assignments() for uid in ids}
            if current.apps and (flow.mode != "停用" or selected - previous):
                available = {
                    p.id for p in (await self.directory(can_import=False)).people
                }
            elif current.apps:
                # Allow an emergency stop even while the Feishu API is unavailable.
                available = previous
            else:
                available = {p.id for p in await bound_employee_options(self.db)}
            if selected - available:
                raise AppException(422, "请选择有效的飞书员工")
        if current.apps or update.apps:
            await save_apps(self.db, update, current, actor)
        return await self.repo.publish(flow, actor)

    async def page(
        self,
        keyword: str,
        phase: str,
        mode: str,
        page: int,
        size: int,
        manager: bool,
        sheet: Sheet = "reports",
    ) -> HazardPage:
        scope = await ledger_department_scope(self.db)
        rows, total = await self.repo.page(
            scope, keyword.strip(), phase, mode, page, size, sheet
        )
        return HazardPage(
            items=[summary(r, n, index) for r, n, index in rows],
            total=total,
            can_manage=manager and scope.is_all,
        )

    async def record(self, case_id: UUID, *, lock: bool = False) -> HazardCase:
        row = await self.repo.get(case_id, lock=lock)
        if row.phase == "草稿":
            raise NotFoundException("上报记录")
        require_ledger_department(await ledger_department_scope(self.db), row.workshop)
        return row

    async def detail(self, case_id: UUID) -> HazardDetail:
        row = await self.record(case_id)
        s = HazardState.model_validate(row.state)
        deliveries = await self.repo.deliveries(case_id)
        return HazardDetail(
            **summary(row, sum(d.status == "失败" for d in deliveries)).model_dump(),
            order=s.order,
            activity=s.activity,
            deliveries=[
                HazardDelivery(
                    title=d.title,
                    recipient=s.names.get(d.recipient, "—"),
                    status=d.status,
                    sent_at=d.sent_at,
                    error=d.error,
                )
                for d in deliveries
                if d.node != "start"
            ],
        )

    async def photo(self, case_id: UUID, photo_id: UUID) -> bytes:
        row = await self.record(case_id)
        if not any(
            photo_id in a.photos for a in HazardState.model_validate(row.state).activity
        ):
            raise NotFoundException("已采纳照片")
        return await self.repo.photo(case_id, photo_id)

    async def retry(self, case_id: UUID, actor: UUID) -> HazardDetail:
        await self.global_config()
        row = await self.record(case_id, lock=True)
        current = await self.repo.config()
        if current.mode != row.mode or current.mode == "停用":
            raise AppException(409, "当前模式与原单不符")
        restore = row.phase in ("待配置核查", "待分配")
        workflow = Workflow(
            row, current if restore else await self.repo.config(row.version)
        )
        workflow.state.names.update(await user_display_names(self.db, {actor}))
        row.updated_by = actor
        if restore:
            row.version = current.version
            recipients = {u for ids in current.assignments() for u in ids}
            workflow.state.names.update(await user_display_names(self.db, recipients))
            path = workflow.route(inspection=row.phase == "待配置核查")
            if row.phase in ("待配置核查", "待分配"):
                raise AppException(409, "分工仍未配置")
            workflow.log("恢复分配", path, actor=actor)
        else:
            failed = [
                d
                for d in await self.repo.deliveries(case_id)
                if d.status == "失败" and (not d.task or d.task == workflow.state.task)
            ]
            if not failed:
                raise AppException(409, "没有可重试通知")
            for item in failed:
                item.status = "待发送"
                item.error = ""
                item.updated_by = actor
            workflow.log("重试失败通知", [], actor=actor)
        self.db.add_all(workflow.outbox)
        await self.db.flush()
        return await self.detail(case_id)
