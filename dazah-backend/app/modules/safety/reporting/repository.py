from uuid import UUID

from sqlalchemy import DateTime, Integer, cast, column, func, literal, or_, select, true
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, NotFoundException
from app.modules.safety.models import (
    HazardCase,
    HazardDispatch,
    HazardEvidence,
    HazardFlowVersion,
    SafetyFeishuAppSettings,
)
from app.platform.identity.data_scope import DepartmentScope, department_in_clause

from .schemas import HazardFlowConfig, Sheet

_RECEIPT_ACTIONS = {
    "dispatch": ("车间派单",),
    "submissions": ("整改回执已采纳",),
    "reviews": ("退回补充", "不符合要求", "复核通过"),
    "awards": ("核定奖励",),
}


class ReportingRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def config(self, version: int | None = None) -> HazardFlowConfig:
        stmt = select(HazardFlowVersion.config).where(
            HazardFlowVersion.is_deleted.is_(False)
        )
        if version is not None:
            stmt = stmt.where(HazardFlowVersion.version == version)
        row = await self.db.scalar(
            stmt.order_by(HazardFlowVersion.version.desc()).limit(1)
        )
        if row is None:
            if version is not None:
                raise NotFoundException("流程版本")
            return HazardFlowConfig.empty()
        return HazardFlowConfig.model_validate(row)

    async def publish(self, flow: HazardFlowConfig, actor: UUID) -> HazardFlowConfig:
        if (await self.config()).version != flow.version:
            raise AppException(409, "配置已变更，请刷新")
        updated = flow.model_copy(update={"version": flow.version + 1})
        created = await self.db.scalar(
            insert(HazardFlowVersion)
            .values(
                version=updated.version,
                config=updated.model_dump(mode="json"),
                created_by=actor,
                updated_by=actor,
            )
            .on_conflict_do_nothing(index_elements=["version"])
            .returning(HazardFlowVersion.id)
        )
        if not created:
            raise AppException(409, "配置已变更，请刷新")
        return updated

    async def create_once(self, record: HazardCase) -> bool:
        return bool(
            await self.db.scalar(
                insert(HazardCase)
                .values(
                    id=record.id,
                    source=record.source,
                    workshop=record.workshop,
                    phase=record.phase,
                    mode=record.mode,
                    state=record.state,
                    version=record.version,
                    created_by=record.created_by,
                )
                .on_conflict_do_nothing(index_elements=["source"])
                .returning(HazardCase.id)
            )
        )

    async def get(self, case_id: UUID, *, lock: bool = False) -> HazardCase:
        stmt = select(HazardCase).where(
            HazardCase.id == case_id, HazardCase.is_deleted.is_(False)
        )
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        row = await self.db.scalar(stmt)
        if row is None:
            raise NotFoundException("上报记录")
        return row

    async def page(
        self,
        scope: DepartmentScope,
        keyword: str,
        phase: str,
        mode: str,
        page: int,
        size: int,
        sheet: Sheet = "reports",
    ) -> tuple[list[tuple[HazardCase, int, int | None]], int]:
        conditions = [HazardCase.is_deleted.is_(False), HazardCase.phase != "草稿"]
        if not scope.is_all:
            conditions.append(department_in_clause(HazardCase.workshop, scope))
        if phase:
            conditions.append(HazardCase.phase == phase)
        if mode:
            conditions.append(HazardCase.mode == mode)
        if keyword:
            conditions.append(
                HazardCase.workshop.contains(keyword, autoescape=True)
                | HazardCase.state["place"].astext.contains(keyword, autoescape=True)
                | HazardCase.state["description"].astext.contains(
                    keyword, autoescape=True
                )
            )
        failures = (
            select(func.count())
            .select_from(HazardDispatch)
            .where(
                HazardDispatch.case_id == HazardCase.id,
                HazardDispatch.status == "失败",
                HazardDispatch.is_deleted.is_(False),
            )
            .scalar_subquery()
        )
        query = select(HazardCase, failures).select_from(HazardCase)
        if sheet in _RECEIPT_ACTIONS:
            # Expand before filtering so ordinality still indexes the original history.
            history = (
                func.jsonb_array_elements(HazardCase.state["activity"])
                .table_valued(column("value", JSONB), with_ordinality="ordinality")
                .lateral()
            )
            query = query.join(history, true())
            event = history.c.value
            action = event["action"].astext
            # Workflow.reject records exactly one refusal step on each failed attempt.
            step = event["steps"][0].astext
            refused = {
                "dispatch": step.startswith("03."),
                "submissions": step.in_(("04.12", "04.13", "04.14")),
                "reviews": step == "05.22",
                "awards": step == "06.16",
            }
            conditions.append(
                action.in_(_RECEIPT_ACTIONS[sheet])
                | ((action == "回执不采纳") & refused[sheet])
            )
            position = history.c.ordinality - 1
            occurred_at = event["at"].astext
        else:
            if sheet in ("rectifications", "rewards"):
                key = "order" if sheet == "rectifications" else "award"
                conditions.append(HazardCase.state[key].astext.is_not(None))
            position = literal(None, Integer)
            # The case is created when the employee requests a blank card.
            submitted = func.jsonb_path_query_first(
                HazardCase.state,
                cast('$.activity[*] ? (@.action == "提交隐患")', JSONPATH),
                type_=JSONB,
            )
            occurred_at = submitted["at"].astext
        sort_time = func.coalesce(
            cast(occurred_at, DateTime(timezone=True)), HazardCase.created_at
        )
        query = query.where(*conditions)
        total = await self.db.scalar(query.with_only_columns(func.count()))
        rows = await self.db.execute(
            query.add_columns(position)
            .order_by(sort_time.desc(), HazardCase.id.desc(), position.desc())
            .offset((page - 1) * size)
            .limit(size)
        )
        return [(row, failed, idx) for row, failed, idx in rows], total or 0

    async def deliveries(self, case_id: UUID) -> list[HazardDispatch]:
        rows = await self.db.scalars(
            select(HazardDispatch)
            .where(
                HazardDispatch.case_id == case_id, HazardDispatch.is_deleted.is_(False)
            )
            .order_by(HazardDispatch.created_at, HazardDispatch.id)
        )
        return list(rows)

    async def by_message(self, message_id: str) -> HazardDispatch:
        row = await self.db.scalar(
            select(HazardDispatch).where(
                HazardDispatch.message_id == message_id,
                HazardDispatch.status == "已发送",
                HazardDispatch.is_deleted.is_(False),
            )
        )
        if row is None:
            raise NotFoundException("办理卡片")
        return row

    async def photo(self, case_id: UUID, photo_id: UUID) -> bytes:
        data = await self.db.scalar(
            select(HazardEvidence.image)
            .join(HazardDispatch)
            .where(
                HazardEvidence.id == photo_id,
                HazardDispatch.case_id == case_id,
                HazardEvidence.is_deleted.is_(False),
            )
        )
        if data is None:
            raise NotFoundException("照片")
        return data

    async def images(self, dispatch_id: UUID) -> list[UUID]:
        return list(
            await self.db.scalars(
                select(HazardEvidence.id)
                .where(
                    HazardEvidence.dispatch_id == dispatch_id,
                    HazardEvidence.is_deleted.is_(False),
                )
                .order_by(HazardEvidence.created_at)
            )
        )

    async def add_image(
        self, delivery: HazardDispatch, source: str, data: bytes
    ) -> bool:
        if len(await self.images(delivery.id)) >= 6:
            if await self.db.scalar(
                select(HazardEvidence.id).where(HazardEvidence.source == source)
            ):
                return False
            raise AppException(422, "一张卡片最多上传 6 张照片")
        inserted = await self.db.scalar(
            insert(HazardEvidence)
            .values(
                source=source,
                dispatch_id=delivery.id,
                image=data,
                created_by=delivery.recipient,
            )
            .on_conflict_do_nothing(index_elements=["source"])
            .returning(HazardEvidence.id)
        )
        return inserted is not None

    async def next_case(self, mode: str) -> HazardCase | None:
        # When the shared app is disabled, leave legacy cards queued without
        # blocking dedicated bot deliveries. Never reroute a historical case.
        shared_enabled = (
            select(SafetyFeishuAppSettings.is_enabled)
            .where(SafetyFeishuAppSettings.is_deleted.is_(False))
            .order_by(SafetyFeishuAppSettings.updated_at.desc())
            .limit(1)
            .scalar_subquery()
        )
        dedicated = (
            select(HazardFlowVersion.id)
            .where(
                HazardFlowVersion.version == HazardCase.version,
                HazardFlowVersion.config["apps"][0]["app_id"].astext.is_not(None),
            )
            .exists()
        )
        # Match the callback lock order. Skip cases another worker owns.
        first = (
            select(func.min(HazardDispatch.created_at))
            .where(
                HazardDispatch.case_id == HazardCase.id,
                HazardDispatch.status == "待发送",
            )
            .scalar_subquery()
        )
        case: HazardCase | None = await self.db.scalar(
            select(HazardCase)
            .where(
                HazardCase.mode == mode,
                or_(shared_enabled.is_(True), dedicated),
                HazardCase.is_deleted.is_(False),
                first.is_not(None),
            )
            .order_by(first)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        return case

    async def next_delivery(self, case_id: UUID) -> HazardDispatch | None:
        dispatch: HazardDispatch | None = await self.db.scalar(
            select(HazardDispatch)
            .where(HazardDispatch.case_id == case_id, HazardDispatch.status == "待发送")
            .order_by(HazardDispatch.created_at, HazardDispatch.id)
            .limit(1)
        )
        return dispatch
