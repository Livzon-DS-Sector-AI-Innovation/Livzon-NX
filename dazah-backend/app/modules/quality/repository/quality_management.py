"""Quality management database queries."""

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Select,
    String,
    and_,
    any_,
    bindparam,
    func,
    or_,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.modules.quality.models import (
    CAPA,
    AttachmentReview,
    CapaPlanTrack,
    ChangeActionPlan,
    ChangeControl,
    DepartmentWeeklyConfirmation,
    Deviation,
    DeviationInvestigationPushRecord,
)
from app.modules.quality.page_access import AttachmentReviewScope
from app.platform.identity.data_scope import DepartmentScope, department_in_clause


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# Deviation repository
async def exists_by_deviation_code(
    db: AsyncSession, deviation_code: str, exclude_id: uuid.UUID | None = None
) -> bool:
    query = select(Deviation.id).where(
        Deviation.deviation_code == deviation_code,
        Deviation.is_deleted.is_(False),
    )
    if exclude_id:
        query = query.where(Deviation.id != exclude_id)
    result = await db.execute(query.limit(1))
    return result.scalar_one_or_none() is not None


async def create_deviation(db: AsyncSession, data: dict[str, Any]) -> Deviation:
    deviation = Deviation(**data)
    db.add(deviation)
    await db.flush()
    return deviation


async def get_deviation_by_id(
    db: AsyncSession, deviation_id: uuid.UUID
) -> Deviation | None:
    result = await db.execute(
        select(Deviation).where(
            Deviation.id == deviation_id,
            Deviation.is_deleted.is_(False),
        )
    )
    return result.scalar_one_or_none()


async def get_deviation_by_code(
    db: AsyncSession, deviation_code: str
) -> Deviation | None:
    result = await db.execute(
        select(Deviation).where(
            Deviation.deviation_code == deviation_code,
            Deviation.is_deleted.is_(False),
        )
    )
    return result.scalar_one_or_none()


async def get_deviation_by_code_include_deleted(
    db: AsyncSession, deviation_code: str
) -> Deviation | None:
    """查找偏差（含软删除记录），避免导入时唯一约束冲突。"""
    result = await db.execute(
        select(Deviation).where(Deviation.deviation_code == deviation_code)
    )
    return result.scalar_one_or_none()


async def get_deviations_by_codes(
    db: AsyncSession, deviation_codes: list[str]
) -> list[Deviation]:
    normalized_codes = [code for code in deviation_codes if code]
    if not normalized_codes:
        return []
    result = await db.execute(
        select(Deviation).where(
            Deviation.deviation_code.in_(normalized_codes),
            Deviation.is_deleted.is_(False),
        )
    )
    return list(result.scalars().all())


