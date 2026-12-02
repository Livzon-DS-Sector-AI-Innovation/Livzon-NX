"""偏差（Deviation）业务逻辑（Q1 拆分自 quality_management.py）。"""

import asyncio
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, ForbiddenException, NotFoundException
from app.modules.quality import repository
from app.modules.quality.models import (
    CAPA,
    DepartmentWeeklyConfirmation,
    Deviation,
)
from app.modules.quality.page_access import (
    DEVIATION_LEDGER_PAGE,
    assert_deviation_department,
    deviation_page_scope,
    quality_record_page_scope,
)
from app.modules.quality.repository.quality_management import get_deviations_for_update
from app.modules.quality.schemas import (
    CreateDeviationRequest,
    DepartmentWeeklyConfirmationOut,
    DeviationDetail,
    DeviationListItem,
    DeviationReportRecordListItem,
    SubmitInvestigationRequest,
    SubmitReviewRequest,
    UpdateDeviationRequest,
)
from app.modules.quality.schemas.deviations import (
    DeviationBatchDeleteResult,
    DeviationReporterOption,
    DeviationReporterPage,
)
from app.modules.quality.service.quality_common import (
    _build_page_result,
    _parse_datetime_filter,
    _parse_datetime_filter_end_exclusive,
)
from app.platform.audit.service import record_audit_log
from app.platform.identity.data_scope import (
    DepartmentScope,
    current_page_key,
    department_in_clause,
)
from app.platform.identity.models import User
from app.platform.integrations.feishu.auth import FeishuCredentialsRequiredError
from app.platform.integrations.feishu.bitable_sync_client import FeishuBitableError

logger = logging.getLogger(__name__)
MONTHLY_DEVIATION_CODE_PATTERN = re.compile(r"^PC-(\d{4})(\d{3})$")

# Workflow constants
APPROVAL_STEP_ORDER = [
    "ai_analysis",
    "investigation",
    "dept_head_review",
    "cross_dept_head_review",
    "qa_review",
    "qa_head_review",
    "quality_head_review",
]

APPROVAL_STEP_LABELS = {
    "ai_analysis": "AI分析",
    "investigation": "调查",
    "dept_head_review": "部门负责人审核",
    "cross_dept_head_review": "跨部门负责人审核",
    "qa_review": "所属QA审核",
    "qa_head_review": "QA负责人审核",
    "quality_head_review": "质量负责人审核",
}

STATUS_TO_STEP = {
    "pending_ai_analysis": "ai_analysis",
    "pending_investigation": "investigation",
    "pending_dept_head_review": "dept_head_review",
    "pending_cross_dept_head_review": "cross_dept_head_review",
    "pending_qa_review": "qa_review",
    "pending_qa_head_review": "qa_head_review",
    "pending_quality_head_review": "quality_head_review",
}

STEP_TO_NEXT_STATUS = {
    "ai_analysis": "pending_investigation",
    "investigation": "pending_dept_head_review",
    "dept_head_review": "pending_cross_dept_head_review",
    "cross_dept_head_review": "pending_qa_review",
    "qa_review": "pending_qa_head_review",
    "qa_head_review": "pending_quality_head_review",
    "quality_head_review": "pending_final_code",
}

STEP_ROLE_LABELS = {
    "ai_analysis": "AI系统",
    "investigation": "调查人",
    "dept_head_review": "部门负责人",
    "cross_dept_head_review": "跨部门负责人",
    "qa_review": "所属QA",
    "qa_head_review": "QA负责人",
    "quality_head_review": "质量负责人",
}

STATUS_TO_PENDING = {
    "ai_analysis": "pending_ai_analysis",
    "investigation": "pending_investigation",
    "dept_head_review": "pending_dept_head_review",
    "cross_dept_head_review": "pending_cross_dept_head_review",
    "qa_review": "pending_qa_review",
    "qa_head_review": "pending_qa_head_review",
    "quality_head_review": "pending_quality_head_review",
}


async def _build_deviation_list_items(
    db: AsyncSession, items: list[Deviation], scope: DepartmentScope | None = None
) -> list[dict[str, Any]]:
    item_dicts: list[dict[str, Any]] = []
    for item in items:
        item_dict = DeviationListItem.model_validate(item).model_dump()
        related_capas = await repository.get_related_capas_for_deviation(
            db, item.id, item.deviation_code
        )
        if scope is not None:
            related_capas = [c for c in related_capas if scope.allows(c.department)]
        item_dict["related_capa_codes"] = [capa.capa_code for capa in related_capas]
        item_dict["related_capas"] = [
            {"id": capa.id, "capa_code": capa.capa_code} for capa in related_capas
        ]
        item_dict["close_time"] = (
            item.status_updated_at if item.status == "closed" else None
        )
        item_dicts.append(item_dict)
    return item_dicts


def _pick_report_status(
    item: dict[str, Any],
) -> str | None:
    return (
        item.get("report_status")
        or item.get("qa_head_result")
        or item.get("qa_result")
        or item.get("department_head_result")
        or item.get("status")
    )


async def _report_record_scope(db: AsyncSession) -> DepartmentScope | None:
    if current_page_key.get() == DEVIATION_LEDGER_PAGE:
        return await deviation_page_scope(db)
    return await quality_record_page_scope(db)


