"""排产异常记录：按发生日期人工登记计划外变化（延后/减批/补种/染菌/其他）。

看板与排产表只呈现「当前正常状态」，本服务负责异常的存、改、废与查：
- 登记以日期为主，批号、罐号、阶段选填，原因必填；
- 登记错了可以修改；不再适用的可以作废（保留记录、时间与原因，不物理删除）；
- 列表按产品/批号/类型/日期筛选并分页，默认不含已作废记录。

不与排产 Excel 比对或上传流程耦合，也没有审批流转。
"""
from __future__ import annotations

import io
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, NamedTuple

import openpyxl
from sqlalchemy import Row, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord
from app.platform.identity.models import User

ANOMALY_TYPE_LABELS: dict[str, str] = {
    "delayed": "延后",
    "reduced": "减批",
    "reseeded": "补种",
    "contamination": "染菌",
    # 看板「批次实时状态」据此把该批标成弃种（二期新增；列注释未随迁）
    "abandoned": "弃种",
    "other": "其他",
}
ANOMALY_TYPES = frozenset(ANOMALY_TYPE_LABELS)

# 异常所在阶段：种子 / 发酵 / 倒罐（两批并罐）/ 放罐
ANOMALY_STAGE_LABELS: dict[str, str] = {
    "seed": "种子",
    "ferment": "发酵",
    "turn": "倒罐",
    "dump": "放罐",
}
ANOMALY_STAGES = frozenset(ANOMALY_STAGE_LABELS)

_Updater = aliased(User)


class AnomalyValidationError(ValueError):
    """异常记录入参不合法（映射 400）。"""


class AnomalyStateError(ValueError):
    """异常记录当前状态不允许该操作（映射 409）。"""


class AnomalyRow(NamedTuple):
    """异常记录及其登记人、最后修改人姓名。"""

    record: ScheduleAnomalyRecord
    created_by_name: str | None
    updated_by_name: str | None


@dataclass(frozen=True)
class AnomalyFields:
    """校验并清理后的可编辑字段。"""

    batch_no: str | None
    tank_no: str | None
    stage: str | None
    anomaly_type: str
    reason: str
    remark: str | None


def _optional_text(value: str | None, *, label: str, max_length: int) -> str | None:
    text = (value or "").strip() or None
    if text is not None and len(text) > max_length:
        raise AnomalyValidationError(f"{label}不能超过 {max_length} 个字符")
    return text


def validate_anomaly_fields(
    *,
    batch_no: str | None,
    tank_no: str | None,
    stage: str | None,
    anomaly_type: str,
    reason: str,
    remark: str | None,
) -> AnomalyFields:
    """登记与修改共用的字段校验：类型、阶段取枚举，原因必填，空白选填项归一为空。"""
    if anomaly_type not in ANOMALY_TYPES:
        raise AnomalyValidationError("不支持的异常类型")
    stage_text = _optional_text(stage, label="阶段", max_length=16)
    if stage_text is not None and stage_text not in ANOMALY_STAGES:
        raise AnomalyValidationError("不支持的阶段")
    reason_text = (reason or "").strip()
    if not reason_text:
        raise AnomalyValidationError("原因不能为空")
    if len(reason_text) > 255:
        raise AnomalyValidationError("原因不能超过 255 个字符")
    return AnomalyFields(
        batch_no=_optional_text(batch_no, label="批号", max_length=64),
        tank_no=_optional_text(tank_no, label="罐号", max_length=64),
        stage=stage_text,
        anomaly_type=anomaly_type,
        reason=reason_text,
        remark=_optional_text(remark, label="备注", max_length=255),
    )


def _require_active(record: ScheduleAnomalyRecord, *, message: str) -> None:
    if record.voided_at is not None:
        raise AnomalyStateError(message)


def _anomaly_filter_conditions(
    *,
    product_code: str,
    batch_no: str | None,
    anomaly_type: str | None,
    date_from: date | None,
    date_to: date | None,
    include_voided: bool,
) -> list[Any]:
    """列表与导出共用的筛选条件（未含分页）；默认不含已作废记录。"""
    conditions: list[Any] = [
        ScheduleAnomalyRecord.is_deleted.is_(False),
        ScheduleAnomalyRecord.product_code == product_code,
    ]
    if not include_voided:
        conditions.append(ScheduleAnomalyRecord.voided_at.is_(None))
    if batch_no:
        conditions.append(ScheduleAnomalyRecord.batch_no == batch_no.strip())
    if anomaly_type:
        conditions.append(ScheduleAnomalyRecord.anomaly_type == anomaly_type)
    if date_from is not None:
        conditions.append(ScheduleAnomalyRecord.event_date >= date_from)
    if date_to is not None:
        conditions.append(ScheduleAnomalyRecord.event_date <= date_to)
    return conditions