async def get_deviations(
    db: AsyncSession,
    status: str | None = None,
    level: str | None = None,
    department: str | None = None,
    keyword: str | None = None,
    reporter_id: uuid.UUID | None = None,
    page: int = 1,
    page_size: int = 20,
    deviation_code: str | None = None,
    product_keyword: str | None = None,
    has_occurred_before: bool | None = None,
    is_closed: bool | None = None,
    investigation_completed_from: datetime | None = None,
    investigation_completed_to: datetime | None = None,
    root_cause_keyword: str | None = None,
    corrective_actions_keyword: str | None = None,
    scope: DepartmentScope | None = None,
) -> tuple[list[Deviation], int]:
    query = select(Deviation).where(Deviation.is_deleted.is_(False))
    count_query = (
        select(func.count())
        .select_from(Deviation)
        .where(Deviation.is_deleted.is_(False))
    )

    filters = []
    if status:
        filters.append(Deviation.status == status)
    if level:
        filters.append(Deviation.level == level)
    if department:
        filters.append(Deviation.department == department)
    if reporter_id:
        filters.append(Deviation.reporter_id == reporter_id)
    # 部门数据隔离（后台可配置可见部门范围）
    scope_clause = department_in_clause(Deviation.department, scope) if scope else None
    if scope_clause is not None:
        filters.append(scope_clause)
    if keyword:
        pattern = f"%{_escape_like(keyword)}%"
        filters.append(
            or_(
                Deviation.deviation_code.ilike(pattern),
                Deviation.title.ilike(pattern),
                Deviation.description.ilike(pattern),
            )
        )
    if deviation_code:
        filters.append(
            Deviation.deviation_code.ilike(f"%{_escape_like(deviation_code)}%")
        )
    if product_keyword:
        pattern = f"%{_escape_like(product_keyword)}%"
        filters.append(
            or_(
                Deviation.affected_items.ilike(pattern),
                Deviation.batch_number.ilike(pattern),
            )
        )
    if has_occurred_before is not None:
        filters.append(Deviation.has_occurred_before == has_occurred_before)
    if is_closed is not None:
        filters.append(
            Deviation.status == "closed" if is_closed else Deviation.status != "closed"
        )
    if investigation_completed_from:
        filters.append(
            Deviation.investigation_completed_at >= investigation_completed_from
        )
    if investigation_completed_to:
        filters.append(
            Deviation.investigation_completed_at < investigation_completed_to
        )
    if root_cause_keyword:
        filters.append(
            Deviation.root_cause_analysis.ilike(f"%{_escape_like(root_cause_keyword)}%")
        )
    if corrective_actions_keyword:
        filters.append(
            Deviation.corrective_actions.ilike(
                f"%{_escape_like(corrective_actions_keyword)}%"
            )
        )

    for filter_condition in filters:
        query = query.where(filter_condition)
        count_query = count_query.where(filter_condition)

    total = (await db.execute(count_query)).scalar_one()

    query = (
        query.order_by(Deviation.deviation_code.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await db.execute(query)
    return list(result.scalars().all()), total


async def update_deviation(
    db: AsyncSession, deviation: Deviation, data: dict[str, Any]
) -> Deviation:
    for key, value in data.items():
        setattr(deviation, key, value)
    await db.flush()
    return deviation


async def get_deviations_for_update(
    db: AsyncSession, ids: list[uuid.UUID]
) -> list[Deviation]:
    result = await db.execute(
        select(Deviation)
        .where(Deviation.id.in_(ids), Deviation.is_deleted.is_(False))
        .order_by(Deviation.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return list(result.scalars().all())


async def delete_deviation(db: AsyncSession, deviation: Deviation) -> None:
    deviation.is_deleted = True
    await db.flush()


# CAPA repository
async def exists_by_capa_code(
    db: AsyncSession, capa_code: str, exclude_id: uuid.UUID | None = None
) -> bool:
    query = select(CAPA.id).where(
        CAPA.capa_code == capa_code,
        CAPA.is_deleted.is_(False),
    )
    if exclude_id:
        query = query.where(CAPA.id != exclude_id)
    result = await db.execute(query.limit(1))
    return result.scalar_one_or_none() is not None


async def create_capa(db: AsyncSession, data: dict[str, Any]) -> CAPA:
    capa = CAPA(**data)
    db.add(capa)
    await db.flush()
    return capa


async def get_capa_by_id(db: AsyncSession, capa_id: uuid.UUID) -> CAPA | None:
    result = await db.execute(
        select(CAPA).where(CAPA.id == capa_id, CAPA.is_deleted.is_(False))
    )
    return result.scalar_one_or_none()


async def get_capa_by_code(
    db: AsyncSession,
    capa_code: str,
    *,
    include_deleted: bool = False,
) -> CAPA | None:
    query = select(CAPA).where(CAPA.capa_code == capa_code)
    if not include_deleted:
        query = query.where(CAPA.is_deleted.is_(False))
    result = await db.execute(query)
    return result.scalar_one_or_none()


async def get_capas(
    db: AsyncSession,
    status: str | None = None,
    source: str | None = None,
    category: str | None = None,
    deviation_id: uuid.UUID | None = None,
    keyword: str | None = None,
    capa_code: str | None = None,
    affected_product: str | None = None,
    source_code: str | None = None,
    evaluation_result: str | None = None,
    closure_date_from: datetime | None = None,
    closure_date_to: datetime | None = None,
    department: str | None = None,
    qa_confirmer: str | None = None,
    page: int = 1,
    page_size: int = 20,
    scope: DepartmentScope | None = None,
) -> tuple[list[CAPA], int]:
    query = select(CAPA).where(CAPA.is_deleted.is_(False))
    count_query = (
        select(func.count()).select_from(CAPA).where(CAPA.is_deleted.is_(False))
    )

    filters = []
    if status:
        filters.append(CAPA.status == status)
    if source:
        filters.append(CAPA.source == source)
    if category:
        filters.append(CAPA.category == category)
    if deviation_id:
        filters.append(CAPA.deviation_id == deviation_id)
    if keyword:
        pattern = f"%{_escape_like(keyword)}%"
        filters.append(or_(CAPA.capa_code.ilike(pattern), CAPA.title.ilike(pattern)))
    if capa_code:
        filters.append(CAPA.capa_code.ilike(f"%{_escape_like(capa_code)}%"))
    if affected_product:
        filters.append(
            CAPA.affected_product.ilike(f"%{_escape_like(affected_product)}%")
        )
    if source_code:
        filters.append(CAPA.source_code.ilike(f"%{_escape_like(source_code)}%"))
    if evaluation_result:
        filters.append(
            CAPA.evaluation_result.ilike(f"%{_escape_like(evaluation_result)}%")
        )
    if closure_date_from:
        filters.append(CAPA.closure_date >= closure_date_from)
    if closure_date_to:
        filters.append(CAPA.closure_date < closure_date_to)
    if department:
        filters.append(CAPA.department.ilike(f"%{_escape_like(department)}%"))
    # 部门数据隔离（后台可配置可见部门范围）
    scope_clause = department_in_clause(CAPA.department, scope) if scope else None
    if scope_clause is not None:
        filters.append(scope_clause)
    if qa_confirmer:
        filters.append(CAPA.qa_confirmer.ilike(f"%{_escape_like(qa_confirmer)}%"))

    for filter_condition in filters:
        query = query.where(filter_condition)
        count_query = count_query.where(filter_condition)

    total = (await db.execute(count_query)).scalar_one()

    query = (
        query.order_by(CAPA.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await db.execute(query)
    return list(result.scalars().all()), total


async def update_capa(db: AsyncSession, capa: CAPA, data: dict[str, Any]) -> CAPA:
    for key, value in data.items():
        setattr(capa, key, value)
    await db.flush()
    return capa


async def delete_capa(db: AsyncSession, capa: CAPA) -> None:
    capa.is_deleted = True
    await db.flush()


# Change Control repository
async def exists_by_change_code(
    db: AsyncSession, change_code: str, exclude_id: uuid.UUID | None = None
) -> bool:
    query = select(ChangeControl.id).where(
        ChangeControl.change_code == change_code,
        ChangeControl.is_deleted.is_(False),
    )
    if exclude_id:
        query = query.where(ChangeControl.id != exclude_id)
    result = await db.execute(query.limit(1))
    return result.scalar_one_or_none() is not None


async def list_change_codes_by_prefix(db: AsyncSession, prefix: str) -> list[str]:
    """Return all persisted change codes matching the generated-code prefix."""
    result = await db.execute(
        select(ChangeControl.change_code).where(
            ChangeControl.change_code.like(f"{_escape_like(prefix)}%", escape="\\")
        )
    )
    return [code for code in result.scalars().all() if code]


async def create_change(db: AsyncSession, data: dict[str, Any]) -> ChangeControl:
    change = ChangeControl(**data)
    db.add(change)
    await db.flush()
    return change


async def get_change_by_id(
    db: AsyncSession, change_id: uuid.UUID
) -> ChangeControl | None:
    result = await db.execute(
        select(ChangeControl).where(
            ChangeControl.id == change_id,
            ChangeControl.is_deleted.is_(False),
        )
    )
    return result.scalar_one_or_none()


async def get_change_by_code(
    db: AsyncSession, change_code: str
) -> ChangeControl | None:
    result = await db.execute(
        select(ChangeControl).where(
            ChangeControl.change_code == change_code,
            ChangeControl.is_deleted.is_(False),
        )
    )
    return result.scalar_one_or_none()


async def get_change_by_code_include_deleted(
    db: AsyncSession, change_code: str
) -> ChangeControl | None:
    """Find a change by code regardless of soft-delete status.

    导入等场景需要检测软删除记录，避免唯一约束冲突：
    软删除行仍占用 change_code 的唯一索引，直接 INSERT 会违反唯一约束。
    """
    result = await db.execute(
        select(ChangeControl).where(ChangeControl.change_code == change_code)
    )
    return result.scalar_one_or_none()


async def get_changes(
    db: AsyncSession,
    change_code: str | None = None,
    change_type: str | None = None,
    applicant_department: str | None = None,
    change_object: str | None = None,
    change_level: str | None = None,
    application_date_from: date | None = None,
    application_date_to: date | None = None,
    planned_approval_date_from: date | None = None,
    planned_approval_date_to: date | None = None,
    execution_date_from: date | None = None,
    execution_date_to: date | None = None,
    closure_date_from: date | None = None,
    closure_date_to: date | None = None,
    content_keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
    scope: DepartmentScope | None = None,
) -> tuple[list[ChangeControl], int]:
    query = select(ChangeControl).where(ChangeControl.is_deleted.is_(False))
    count_query = (
        select(func.count())
        .select_from(ChangeControl)
        .where(ChangeControl.is_deleted.is_(False))
    )

    filters = []
    if change_type:
        filters.append(ChangeControl.change_type == change_type)
    if change_code:
        filters.append(
            ChangeControl.change_code.ilike(f"%{_escape_like(change_code)}%")
        )
    if applicant_department:
        filters.append(
            ChangeControl.applicant_department.ilike(
                f"%{_escape_like(applicant_department)}%"
            )
        )
    # 部门数据隔离（后台可配置可见部门范围）
    scope_clause = (
        department_in_clause(ChangeControl.applicant_department, scope)
        if scope
        else None
    )
    if scope_clause is not None:
        filters.append(scope_clause)
    if change_object:
        filters.append(
            ChangeControl.change_object.ilike(f"%{_escape_like(change_object)}%")
        )
    if change_level:
        filters.append(ChangeControl.change_level == change_level)
    if application_date_from:
        filters.append(ChangeControl.application_date >= application_date_from)
    if application_date_to:
        filters.append(ChangeControl.application_date <= application_date_to)
    if planned_approval_date_from:
        filters.append(
            ChangeControl.planned_approval_date >= planned_approval_date_from
        )
    if planned_approval_date_to:
        filters.append(ChangeControl.planned_approval_date <= planned_approval_date_to)
    if execution_date_from:
        filters.append(ChangeControl.execution_date >= execution_date_from)
    if execution_date_to:
        filters.append(ChangeControl.execution_date <= execution_date_to)
    if closure_date_from:
        filters.append(ChangeControl.closure_date >= closure_date_from)
    if closure_date_to:
        filters.append(ChangeControl.closure_date <= closure_date_to)
    if content_keyword:
        filters.append(
            ChangeControl.change_content.ilike(f"%{_escape_like(content_keyword)}%")
        )

    for filter_condition in filters:
        query = query.where(filter_condition)
        count_query = count_query.where(filter_condition)

    total = (await db.execute(count_query)).scalar_one()

    query = (
        query.order_by(ChangeControl.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await db.execute(query)
    return list(result.scalars().all()), total


async def update_change(
    db: AsyncSession, change: ChangeControl, data: dict[str, Any]
) -> ChangeControl:
    for key, value in data.items():
        setattr(change, key, value)
    await db.flush()
    return change


async def delete_change(db: AsyncSession, change: ChangeControl) -> None:
    change.is_deleted = True
    await db.flush()


# Change Action Plan repository
async def get_change_action_plan_counts_by_change_ids(
    db: AsyncSession, change_ids: list[uuid.UUID]
) -> dict[str, int]:
    if not change_ids:
        return {}
    q = (
        select(
            ChangeControl.id,
            func.count(ChangeActionPlan.id),
        )
        .select_from(ChangeActionPlan)
        .join(ChangeControl, _change_plan_owner_join())
        .where(
            ChangeControl.id.in_(change_ids),
            ChangeControl.is_deleted.is_(False),
            ChangeActionPlan.is_deleted.is_(False),
        )
        .group_by(ChangeControl.id)
    )
    rows = (await db.execute(q)).all()
    return {str(row[0]): row[1] for row in rows}


async def create_change_action_plan(
    db: AsyncSession, data: dict[str, Any]
) -> ChangeActionPlan:
    plan = ChangeActionPlan(**data)
    db.add(plan)
    await db.flush()
    return plan


async def get_change_action_plan_by_id(
    db: AsyncSession,
    plan_id: uuid.UUID,
    *,
    scope: DepartmentScope | None = None,
    change_type: str | None = None,
    for_update: bool = False,
) -> ChangeActionPlan | None:
    query = select(ChangeActionPlan).where(
        ChangeActionPlan.id == plan_id,
        ChangeActionPlan.is_deleted.is_(False),
    )
    query = scope_change_action_plans(query, scope, change_type)
    if for_update:
        query = query.with_for_update(of=ChangeActionPlan).execution_options(
            populate_existing=True
        )
    result = await db.execute(query)
    return result.scalar_one_or_none()


async def get_change_action_plan_by_feishu_record_id(
    db: AsyncSession, feishu_record_id: str
) -> ChangeActionPlan | None:
    """Lock the linked plan for pull, including soft-deleted plans."""
    result = await db.execute(
        select(ChangeActionPlan)
        .where(ChangeActionPlan.feishu_record_id == feishu_record_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def get_change_action_plan_by_match_fields(
    db: AsyncSession,
    *,
    change_code: str,
    project_name: str,
    related_work: str | None,
) -> ChangeActionPlan | None:
    """Only an unlinked, active plan may claim a remote ID by field matching."""
    result = await db.execute(
        select(ChangeActionPlan)
        .where(
            ChangeActionPlan.change_code == change_code,
            ChangeActionPlan.project_name == project_name,
            ChangeActionPlan.related_work == related_work,
            ChangeActionPlan.is_deleted.is_(False),
            or_(
                ChangeActionPlan.feishu_create_fields.is_(None),
                ChangeActionPlan.feishu_create_fields == {},
            ),
            or_(
                ChangeActionPlan.feishu_record_id.is_(None),
                ChangeActionPlan.feishu_record_id == "",
            ),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def has_unconfirmed_change_plan_creation(
    db: AsyncSession, source_key: str, field_values: dict[str, str | None]
) -> bool:
    fields = ChangeActionPlan.feishu_create_fields
    query = select(ChangeActionPlan.id).where(
        ChangeActionPlan.feishu_source_key == source_key,
        ChangeActionPlan.feishu_record_id.is_(None),
        fields.is_not(None),
        fields != {},
        *(
            func.nullif(func.btrim(fields[label].astext), "") == value
            for label, value in field_values.items()
        ),
    )
    return await db.scalar(query.limit(1)) is not None


def _change_plan_owner_join() -> ColumnElement[bool]:
    code_owner = aliased(ChangeControl)
    has_code = func.trim(ChangeActionPlan.change_code) != ""
    conflicting_code = (
        select(code_owner.id)
        .where(
            has_code,
            code_owner.change_code == ChangeActionPlan.change_code,
            code_owner.id != ChangeActionPlan.change_id,
        )
        .correlate(ChangeActionPlan)
        .exists()
    )
    return or_(
        and_(
            ChangeActionPlan.change_id.is_(None),
            has_code,
            ChangeActionPlan.change_code == ChangeControl.change_code,
        ),
        and_(ChangeActionPlan.change_id == ChangeControl.id, ~conflicting_code),
    )


def scope_change_action_plans(
    query: Select[Any],
    scope: DepartmentScope | None,
    change_type: str | None = None,
    change_id: uuid.UUID | None = None,
) -> Select[Any]:
    department_filter = (
        department_in_clause(ChangeControl.applicant_department, scope)
        if scope is not None
        else None
    )
    if scope is None and change_type is None and change_id is None:
        return query
    owner = _change_plan_owner_join()
    if department_filter is None and change_type != "file" and change_id is None:
        linked: list[ColumnElement[bool]] = [ChangeControl.is_deleted.is_(False)]
        if change_type is not None:
            linked.append(ChangeControl.change_type == change_type)
        return query.outerjoin(ChangeControl, owner).where(
            or_(
                and_(ChangeControl.id.is_(None), ChangeActionPlan.change_id.is_(None)),
                and_(*linked),
            )
        )
    query = query.join(ChangeControl, owner).where(ChangeControl.is_deleted.is_(False))
    if change_id is not None:
        query = query.where(ChangeControl.id == change_id)
    if change_type is not None:
        query = query.where(ChangeControl.change_type == change_type)
    if department_filter is not None:
        query = query.where(department_filter)
    return query


async def get_change_action_plans(
    db: AsyncSession,
    *,
    change_id: uuid.UUID | None = None,
    change_code: str | None = None,
    project_name: str | None = None,
    related_work: str | None = None,
    owner_name: str | None = None,
    director_name: str | None = None,
    status: str | None = None,
    delay_flag: str | None = None,
    sync_status: str | None = None,
    deadline_date_from: date | None = None,
    deadline_date_to: date | None = None,
    page: int = 1,
    page_size: int = 20,
    scope: DepartmentScope | None = None,
    change_type: str | None = None,
) -> tuple[list[ChangeActionPlan], int]:
    query = select(ChangeActionPlan).where(ChangeActionPlan.is_deleted.is_(False))
    count_query = (
        select(func.count())
        .select_from(ChangeActionPlan)
        .where(ChangeActionPlan.is_deleted.is_(False))
    )
    query = scope_change_action_plans(query, scope, change_type, change_id)
    count_query = scope_change_action_plans(count_query, scope, change_type, change_id)

    filters: list[ColumnElement[bool]] = []
    if change_code:
        filters.append(
            ChangeActionPlan.change_code.ilike(f"%{_escape_like(change_code)}%")
        )
    if project_name:
        filters.append(
            ChangeActionPlan.project_name.ilike(f"%{_escape_like(project_name)}%")
        )
    if related_work:
        filters.append(
            ChangeActionPlan.related_work.ilike(f"%{_escape_like(related_work)}%")
        )
    if owner_name:
        filters.append(
            ChangeActionPlan.owner_name.ilike(f"%{_escape_like(owner_name)}%")
        )
    if director_name:
        filters.append(
            ChangeActionPlan.director_name.ilike(f"%{_escape_like(director_name)}%")
        )
    if status:
        filters.append(ChangeActionPlan.status == status)
    if delay_flag:
        filters.append(ChangeActionPlan.delay_flag == delay_flag)
    if sync_status:
        filters.append(ChangeActionPlan.sync_status == sync_status)
    if deadline_date_from:
        filters.append(ChangeActionPlan.deadline_date >= deadline_date_from)
    if deadline_date_to:
        filters.append(ChangeActionPlan.deadline_date <= deadline_date_to)

    for filter_condition in filters:
        query = query.where(filter_condition)
        count_query = count_query.where(filter_condition)

    total = (await db.execute(count_query)).scalar_one()
    query = (
        query.order_by(ChangeActionPlan.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await db.execute(query)
    return list(result.scalars().all()), total


async def update_change_action_plan(
    db: AsyncSession, plan: ChangeActionPlan, data: dict[str, Any]
) -> ChangeActionPlan:
    for key, value in data.items():
        setattr(plan, key, value)
    await db.flush()
    return plan


async def delete_change_action_plan(db: AsyncSession, plan: ChangeActionPlan) -> None:
    plan.is_deleted = True
    await db.flush()


async def create_deviation_investigation_push_record(
    db: AsyncSession, data: dict[str, Any]
) -> DeviationInvestigationPushRecord:
    record = DeviationInvestigationPushRecord(**data)
    db.add(record)
    await db.flush()
    return record


async def get_deviation_investigation_push_record_by_id(
    db: AsyncSession, record_id: uuid.UUID
) -> DeviationInvestigationPushRecord | None:
    result = await db.execute(
        select(DeviationInvestigationPushRecord).where(
            DeviationInvestigationPushRecord.id == record_id,
            DeviationInvestigationPushRecord.is_deleted.is_(False),
        )
    )
    return result.scalar_one_or_none()


async def get_deviation_investigation_push_records(
    db: AsyncSession,
    *,
    deviation_id: uuid.UUID | None = None,
    deviation_code: str | None = None,
    push_round: str | None = None,
    submitter: str | None = None,
    department_head_result: str | None = None,
    qa_result: str | None = None,
    qa_head_result: str | None = None,
    submitted_at_from: datetime | None = None,
    submitted_at_to: datetime | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[DeviationInvestigationPushRecord], int]:
    query = select(DeviationInvestigationPushRecord).where(
        DeviationInvestigationPushRecord.is_deleted.is_(False)
    )
    count_query = (
        select(func.count())
        .select_from(DeviationInvestigationPushRecord)
        .where(DeviationInvestigationPushRecord.is_deleted.is_(False))
    )

    filters = []
    if deviation_id:
        filters.append(DeviationInvestigationPushRecord.deviation_id == deviation_id)
    if deviation_code:
        filters.append(
            DeviationInvestigationPushRecord.deviation_code.ilike(
                f"%{_escape_like(deviation_code)}%"
            )
        )
    if push_round:
        filters.append(DeviationInvestigationPushRecord.push_round == push_round)
    if submitter:
        filters.append(
            DeviationInvestigationPushRecord.submitter.ilike(
                f"%{_escape_like(submitter)}%"
            )
        )
    if department_head_result:
        filters.append(
            DeviationInvestigationPushRecord.department_head_result
            == department_head_result
        )
    if qa_result:
        filters.append(DeviationInvestigationPushRecord.qa_result == qa_result)
    if qa_head_result:
        filters.append(
            DeviationInvestigationPushRecord.qa_head_result == qa_head_result
        )
    if submitted_at_from:
        filters.append(
            DeviationInvestigationPushRecord.submitted_at >= submitted_at_from
        )
    if submitted_at_to:
        filters.append(DeviationInvestigationPushRecord.submitted_at < submitted_at_to)

    for filter_condition in filters:
        query = query.where(filter_condition)
        count_query = count_query.where(filter_condition)

    total = (await db.execute(count_query)).scalar_one()
    result = await db.execute(
        query.order_by(DeviationInvestigationPushRecord.submitted_at.desc().nullslast())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(result.scalars().all()), total


async def get_latest_deviation_investigation_push_records_by_deviation_ids(
    db: AsyncSession,
    deviation_ids: list[uuid.UUID],
) -> list[DeviationInvestigationPushRecord]:
    if not deviation_ids:
        return []

    result = await db.execute(
        select(DeviationInvestigationPushRecord)
        .where(
            DeviationInvestigationPushRecord.is_deleted.is_(False),
            DeviationInvestigationPushRecord.deviation_id.in_(deviation_ids),
        )
        .order_by(
            DeviationInvestigationPushRecord.deviation_id.asc(),
            DeviationInvestigationPushRecord.submitted_at.desc().nullslast(),
            DeviationInvestigationPushRecord.updated_at.desc(),
            DeviationInvestigationPushRecord.created_at.desc(),
        )
    )
    records = result.scalars().all()

    latest_records: list[DeviationInvestigationPushRecord] = []
    seen: set[uuid.UUID] = set()
    for record in records:
        if record.deviation_id in seen:
            continue
        seen.add(record.deviation_id)
        latest_records.append(record)
    return latest_records


async def get_deviation_investigation_push_record_by_deviation_and_round(
    db: AsyncSession,
    deviation_id: uuid.UUID,
    push_round: str,
) -> DeviationInvestigationPushRecord | None:
    result = await db.execute(
        select(DeviationInvestigationPushRecord).where(
            DeviationInvestigationPushRecord.is_deleted.is_(False),
            DeviationInvestigationPushRecord.deviation_id == deviation_id,
            DeviationInvestigationPushRecord.push_round == push_round,
        )
    )
    return result.scalar_one_or_none()


async def get_deviation_investigation_push_records_by_codes(
    db: AsyncSession,
    deviation_codes: list[str],
) -> list[DeviationInvestigationPushRecord]:
    if not deviation_codes:
        return []
    result = await db.execute(
        select(DeviationInvestigationPushRecord).where(
            DeviationInvestigationPushRecord.is_deleted.is_(False),
            DeviationInvestigationPushRecord.deviation_code.in_(deviation_codes),
        )
    )
    return list(result.scalars().all())


async def update_deviation_investigation_push_record(
    db: AsyncSession,
    record: DeviationInvestigationPushRecord,
    data: dict[str, Any],
) -> DeviationInvestigationPushRecord:
    for key, value in data.items():
        setattr(record, key, value)
    record.updated_at = datetime.now(UTC)
    await db.flush()
    return record


async def create_capa_plan_track(
    db: AsyncSession, data: dict[str, Any]
) -> CapaPlanTrack:
    record = CapaPlanTrack(**data)
    db.add(record)
    await db.flush()
    return record


async def delete_capa_plan_track(db: AsyncSession, record: CapaPlanTrack) -> None:
    """Soft-delete the locked track while retaining its Feishu identity."""
    record.is_deleted = True
    await db.flush()


async def get_capa_plan_track_by_id(
    db: AsyncSession, track_id: uuid.UUID, *, for_update: bool = False
) -> CapaPlanTrack | None:
    query = select(CapaPlanTrack).where(
        CapaPlanTrack.id == track_id,
        CapaPlanTrack.is_deleted.is_(False),
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    result = await db.execute(query)
    return result.scalar_one_or_none()


async def lock_capa_plan_track_by_feishu_id(
    db: AsyncSession, record_id: str
) -> CapaPlanTrack | None:
    result = await db.execute(
        select(CapaPlanTrack)
        .where(CapaPlanTrack.feishu_base_record_id == record_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def visible_capa_plan_feishu_ids(
    db: AsyncSession,
    record_ids: set[str],
    table_id: str,
    scope: DepartmentScope,
) -> set[str]:
    """Check the local binding, including tombstones, before exposing source rows."""
    if not record_ids:
        return set()
    visible = and_(
        CapaPlanTrack.is_deleted.is_(False),
        CAPA.id.is_not(None),
        or_(
            CapaPlanTrack.feishu_base_table_id.is_(None),
            CapaPlanTrack.feishu_base_table_id.in_(["", table_id]),
        ),
    )
    department = department_in_clause(CAPA.department, scope)
    if department is not None:
        visible = and_(visible, department)
    stmt = (
        select(CapaPlanTrack.feishu_base_record_id, visible)
        .outerjoin(
            CAPA, and_(CAPA.id == CapaPlanTrack.capa_id, CAPA.is_deleted.is_(False))
        )
        .where(
            CapaPlanTrack.feishu_base_record_id
            == any_(bindparam("record_ids", list(record_ids), type_=ARRAY(String)))
        )
    )
    bindings = {record_id: allowed for record_id, allowed in await db.execute(stmt)}
    return {
        record_id for record_id in record_ids if bindings.get(record_id, scope.is_all)
    }


async def find_unlinked_capa_plan_tracks(
    db: AsyncSession, capa_id: uuid.UUID, plan_content: str, *, for_update: bool = False
) -> list[CapaPlanTrack]:
    stmt = (
        select(CapaPlanTrack)
        .where(
            CapaPlanTrack.capa_id == capa_id,
            CapaPlanTrack.plan_content == plan_content,
            CapaPlanTrack.is_deleted.is_(False),
            or_(
                CapaPlanTrack.feishu_base_record_id.is_(None),
                CapaPlanTrack.feishu_base_record_id == "",
            ),
        )
        .order_by(CapaPlanTrack.id)
        .limit(2)
    )
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    result = await db.scalars(stmt)
    return list(result)


async def has_unconfirmed_capa_plan_creation(
    db: AsyncSession, source_key: str, capa_code: str, plan_content: str
) -> bool:
    request = CapaPlanTrack.feishu_create_request
    local_fields = request["local_fields"]
    query = select(CapaPlanTrack.id).where(
        request["source_key"].astext == source_key,
        func.btrim(local_fields["capa_code"].astext) == capa_code.strip(),
        func.btrim(local_fields["plan_content"].astext) == plan_content.strip(),
        CapaPlanTrack.feishu_base_record_id.is_(None),
    )
    return await db.scalar(query.limit(1)) is not None


async def get_capa_plan_tracks(
    db: AsyncSession,
    *,
    capa_id: uuid.UUID | None = None,
    capa_code: str | None = None,
    progress: str | None = None,
    owner_name: str | None = None,
    reminder_status: str | None = None,
    due_date_from: date | None = None,
    due_date_to: date | None = None,
    page: int = 1,
    page_size: int = 20,
    scope: DepartmentScope | None = None,
) -> tuple[list[CapaPlanTrack], int]:
    query = select(CapaPlanTrack).where(CapaPlanTrack.is_deleted.is_(False))
    count_query = (
        select(func.count())
        .select_from(CapaPlanTrack)
        .where(CapaPlanTrack.is_deleted.is_(False))
    )
    if scope is not None and not scope.is_all:
        query = query.join(CAPA, CapaPlanTrack.capa_id == CAPA.id)
        count_query = count_query.join(CAPA, CapaPlanTrack.capa_id == CAPA.id)
        department_filter = department_in_clause(CAPA.department, scope)
        query = query.where(CAPA.is_deleted.is_(False), department_filter)
        count_query = count_query.where(CAPA.is_deleted.is_(False), department_filter)

    filters = []
    if capa_id:
        filters.append(CapaPlanTrack.capa_id == capa_id)
    if capa_code:
        filters.append(CapaPlanTrack.capa_code.ilike(f"%{_escape_like(capa_code)}%"))
    if progress:
        filters.append(CapaPlanTrack.progress == progress)
    if owner_name:
        filters.append(CapaPlanTrack.owner_name.ilike(f"%{_escape_like(owner_name)}%"))
    if reminder_status:
        filters.append(CapaPlanTrack.reminder_status == reminder_status)
    if due_date_from:
        filters.append(CapaPlanTrack.due_date >= due_date_from)
    if due_date_to:
        filters.append(CapaPlanTrack.due_date <= due_date_to)

    for filter_condition in filters:
        query = query.where(filter_condition)
        count_query = count_query.where(filter_condition)

    total = (await db.execute(count_query)).scalar_one()
    result = await db.execute(
        query.order_by(CapaPlanTrack.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(result.scalars().all()), total


async def get_capa_plan_tracks_by_capa_ids(
    db: AsyncSession,
    capa_ids: list[uuid.UUID],
) -> list[CapaPlanTrack]:
    if not capa_ids:
        return []

    result = await db.execute(
        select(CapaPlanTrack)
        .where(
            CapaPlanTrack.capa_id.in_(capa_ids),
            CapaPlanTrack.is_deleted.is_(False),
        )
        .order_by(CapaPlanTrack.updated_at.desc(), CapaPlanTrack.created_at.desc())
    )
    return list(result.scalars().all())


async def update_capa_plan_track(
    db: AsyncSession,
    track: CapaPlanTrack,
    data: dict[str, Any],
) -> CapaPlanTrack:
    for key, value in data.items():
        setattr(track, key, value)
    track.updated_at = datetime.now(UTC)
    await db.flush()
    return track


# Department Weekly Confirmation repository
async def get_weekly_confirmation_by_id(
    db: AsyncSession, confirmation_id: uuid.UUID
) -> DepartmentWeeklyConfirmation | None:
    result = await db.execute(
        select(DepartmentWeeklyConfirmation).where(
            DepartmentWeeklyConfirmation.id == confirmation_id,
            DepartmentWeeklyConfirmation.is_deleted.is_(False),
        )
    )
    return result.scalar_one_or_none()


async def get_weekly_confirmation_by_department_week(
    db: AsyncSession, department: str, week_key: str
) -> DepartmentWeeklyConfirmation | None:
    result = await db.execute(
        select(DepartmentWeeklyConfirmation).where(
            DepartmentWeeklyConfirmation.department == department,
            DepartmentWeeklyConfirmation.week_key == week_key,
            DepartmentWeeklyConfirmation.is_deleted.is_(False),
        )
    )
    return result.scalar_one_or_none()


async def get_weekly_confirmations(
    db: AsyncSession,
    department: str | None = None,
    week_key: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[DepartmentWeeklyConfirmation], int]:
    query = select(DepartmentWeeklyConfirmation).where(
        DepartmentWeeklyConfirmation.is_deleted.is_(False)
    )
    count_query = (
        select(func.count())
        .select_from(DepartmentWeeklyConfirmation)
        .where(DepartmentWeeklyConfirmation.is_deleted.is_(False))
    )

    if department:
        query = query.where(DepartmentWeeklyConfirmation.department == department)
        count_query = count_query.where(
            DepartmentWeeklyConfirmation.department == department
        )
    if week_key:
        query = query.where(DepartmentWeeklyConfirmation.week_key == week_key)
        count_query = count_query.where(
            DepartmentWeeklyConfirmation.week_key == week_key
        )

    total = (await db.execute(count_query)).scalar_one()

    query = (
        query.order_by(DepartmentWeeklyConfirmation.confirmed_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await db.execute(query)
    return list(result.scalars().all()), total


async def create_weekly_confirmation(
    db: AsyncSession, data: dict[str, Any]
) -> DepartmentWeeklyConfirmation:
    confirmation = DepartmentWeeklyConfirmation(**data)
    db.add(confirmation)
    await db.flush()
    return confirmation


async def update_weekly_confirmation(
    db: AsyncSession,
    confirmation: DepartmentWeeklyConfirmation,
    data: dict[str, Any],
) -> DepartmentWeeklyConfirmation:
    for key, value in data.items():
        setattr(confirmation, key, value)
    await db.flush()
    return confirmation


async def delete_weekly_confirmation(
    db: AsyncSession, confirmation: DepartmentWeeklyConfirmation
) -> None:
    confirmation.is_deleted = True
    await db.flush()


# Attachment Review repository
def _attachment_review_filters(
    scope: AttachmentReviewScope | None,
) -> list[ColumnElement[bool]]:
    filters: list[ColumnElement[bool]] = []
    for parent, parent_id, parent_scope in (
        (Deviation, AttachmentReview.deviation_id, scope.deviation if scope else None),
        (CAPA, AttachmentReview.capa_id, scope.capa if scope else None),
    ):
        visible_parent = select(parent.id).where(
            parent.id == parent_id, parent.is_deleted.is_(False)
        )
        if parent_scope is not None:
            department_filter = department_in_clause(parent.department, parent_scope)
            if department_filter is not None:
                visible_parent = visible_parent.where(department_filter)
        filters.append(or_(parent_id.is_(None), visible_parent.exists()))
    if scope is not None:
        filters.append(
            or_(
                AttachmentReview.deviation_id.is_not(None),
                AttachmentReview.capa_id.is_not(None),
                AttachmentReview.reviewer_id == scope.reviewer_id,
            )
        )
    return filters


async def get_attachment_review_by_id(
    db: AsyncSession,
    review_id: uuid.UUID,
    *,
    scope: AttachmentReviewScope | None,
) -> AttachmentReview | None:
    result = await db.execute(
        select(AttachmentReview)
        .where(
            AttachmentReview.id == review_id,
            *_attachment_review_filters(scope),
        )
        .with_for_update(of=AttachmentReview)
    )
    return result.scalar_one_or_none()


async def get_attachment_reviews(
    db: AsyncSession,
    deviation_id: uuid.UUID | None = None,
    capa_id: uuid.UUID | None = None,
    attachment_url: str | None = None,
    *,
    scope: AttachmentReviewScope | None,
) -> list[AttachmentReview]:
    query = select(AttachmentReview).where(
        AttachmentReview.is_deleted.is_(False),
        *_attachment_review_filters(scope),
    )

    if deviation_id:
        query = query.where(AttachmentReview.deviation_id == deviation_id)
    if capa_id:
        query = query.where(AttachmentReview.capa_id == capa_id)
    if attachment_url:
        query = query.where(AttachmentReview.attachment_url == attachment_url)
    result = await db.scalars(
        query.order_by(AttachmentReview.review_time.desc(), AttachmentReview.id)
    )
    return list(result.all())


async def create_attachment_review(
    db: AsyncSession, data: dict[str, Any]
) -> AttachmentReview:
    review = AttachmentReview(**data)
    db.add(review)
    await db.flush()
    return review


async def delete_attachment_review(db: AsyncSession, review: AttachmentReview) -> None:
    review.is_deleted = True
    await db.flush()


# Deviation <-> CAPA link repository
async def get_related_capas_for_deviation(
    db: AsyncSession,
    deviation_id: uuid.UUID,
    deviation_code: str,
) -> list[CAPA]:
    """Return CAPAs linked to a deviation by three precise matching rules.

    Priority:
    1. CAPA.deviation_id == deviation_id
    2. CAPA.source == 'deviation' and CAPA.source_code == deviation_code
    3. CAPA.capa_code == 'CAPA-{deviation_code}'
    """
    from sqlalchemy import case

    expected_capa_code = f"CAPA-{deviation_code}"
    priority = case(
        (CAPA.deviation_id == deviation_id, 1),
        (
            (CAPA.source == "deviation") & (CAPA.source_code == deviation_code),
            2,
        ),
        (CAPA.capa_code == expected_capa_code, 3),
        else_=99,
    )
    query = (
        select(CAPA)
        .where(CAPA.is_deleted.is_(False))
        .where(
            or_(
                CAPA.deviation_id == deviation_id,
                ((CAPA.source == "deviation") & (CAPA.source_code == deviation_code)),
                CAPA.capa_code == expected_capa_code,
            )
        )
        .order_by(priority.asc(), CAPA.updated_at.desc())
    )
    result = await db.execute(query)
    return list(result.scalars().all())
