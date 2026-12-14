"""Production database queries live here."""

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    Date,
    RowMapping,
    Select,
    case,
    cast,
    false,
    func,
    null,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.elements import ColumnElement

from app.modules.production.batch_scope import allowed_batch_workshops
from app.modules.production.models import (
    Batch,
    BatchMaterial,
    MaterialBalance,
    ProcessParameter,
    ProcessSpec,
    ProcessStep,
    ProductionPlan,
    ProductionRecord,
    SalesPlanDetail,
)
from app.modules.production.overview_visibility import (
    PRODUCT_NAMES,
    overview_visible_sections,
)
from app.modules.production.production_feishu_models import ProductionFeishuConfig
from app.modules.production.production_stage_access import (
    overview_product_stages,
    production_product_stages,
)
from app.platform.identity.data_scope import current_page_actor, current_page_key
from app.platform.identity.page_permissions import PagePermissionService

# 生产计划台账的车间展示顺序（业务约定，严格按此排序；
# 未在清单内的车间排在已知车间之后，按名称排序）
PRODUCTION_PLAN_WORKSHOP_ORDER = (
    "201-1车间",
    "201-2车间",
    "203车间",
    "203-3车间",
    "102-2车间",
    "101-2发酵车间",
    "102-1发酵车间",
    "103发酵车间",
    "菌种中心",
)