def _ordered_query() -> Select[tuple[ScheduleAnomalyRecord, str, str]]:
    return (
        select(
            ScheduleAnomalyRecord,
            User.name.label("created_by_name"),
            _Updater.name.label("updated_by_name"),
        )
        .outerjoin(User, User.id == ScheduleAnomalyRecord.created_by)
        .outerjoin(_Updater, _Updater.id == ScheduleAnomalyRecord.updated_by)
    )


_ORDER_BY = (
    ScheduleAnomalyRecord.event_date.desc(),
    ScheduleAnomalyRecord.created_at.desc(),
)


async def list_anomalies(
    session: AsyncSession,
    *,
    product_code: str,
    batch_no: str | None = None,
    anomaly_type: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    include_voided: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[AnomalyRow], int]:
    """按筛选条件分页返回异常记录及登记人、最后修改人姓名。"""
    conditions = _anomaly_filter_conditions(
        product_code=product_code,
        batch_no=batch_no,
        anomaly_type=anomaly_type,
        date_from=date_from,
        date_to=date_to,
        include_voided=include_voided,
    )

    total = (
        await session.execute(
            select(func.count())
            .select_from(ScheduleAnomalyRecord)
            .where(*conditions)
        )
    ).scalar_one()
    rows = (
        await session.execute(
            _ordered_query()
            .where(*conditions)
            .order_by(*_ORDER_BY)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return _to_rows(rows), int(total)


# 导出上限：异常记录为人工登记、频次低，5000 条足够覆盖日常台账
EXPORT_ROW_LIMIT = 5000


async def list_anomalies_for_export(
    session: AsyncSession,
    *,
    product_code: str,
    batch_no: str | None = None,
    anomaly_type: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    include_voided: bool = False,
    limit: int | None = EXPORT_ROW_LIMIT,
) -> list[AnomalyRow]:
    """导出用：与列表同筛选，不分页，按导出上限截断。"""
    conditions = _anomaly_filter_conditions(
        product_code=product_code,
        batch_no=batch_no,
        anomaly_type=anomaly_type,
        date_from=date_from,
        date_to=date_to,
        include_voided=include_voided,
    )
    rows = (
        await session.execute(
            _ordered_query()
            .where(*conditions)
            .order_by(*_ORDER_BY)
            .limit(limit)
        )
    ).all()
    return _to_rows(rows)


def _to_rows(
    rows: Sequence[Row[tuple[ScheduleAnomalyRecord, Any, Any]]],
) -> list[AnomalyRow]:
    return [
        AnomalyRow(record=record, created_by_name=creator, updated_by_name=updater)
        for record, creator, updater in rows
    ]


def build_anomalies_workbook(rows: list[AnomalyRow]) -> bytes:
    """把异常记录组装为 xlsx 字节流（导出用，单工作表）。"""
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    assert sheet is not None  # 新建工作簿必含默认工作表
    sheet.title = "排产异常记录"
    sheet.append(
        [
            "类型",
            "阶段",
            "批号",
            "罐号",
            "发生日期",
            "原因",
            "备注",
            "标记人",
            "标记时间",
        ]
    )
    for item in rows:
        record = item.record
        sheet.append(
            [
                ANOMALY_TYPE_LABELS.get(record.anomaly_type, record.anomaly_type),
                ANOMALY_STAGE_LABELS.get(record.stage or "", ""),
                record.batch_no or "",
                record.tank_no or "",
                record.event_date.isoformat() if record.event_date else "",
                record.reason or "",
                record.remark or "",
                item.created_by_name or "",
                (
                    record.created_at.strftime("%Y-%m-%d %H:%M")
                    if record.created_at
                    else ""
                ),
            ]
        )
    # 原因/备注列适当加宽，避免导出后全部挤在一列
    for column, width in (("C", 14), ("F", 40), ("G", 24), ("H", 12)):
        sheet.column_dimensions[column].width = width
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


async def create_anomaly(
    session: AsyncSession,
    *,
    product_code: str,
    anomaly_type: str,
    event_date: date,
    reason: str,
    batch_no: str | None = None,
    tank_no: str | None = None,
    stage: str | None = None,
    remark: str | None = None,
    note_key: str | None = None,
    created_by: uuid.UUID | None = None,
) -> ScheduleAnomalyRecord:
    """新增一条异常记录；类型、阶段与必填字段在此统一校验。

    note_key 记下这条登记来自哪条待确认的减批备注，带上后该备注不再提示。
    """
    fields = validate_anomaly_fields(
        batch_no=batch_no,
        tank_no=tank_no,
        stage=stage,
        anomaly_type=anomaly_type,
        reason=reason,
        remark=remark,
    )
    record = ScheduleAnomalyRecord(
        product_code=product_code,
        note_key=_optional_text(note_key, label="备注标识", max_length=64),
        batch_no=fields.batch_no,
        tank_no=fields.tank_no,
        stage=fields.stage,
        anomaly_type=fields.anomaly_type,
        event_date=event_date,
        reason=fields.reason,
        remark=fields.remark,
        created_by=created_by,
        updated_by=created_by,
    )
    session.add(record)
    await session.flush()
    return record


async def get_anomaly(
    session: AsyncSession, anomaly_id: uuid.UUID
) -> ScheduleAnomalyRecord | None:
    """按 ID 取未删除的异常记录；不存在时返回 None。"""
    record = await session.get(ScheduleAnomalyRecord, anomaly_id)
    if record is None or record.is_deleted:
        return None
    return record


async def update_anomaly(
    session: AsyncSession,
    record: ScheduleAnomalyRecord,
    *,
    batch_no: str | None,
    tank_no: str | None,
    stage: str | None,
    anomaly_type: str,
    event_date: date,
    reason: str,
    remark: str | None,
    updated_by: uuid.UUID | None,
) -> ScheduleAnomalyRecord:
    """修改一条未作废的异常记录；产品不可改，最后修改人记为操作人。"""
    _require_active(record, message="该异常已作废，不能修改")
    fields = validate_anomaly_fields(
        batch_no=batch_no,
        tank_no=tank_no,
        stage=stage,
        anomaly_type=anomaly_type,
        reason=reason,
        remark=remark,
    )
    record.batch_no = fields.batch_no
    record.tank_no = fields.tank_no
    record.stage = fields.stage
    record.anomaly_type = fields.anomaly_type
    record.event_date = event_date
    record.reason = fields.reason
    record.remark = fields.remark
    record.updated_by = updated_by
    await session.flush()
    return record


async def void_anomaly(
    session: AsyncSession,
    record: ScheduleAnomalyRecord,
    *,
    void_reason: str,
    updated_by: uuid.UUID | None,
) -> ScheduleAnomalyRecord:
    """作废一条异常记录：保留记录并记下作废时间、原因，作废人取 updated_by。"""
    _require_active(record, message="该异常已作废，无需重复作废")
    reason = (void_reason or "").strip()
    if not reason:
        raise AnomalyValidationError("作废原因不能为空")
    if len(reason) > 255:
        raise AnomalyValidationError("作废原因不能超过 255 个字符")
    record.voided_at = datetime.now(UTC)
    record.void_reason = reason
    record.updated_by = updated_by
    await session.flush()
    return record


async def load_anomaly_names(
    session: AsyncSession, record: ScheduleAnomalyRecord
) -> AnomalyRow:
    """取登记人与最后修改人姓名，供写接口返回；已删除用户姓名为空。"""
    wanted = [
        user_id
        for user_id in (record.created_by, record.updated_by)
        if user_id is not None
    ]
    names: dict[uuid.UUID, str | None] = {}
    if wanted:
        rows = await session.execute(
            select(User.id, User.name).where(User.id.in_(wanted))
        )
        names = {user_id: name for user_id, name in rows.tuples().all()}
    return AnomalyRow(
        record=record,
        created_by_name=names.get(record.created_by) if record.created_by else None,
        updated_by_name=names.get(record.updated_by) if record.updated_by else None,
    )


def serialize_anomaly(
    record: ScheduleAnomalyRecord,
    *,
    created_by_name: str | None = None,
    updated_by_name: str | None = None,
) -> dict[str, Any]:
    return {
        "id": str(record.id),
        "product_code": record.product_code,
        "batch_no": record.batch_no,
        "tank_no": record.tank_no,
        "stage": record.stage,
        "stage_label": (
            ANOMALY_STAGE_LABELS[record.stage]
            if record.stage in ANOMALY_STAGE_LABELS
            else None
        ),
        "anomaly_type": record.anomaly_type,
        "anomaly_type_label": ANOMALY_TYPE_LABELS.get(
            record.anomaly_type, record.anomaly_type
        ),
        "event_date": record.event_date.isoformat() if record.event_date else None,
        "reason": record.reason,
        "remark": record.remark,
        "created_by_name": created_by_name,
        "updated_by_name": updated_by_name,
        "voided_at": record.voided_at.isoformat() if record.voided_at else None,
        "void_reason": record.void_reason,
        "created_at": (
            record.created_at.isoformat() if record.created_at else None
        ),
        "updated_at": (
            record.updated_at.isoformat() if record.updated_at else None
        ),
    }