async def _build_deviation_report_record_items_from_feishu(
    db: AsyncSession,
    *,
    page: int,
    page_size: int,
    scope: DepartmentScope | None = None,
) -> dict[str, Any] | None:
    from app.modules.quality.service import quality_feishu_sync as feishu_sync_service

    runtime = await feishu_sync_service.feishu_sync._resolve_runtime(db)
    report_entity = runtime.get_entity_config(
        "deviation_report_record", direction="pull"
    )
    if not runtime.is_enabled() or not report_entity or not report_entity.table_id:
        return None

    try:
        records = await feishu_sync_service.feishu_sync.search_records(
            db,
            "deviation_report_record",
            None,
        )
    except (FeishuBitableError, FeishuCredentialsRequiredError, httpx.HTTPError) as exc:
        logger.warning("偏差报告记录飞书读取失败: %s", type(exc).__name__)
        return None
    if not records:
        return None
    field_value = feishu_sync_service._get_mapped_field_value
    normalize_text = feishu_sync_service._normalize_text
    normalize_option_list = feishu_sync_service._normalize_option_list
    join_product_batch = feishu_sync_service._join_product_batch
    parse_datetime = feishu_sync_service._parse_feishu_datetime
    normalize_review_result = feishu_sync_service._normalize_review_result
    get_record_modified_at = feishu_sync_service._get_record_modified_at
    if scope is not None:
        records = [
            record
            for record in records
            if scope.allows(
                normalize_text(
                    field_value(report_entity, record.get("fields") or {}, "部门")
                )
            )
        ]

    deviation_codes = [
        normalize_text(
            field_value(report_entity, record.get("fields") or {}, "偏差编号")
        )
        for record in records
    ]
    linked_deviations = await repository.get_deviations_by_codes(
        db, [code for code in deviation_codes if code]
    )
    deviation_map = {
        deviation.deviation_code: deviation
        for deviation in linked_deviations
        if scope is None or scope.allows(deviation.department)
    }

    items: list[dict[str, Any]] = []
    for record in records:
        fields = record.get("fields") or {}
        deviation_code = normalize_text(field_value(report_entity, fields, "偏差编号"))
        linked_deviation = deviation_map.get(deviation_code) if deviation_code else None
        products = normalize_option_list(field_value(report_entity, fields, "涉及产品"))
        batch_numbers = normalize_text(field_value(report_entity, fields, "涉及批次"))
        item = DeviationReportRecordListItem(
            id=record.get("record_id", ""),
            deviation_id=linked_deviation.id if linked_deviation else None,
            deviation_code=deviation_code,
            report_time=parse_datetime(field_value(report_entity, fields, "报告时间")),
            event_type=normalize_text(field_value(report_entity, fields, "事件类型")),
            description=normalize_text(field_value(report_entity, fields, "偏差内容")),
            products=products,
            batch_numbers=batch_numbers,
            product_batch=join_product_batch(products, batch_numbers),
            department=normalize_text(field_value(report_entity, fields, "部门")),
            reporter_name=normalize_text(field_value(report_entity, fields, "报告人")),
            department_head=normalize_text(
                field_value(report_entity, fields, "部门负责人")
            ),
            department_head_result=normalize_review_result(
                field_value(report_entity, fields, "部门负责人确认")
            ),
            department_head_reviewed_at=parse_datetime(
                field_value(report_entity, fields, "部门负责人确认时间")
            ),
            qa_name=normalize_text(field_value(report_entity, fields, "QA")),
            qa_result=normalize_review_result(
                field_value(report_entity, fields, "QA确认")
            ),
            qa_reviewed_at=parse_datetime(
                field_value(report_entity, fields, "QA确认时间")
            ),
            qa_head_name=normalize_text(field_value(report_entity, fields, "QA负责人")),
            qa_head_result=normalize_review_result(
                field_value(report_entity, fields, "QA负责人确认")
            ),
            qa_head_reviewed_at=parse_datetime(
                field_value(report_entity, fields, "QA负责人确认时间")
            ),
            report_status=normalize_text(
                field_value(report_entity, fields, "报告状态")
            ),
            feishu_base_table_id=report_entity.table_id,
            feishu_base_record_id=record.get("record_id"),
            feishu_sync_status="synced",
            feishu_last_sync_error=None,
            feishu_last_sync_direction="base_to_system",
            feishu_synced_at=get_record_modified_at(record),
            feishu_source_updated_at=get_record_modified_at(record),
        ).model_dump()
        item["reporters"] = feishu_sync_service._parse_person_field(
            field_value(report_entity, fields, "报告人")
        )
        item["department_heads"] = feishu_sync_service._parse_person_field(
            field_value(report_entity, fields, "部门负责人")
        )
        item["qas"] = feishu_sync_service._parse_person_field(
            field_value(report_entity, fields, "QA")
        )
        item["qa_heads"] = feishu_sync_service._parse_person_field(
            field_value(report_entity, fields, "QA负责人")
        )
        item["attachments"] = feishu_sync_service._parse_attachment_field(
            field_value(report_entity, fields, "相关附件")
        )
        item["report_status"] = _pick_report_status(item)
        items.append(item)

    items.sort(
        key=lambda item: (
            item.get("report_time") or datetime.min.replace(tzinfo=UTC),
            item.get("feishu_source_updated_at") or datetime.min.replace(tzinfo=UTC),
        ),
        reverse=True,
    )
    start = (page - 1) * page_size
    end = start + page_size
    return _build_page_result(items[start:end], len(items), page, page_size)


async def _get_deviation_report_record_from_feishu(
    db: AsyncSession,
    feishu_record_id: str,
) -> tuple[dict[str, Any], Any, Any]:
    from app.modules.quality.service import quality_feishu_sync as feishu_sync_service

    runtime = await feishu_sync_service.feishu_sync._resolve_runtime(db)
    report_entity = runtime.get_entity_config(
        "deviation_report_record", direction="pull"
    )
    if not runtime.is_enabled() or not report_entity:
        raise AppException(message="报告记录飞书 Base 未启用")

    records = await feishu_sync_service.feishu_sync.search_records(
        db,
        "deviation_report_record",
        None,
    )
    for record in records:
        if str(record.get("record_id") or "") == feishu_record_id:
            return record, report_entity, feishu_sync_service
    raise NotFoundException(resource="偏差报告记录")