class ProductionRepository:
    """Production module repository"""

    async def get_sales_plan_details(
        self,
        *,
        page: int,
        page_size: int,
        product_name: str | None = None,
        month: str | None = None,
    ) -> tuple[list[SalesPlanDetail], int]:
        conditions: list[ColumnElement[bool]] = [SalesPlanDetail.is_deleted.is_(False)]
        if product_name:
            conditions.append(SalesPlanDetail.product_name == product_name)
        if month:
            conditions.append(SalesPlanDetail.data_month == month)
        total = await self.session.scalar(
            select(func.count()).select_from(SalesPlanDetail).where(*conditions)
        )
        rows = await self.session.scalars(
            select(SalesPlanDetail)
            .where(*conditions)
            .order_by(SalesPlanDetail.created_at.desc(), SalesPlanDetail.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(rows.all()), total or 0

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _batch_predicate(self, *, write: bool = False) -> ColumnElement[bool]:
        allowed = await allowed_batch_workshops(self.session, write=write)
        active: ColumnElement[bool] = Batch.is_deleted.is_(False)
        if allowed is not None:
            active &= Batch.workshop_code.in_(allowed)
        visible = overview_visible_sections()
        if visible is not None:
            active &= Batch.product_code.in_(visible)
        actor = current_page_actor.get()
        if actor is None or actor.role == "admin":
            return active
        grants = await PagePermissionService().effective_grants(
            self.session, user=actor
        )
        workshop_by_stage = {
            "MC": (("101-2",), ("201-2",)),
            "LN": (("101-2",), ()),
            "DR": (("102-1",), ("201-3",)),
            "FA": (("103",), ("203",)),
            "LV": (("101-2", "103"), ()),
            "MV": (("101-2", "103"), ()),
            "TY": ((), ()),
            "FL": ((), ()),
        }
        for code, (ferment_workshops, extract_workshops) in workshop_by_stage.items():
            fermentation, extraction = production_product_stages(
                grants, code, "operate" if write else "query"
            )
            if (fermentation and extraction) or (code == "FL" and extraction):
                continue
            other_product = ~or_(
                func.upper(Batch.product_code) == code,
                func.coalesce(func.trim(Batch.product_name), "") == PRODUCT_NAMES[code],
            )
            stage_workshops = (
                ferment_workshops
                if fermentation
                else extract_workshops
                if extraction
                else ()
            )
            active &= other_product | func.coalesce(Batch.workshop_code, "").in_(
                stage_workshops
            )
        return active

    async def _owned_batch_ids(
        self, *, write: bool = False
    ) -> Select[tuple[uuid.UUID]]:
        return select(Batch.id).where(await self._batch_predicate(write=write))

    async def get_active_feishu_config(self) -> ProductionFeishuConfig | None:
        """Return the latest active Feishu configuration for compatibility jobs."""
        query = (
            select(ProductionFeishuConfig)
            .where(
                ProductionFeishuConfig.is_deleted.is_(False),
                ProductionFeishuConfig.is_active.is_(True),
            )
            .order_by(ProductionFeishuConfig.updated_at.desc())
            .limit(1)
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    # ============ Batch Operations ============

    async def get_batches(
        self,
        skip: int = 0,
        limit: int = 20,
        status: str | None = None,
        product_code: str | None = None,
        batch_no: str | None = None,
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        exclude_cancelled: bool = False,
    ) -> tuple[list[Batch], int]:
        """获取批次列表

        Args:
            exclude_cancelled: 是否排除已取消的批次，用于生产记录下拉框等场景
        """
        predicate = await self._batch_predicate()
        query = select(Batch).where(predicate)

        if exclude_cancelled:
            query = query.where(Batch.status != "cancelled")
        if status:
            query = query.where(Batch.status == status)
        if product_code:
            query = query.where(Batch.product_code == product_code)
        if batch_no:
            query = query.where(Batch.batch_no.contains(batch_no))
        if start_date:
            query = query.where(Batch.start_time >= start_date)
        if end_date:
            query = query.where(Batch.end_time <= end_date)

        count_query = select(func.count()).select_from(query.subquery())
        total = await self.session.scalar(count_query)
        query = query.offset(skip).limit(limit).order_by(Batch.created_at.desc())
        result = await self.session.execute(query)
        batches = list(result.scalars().all())
        return batches, total or 0

    async def get_batch_by_id(
        self, batch_id: uuid.UUID, *, for_write: bool = False
    ) -> Batch | None:
        """获取批次详情"""
        query = select(Batch).where(
            Batch.id == batch_id, await self._batch_predicate(write=for_write)
        )
        if for_write:
            query = query.with_for_update()
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def create_batch(self, data: dict[str, Any]) -> Batch:
        """创建批次"""
        batch = Batch(**data)
        self.session.add(batch)
        await self.session.flush()
        await self.session.refresh(batch)
        return batch

    async def update_batch(
        self, batch_id: uuid.UUID, data: dict[str, Any]
    ) -> Batch | None:
        """更新批次"""
        query = (
            update(Batch)
            .where(Batch.id == batch_id, await self._batch_predicate(write=True))
            .values(**data)
            .returning(Batch)
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def delete_batch(self, batch_id: uuid.UUID) -> bool:
        """删除批次(软删除)"""
        query = (
            update(Batch)
            .where(Batch.id == batch_id, await self._batch_predicate(write=True))
            .values(is_deleted=True)
        )
        result = await self.session.execute(query)
        return bool(getattr(result, "rowcount", 0))

    # ============ BatchMaterial Operations ============

    async def get_batch_materials(self, batch_id: uuid.UUID) -> list[BatchMaterial]:
        """获取批次物料列表"""
        query = select(BatchMaterial).where(
            BatchMaterial.batch_id == batch_id,
            BatchMaterial.is_deleted.is_(False),
            BatchMaterial.batch_id.in_(await self._owned_batch_ids()),
        )
        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def create_batch_material(self, data: dict[str, Any]) -> BatchMaterial:
        """创建批次物料"""
        material = BatchMaterial(**data)
        self.session.add(material)
        await self.session.flush()
        await self.session.refresh(material)
        return material

    async def update_batch_material(
        self, material_id: uuid.UUID, data: dict[str, Any]
    ) -> BatchMaterial | None:
        """更新批次物料"""
        query = (
            update(BatchMaterial)
            .where(
                BatchMaterial.id == material_id,
                BatchMaterial.is_deleted.is_(False),
                BatchMaterial.batch_id.in_(await self._owned_batch_ids(write=True)),
            )
            .values(**data)
            .returning(BatchMaterial)
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def delete_batch_material(self, material_id: uuid.UUID) -> bool:
        """删除批次物料"""
        query = (
            update(BatchMaterial)
            .where(
                BatchMaterial.id == material_id,
                BatchMaterial.is_deleted.is_(False),
                BatchMaterial.batch_id.in_(await self._owned_batch_ids(write=True)),
            )
            .values(is_deleted=True)
        )
        result = await self.session.execute(query)
        return bool(getattr(result, "rowcount", 0))

    # ============ ProductionPlan Operations ============

    @staticmethod
    def _plan_conditions(
        product_name: str | None,
        workshop: str | None,
        date_from: date | None,
        date_to: date | None,
    ) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = [ProductionPlan.is_deleted.is_(False)]
        if product_name:
            conditions.append(ProductionPlan.product_name == product_name)
        if workshop:
            conditions.append(ProductionPlan.workshop == workshop)
        if date_from is not None:
            conditions.append(ProductionPlan.plan_date >= date_from)
        if date_to is not None:
            conditions.append(ProductionPlan.plan_date <= date_to)
        return conditions

    async def get_plans(
        self,
        skip: int = 0,
        limit: int = 20,
        product_name: str | None = None,
        workshop: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
    ) -> tuple[list[ProductionPlan], int]:
        """获取生产计划列表（按车间业务顺序 + 飞书行序稳定排序）"""
        conditions = self._plan_conditions(product_name, workshop, date_from, date_to)
        actor = current_page_actor.get()
        if (
            current_page_key.get() == "production:overview"
            and actor is not None
            and actor.role != "admin"
        ):
            grants = await PagePermissionService().effective_grants(
                self.session, user=actor
            )
            visible = []
            name_column = ProductionPlan.workshop
            fermentation_workshops = or_(
                name_column.contains("发酵"),
                name_column.contains("菌种"),
                *(name_column.startswith(prefix) for prefix in ("101", "102", "103")),
            )
            extraction_workshops = or_(
                name_column.contains("提炼"),
                *(name_column.startswith(prefix) for prefix in ("201", "202", "203")),
            )
            for code, name in PRODUCT_NAMES.items():
                if product_name is not None and name != product_name:
                    continue
                fermentation, extraction = overview_product_stages(grants, code)
                match = ProductionPlan.product_name == name
                if fermentation and extraction:
                    visible.append(match)
                elif fermentation:
                    visible.append(match & fermentation_workshops)
                elif extraction:
                    visible.append(match & extraction_workshops)
            conditions.append(or_(false(), *visible))
        query = select(ProductionPlan).where(*conditions)
        total = await self.session.scalar(
            select(func.count(ProductionPlan.id)).where(*conditions)
        )
        workshop_rank = case(
            {name: index for index, name in enumerate(PRODUCTION_PLAN_WORKSHOP_ORDER)},
            value=ProductionPlan.workshop,
            else_=len(PRODUCTION_PLAN_WORKSHOP_ORDER),
        )
        query = (
            query.offset(skip)
            .limit(limit)
            .order_by(
                # 与插入时间无关：日期倒序 + 车间业务顺序 + 飞书行序
                ProductionPlan.plan_date.desc().nullslast(),
                workshop_rank.asc(),
                ProductionPlan.row_order.asc(),
                ProductionPlan.product_name.asc().nullslast(),
                ProductionPlan.id.asc(),
            )
        )
        result = await self.session.execute(query)
        plans = list(result.scalars().all())
        return plans, total or 0

    async def get_plan_statistics(
        self,
        *,
        date_from: date,
        date_to: date,
        product_name: str | None,
        workshop: str | None,
        group_by_month: bool,
        offset: int,
        limit: int,
    ) -> tuple[list[RowMapping], int, int]:
        """Aggregate the entire filtered period before paging the groups."""
        month = (
            cast(func.date_trunc("month", ProductionPlan.plan_date), Date)
            if group_by_month
            else cast(null(), Date)
        )
        unit = func.nullif(func.btrim(ProductionPlan.unit), "")
        groups = (
            select(
                month.label("month"),
                ProductionPlan.workshop,
                unit.label("unit"),
                func.count().label("plan_count"),
                func.count(ProductionPlan.planned_yield).label("planned_count"),
                func.count(ProductionPlan.actual_completion).label("actual_count"),
                func.sum(ProductionPlan.planned_yield).label("planned_yield"),
                func.sum(ProductionPlan.actual_completion).label("actual_completion"),
            )
            .where(*self._plan_conditions(product_name, workshop, date_from, date_to))
            .group_by(month, ProductionPlan.workshop, unit)
            .cte("plan_groups")
        )
        coverage = (
            select(
                func.count().label("total_groups"),
                func.coalesce(func.sum(groups.c.plan_count), 0).label("matching_plans"),
            )
            .select_from(groups)
            .subquery()
        )
        page = (
            select(groups)
            .order_by(groups.c.month, groups.c.workshop, groups.c.unit)
            .offset(offset)
            .limit(limit)
            .subquery()
        )
        # Keep full-range coverage even when the requested groups page is empty.
        result = await self.session.execute(
            select(coverage, page)
            .select_from(coverage.outerjoin(page, true()))
            .order_by(page.c.month, page.c.workshop, page.c.unit)
        )
        rows = result.mappings().all()
        return (
            [row for row in rows if row["plan_count"] is not None],
            rows[0]["total_groups"],
            int(rows[0]["matching_plans"]),
        )

    async def get_plan_monthly_summary(
        self, *, date_from: datetime, date_to: datetime
    ) -> list[dict[str, Any]]:
        """按自然月汇总生产计划：计划/实际/完成率，按单位分组（KG 与批分开）。"""
        result = await self.session.execute(
            select(
                ProductionPlan.unit,
                func.coalesce(func.sum(ProductionPlan.planned_yield), 0.0),
                func.coalesce(func.sum(ProductionPlan.actual_completion), 0.0),
            )
            .where(
                ProductionPlan.is_deleted.is_(False),
                ProductionPlan.plan_date >= date_from,
                ProductionPlan.plan_date <= date_to,
            )
            .group_by(ProductionPlan.unit)
        )
        summary: list[dict[str, Any]] = []
        for unit, planned, actual in result.all():
            planned_total = float(planned or 0.0)
            actual_total = float(actual or 0.0)
            # 无单位且无产量的行（如"供种/接种/培养基"类目行）不进汇总
            if not unit and planned_total == 0 and actual_total == 0:
                continue
            summary.append(
                {
                    "unit": unit or "",
                    "planned_yield": planned_total,
                    "actual_completion": actual_total,
                    "completion_rate": (
                        round(actual_total / planned_total, 4)
                        if planned_total
                        else None
                    ),
                }
            )
        # KG 类在前，批次在后，其余单位按名称
        summary.sort(
            key=lambda item: (
                {"KG": 0, "kg": 1, "批": 2}.get(item["unit"], 3),
                item["unit"],
            )
        )
        return summary

    async def get_plan_by_id(self, plan_id: uuid.UUID) -> ProductionPlan | None:
        """获取生产计划详情"""
        query = select(ProductionPlan).where(
            ProductionPlan.id == plan_id, ProductionPlan.is_deleted.is_(False)
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def create_plan(self, data: dict[str, Any]) -> ProductionPlan:
        """创建生产计划"""
        plan = ProductionPlan(**data)
        self.session.add(plan)
        await self.session.flush()
        await self.session.refresh(plan)
        return plan

    async def update_plan(
        self, plan_id: uuid.UUID, data: dict[str, Any]
    ) -> ProductionPlan | None:
        """更新生产计划"""
        query = (
            update(ProductionPlan)
            .where(ProductionPlan.id == plan_id, ProductionPlan.is_deleted.is_(False))
            .values(**data)
            .returning(ProductionPlan)
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def delete_plan(self, plan_id: uuid.UUID) -> bool:
        """删除生产计划"""
        query = (
            update(ProductionPlan)
            .where(ProductionPlan.id == plan_id, ProductionPlan.is_deleted.is_(False))
            .values(is_deleted=True)
        )
        result = await self.session.execute(query)
        return bool(getattr(result, "rowcount", 0))

    # ============ ProcessSpec Operations ============

    async def get_process_specs(
        self,
        skip: int = 0,
        limit: int = 20,
        status: str | None = None,
        product_code: str | None = None,
    ) -> tuple[list[ProcessSpec], int]:
        """获取工艺规程列表"""
        query = select(ProcessSpec).where(ProcessSpec.is_deleted.is_(False))

        if status:
            query = query.where(ProcessSpec.status == status)
        if product_code:
            query = query.where(ProcessSpec.product_code == product_code)

        count_query = select(func.count(ProcessSpec.id)).where(
            ProcessSpec.is_deleted.is_(False)
        )
        if status:
            count_query = count_query.where(ProcessSpec.status == status)
        if product_code:
            count_query = count_query.where(ProcessSpec.product_code == product_code)

        total = await self.session.scalar(count_query)
        query = query.offset(skip).limit(limit).order_by(ProcessSpec.created_at.desc())
        result = await self.session.execute(query)
        specs = list(result.scalars().all())
        return specs, total or 0

    async def get_process_spec_by_id(self, spec_id: uuid.UUID) -> ProcessSpec | None:
        """获取工艺规程详情"""
        query = (
            select(ProcessSpec)
            .options(
                selectinload(ProcessSpec.steps).selectinload(ProcessStep.parameters)
            )
            .where(ProcessSpec.id == spec_id, ProcessSpec.is_deleted.is_(False))
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def create_process_spec(self, data: dict[str, Any]) -> ProcessSpec:
        """创建工艺规程"""
        spec = ProcessSpec(**data)
        self.session.add(spec)
        await self.session.flush()
        await self.session.refresh(spec)
        return spec

    async def update_process_spec(
        self, spec_id: uuid.UUID, data: dict[str, Any]
    ) -> ProcessSpec | None:
        """更新工艺规程"""
        query = (
            update(ProcessSpec)
            .where(ProcessSpec.id == spec_id, ProcessSpec.is_deleted.is_(False))
            .values(**data)
            .returning(ProcessSpec)
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def delete_process_spec(self, spec_id: uuid.UUID) -> bool:
        """删除工艺规程"""
        query = (
            update(ProcessSpec)
            .where(ProcessSpec.id == spec_id, ProcessSpec.is_deleted.is_(False))
            .values(is_deleted=True)
        )
        result = await self.session.execute(query)
        return bool(getattr(result, "rowcount", 0))

    # ============ ProcessStep Operations ============

    async def get_steps_by_spec(self, spec_id: uuid.UUID) -> list[ProcessStep]:
        """获取工艺步骤列表"""
        query = (
            select(ProcessStep)
            .options(selectinload(ProcessStep.parameters))
            .where(ProcessStep.spec_id == spec_id, ProcessStep.is_deleted.is_(False))
        )
        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def create_process_step(self, data: dict[str, Any]) -> ProcessStep:
        """创建工艺步骤"""
        step = ProcessStep(**data)
        self.session.add(step)
        await self.session.flush()
        await self.session.refresh(step)
        return step

    async def update_process_step(
        self, step_id: uuid.UUID, data: dict[str, Any]
    ) -> ProcessStep | None:
        """更新工艺步骤"""
        query = (
            update(ProcessStep)
            .where(ProcessStep.id == step_id, ProcessStep.is_deleted.is_(False))
            .values(**data)
            .returning(ProcessStep)
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def delete_process_step(self, step_id: uuid.UUID) -> bool:
        """删除工艺步骤"""
        query = (
            update(ProcessStep)
            .where(ProcessStep.id == step_id, ProcessStep.is_deleted.is_(False))
            .values(is_deleted=True)
        )
        result = await self.session.execute(query)
        return bool(getattr(result, "rowcount", 0))

    # ============ ProcessParameter Operations ============

    async def get_parameters_by_step(
        self, step_id: uuid.UUID
    ) -> list[ProcessParameter]:
        """获取工艺参数列表"""
        query = select(ProcessParameter).where(
            ProcessParameter.step_id == step_id, ProcessParameter.is_deleted.is_(False)
        )
        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def create_process_parameter(self, data: dict[str, Any]) -> ProcessParameter:
        """创建工艺参数"""
        param = ProcessParameter(**data)
        self.session.add(param)
        await self.session.flush()
        await self.session.refresh(param)
        return param

    async def update_process_parameter(
        self, param_id: uuid.UUID, data: dict[str, Any]
    ) -> ProcessParameter | None:
        """更新工艺参数"""
        query = (
            update(ProcessParameter)
            .where(
                ProcessParameter.id == param_id, ProcessParameter.is_deleted.is_(False)
            )
            .values(**data)
            .returning(ProcessParameter)
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def delete_process_parameter(self, param_id: uuid.UUID) -> bool:
        """删除工艺参数"""
        query = (
            update(ProcessParameter)
            .where(
                ProcessParameter.id == param_id, ProcessParameter.is_deleted.is_(False)
            )
            .values(is_deleted=True)
        )
        result = await self.session.execute(query)
        return bool(getattr(result, "rowcount", 0))

    # ============ ProductionRecord Operations ============

    async def get_records_by_batch(
        self, batch_id: uuid.UUID, skip: int = 0, limit: int = 100
    ) -> list[ProductionRecord]:
        """获取生产记录列表"""
        query = (
            select(ProductionRecord)
            .where(
                ProductionRecord.batch_id == batch_id,
                ProductionRecord.is_deleted.is_(False),
                ProductionRecord.batch_id.in_(await self._owned_batch_ids()),
            )
            .offset(skip)
            .limit(limit)
            .order_by(ProductionRecord.operation_time.desc())
        )
        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def get_record_by_id(self, record_id: uuid.UUID) -> ProductionRecord | None:
        """通过ID获取单条生产记录"""
        query = select(ProductionRecord).where(
            ProductionRecord.id == record_id,
            ProductionRecord.is_deleted.is_(False),
            ProductionRecord.batch_id.in_(await self._owned_batch_ids()),
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def create_production_record(self, data: dict[str, Any]) -> ProductionRecord:
        """创建生产记录"""
        record = ProductionRecord(**data)
        self.session.add(record)
        await self.session.flush()
        await self.session.refresh(record)
        return record

    async def update_production_record(
        self, record_id: uuid.UUID, data: dict[str, Any]
    ) -> ProductionRecord | None:
        """更新生产记录"""
        query = (
            update(ProductionRecord)
            .where(
                ProductionRecord.id == record_id,
                ProductionRecord.is_deleted.is_(False),
                ProductionRecord.batch_id.in_(await self._owned_batch_ids(write=True)),
            )
            .values(**data)
            .returning(ProductionRecord)
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def delete_production_record(self, record_id: uuid.UUID) -> bool:
        """删除生产记录"""
        query = (
            update(ProductionRecord)
            .where(
                ProductionRecord.id == record_id,
                ProductionRecord.is_deleted.is_(False),
                ProductionRecord.batch_id.in_(await self._owned_batch_ids(write=True)),
            )
            .values(is_deleted=True)
        )
        result = await self.session.execute(query)
        return bool(getattr(result, "rowcount", 0))

    # ============ MaterialBalance Operations ============

    async def get_material_balance(self, batch_id: uuid.UUID) -> MaterialBalance | None:
        """获取物料平衡"""
        query = select(MaterialBalance).where(
            MaterialBalance.batch_id == batch_id,
            MaterialBalance.is_deleted.is_(False),
            MaterialBalance.batch_id.in_(await self._owned_batch_ids()),
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def create_material_balance(self, data: dict[str, Any]) -> MaterialBalance:
        """创建物料平衡"""
        balance = MaterialBalance(**data)
        self.session.add(balance)
        await self.session.flush()
        await self.session.refresh(balance)
        return balance

    async def update_material_balance(
        self, batch_id: uuid.UUID, data: dict[str, Any]
    ) -> MaterialBalance | None:
        """更新物料平衡"""
        query = (
            update(MaterialBalance)
            .where(
                MaterialBalance.batch_id == batch_id,
                MaterialBalance.is_deleted.is_(False),
                MaterialBalance.batch_id.in_(await self._owned_batch_ids(write=True)),
            )
            .values(**data)
            .returning(MaterialBalance)
        )
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def delete_material_balance(self, batch_id: uuid.UUID) -> bool:
        """软删除物料平衡"""
        query = (
            update(MaterialBalance)
            .where(
                MaterialBalance.batch_id == batch_id,
                MaterialBalance.is_deleted.is_(False),
                MaterialBalance.batch_id.in_(await self._owned_batch_ids(write=True)),
            )
            .values(is_deleted=True)
        )
        result = await self.session.execute(query)
        return bool(getattr(result, "rowcount", 0) > 0)
