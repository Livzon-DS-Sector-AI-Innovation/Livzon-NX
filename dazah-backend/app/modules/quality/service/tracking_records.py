"""Service layer for deviation investigation pushes and CAPA plan tracks."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, NotFoundException
from app.modules.quality import repository
from app.modules.quality.models import CAPA
from app.modules.quality.page_access import assert_quality_record_department
from app.modules.quality.schemas import (
    CapaPlanTrackDetail,
    CapaPlanTrackListItem,
    CreateCapaPlanTrackRequest,
    CreateDeviationInvestigationPushRecordRequest,
    DeviationInvestigationPushRecordDetail,
    DeviationInvestigationPushRecordListItem,
    UpdateCapaPlanTrackRequest,
    UpdateDeviationInvestigationPushRecordRequest,
)
from app.modules.quality.service.quality_common import _build_page_result
from app.platform.audit.service import record_audit_log
from app.platform.identity.data_scope import DepartmentScope, current_page_actor

logger = logging.getLogger(__name__)


def _serialize_capa_plan_track_items(items: list[Any]) -> list[dict[str, Any]]:
    item_dicts: list[dict[str, Any]] = []
    for item in items:
        item_dict = CapaPlanTrackListItem.model_validate(item).model_dump()
        item_dict["linked_capa_code"] = item.capa_code
        item_dicts.append(item_dict)
    return item_dicts


def _parse_date_filter(value: str | None) -> date | None:
    if not value:
        return None
    return date.fromisoformat(value)


def _parse_datetime_filter(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


def _parse_datetime_filter_end_exclusive(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value) + timedelta(days=1)


def _contains_text(value: str | None, keyword: str | None) -> bool:
    if not keyword:
        return True
    return keyword.lower() in (value or "").lower()


def _get_record_created_at(record: dict[str, Any]) -> datetime | None:
    value = record.get("created_time")
    if value in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None


def _extract_feishu_link(value: Any) -> str | None:
    if value in (None, "", []):
        return None
    if isinstance(value, str):
        text = value.strip()
        return text or None
    if isinstance(value, list):
        for item in value:
            extracted = _extract_feishu_link(item)
            if extracted:
                return extracted
        return None
    if isinstance(value, dict):
        for key in ("link", "url", "href", "value", "text", "name"):
            if key in value:
                extracted = _extract_feishu_link(value[key])
                if extracted:
                    return extracted
        return None
    return str(value).strip() or None


def _to_feishu_url_field(value: str | None) -> str:
    normalized = (value or "").strip()
    if not normalized:
        return ""
    parsed = urlparse(normalized)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return normalized
    raise ValueError("偏差调查报告必须填写有效链接")


async def _resolve_selected_submitter_contact(
    db: AsyncSession, submitter_open_id: str | None
) -> dict[str, str]:
    normalized_open_id = (submitter_open_id or "").strip()
    if not normalized_open_id:
        raise AppException(message="提交人不能为空")

    from app.modules.quality.service.person_directory import (
        resolve_person_by_open_id,
    )

    contact = await resolve_person_by_open_id(db, normalized_open_id)
    if contact is not None:
        return {
            "name": str(contact.get("name") or "").strip(),
            "open_id": normalized_open_id,
            "department": str(contact.get("department") or "").strip(),
        }

    raise AppException(message="所选提交人不在人事飞书联系人目录中")


async def _build_deviation_investigation_push_items_from_feishu(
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
    page: int,
    page_size: int,
) -> dict[str, Any]:
    from app.modules.quality.service import quality_feishu_sync as feishu_sync_service

    runtime = await feishu_sync_service.feishu_sync._resolve_runtime(db)
    entity = runtime.get_entity_config(
        "deviation_investigation_push_record", direction="pull"
    )
    if not runtime.is_enabled() or not entity:
        return _build_page_result([], 0, page, page_size)

    records = await feishu_sync_service.feishu_sync.search_records(
        db,
        "deviation_investigation_push_record",
        None,
    )
    field_value = feishu_sync_service._get_mapped_field_value
    normalize_text = feishu_sync_service._normalize_text
    parse_datetime = feishu_sync_service._parse_feishu_datetime
    normalize_review_result = feishu_sync_service._normalize_review_result
    get_record_modified_at = feishu_sync_service._get_record_modified_at

    deviation_codes = []
    for record in records:
        code = normalize_text(
            field_value(entity, record.get("fields") or {}, "偏差编号")
        )
        if code:
            deviation_codes.append(code)

    items: list[dict[str, Any]] = []
    for record in records:
        fields = record.get("fields") or {}
        current_deviation_code = (
            normalize_text(field_value(entity, fields, "偏差编号")) or ""
        )
        current_push_round = (
            normalize_text(field_value(entity, fields, "第N次推送")) or "第1次"
        )
        submitted_at_value = parse_datetime(field_value(entity, fields, "提交日期"))
        linked_deviation = (
            await repository.get_deviation_by_code(db, current_deviation_code)
            if current_deviation_code
            else None
        )
        item = DeviationInvestigationPushRecordListItem(
            id=record.get("record_id", ""),
            local_record_id=None,
            deviation_id=linked_deviation.id if linked_deviation else None,
            deviation_code=current_deviation_code,
            push_round=current_push_round,
            investigation_report_url=_extract_feishu_link(
                field_value(entity, fields, "偏差调查报告")
            ),
            submitted_at=submitted_at_value,
            submitter=normalize_text(field_value(entity, fields, "提交人")),
            department=normalize_text(field_value(entity, fields, "部门")),
            process_status=normalize_text(field_value(entity, fields, "流程状态")),
            need_resubmit=feishu_sync_service._normalize_bool_from_yes_no(
                field_value(entity, fields, "已退回待重新提交")
            ),
            submitters=feishu_sync_service._parse_person_field(
                field_value(entity, fields, "提交人")
            ),
            department_head=normalize_text(field_value(entity, fields, "部门负责人")),
            department_heads=feishu_sync_service._parse_person_field(
                field_value(entity, fields, "部门负责人")
            ),
            department_head_result=normalize_review_result(
                field_value(entity, fields, "部门负责人审核结果")
            ),
            department_head_reviewed_at=parse_datetime(
                field_value(entity, fields, "部门负责人审核时间")
            ),
            qa_name=normalize_text(field_value(entity, fields, "QA")),
            qas=feishu_sync_service._parse_person_field(
                field_value(entity, fields, "QA")
            ),
            qa_result=normalize_review_result(
                field_value(entity, fields, "QA审核结果")
            ),
            qa_reviewed_at=parse_datetime(field_value(entity, fields, "QA审核时间")),
            qa_head_name=normalize_text(field_value(entity, fields, "QA负责人")),
            qa_heads=feishu_sync_service._parse_person_field(
                field_value(entity, fields, "QA负责人")
            ),
            qa_head_result=normalize_review_result(
                field_value(entity, fields, "QA负责人审核结果")
            ),
            qa_head_reviewed_at=parse_datetime(
                field_value(entity, fields, "QA负责人审核时间")
            ),
            feishu_base_table_id=entity.table_id,
            feishu_base_record_id=record.get("record_id"),
            feishu_sync_status="synced",
            feishu_last_sync_error=None,
            feishu_last_sync_direction="base_to_system",
            feishu_synced_at=get_record_modified_at(record),
            feishu_source_updated_at=get_record_modified_at(record),
            created_at=_get_record_created_at(record) or get_record_modified_at(record),
            updated_at=get_record_modified_at(record),
        ).model_dump()

        if deviation_id and item.get("deviation_id") != deviation_id:
            continue
        if deviation_code and not _contains_text(
            item.get("deviation_code"), deviation_code
        ):
            continue
        if push_round and item.get("push_round") != push_round:
            continue
        if submitter and not _contains_text(item.get("submitter"), submitter):
            continue
        if (
            department_head_result
            and item.get("department_head_result") != department_head_result
        ):
            continue
        if qa_result and item.get("qa_result") != qa_result:
            continue
        if qa_head_result and item.get("qa_head_result") != qa_head_result:
            continue
        if submitted_at_from and (
            item.get("submitted_at") is None or item["submitted_at"] < submitted_at_from
        ):
            continue
        if submitted_at_to and (
            item.get("submitted_at") is None or item["submitted_at"] >= submitted_at_to
        ):
            continue
        items.append(item)

    items.sort(
        key=lambda item: (
            item.get("submitted_at") or datetime.min.replace(tzinfo=UTC),
            item.get("feishu_source_updated_at") or datetime.min.replace(tzinfo=UTC),
        ),
        reverse=True,
    )
    start = (page - 1) * page_size
    end = start + page_size
    return _build_page_result(items[start:end], len(items), page, page_size)


async def get_deviation_report_record_from_feishu(
    db: AsyncSession,
    record_id: str,
) -> dict[str, Any]:
    from app.modules.quality.service import quality_feishu_sync as feishu_sync_service

    runtime = await feishu_sync_service.feishu_sync._resolve_runtime(db)
    entity = runtime.get_entity_config("deviation_report_record", direction="pull")
    if not runtime.is_enabled() or not entity:
        raise AppException(message="飞书报告记录未启用")

    records = await feishu_sync_service.feishu_sync.search_records(
        db, "deviation_report_record", None
    )
    field_value = feishu_sync_service._get_mapped_field_value
    normalize_text = feishu_sync_service._normalize_text
    parse_datetime = feishu_sync_service._parse_feishu_datetime
    get_record_modified_at = feishu_sync_service._get_record_modified_at

    for record in records:
        if str(record.get("record_id") or "") != record_id:
            continue
        fields = record.get("fields") or {}
        modified_at = get_record_modified_at(record)
        created_at = parse_datetime(record.get("created_time")) or modified_at
        products = feishu_sync_service._normalize_option_list(
            field_value(entity, fields, "涉及产品")
        )
        batch_numbers = normalize_text(field_value(entity, fields, "涉及批次"))
        return {
            "deviation_code": normalize_text(
                field_value(entity, fields, "偏差编号")
            ),
            "description": normalize_text(field_value(entity, fields, "偏差内容")),
            "report_time": parse_datetime(field_value(entity, fields, "报告时间")),
            "event_type": normalize_text(field_value(entity, fields, "事件类型")),
            "products": products,
            "batch_numbers": batch_numbers,
            "product_batch": feishu_sync_service._join_product_batch(
                products, batch_numbers
            ),
            "department": normalize_text(field_value(entity, fields, "部门")),
            "reporter_name": normalize_text(field_value(entity, fields, "报告人")),
            "reporters": feishu_sync_service._parse_person_field(
                field_value(entity, fields, "报告人")
            ),
            "department_head": normalize_text(
                field_value(entity, fields, "部门负责人")
            ),
            "department_heads": feishu_sync_service._parse_person_field(
                field_value(entity, fields, "部门负责人")
            ),
            "department_head_result": _normalize_checkbox_result(
                field_value(entity, fields, "部门负责人确认")
            ),
            "department_head_reviewed_at": parse_datetime(
                field_value(entity, fields, "部门负责人确认时间")
            ),
            "qa_name": normalize_text(field_value(entity, fields, "QA")),
            "qas": feishu_sync_service._parse_person_field(
                field_value(entity, fields, "QA")
            ),
            "qa_result": _normalize_checkbox_result(
                field_value(entity, fields, "QA确认")
            ),
            "qa_reviewed_at": parse_datetime(
                field_value(entity, fields, "QA确认时间")
            ),
            "qa_head_name": normalize_text(field_value(entity, fields, "QA负责人")),
            "qa_heads": feishu_sync_service._parse_person_field(
                field_value(entity, fields, "QA负责人")
            ),
            "qa_head_result": _normalize_checkbox_result(
                field_value(entity, fields, "QA负责人确认")
            ),
            "qa_head_reviewed_at": parse_datetime(
                field_value(entity, fields, "QA负责人确认时间")
            ),
            "report_status": normalize_text(
                field_value(entity, fields, "报告状态")
            ),
            "attachments": feishu_sync_service._parse_attachment_field(
                field_value(entity, fields, "相关附件")
            ),
            "record_id": record_id,
            "feishu_base_table_id": entity.table_id,
            "feishu_base_record_id": record_id,
            "feishu_sync_status": "synced",
            "feishu_last_sync_direction": "base_to_system",
            "feishu_synced_at": modified_at,
            "feishu_source_updated_at": modified_at,
            "created_at": created_at,
            "updated_at": modified_at,
        }

    raise NotFoundException(resource="偏差报告记录")


async def _get_deviation_investigation_push_record_from_feishu(
    db: AsyncSession,
    feishu_record_id: str,
) -> tuple[dict[str, Any], dict[str, Any], Any]:
    from app.modules.quality.service import quality_feishu_sync as feishu_sync_service

    runtime = await feishu_sync_service.feishu_sync._resolve_runtime(db)
    entity = runtime.get_entity_config(
        "deviation_investigation_push_record", direction="pull"
    )
    if not runtime.is_enabled() or not entity:
        raise AppException(message="调查推送飞书 Base 未启用")

    records = await feishu_sync_service.feishu_sync.search_records(
        db,
        "deviation_investigation_push_record",
        None,
    )
    field_value = feishu_sync_service._get_mapped_field_value
    normalize_text = feishu_sync_service._normalize_text
    parse_datetime = feishu_sync_service._parse_feishu_datetime
    normalize_review_result = feishu_sync_service._normalize_review_result
    get_record_modified_at = feishu_sync_service._get_record_modified_at

    for record in records:
        if str(record.get("record_id") or "") != feishu_record_id:
            continue
        fields = record.get("fields") or {}
        current_deviation_code = (
            normalize_text(field_value(entity, fields, "偏差编号")) or ""
        )
        current_push_round = (
            normalize_text(field_value(entity, fields, "第N次推送")) or "第1次"
        )
        submitted_at_value = parse_datetime(field_value(entity, fields, "提交日期"))
        parsed_item = DeviationInvestigationPushRecordListItem(
            id=record.get("record_id", ""),
            deviation_code=current_deviation_code,
            push_round=current_push_round,
            investigation_report_url=_extract_feishu_link(
                field_value(entity, fields, "偏差调查报告")
            ),
            submitted_at=submitted_at_value,
            submitter=normalize_text(field_value(entity, fields, "提交人")),
            department=normalize_text(field_value(entity, fields, "部门")),
            process_status=normalize_text(field_value(entity, fields, "流程状态")),
            need_resubmit=feishu_sync_service._normalize_bool_from_yes_no(
                field_value(entity, fields, "已退回待重新提交")
            ),
            submitters=feishu_sync_service._parse_person_field(
                field_value(entity, fields, "提交人")
            ),
            department_head=normalize_text(field_value(entity, fields, "部门负责人")),
            department_heads=feishu_sync_service._parse_person_field(
                field_value(entity, fields, "部门负责人")
            ),
            department_head_result=normalize_review_result(
                field_value(entity, fields, "部门负责人审核结果")
            ),
            department_head_reviewed_at=parse_datetime(
                field_value(entity, fields, "部门负责人审核时间")
            ),
            qa_name=normalize_text(field_value(entity, fields, "QA")),
            qas=feishu_sync_service._parse_person_field(
                field_value(entity, fields, "QA")
            ),
            qa_result=normalize_review_result(
                field_value(entity, fields, "QA审核结果")
            ),
            qa_reviewed_at=parse_datetime(field_value(entity, fields, "QA审核时间")),
            qa_head_name=normalize_text(field_value(entity, fields, "QA负责人")),
            qa_heads=feishu_sync_service._parse_person_field(
                field_value(entity, fields, "QA负责人")
            ),
            qa_head_result=normalize_review_result(
                field_value(entity, fields, "QA负责人审核结果")
            ),
            qa_head_reviewed_at=parse_datetime(
                field_value(entity, fields, "QA负责人审核时间")
            ),
            feishu_base_table_id=entity.table_id,
            feishu_base_record_id=record.get("record_id"),
            feishu_sync_status="synced",
            feishu_last_sync_error=None,
            feishu_last_sync_direction="base_to_system",
            feishu_synced_at=get_record_modified_at(record),
            feishu_source_updated_at=get_record_modified_at(record),
            created_at=_get_record_created_at(record) or get_record_modified_at(record),
            updated_at=get_record_modified_at(record),
        ).model_dump()
        return record, parsed_item, feishu_sync_service
    raise NotFoundException(resource="偏差调查推送记录")


async def get_deviation_investigation_push_record_list(
    db: AsyncSession,
    *,
    deviation_id: uuid.UUID | None = None,
    deviation_code: str | None = None,
    push_round: str | None = None,
    submitter: str | None = None,
    department_head_result: str | None = None,
    qa_result: str | None = None,
    qa_head_result: str | None = None,
    submitted_at_from: str | None = None,
    submitted_at_to: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    return await _build_deviation_investigation_push_items_from_feishu(
        db,
        deviation_id=deviation_id,
        deviation_code=deviation_code,
        push_round=push_round,
        submitter=submitter,
        department_head_result=department_head_result,
        qa_result=qa_result,
        qa_head_result=qa_head_result,
        submitted_at_from=_parse_datetime_filter(submitted_at_from),
        submitted_at_to=_parse_datetime_filter_end_exclusive(submitted_at_to),
        page=page,
        page_size=page_size,
    )


async def get_deviation_investigation_push_record_detail(
    db: AsyncSession, record_id: uuid.UUID
) -> DeviationInvestigationPushRecordDetail:
    record = await repository.get_deviation_investigation_push_record_by_id(
        db, record_id
    )
    if not record:
        raise NotFoundException(resource="偏差调查推送记录", resource_id=str(record_id))
    return DeviationInvestigationPushRecordDetail.model_validate(record)


async def _dump_deviation_investigation_push_record(
    db: AsyncSession, record_id: uuid.UUID
) -> dict[str, Any]:
    record = await repository.get_deviation_investigation_push_record_by_id(
        db, record_id
    )
    if not record:
        raise NotFoundException(resource="偏差调查推送记录", resource_id=str(record_id))
    return DeviationInvestigationPushRecordDetail.model_validate(record).model_dump(
        mode="json"
    )


async def create_deviation_investigation_push_record(
    db: AsyncSession,
    data: CreateDeviationInvestigationPushRecordRequest,
    user_id: str,
) -> dict[str, str]:
    if data.deviation_id is None:
        raise AppException(message="偏差记录不能为空")
    deviation = await repository.get_deviation_by_id(db, data.deviation_id)
    if not deviation:
        raise NotFoundException(resource="偏差", resource_id=str(data.deviation_id))

    submitter_contact = await _resolve_selected_submitter_contact(
        db, data.submitter_open_id
    )
    investigation_report_url = _to_feishu_url_field(data.investigation_report_url)
    if not data.push_round.strip():
        raise AppException(message="第N次推送不能为空")

    payload = data.model_dump()
    payload.pop("submitter_open_id", None)
    payload["deviation_code"] = deviation.deviation_code
    payload["push_round"] = data.push_round.strip()
    payload["investigation_report_url"] = investigation_report_url
    payload["submitted_at"] = data.submitted_at or datetime.now(UTC)
    payload["submitter"] = submitter_contact["name"] or deviation.discoverer or ""
    payload.pop("department_head", None)
    payload["created_by"] = None
    payload["updated_by"] = None
    record = await repository.create_deviation_investigation_push_record(db, payload)
    await db.commit()
    from app.modules.quality.service import quality_feishu_sync as feishu_sync_service

    await feishu_sync_service.auto_sync_deviation_investigation_push_record_after_write(
        db, record.id
    )
    return await _dump_deviation_investigation_push_record(db, record.id)


async def update_deviation_investigation_push_record(
    db: AsyncSession,
    record_id: str | uuid.UUID,
    data: UpdateDeviationInvestigationPushRecordRequest,
    user_id: str,
) -> dict[str, Any]:
    try:
        local_id = (
            record_id if isinstance(record_id, uuid.UUID) else uuid.UUID(str(record_id))
        )
    except (ValueError, TypeError):
        return await update_deviation_investigation_push_record_by_ref(
            db, str(record_id), data, user_id
        )

    record = await repository.get_deviation_investigation_push_record_by_id(
        db, local_id
    )
    if not record:
        raise ValueError(f"Deviation investigation push record {record_id} not found")

    payload = data.model_dump(exclude_unset=True)
    submitter_open_id = payload.pop("submitter_open_id", None)
    payload.pop("department_head", None)
    if submitter_open_id:
        contact = await _resolve_selected_submitter_contact(db, submitter_open_id)
        payload["submitter"] = contact["name"]

    await repository.update_deviation_investigation_push_record(db, record, payload)
    await db.commit()
    from app.modules.quality.service import quality_feishu_sync as feishu_sync_service

    await feishu_sync_service.auto_sync_deviation_investigation_push_record_after_write(
        db, record.id
    )
    return await _dump_deviation_investigation_push_record(db, record.id)


async def update_deviation_investigation_push_record_by_ref(
    db: AsyncSession,
    record_ref: str,
    data: UpdateDeviationInvestigationPushRecordRequest,
    user_id: str,
) -> dict[str, Any]:
    if isinstance(record_ref, uuid.UUID):
        local_id = record_ref
    else:
        try:
            local_id = uuid.UUID(str(record_ref))
        except (ValueError, TypeError):
            local_id = None

    if local_id:
        local_record = await repository.get_deviation_investigation_push_record_by_id(
            db, local_id
        )
        if local_record:
            return await update_deviation_investigation_push_record(
                db, local_id, data, user_id
            )

    from app.modules.quality.service.quality_feishu_pages import (
        update_investigation_push_record,
    )

    return await update_investigation_push_record(
        db, str(record_ref), data.model_dump(exclude_unset=True)
    )


async def sync_deviation_investigation_push_record_to_feishu_by_ref(
    db: AsyncSession,
    record_ref: str,
) -> dict[str, Any]:
    try:
        local_id = uuid.UUID(record_ref)
    except ValueError:
        local_id = None

    if local_id:
        local_record = await repository.get_deviation_investigation_push_record_by_id(
            db, local_id
        )
        if local_record:
            from app.modules.quality.service import (
                quality_feishu_sync as feishu_sync_service,
            )

            sync_push_record = (
                feishu_sync_service.sync_deviation_investigation_push_record_to_feishu
            )
            return await sync_push_record(
                db,
                local_id,
            )

    _, remote_item, _ = await _get_deviation_investigation_push_record_from_feishu(
        db, record_ref
    )
    return {
        "record_id": remote_item.get("feishu_base_record_id") or record_ref,
        "table_id": remote_item.get("feishu_base_table_id"),
    }


async def get_capa_plan_track_list(
    db: AsyncSession,
    *,
    capa_id: uuid.UUID | None = None,
    capa_code: str | None = None,
    progress: str | None = None,
    owner_name: str | None = None,
    reminder_status: str | None = None,
    due_date_from: str | None = None,
    due_date_to: str | None = None,
    page: int = 1,
    page_size: int = 20,
    scope: DepartmentScope | None = None,
) -> dict[str, Any]:
    items, total = await repository.get_capa_plan_tracks(
        db,
        capa_id=capa_id,
        capa_code=capa_code,
        progress=progress,
        owner_name=owner_name,
        reminder_status=reminder_status,
        due_date_from=_parse_date_filter(due_date_from),
        due_date_to=_parse_date_filter(due_date_to),
        page=page,
        page_size=page_size,
        scope=scope,
    )
    return _build_page_result(
        _serialize_capa_plan_track_items(items),
        total,
        page,
        page_size,
    )


async def get_capa_plan_track_detail(
    db: AsyncSession, track_id: uuid.UUID
) -> CapaPlanTrackDetail:
    track = await repository.get_capa_plan_track_by_id(db, track_id)
    if not track:
        raise NotFoundException(resource="CAPA计划跟踪", resource_id=str(track_id))
    await _assert_capa_plan_track_department(db, track.capa_id)
    return _cap_plan_track_to_detail(track)


async def _assert_capa_plan_track_department(
    db: AsyncSession, capa_id: uuid.UUID
) -> None:
    capa = await repository.get_capa_by_id(db, capa_id)
    if not capa:
        raise NotFoundException(resource="CAPA", resource_id=str(capa_id))
    await assert_quality_record_department(db, capa.department)


def _cap_plan_track_to_detail(track: Any) -> CapaPlanTrackDetail:
    """Convert ORM object to detail schema, bypassing SQLAlchemy descriptor protocol."""
    raw = {k: v for k, v in track.__dict__.items() if not k.startswith("_sa_")}
    for col in track.__table__.columns:
        if col.key not in raw:
            raw[col.key] = None
    # Fix None values for required datetime columns
    now = datetime.now(UTC)
    for key in ("created_at", "updated_at"):
        if raw.get(key) is None:
            raw[key] = now
    return CapaPlanTrackDetail(**raw)


def _cap_plan_track_to_dict(track: Any) -> dict[str, Any]:
    """Convert ORM object to plain dict, bypassing all Pydantic validation."""
    return _cap_plan_track_to_detail(track).model_dump(mode="json")


def _generate_capa_code() -> str:
    return f"CAPA-{datetime.now(UTC).strftime('%Y%m%d')}-{uuid.uuid4().hex[:6]}"


async def _resolve_capa_for_plan_track(
    db: AsyncSession,
    capa_id: uuid.UUID | None,
    capa_code: str | None,
    department: str | None,
) -> CAPA:
    """Resolve the CAPA a plan track belongs to.

    Handwritten codes are matched against existing CAPAs first; an unknown
    code creates a draft CAPA (same behaviour as the Feishu pull path), and a
    missing code falls back to the system code generator.
    """
    if capa_id is not None:
        capa = await repository.get_capa_by_id(db, capa_id)
        if not capa:
            raise NotFoundException(resource="CAPA", resource_id=str(capa_id))
        return capa
    code = (capa_code or "").strip()
    if not code:
        code = _generate_capa_code()
    capa = await repository.get_capa_by_code(db, code)
    if capa:
        return capa
    actor = current_page_actor.get()
    return await repository.create_capa(
        db,
        {
            "capa_code": code,
            "title": code,
            "status": "draft",
            "department": department or (actor.department if actor else None),
        },
    )


async def create_capa_plan_track(
    db: AsyncSession,
    data: CreateCapaPlanTrackRequest,
    user_id: str,
) -> dict[str, str]:
    capa = await _resolve_capa_for_plan_track(
        db, data.capa_id, data.capa_code, data.department
    )
    await assert_quality_record_department(db, capa.department)

    payload = data.model_dump()
    payload.pop("capa_id", None)
    payload.pop("capa_code", None)
    payload["capa_id"] = capa.id
    payload["capa_code"] = capa.capa_code
    payload["plan_content"] = data.plan_content or ""
    payload["feishu_create_request"] = {}
    if payload.get("department"):
        await assert_quality_record_department(db, payload["department"])
    payload.pop("department_head", None)
    payload.pop("owner_confirmed", None)
    payload.pop("department_head_confirmed", None)
    payload["created_by"] = None
    payload["updated_by"] = None
    record = await repository.create_capa_plan_track(db, payload)
    await db.commit()
    # Re-fetch to ensure all server-generated columns are loaded
    result = await repository.get_capa_plan_track_by_id(db, record.id)
    if not result:
        raise AppException(message=f"Failed to re-fetch CAPA plan track {record.id}")
    from app.modules.quality.service import quality_feishu_sync as feishu_sync_service

    await feishu_sync_service.auto_sync_capa_plan_track_after_write(db, record.id)
    return _cap_plan_track_to_dict(result)


async def update_capa_plan_track(
    db: AsyncSession,
    track_id: uuid.UUID,
    data: UpdateCapaPlanTrackRequest,
    user_id: str,
) -> dict[str, str]:
    track = await repository.get_capa_plan_track_by_id(db, track_id, for_update=True)
    if not track:
        raise NotFoundException(resource="CAPA计划跟踪", resource_id=str(track_id))
    await _assert_capa_plan_track_department(db, track.capa_id)

    previous_capa_id = track.capa_id
    payload = data.model_dump(exclude_unset=True)
    if "capa_code" in payload:
        new_code = (payload.pop("capa_code") or "").strip()
        if new_code and new_code != track.capa_code:
            capa = await _resolve_capa_for_plan_track(
                db, None, new_code, payload.get("department") or track.department
            )
            track.capa_id = capa.id
            track.capa_code = capa.capa_code
            await _assert_capa_plan_track_department(db, capa.id)
    if "capa_id" in payload:
        await _assert_capa_plan_track_department(db, payload["capa_id"])
    if payload.get("department"):
        await assert_quality_record_department(db, payload["department"])
    payload.pop("department_head", None)
    payload.pop("owner_confirmed", None)
    payload.pop("department_head_confirmed", None)
    if payload.get("plan_content") is None:
        payload.pop("plan_content", None)
    changed = track.capa_id != previous_capa_id or any(
        getattr(track, key) != value for key, value in payload.items()
    )
    if changed:
        if track.feishu_sync_status != "conflict" and not track.feishu_create_request:
            payload["feishu_sync_status"] = "pending"
            payload["feishu_last_sync_error"] = None
        await repository.update_capa_plan_track(db, track, payload)
    await db.commit()
    result = await repository.get_capa_plan_track_by_id(db, track.id)
    if not result:
        raise AppException(message=f"Failed to re-fetch CAPA plan track {track.id}")
    from app.modules.quality.service import quality_feishu_sync as feishu_sync_service

    if changed or track.feishu_sync_status in {"pending", "failed"}:
        await feishu_sync_service.auto_sync_capa_plan_track_after_write(db, track.id)
    return _cap_plan_track_to_detail(result).model_dump(mode="json")


async def delete_capa_plan_track(
    db: AsyncSession,
    track_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None = None,
) -> None:
    track = await repository.get_capa_plan_track_by_id(db, track_id, for_update=True)
    if not track:
        raise NotFoundException(resource="CAPA计划跟踪", resource_id=str(track_id))
    await _assert_capa_plan_track_department(db, track.capa_id)
    if actor_user_id is not None:
        track.updated_by = actor_user_id
    await repository.delete_capa_plan_track(db, track)
    await record_audit_log(
        db,
        action="capa_plan_track_deleted",
        user_id=actor_user_id,
        resource_type="quality.capa_plan_track",
        resource_id=track_id,
        new_value={"is_deleted": True},
        extra={"feishu_record_id": track.feishu_base_record_id}
        if track.feishu_base_record_id
        else None,
    )
    await db.commit()


def _normalize_checkbox_result(value: Any) -> str:
    return "已确认" if value else "待确认"


async def get_deviation_report_record_list_from_feishu(
    db: AsyncSession,
    *,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    from app.modules.quality.service import quality_feishu_sync as feishu_sync_service

    runtime = await feishu_sync_service.feishu_sync._resolve_runtime(db)
    entity = runtime.get_entity_config("deviation_report_record", direction="pull")
    if not runtime.is_enabled() or not entity:
        return _build_page_result([], 0, page, page_size)

    records = await feishu_sync_service.feishu_sync.search_records(
        db,
        "deviation_report_record",
        None,
    )
    field_value = feishu_sync_service._get_mapped_field_value
    normalize_text = feishu_sync_service._normalize_text
    normalize_option_list = feishu_sync_service._normalize_option_list
    join_product_batch = feishu_sync_service._join_product_batch
    parse_datetime = feishu_sync_service._parse_feishu_datetime
    get_record_modified_at = feishu_sync_service._get_record_modified_at

    items: list[dict[str, Any]] = []
    for record in records:
        fields = record.get("fields") or {}
        modified_at = get_record_modified_at(record)
        created_at = parse_datetime(record.get("created_time")) or modified_at
        record_id = str(record.get("record_id") or "")
        products = normalize_option_list(field_value(entity, fields, "涉及产品"))
        batch_numbers = normalize_text(field_value(entity, fields, "涉及批次"))
        items.append(
            {
                "deviation_code": normalize_text(
                    field_value(entity, fields, "偏差编号")
                ),
                "description": normalize_text(field_value(entity, fields, "偏差内容")),
                "report_time": parse_datetime(field_value(entity, fields, "报告时间")),
                "event_type": normalize_text(field_value(entity, fields, "事件类型")),
                "products": products,
                "batch_numbers": batch_numbers,
                "product_batch": join_product_batch(products, batch_numbers),
                "department": normalize_text(field_value(entity, fields, "部门")),
                "reporter_name": normalize_text(field_value(entity, fields, "报告人")),
                "reporters": feishu_sync_service._parse_person_field(
                    field_value(entity, fields, "报告人")
                ),
                "department_head": normalize_text(
                    field_value(entity, fields, "部门负责人")
                ),
                "department_heads": feishu_sync_service._parse_person_field(
                    field_value(entity, fields, "部门负责人")
                ),
                "department_head_result": _normalize_checkbox_result(
                    field_value(entity, fields, "部门负责人确认")
                ),
                "department_head_reviewed_at": parse_datetime(
                    field_value(entity, fields, "部门负责人确认时间")
                ),
                "qa_name": normalize_text(field_value(entity, fields, "QA")),
                "qas": feishu_sync_service._parse_person_field(
                    field_value(entity, fields, "QA")
                ),
                "qa_result": _normalize_checkbox_result(
                    field_value(entity, fields, "QA确认")
                ),
                "qa_reviewed_at": parse_datetime(
                    field_value(entity, fields, "QA确认时间")
                ),
                "qa_head_name": normalize_text(field_value(entity, fields, "QA负责人")),
                "qa_heads": feishu_sync_service._parse_person_field(
                    field_value(entity, fields, "QA负责人")
                ),
                "qa_head_result": _normalize_checkbox_result(
                    field_value(entity, fields, "QA负责人确认")
                ),
                "qa_head_reviewed_at": parse_datetime(
                    field_value(entity, fields, "QA负责人确认时间")
                ),
                "report_status": normalize_text(
                    field_value(entity, fields, "报告状态")
                ),
                "attachments": feishu_sync_service._parse_attachment_field(
                    field_value(entity, fields, "相关附件")
                ),
                "record_id": record_id,
                "feishu_base_table_id": entity.table_id,
                "feishu_base_record_id": record_id,
                "feishu_sync_status": "synced",
                "feishu_last_sync_direction": "base_to_system",
                "feishu_synced_at": modified_at,
                "feishu_source_updated_at": modified_at,
                "created_at": created_at,
                "updated_at": modified_at,
            }
        )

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