async def ensure_deviation_from_report_record(
    db: AsyncSession,
    feishu_record_id: str,
) -> dict[str, Any]:
    scope = await _report_record_scope(db)
    (
        record,
        report_entity,
        feishu_sync_service,
    ) = await _get_deviation_report_record_from_feishu(
        db,
        feishu_record_id,
    )
    fields = record.get("fields") or {}
    field_value = feishu_sync_service._get_mapped_field_value
    normalize_text = feishu_sync_service._normalize_text
    normalize_option_list = feishu_sync_service._normalize_option_list
    join_product_batch = feishu_sync_service._join_product_batch
    parse_datetime = feishu_sync_service._parse_feishu_datetime
    get_record_modified_at = feishu_sync_service._get_record_modified_at

    deviation_code = normalize_text(field_value(report_entity, fields, "偏差编号"))
    if not deviation_code:
        raise AppException(message="飞书报告记录缺少偏差编号")

    description = normalize_text(field_value(report_entity, fields, "偏差内容"))
    products = normalize_option_list(field_value(report_entity, fields, "涉及产品"))
    batch_numbers = normalize_text(field_value(report_entity, fields, "涉及批次"))
    product_batch = join_product_batch(products, batch_numbers)
    department = normalize_text(field_value(report_entity, fields, "部门"))
    assert_deviation_department(scope, department)
    reporter_name = normalize_text(field_value(report_entity, fields, "报告人"))
    report_time = parse_datetime(field_value(report_entity, fields, "报告时间"))
    source_updated_at = get_record_modified_at(record)

    result = await db.execute(
        select(Deviation).where(
            Deviation.feishu_base_record_id == feishu_record_id,
            Deviation.is_deleted.is_(False),
        )
    )
    deviation = result.scalar_one_or_none()
    created = False
    if not deviation:
        deviation = await repository.get_deviation_by_code(db, deviation_code)

    payload = {
        "deviation_code": deviation_code,
        "title": description or deviation_code,
        "department": department,
        "discovery_date": report_time,
        "description": description,
        "affected_items": product_batch,
        "discoverer": reporter_name,
    }

    if not deviation:
        try:
            deviation = await repository.create_deviation(
                db,
                {
                    **payload,
                    "status": "draft",
                },
            )
            created = True
        except IntegrityError:
            await db.rollback()
            deviation = await repository.get_deviation_by_code(db, deviation_code)
            if not deviation:
                raise
            assert_deviation_department(scope, deviation.department)
    else:
        assert_deviation_department(scope, deviation.department)
        await repository.update_deviation(db, deviation, payload)

    await feishu_sync_service._mark_sync_success(
        db,
        deviation,
        table_id=report_entity.table_id,
        record_id=feishu_record_id,
        direction="base_to_system",
        source_updated_at=source_updated_at,
    )
    return {
        "deviation_id": str(deviation.id),
        "deviation_code": deviation.deviation_code,
        "created": created,
    }


async def _search_deviation_report_record_codes_from_feishu(
    db: AsyncSession,
) -> list[str]:
    from app.modules.quality.service import quality_feishu_sync as feishu_sync_service

    runtime = await feishu_sync_service.feishu_sync._resolve_runtime(db)
    report_entity = runtime.get_entity_config(
        "deviation_report_record", direction="pull"
    )
    if not runtime.is_enabled() or not report_entity:
        raise AppException(message="无法从飞书报告记录表生成偏差编号")

    records = await feishu_sync_service.feishu_sync.search_records(
        db,
        "deviation_report_record",
        None,
    )
    field_value = feishu_sync_service._get_mapped_field_value
    normalize_text = feishu_sync_service._normalize_text

    codes: list[str] = []
    for record in records:
        fields = record.get("fields") or {}
        code = normalize_text(field_value(report_entity, fields, "偏差编号"))
        if code:
            codes.append(code)
    return codes


async def _generate_monthly_deviation_code(
    db: AsyncSession,
    now: datetime,
) -> str:
    prefix = f"PC-{now.strftime('%y%m')}"
    try:
        codes = await _search_deviation_report_record_codes_from_feishu(db)
    except Exception:  # pragma: no cover - guarded by tests below
        raise AppException(message="无法从飞书报告记录表生成偏差编号")

    max_sequence = 0
    for code in codes:
        match = MONTHLY_DEVIATION_CODE_PATTERN.match(code)
        if not match:
            continue
        code_prefix, sequence = match.groups()
        if f"PC-{code_prefix}" != prefix:
            continue
        max_sequence = max(max_sequence, int(sequence))
    return f"{prefix}{max_sequence + 1:03d}"


