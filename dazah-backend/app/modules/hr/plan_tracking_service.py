"""培训计划跟踪 Service."""

import hashlib
import logging
import re
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.hr.models import (
    AnnualTrainingPlan,
    AnnualTrainingPlanItem,
    PlanTrackingRecord,
    TrainingSession,
)
from app.modules.hr.plan_tracking_repository import PlanTrackingRepository

logger = logging.getLogger(__name__)

MAX_TRACKING_ADDITIONS = 50


class TrainingTrackingBasisChanged(HTTPException):
    def __init__(self) -> None:
        super().__init__(409, "培训核对依据已变化，请重新核对并确认")


class TrainingTrackingPeriod(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    department: str = Field(min_length=1, max_length=64)
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)


class TrainingTrackingBackfill(TrainingTrackingPeriod):
    basis: str = Field(pattern=r"^[a-f0-9]{64}$")


class TrainingTrackingFinding(BaseModel):
    plan_item_id: UUID
    title: str
    audience: str | None
    training_type: str | None
    assessment_method: str | None
    sort_order: int | None
    tracking_ids: list[UUID]
    sessions: str
    status: str


class TrainingTrackingReview(BaseModel):
    period: TrainingTrackingPeriod
    plan_id: UUID | None
    findings: list[TrainingTrackingFinding]

    def summary(self) -> str:
        period = self.period
        title = f"{period.department} {period.year}年{period.month}月培训核对"
        if self.plan_id is None:
            return f"{title}：未找到部门级年度培训计划，无可补录项目。"
        counts = {"已完成": 0, "未完成": 0, "待核实": 0, "缺跟踪记录": 0}
        for finding in self.findings:
            counts[finding.status] += 1
        details = "、".join(f"{label} {count} 项" for label, count in counts.items())
        return f"{title}：当月计划 {len(self.findings)} 项，{details}。"

    def basis(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def _parse_month_int(value: str | None) -> int | None:
    """归一化月份字符串为整数月，兼容 "1"/"01"/"1月" 等格式."""
    if not value:
        return None
    m = re.search(r"\d{1,2}", str(value))
    if not m:
        return None
    try:
        month = int(m.group())
    except ValueError:
        return None
    return month if 1 <= month <= 12 else None


def _format_session_time(session: TrainingSession) -> str:
    """格式化单场培训时间为「日期 时间段」（如 8月15日 14:00-16:00）."""
    if not session.training_date:
        return ""
    text = f"{session.training_date.month}月{session.training_date.day}日"
    if session.time_start and session.time_end:
        text += f" {session.time_start}-{session.time_end}"
    elif session.time_start:
        text += f" {session.time_start}"
    return text


class PlanTrackingService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = PlanTrackingRepository(session)
        self.session = session

    async def list_records(
        self,
        page: int = 1,
        page_size: int = 20,
        plan_id: UUID | None = None,
        dept_alias_set: set[str] | None = None,
    ) -> tuple[list[PlanTrackingRecord], int]:
        return await self.repo.list_records(
            page=page,
            page_size=page_size,
            plan_id=plan_id,
            dept_alias_set=dept_alias_set,
        )

    async def get_by_id(self, record_id: UUID) -> PlanTrackingRecord | None:
        return await self.repo.get_by_id(record_id)

    async def create(self, data: dict[str, Any]) -> PlanTrackingRecord:
        source = data.get("plan_item_id")
        year, month, level = (data.get(key) for key in ("year", "month", "plan_level"))
        period = _parse_month_int(month)
        if source is not None and year and level and period:
            await self.repo.lock_period(year, period, level)
            existing = await self.repo.list_by_period(
                year, period, level, data.get("department")
            )
            if any(row.plan_item_id == source for row in existing):
                raise HTTPException(409, "该计划明细已有当月跟踪记录")
        record = PlanTrackingRecord(**data)
        return await self.repo.create(record)

    async def update(
        self, record_id: UUID, data: dict[str, Any]
    ) -> PlanTrackingRecord | None:
        record = await self.repo.get_by_id(record_id)
        if not record:
            return None
        await self.repo.update(record, data)
        # updated_at 由服务端 onupdate 生成，flush 后处于过期态；
        # 显式刷新避免响应序列化时触发异步懒加载（MissingGreenlet）
        await self.session.refresh(record)
        return record

    async def delete(self, record_id: UUID) -> bool:
        record = await self.repo.get_by_id(record_id)
        if not record:
            return False
        await self.repo.delete(record)
        return True

    # ─── 按年按月自动录入（公司级/部门级）───

    async def _find_period_plans(
        self,
        year: int,
        plan_level: str,
        department: str | None,
        dept_alias_set: set[str] | None = None,
    ) -> list[AnnualTrainingPlan]:
        """查找年度+级别(+部门)的计划；公司级取最新一个，部门级按部门去重取最新."""
        query = (
            select(AnnualTrainingPlan)
            .options(selectinload(AnnualTrainingPlan.items))
            .where(
                AnnualTrainingPlan.is_deleted.is_(False),
                AnnualTrainingPlan.year == year,
                AnnualTrainingPlan.plan_level == plan_level,
            )
        )
        if plan_level == "部门级" and department:
            query = query.where(AnnualTrainingPlan.department == department)
        elif plan_level == "部门级" and dept_alias_set is not None:
            # 部门级数据隔离：部门级汇总仅包含可见部门
            query = query.where(AnnualTrainingPlan.department.in_(dept_alias_set))
        query = query.order_by(
            AnnualTrainingPlan.department.asc(), AnnualTrainingPlan.created_at.desc()
        )
        result = await self.session.execute(query)
        plans = list(result.scalars().all())
        if plan_level == "公司级":
            # 公司级取最新创建的一个计划（查询已按 created_at.desc 排序）
            return plans[:1]
        # 部门级：同一部门多个计划时取最新者，全部部门汇总
        seen: set[str] = set()
        out: list[AnnualTrainingPlan] = []
        for p in plans:
            if p.department in seen:
                continue
            seen.add(p.department)
            out.append(p)
        return out

    async def _aggregate_sessions(self, plan_item_ids: list[UUID]) -> dict[UUID, str]:
        """按计划明细聚合关联培训资料（TrainingSession）的多场时间，每场一行."""
        if not plan_item_ids:
            return {}
        query = (
            select(TrainingSession)
            .where(
                TrainingSession.is_deleted.is_(False),
                TrainingSession.plan_item_id.in_(plan_item_ids),
            )
            .order_by(
                TrainingSession.training_date.asc(), TrainingSession.created_at.asc()
            )
        )
        result = await self.session.execute(query)
        grouped: dict[UUID, list[str]] = {}
        for s in result.scalars().all():
            line = _format_session_time(s)
            if line and s.plan_item_id:
                grouped.setdefault(s.plan_item_id, []).append(line)
        return {k: "\n".join(v) for k, v in grouped.items()}

    async def review_department_period(
        self, period: TrainingTrackingPeriod
    ) -> TrainingTrackingReview:
        plans = await self._find_period_plans(period.year, "部门级", period.department)
        if not plans:
            return TrainingTrackingReview(period=period, plan_id=None, findings=[])
        plan = plans[0]
        items = sorted(
            (item for item in plan.items if not item.is_deleted
             and _parse_month_int(item.training_month or item.month) == period.month),
            key=lambda item: (item.sort_order or 0, item.id),
        )
        sessions = await self._aggregate_sessions([item.id for item in items])
        rows = await self.repo.list_by_period(
            period.year, period.month, "部门级", period.department
        )
        by_item: dict[UUID, list[PlanTrackingRecord]] = {}
        manual_titles = set()
        for row in rows:
            if row.plan_item_id is not None:
                by_item.setdefault(row.plan_item_id, []).append(row)
            elif row.training_content:
                manual_titles.add(row.training_content.strip())
        findings = [
            self._review_finding(
                item, by_item.get(item.id, []), sessions, manual_titles
            )
            for item in items
        ]
        return TrainingTrackingReview(period=period, plan_id=plan.id, findings=findings)

    @staticmethod
    def _review_finding(
        item: AnnualTrainingPlanItem,
        rows: list[PlanTrackingRecord],
        sessions: dict[UUID, str],
        manual_titles: set[str],
    ) -> TrainingTrackingFinding:
        title = (item.content_textbook or item.content_and_textbook or "").strip()
        status = "待核实"
        if not rows and title and title not in manual_titles:
            status = "缺跟踪记录"
        elif len(rows) == 1 and rows[0].is_completed is not None:
            status = "已完成" if rows[0].is_completed else "未完成"
        return TrainingTrackingFinding(
            plan_item_id=item.id, title=title,
            audience=item.target_audience_new or item.target_audience,
            training_type=item.training_type, assessment_method=item.assessment_method,
            sort_order=item.sort_order, tracking_ids=sorted(row.id for row in rows),
            sessions=sessions.get(item.id, ""), status=status,
        )

    async def backfill_department_period(
        self, request: TrainingTrackingBackfill
    ) -> list[UUID]:
        period = TrainingTrackingPeriod.model_validate(
            request.model_dump(exclude={"basis"})
        )
        await self.repo.lock_period(period.year, period.month, "部门级")
        review = await self.review_department_period(period)
        if review.basis() != request.basis:
            raise TrainingTrackingBasisChanged()
        missing = [item for item in review.findings if item.status == "缺跟踪记录"]
        if len(missing) > MAX_TRACKING_ADDITIONS:
            raise HTTPException(409, "本次可补录的培训项目超过上限，请在人事页面处理")
        ids = []
        for item in missing:
            audience = f"{period.department} {item.audience}" if item.audience else None
            sessions = item.sessions or None
            # Keep evidence that exceeds the column limit in the report.
            actual_time = sessions if sessions and len(sessions) <= 64 else None
            row = await self.repo.create(PlanTrackingRecord(
                plan_id=review.plan_id, plan_item_id=item.plan_item_id,
                year=period.year, month=str(period.month),
                department=period.department, plan_level="部门级",
                training_content=item.title, target_audience=audience,
                training_type=item.training_type,
                tracking_assessment_method=item.assessment_method,
                sort_order=item.sort_order, actual_time=actual_time,
                sessions_snapshot=actual_time,
                is_completed=None,
            ))
            ids.append(row.id)
        if ids:
            await self.session.execute(sa_update(PlanTrackingRecord).where(
                PlanTrackingRecord.id.in_(ids)
            ).values(is_completed=None))
        return ids

    async def sync_period(
        self,
        year: int,
        month: int,
        plan_level: str,
        department: str | None = None,
        dept_alias_set: set[str] | None = None,
    ) -> list[PlanTrackingRecord]:
        """幂等自动录入：将年度计划当月明细补录为跟踪记录，并汇总培训会话时间.

        - 部门级未指定部门时全部部门汇总；培训对象前拼接部门（如「QA 全员」）
        - 实际培训时间自动汇总关联培训资料的多场时间（每场一行）；
          仅在为空或等于上次汇总值时回填，手工修改过的不覆盖
        """
        await self.repo.lock_period(year, month, plan_level)
        plans = await self._find_period_plans(
            year, plan_level, department, dept_alias_set=dept_alias_set
        )
        existing = {
            r.plan_item_id: r
            for r in await self.repo.list_by_period(
                year=year,
                month=month,
                plan_level=plan_level,
                department=department,
                dept_alias_set=dept_alias_set,
            )
            if r.plan_item_id
        }
        created: list[PlanTrackingRecord] = []
        for plan in plans:
            for item in plan.items:
                if item.is_deleted:
                    continue
                if _parse_month_int(item.training_month or item.month) != month:
                    continue
                if item.id in existing:
                    continue
                audience = item.target_audience_new or item.target_audience
                if plan_level == "部门级" and audience:
                    audience = f"{plan.department} {audience}"
                record = PlanTrackingRecord(
                    plan_id=plan.id,
                    plan_item_id=item.id,
                    year=year,
                    month=str(month),
                    plan_level=plan_level,
                    department=plan.department,
                    sort_order=item.sort_order,
                    training_content=item.content_textbook or item.content_and_textbook,
                    target_audience=audience,
                    training_type=item.training_type,
                    tracking_assessment_method=item.assessment_method,
                )
                await self.repo.create(record)
                created.append(record)
        await self.session.flush()
        if created:
            # server_default 会使新行
            # is_completed=false；显式置 NULL 保持未跟踪态（□是
            # □否）
            await self.session.execute(
                sa_update(PlanTrackingRecord)
                .where(PlanTrackingRecord.id.in_([r.id for r in created]))
                .values(is_completed=None)
            )
            await self.session.flush()

        # 培训会话时间汇总回填（仅覆盖未手工修改过的记录）
        records = await self.repo.list_by_period(
            year=year,
            month=month,
            plan_level=plan_level,
            department=department,
            dept_alias_set=dept_alias_set,
        )
        aggregated = await self._aggregate_sessions(
            [r.plan_item_id for r in records if r.plan_item_id]
        )
        changed = False
        for r in records:
            if not r.plan_item_id:
                continue
            agg = aggregated.get(r.plan_item_id, "")
            manual_modified = bool(r.actual_time) and r.actual_time != (
                r.sessions_snapshot or ""
            )
            if manual_modified:
                continue
            if (r.actual_time or "") != agg:
                r.actual_time = agg or None
                changed = True
            if (r.sessions_snapshot or "") != agg:
                r.sessions_snapshot = agg or None
                changed = True
        if changed:
            await self.session.flush()
            records = await self.repo.list_by_period(
                year=year,
                month=month,
                plan_level=plan_level,
                department=department,
                dept_alias_set=dept_alias_set,
            )
        return records