# ============ Deviation Service ============
async def get_deviation_list(
    db: AsyncSession,
    status: str | None = None,
    level: str | None = None,
    department: str | None = None,
    keyword: str | None = None,
    deviation_code: str | None = None,
    product_keyword: str | None = None,
    has_occurred_before: bool | None = None,
    is_closed: bool | None = None,
    investigation_completed_from: str | None = None,
    investigation_completed_to: str | None = None,
    root_cause_keyword: str | None = None,
    corrective_actions_keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
    scope: DepartmentScope | None = None,
) -> dict[str, Any]:
    page_scope = await deviation_page_scope(db)
    if page_scope is not None:
        scope = page_scope
        if department is not None:
            assert_deviation_department(scope, department)
    items, total = await repository.get_deviations(
        db,
        status=status,
        level=level,
        department=department,
        keyword=keyword,
        page=page,
        page_size=page_size,
        deviation_code=deviation_code,
        product_keyword=product_keyword,
        has_occurred_before=has_occurred_before,
        is_closed=is_closed,
        investigation_completed_from=_parse_datetime_filter(
            investigation_completed_from
        ),
        investigation_completed_to=_parse_datetime_filter_end_exclusive(
            investigation_completed_to
        ),
        root_cause_keyword=root_cause_keyword,
        corrective_actions_keyword=corrective_actions_keyword,
        scope=scope,
    )

    return _build_page_result(
        await _build_deviation_list_items(db, items, scope=scope),
        total,
        page,
        page_size,
    )


async def get_deviation_report_record_list(
    db: AsyncSession,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    scope = await _report_record_scope(db)
    result = await _build_deviation_report_record_items_from_feishu(
        db,
        page=page,
        page_size=page_size,
        scope=scope,
    )
    if result is not None:
        return result

    filters = [Deviation.is_deleted.is_(False)]
    if scope is not None:
        department_filter = department_in_clause(Deviation.department, scope)
        if department_filter is not None:
            filters.append(department_filter)
    total = (
        await db.execute(select(func.count()).select_from(Deviation).where(*filters))
    ).scalar_one()
    rows = (
        await db.scalars(
            select(Deviation)
            .where(*filters)
            .order_by(
                Deviation.discovery_date.desc().nullslast(),
                Deviation.created_at.desc(),
                Deviation.id,
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    items = [
        DeviationReportRecordListItem(
            id=str(item.id),
            deviation_id=item.id,
            deviation_code=item.deviation_code,
            report_time=item.discovery_date,
            description=item.description,
            batch_numbers=item.batch_number,
            product_batch=item.affected_items or item.batch_number,
            department=item.department,
            reporter_name=item.discoverer,
            report_status=item.status,
            feishu_base_table_id=item.feishu_base_table_id,
            feishu_base_record_id=item.feishu_base_record_id,
            feishu_sync_status=item.feishu_sync_status,
            feishu_last_sync_error=item.feishu_last_sync_error,
            feishu_last_sync_direction=item.feishu_last_sync_direction,
            feishu_synced_at=item.feishu_synced_at,
            feishu_source_updated_at=item.feishu_source_updated_at,
        ).model_dump()
        for item in rows
    ]
    return _build_page_result(items, total, page, page_size)


async def get_deviation_detail(
    db: AsyncSession, deviation_id: uuid.UUID
) -> DeviationDetail:
    scope = await deviation_page_scope(db)
    result = await db.execute(
        select(Deviation).where(
            Deviation.id == deviation_id, Deviation.is_deleted.is_(False)
        )
    )
    deviation = result.scalar_one_or_none()
    if not deviation:
        raise NotFoundException(resource="偏差", resource_id=str(deviation_id))
    assert_deviation_department(scope, deviation.department)
    detail = DeviationDetail.model_validate(deviation)
    # 本地模型无 close_time 列：已关闭记录以状态更新时间作为关闭时间返回
    detail.close_time = (
        deviation.status_updated_at if deviation.status == "closed" else None
    )
    return detail


async def get_related_capas_for_deviation(
    db: AsyncSession,
    deviation_id: uuid.UUID,
) -> list[dict[str, Any]]:
    """Return deduplicated CAPA list linked to a deviation.

    Uses repository.get_related_capas_for_deviation and removes duplicates by CAPA.id.
    """
    from app.modules.quality.repository import quality_management as repository
    from app.modules.quality.schemas.capa import CapaListItem

    scope = await deviation_page_scope(db)
    deviation = await db.get(Deviation, deviation_id)
    if not deviation or deviation.is_deleted:
        raise NotFoundException(resource="偏差")
    assert_deviation_department(scope, deviation.department)

    capas = await repository.get_related_capas_for_deviation(
        db, deviation.id, deviation.deviation_code
    )
    unique: list[CAPA] = []
    seen: set[uuid.UUID] = set()
    for capa in capas:
        if scope is not None and not scope.allows(capa.department):
            continue
        if capa.id in seen:
            continue
        seen.add(capa.id)
        unique.append(capa)
    return [CapaListItem.model_validate(capa).model_dump() for capa in unique]


@dataclass(slots=True)
class SelectedReporterContact:
    name: str | None
    open_id: str | None
    department: str | None = None


async def _resolve_selected_reporter_contact(
    db: AsyncSession, reporter_open_id: str | None
) -> SelectedReporterContact:
    normalized_open_id = (reporter_open_id or "").strip()
    if not normalized_open_id:
        raise AppException(message="报告人不能为空")

    from app.modules.quality.service.person_directory import (
        resolve_person_by_open_id,
    )

    person = await resolve_person_by_open_id(db, normalized_open_id)
    if person is not None:
        return SelectedReporterContact(
            name=person.get("name"),
            open_id=person.get("open_id"),
            department=person.get("department"),
        )

    raise AppException(message="所选报告人不在人事飞书联系人目录中")


async def _reporter_contacts(
    db: AsyncSession,
    *,
    page: int = 1,
    page_size: int = 50,
    scope: DepartmentScope | None = None,
    keyword: str | None = None,
    open_id: str | None = None,
) -> dict[str, Any]:
    from app.modules.quality.service.person_directory import get_person_options

    try:
        items = await get_person_options(db, limit=5000)
    except AppException:
        raise
    except Exception as exc:
        raise AppException(
            status_code=503, message="人员目录暂不可用，请稍后重试"
        ) from exc
    normalized_keyword = (keyword or "").strip().lower()
    if normalized_keyword:
        items = [
            item
            for item in items
            if normalized_keyword in str(item.get("name") or "").lower()
            or normalized_keyword in str(item.get("department") or "").lower()
        ]
    if open_id:
        items = [
            item
            for item in items
            if str(item.get("open_id") or "").strip() == open_id.strip()
        ]
    if scope is not None:
        items = [
            item for item in items if scope.allows(str(item.get("department") or ""))
        ]
    total = len(items)
    start = (page - 1) * page_size
    page_items = items[start : start + page_size]
    return {"items": page_items, "total": total}


async def get_deviation_reporters(
    db: AsyncSession,
    *,
    page: int = 1,
    page_size: int = 50,
    keyword: str | None = None,
    scope: DepartmentScope | None = None,
) -> DeviationReporterPage:
    page_scope = await deviation_page_scope(db)
    result = await _reporter_contacts(
        db,
        page=page,
        page_size=page_size,
        keyword=keyword,
        scope=page_scope if page_scope is not None else scope,
    )
    return DeviationReporterPage(
        items=[
            DeviationReporterOption.model_validate(item) for item in result["items"]
        ],
        total=result["total"],
        page=page,
        page_size=page_size,
    )


async def create_deviation(
    db: AsyncSession,
    data: CreateDeviationRequest,
    user_id: str,
    current_user: User | None = None,
    *,
    commit: bool = True,
) -> dict[str, str]:
    scope = await deviation_page_scope(db)
    assert_deviation_department(scope, (data.department or "").strip())
    if scope is not None and (data.is_closed or data.close_time):
        raise ForbiddenException("偏差关闭请通过对应业务流程执行")
    # 台账口径：报告人/部门不再强制（与台账表格列保持一致）。
    # 仍提供报告人时沿用原校验；未提供时报告人留空。
    if (data.reporter_open_id or "").strip():
        reporter_contact = await _resolve_selected_reporter_contact(
            db, data.reporter_open_id
        )
        if scope is not None:
            assert_deviation_department(scope, reporter_contact.department)
            if reporter_contact.department != (data.department or "").strip():
                raise AppException(message="报告人部门已变化，请重新选择报告人后提交")
    else:
        reporter_contact = SelectedReporterContact(name="", open_id=None, department="")
    description = (data.description or "").strip()
    product_batch = (data.affected_items or "").strip()
    # 部门缺省回落到创建人所属部门；部门范围受限且仍无法归属时报错，
    # 避免产生当前用户不可见的记录（管理员全范围允许空部门，与导入路径一致）
    department = (data.department or "").strip()
    if not department and current_user is not None:
        department = (getattr(current_user, "department", "") or "").strip()
    if scope is not None and not scope.is_all and not department:
        raise AppException(message="部门不能为空")
    if not description:
        raise AppException(message="偏差内容不能为空")
    if not product_batch:
        raise AppException(message="涉及产品名称/批号不能为空")

    now = datetime.now(UTC)
    # 偏差编号：允许手动指定（仅查重），留空则按月自动生成
    manual_code = (data.deviation_code or "").strip()
    if manual_code and await repository.exists_by_deviation_code(db, manual_code):
        raise AppException(message="偏差编号已存在")
    # 台账口径：允许创建时直接登记关闭状态（页面上下文已在上方禁止）
    create_is_closed = bool(data.is_closed)
    create_close_time = (
        datetime.fromisoformat(str(data.close_time).replace("Z", "+00:00"))
        if data.close_time
        else None
    )
    create_status = "closed" if create_is_closed else "draft"
    create_status_updated_at = (create_close_time or now) if create_is_closed else now
    deviation = Deviation(
        deviation_code=manual_code or await _generate_monthly_deviation_code(db, now),
        title=(data.title or description)[:255],
        department=department,
        discovery_date=(
            datetime.fromisoformat(data.discovery_date) if data.discovery_date else now
        ),
        discovery_time=data.discovery_time,
        discovery_location=data.discovery_location,
        level=data.level,
        root_cause_category=data.root_cause_category,
        description=description,
        immediate_actions=data.immediate_actions,
        attachments=data.attachments,
        affected_items=product_batch,
        batch_number=data.batch_number,
        has_occurred_before=data.has_occurred_before,
        previous_occurrence_code=data.previous_occurrence_code,
        material_disposition=data.material_disposition,
        corrective_actions=data.corrective_actions,
        root_cause_analysis=data.root_cause_analysis,
        investigation_completed_at=(
            datetime.fromisoformat(data.investigation_completed_at)
            if data.investigation_completed_at
            else None
        ),
        handler=data.handler,
        needs_cross_dept_review=data.needs_cross_dept_review,
        cross_dept_reviewers=[r.model_dump() for r in data.cross_dept_reviewers]
        if data.cross_dept_reviewers
        else [],
        reporter_id=None,
        discoverer=reporter_contact.name or "",
        status=create_status,
        status_updated_at=create_status_updated_at,
    )
    db.add(deviation)
    try:
        if scope is not None:
            await db.flush()
            await record_audit_log(
                db,
                action="创建偏差记录",
                user_id=uuid.UUID(user_id),
                resource_type="quality.deviation",
                resource_id=deviation.id,
                extra={"page_key": current_page_key.get()},
            )
        if commit:
            await db.commit()
        elif scope is None:
            await db.flush()

    except Exception:
        if commit:
            await db.rollback()

        raise
    result = await db.execute(select(Deviation).where(Deviation.id == deviation.id))
    deviation = result.scalar_one()
    return {"id": str(deviation.id), "code": deviation.deviation_code}


async def update_deviation(
    db: AsyncSession,
    deviation_id: uuid.UUID,
    data: UpdateDeviationRequest,
    user_id: str,
) -> dict[str, bool]:
    scope = await deviation_page_scope(db)
    result = await db.execute(
        select(Deviation)
        .where(Deviation.id == deviation_id, Deviation.is_deleted.is_(False))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    deviation = result.scalar_one_or_none()
    if not deviation:
        raise NotFoundException(resource="偏差", resource_id=str(deviation_id))

    update_data = data.model_dump(exclude_unset=True)
    assert_deviation_department(scope, deviation.department)
    assert_deviation_department(
        scope, update_data.get("department", deviation.department)
    )
    # 台账口径：是否关闭/关闭时间允许在编辑中登记，其余流程字段仍走业务流程
    is_closed = update_data.pop("is_closed", None)
    close_time_raw = update_data.pop("close_time", None)
    if "deviation_code" in update_data:
        # 偏差编号允许编辑，但必须非空且不与其他记录重复
        new_code = (update_data.get("deviation_code") or "").strip()
        if not new_code:
            raise AppException(message="偏差编号不能为空")
        if (
            new_code != deviation.deviation_code
            and await repository.exists_by_deviation_code(
                db, new_code, exclude_id=deviation.id
            )
        ):
            raise AppException(message="偏差编号已存在")
        update_data["deviation_code"] = new_code
    if scope is not None:
        for field in (
            "status",
            "review_opinions",
            "final_code",
            "returned_step",
            "report_versions",
            "ai_analysis",
            "investigation_records",
            "needs_cross_dept_review",
            "cross_dept_reviewers",
        ):
            if field in update_data and update_data[field] != getattr(
                deviation, field, None
            ):
                raise ForbiddenException("审批、关闭和流程记录请通过对应业务流程调整")
    # 日期字段：前端传 ISO 字符串，需转换为 datetime，否则 SQLAlchemy 类型绑定失败
    date_fields = ["discovery_date", "investigation_completed_at", "close_time"]
    for field, value in update_data.items():
        if field in [
            "ai_analysis",
            "investigation_records",
            "review_opinions",
            "cross_dept_reviewers",
            "report_versions",
        ]:
            setattr(deviation, field, value)
        elif field in date_fields and value:
            setattr(
                deviation,
                field,
                datetime.fromisoformat(str(value).replace("Z", "+00:00")),
            )
        else:
            setattr(deviation, field, value)

    deviation.updated_at = datetime.now(UTC)
    if data.status:
        deviation.status_updated_at = datetime.now(UTC)

    # 是否关闭：按台账登记维护关闭状态；关闭时间只登记到日期
    if is_closed is not None:
        if is_closed:
            deviation.status = "closed"
            close_time = (
                datetime.fromisoformat(str(close_time_raw).replace("Z", "+00:00"))
                if close_time_raw
                else None
            )
            if close_time is not None and close_time.tzinfo is None:
                close_time = close_time.replace(tzinfo=UTC)
            deviation.status_updated_at = close_time or datetime.now(UTC)
        elif deviation.status == "closed":
            deviation.status = "draft"
            deviation.status_updated_at = datetime.now(UTC)

    try:
        if scope is not None:
            await record_audit_log(
                db,
                action="修改偏差记录",
                user_id=uuid.UUID(user_id),
                resource_type="quality.deviation",
                resource_id=deviation.id,
                extra={
                    "page_key": current_page_key.get(),
                    "fields": sorted(update_data),
                },
            )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return {"success": True}


async def delete_deviation(
    db: AsyncSession, deviation_id: uuid.UUID, deleted_by: uuid.UUID | None = None
) -> dict[str, bool]:
    scope = await deviation_page_scope(db)
    result = await db.execute(
        select(Deviation)
        .where(Deviation.id == deviation_id, Deviation.is_deleted.is_(False))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    deviation = result.scalar_one_or_none()
    if not deviation:
        raise NotFoundException(resource="偏差", resource_id=str(deviation_id))
    assert_deviation_department(scope, deviation.department)
    deviation.is_deleted = True
    deviation.deleted_by = deleted_by
    deviation.deleted_at = datetime.now(UTC)
    deviation.updated_at = datetime.now(UTC)
    await record_audit_log(
        db,
        action="delete",
        user_id=deleted_by,
        resource_type="quality.deviation",
        resource_id=deviation.id,
        old_value={
            "deviation_code": deviation.deviation_code,
            "title": deviation.title,
            "status": deviation.status,
        },
        extra={"page_key": current_page_key.get()},
    )
    try:
        await db.commit()

    except Exception:
        await db.rollback()

        raise
    return {"success": True}


async def batch_delete_deviations(
    db: AsyncSession, ids: list[uuid.UUID], *, deleted_by: uuid.UUID
) -> DeviationBatchDeleteResult:
    """Validate the whole locked set before writing; commit records and audit once."""
    scope = await deviation_page_scope(db)
    rows = await get_deviations_for_update(db, ids)
    for row in rows:
        assert_deviation_department(scope, row.department)
    if len(rows) != len(ids):
        raise NotFoundException(resource="所选偏差记录（可能已删除）")
    try:
        now = datetime.now(UTC)
        for row in rows:
            row.is_deleted = True
            row.deleted_by = deleted_by
            row.deleted_at = now
            row.updated_at = now
            await record_audit_log(
                db,
                action="批量删除偏差记录",
                user_id=deleted_by,
                resource_type="quality.deviation",
                resource_id=row.id,
                extra={"page_key": current_page_key.get(), "batch_size": len(rows)},
            )
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    return DeviationBatchDeleteResult(deleted=len(rows))


async def submit_investigation(
    db: AsyncSession,
    deviation_id: uuid.UUID,
    data: SubmitInvestigationRequest,
    user_id: str,
) -> dict[str, bool]:
    result = await db.execute(
        select(Deviation).where(
            Deviation.id == deviation_id, Deviation.is_deleted.is_(False)
        )
    )
    deviation = result.scalar_one_or_none()
    if not deviation:
        raise NotFoundException(resource="偏差", resource_id=str(deviation_id))
    assert_deviation_department(await deviation_page_scope(db), deviation.department)
    if deviation.status != "pending_investigation":
        raise AppException(message="只有待调查状态的偏差才能提交调查报告")

    if data.description:
        deviation.description = data.description
    if data.investigation_records:
        deviation.investigation_records = data.investigation_records

    deviation.status = "pending_dept_head_review"
    deviation.status_updated_at = datetime.now(UTC)
    deviation.updated_at = datetime.now(UTC)
    try:
        await db.commit()

    except Exception:
        await db.rollback()

        raise
    return {"success": True}


async def submit_review(
    db: AsyncSession, deviation_id: uuid.UUID, data: SubmitReviewRequest, user_id: str
) -> dict[str, bool]:
    result = await db.execute(
        select(Deviation).where(
            Deviation.id == deviation_id, Deviation.is_deleted.is_(False)
        )
    )
    deviation = result.scalar_one_or_none()
    if not deviation:
        raise NotFoundException(resource="偏差", resource_id=str(deviation_id))

    current_step = STATUS_TO_STEP.get(deviation.status)
    if not current_step:
        raise AppException(message="当前状态不在审核流程中")
    if current_step != data.step:
        raise AppException(message="当前需要完成的审核步骤与提交的不一致")

    review_opinions = deviation.review_opinions or []
    new_opinion = {
        "content": data.content,
        "author": user_id,
        "step": data.step,
        "result": data.result,
        "createTime": datetime.now(UTC).isoformat(),
    }
    review_opinions.append(new_opinion)

    if data.result == "rejected":
        deviation.status = "returned"
        deviation.returned_step = data.step
        deviation.review_opinions = review_opinions
        deviation.status_updated_at = datetime.now(UTC)
        deviation.updated_at = datetime.now(UTC)
        try:
            await db.commit()

        except Exception:
            await db.rollback()

            raise
        return {"success": True}

    next_status = STEP_TO_NEXT_STATUS.get(data.step)
    if not next_status:
        raise AppException(message="无法确定下一步状态")

    if data.step == "qa_review" and data.result == "approved" and data.reason_category:
        deviation.root_cause_category = data.reason_category
    if data.step == "qa_head_review" and data.deviation_level:
        deviation.level = data.deviation_level

    deviation.status = next_status
    deviation.review_opinions = review_opinions
    deviation.status_updated_at = datetime.now(UTC)
    deviation.updated_at = datetime.now(UTC)
    try:
        await db.commit()

    except Exception:
        await db.rollback()

        raise
    return {"success": True}


async def submit_final_code(
    db: AsyncSession, deviation_id: uuid.UUID, final_code: str, user_id: str
) -> dict[str, bool]:
    result = await db.execute(
        select(Deviation).where(
            Deviation.id == deviation_id, Deviation.is_deleted.is_(False)
        )
    )
    deviation = result.scalar_one_or_none()
    if not deviation:
        raise NotFoundException(resource="偏差", resource_id=str(deviation_id))
    if deviation.status != "pending_final_code":
        raise AppException(message="当前状态不允许提交最终编号")
    if not final_code or not final_code.strip():
        raise AppException(message="最终编号不能为空")

    deviation.final_code = final_code.strip()
    deviation.status = "closed"
    deviation.status_updated_at = datetime.now(UTC)
    deviation.updated_at = datetime.now(UTC)
    try:
        await db.commit()

    except Exception:
        await db.rollback()

        raise
    return {"success": True}


async def resubmit_deviation(
    db: AsyncSession, deviation_id: uuid.UUID, user_id: str
) -> dict[str, bool]:
    result = await db.execute(
        select(Deviation).where(
            Deviation.id == deviation_id, Deviation.is_deleted.is_(False)
        )
    )
    deviation = result.scalar_one_or_none()
    if not deviation:
        raise NotFoundException(resource="偏差", resource_id=str(deviation_id))
    assert_deviation_department(await deviation_page_scope(db), deviation.department)
    if deviation.status != "returned":
        raise AppException(message="只有退回状态的偏差才能重新提交")

    returned_step = deviation.returned_step
    target_status = (
        STATUS_TO_PENDING.get(returned_step, "pending_investigation")
        if returned_step
        else "pending_investigation"
    )

    deviation.status = target_status
    deviation.returned_step = None
    deviation.status_updated_at = datetime.now(UTC)
    deviation.updated_at = datetime.now(UTC)
    try:
        await db.commit()

    except Exception:
        await db.rollback()

        raise
    return {"success": True}


# ============ NEW: Deviation Workflow Endpoints ============


async def submit_for_review(
    db: AsyncSession, deviation_id: uuid.UUID, user_id: str
) -> dict[str, bool]:
    """Submit deviation to start review workflow. draft → pending_ai_analysis."""
    from app.core.jobs import submit_job

    scope = await deviation_page_scope(db)
    rows = await get_deviations_for_update(db, [deviation_id])
    if not rows:
        raise NotFoundException(resource="偏差")
    deviation = rows[0]
    assert_deviation_department(scope, deviation.department)
    if deviation.status != "draft":
        raise AppException(
            message=f"只有草稿状态的偏差可以提交，当前状态: {deviation.status}"
        )

    deviation.status = "pending_ai_analysis"
    deviation.status_updated_at = datetime.now(UTC)
    deviation.updated_by = uuid.UUID(user_id) if user_id != "system" else None
    await db.flush()

    # The analysis worker opens its own session and must see the committed status.
    committed: asyncio.Future[bool] = asyncio.get_running_loop().create_future()

    async def analyze_after_commit() -> None:
        if await asyncio.shield(committed):
            await _trigger_ai_analysis(deviation_id, user_id)

    did_commit = False
    try:
        await submit_job(analyze_after_commit)
        await db.commit()
        did_commit = True
    finally:
        committed.set_result(did_commit)

    return {"success": True}


async def _trigger_ai_analysis(deviation_id: uuid.UUID, user_id: str) -> Any:
    """Async trigger AI analysis for a deviation."""
    from app.modules.quality.service.ai_analysis import analyze_deviation_async

    try:
        await analyze_deviation_async(deviation_id, user_id)
    except Exception:
        logger.exception("AI analysis failed for deviation %s", deviation_id)


async def complete_ai_analysis(
    db: AsyncSession,
    deviation_id: uuid.UUID,
    ai_analysis: dict[str, Any] | None,
    user_id: str,
) -> dict[str, bool]:
    """Mark AI analysis complete and advance to pending_investigation."""
    deviation = await db.get(Deviation, deviation_id)
    if not deviation or deviation.is_deleted:
        raise NotFoundException(resource="偏差")
    if deviation.status != "pending_ai_analysis":
        raise AppException(
            message=(
                f"只有待AI分析状态的偏差才能完成AI分析，当前状态: {deviation.status}"
            )
        )

    if ai_analysis is not None:
        deviation.ai_analysis = ai_analysis
    deviation.status = "pending_investigation"
    deviation.status_updated_at = datetime.now(UTC)
    deviation.updated_by = uuid.UUID(user_id) if user_id != "system" else None
    await db.flush()
    return {"success": True}


async def batch_update_status(
    db: AsyncSession,
    deviation_ids: list[uuid.UUID],
    target_status: str,
    user_id: str,
) -> dict[str, Any]:
    """Batch update status for multiple deviations."""
    updated = 0
    failures = []

    for did in deviation_ids:
        try:
            deviation = await db.get(Deviation, did)
            if not deviation or deviation.is_deleted:
                failures.append({"id": str(did), "reason": "偏差不存在"})
                continue

            deviation.status = target_status
            deviation.status_updated_at = datetime.now(UTC)
            deviation.updated_by = uuid.UUID(user_id) if user_id != "system" else None
            updated += 1
        except Exception as e:
            failures.append({"id": str(did), "reason": str(e)})

    await db.flush()
    return {
        "updated_count": updated,
        "failed_count": len(failures),
        "failures": failures,
    }


async def get_department_confirmations(
    db: AsyncSession,
    week_key: str | None = None,
    page: int = 1,
    page_size: int = 20,
    *,
    scope: DepartmentScope | None = None,
) -> dict[str, Any]:
    """List department weekly confirmations."""
    query = select(DepartmentWeeklyConfirmation).where(
        DepartmentWeeklyConfirmation.is_deleted.is_(False)
    )
    if week_key:
        query = query.where(DepartmentWeeklyConfirmation.week_key == week_key)
    if scope is not None and not scope.is_all:
        query = query.where(
            DepartmentWeeklyConfirmation.department.in_(scope.department_names)
        )

    # Count total
    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar() or 0

    # Paginate
    query = query.order_by(DepartmentWeeklyConfirmation.updated_at.desc())
    query = query.offset((page - 1) * page_size).limit(page_size)
    result = await db.execute(query)
    items = result.scalars().all()

    return {
        "items": [
            DepartmentWeeklyConfirmationOut.model_validate(item).model_dump()
            for item in items
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


async def confirm_production_status(
    db: AsyncSession,
    data: Any,
    user_id: str,
) -> dict[str, bool]:
    """Create or update a department weekly confirmation."""
    query = select(DepartmentWeeklyConfirmation).where(
        DepartmentWeeklyConfirmation.department == data.department,
        DepartmentWeeklyConfirmation.week_key == data.week_key,
        DepartmentWeeklyConfirmation.is_deleted.is_(False),
    )
    result = await db.execute(query)
    existing = result.scalar_one_or_none()

    now = datetime.now(UTC)
    if existing:
        existing.production_status = data.production_status
        existing.deviation_status = data.deviation_status
        existing.confirmed_by_id = uuid.UUID(user_id) if user_id != "system" else None
        existing.confirmed_at = now
        existing.updated_at = now
    else:
        confirmation = DepartmentWeeklyConfirmation(
            department=data.department,
            week_key=data.week_key,
            production_status=data.production_status,
            deviation_status=data.deviation_status,
            confirmed_by_id=uuid.UUID(user_id) if user_id != "system" else None,
            confirmed_at=now,
        )
        db.add(confirmation)

    await db.flush()
    return {"success": True}


async def get_stopped_departments(db: AsyncSession, week_key: str) -> list[str]:
    """Get departments with stopped production status for a given week."""
    query = select(DepartmentWeeklyConfirmation.department).where(
        DepartmentWeeklyConfirmation.week_key == week_key,
        DepartmentWeeklyConfirmation.production_status == "stopped",
        DepartmentWeeklyConfirmation.is_deleted.is_(False),
    )
    result = await db.execute(query)
    return [row[0] for row in result.all()]
