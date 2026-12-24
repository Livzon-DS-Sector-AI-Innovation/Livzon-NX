"""排产计划 Excel 存档 API。

前端上传排产 Excel → 后端解析存档（全量行列/合并/列宽 + 原件），
支持历史列表回看、原件下载与删除；上传后自动跑排产校验（FA），
另有按存档校验与排产约束配置端点。数据可被其他模块后续引用。
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any
from zipfile import BadZipFile

from fastapi import Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from xlrd.biffh import XLRDError  # type: ignore[import-untyped]

from app.core.config import get_settings
from app.core.database import get_db
from app.core.response import paginated_response, success_response
from app.core.upload_security import validate_upload_metadata
from app.modules.production import schedule_excel_service, schedule_validation_service
from app.modules.production.schedule_batch_number_check import (
    BatchCheckInput,
    BatchCheckSource,
    ScheduleBatchNumberReport,
    check_batch_numbers,
)
from app.modules.production.sync_overview import pause_schedule_for_upload
from app.platform.audit.service import record_audit_log
from app.platform.identity.data_scope import (
    current_page_key,
    current_page_visible_sections,
)
from app.platform.identity.deps import CurrentUser
from app.platform.identity.page_permissions import PagePermissionService
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE
from app.shared.schemas import ApiResponseEnvelope

logger = logging.getLogger(__name__)

router = create_module_router(MODULES_BY_CODE["production"])

BEIJING_TZ = timezone(timedelta(hours=8))

_ALLOWED_EXTENSIONS = {".xlsx", ".xls"}
_ALLOWED_MIMES = {
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
}
_MAX_UPLOAD_BYTES = 1024 * 1024  # 1MB（排产表通常几十 KB，与前端上传提示同步）
_UPLOAD_SUB_DIR = "schedule_excel"
# 以新文件修正历史列（覆盖冻结规则）所需的细粒度权限
SCHEDULE_ARCHIVE_ACTION = "schedule-archive"


class ScheduleConstraintBody(BaseModel):
    """排产约束配置写入体（全字段可空，空值表示该项检查跳过）。"""

    standard_cycle_hours: float | None = Field(
        None, ge=0, le=10000, description="标准培养周期(h)"
    )
    cycle_tolerance_hours: float | None = Field(
        None, ge=0, le=1000, description="周期容差(h)"
    )
    max_cycle_hours: float | None = Field(
        None, ge=0, le=10000, description="最大培养周期(h)，工艺上限"
    )
    turnaround_hours: float | None = Field(
        None, ge=0, le=1000, description="罐最小周转时间(h)"
    )
    monthly_dump_target: int | None = Field(
        None, ge=0, le=1000, description="月计划放罐批数"
    )


def _require_visible_product(product_code: str) -> None:
    sections = current_page_visible_sections.get()
    if (
        current_page_key.get() == "production:plan:scheduling"
        and sections is not None
        and product_code not in sections
    ):
        raise HTTPException(403, "未获授权访问排产计划中的该产品")


def _original_upload_dir() -> Path:
    base = Path(get_settings().UPLOAD_DIR)
    directory = base / _UPLOAD_SUB_DIR
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _ensure_archive_file(original_path: str) -> Path:
    """original_path 相对 uploads 根目录，返回真实文件路径并校验存在。"""
    base = Path(get_settings().UPLOAD_DIR).resolve()
    path = (base / original_path).resolve()
    if base not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="原始文件不存在")
    return path


@router.post(
    "/schedule-excel",
    summary="上传并存档排产计划 Excel",
)
async def upload_schedule_excel(
    file: UploadFile = File(..., description="排产计划 .xlsx / .xls 文件"),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
    product: str = Query("FA", min_length=1, max_length=32, description="产品代码"),
    allow_history_fix: bool = Form(
        False, description="以新文件修正「今天之前」的历史列（需专属权限）"
    ),
    history_fix_reason: str = Form(
        "", max_length=255, description="历史修正原因（修正时必填）"
    ),
    disable_auto_sync: bool = Form(
        False, description="存档成功时关闭该产品的飞书排产自动同步（需同步配置权限）"
    ),
) -> Any:
    _require_visible_product(product)
    # 同步开关沿用排产同步策略接口的管理员与普通用户授权规则。
    check_sync_grant = disable_auto_sync and (
        current_user is None or current_user.role != "admin"
    )
    if check_sync_grant or allow_history_fix:
        grants = (
            await PagePermissionService().effective_grants(db, user=current_user)
            if current_user is not None
            else []
        )
        actions = {
            action
            for grant in grants
            if grant.page_key == "production:plan:scheduling"
            and "operate" in grant.permissions
            for action in grant.sensitive_actions
        }
        if check_sync_grant and "sync_config" not in actions:
            raise HTTPException(403, "未获得排产同步配置授权")
        if allow_history_fix and SCHEDULE_ARCHIVE_ACTION not in actions:
            raise HTTPException(403, "未获得排产历史修正授权")
    filename = validate_upload_metadata(
        file,
        allowed_extensions=_ALLOWED_EXTENSIONS,
        allowed_mimes=_ALLOWED_MIMES,
    )
    extension = Path(filename).suffix.lower()

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > _MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="排产 Excel 不能超过 1MB")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise HTTPException(status_code=400, detail="上传文件为空")

    try:
        parsed = schedule_excel_service.parse_workbook_bytes(data)
    except Exception as exc:  # noqa: BLE001 - 解析失败统一转业务错误
        raise HTTPException(
            status_code=400, detail=f"Excel 解析失败：{exc}"
        ) from exc

    if disable_auto_sync:
        # create_archive 成功后提交同一事务；文件或存档失败由 get_db 回滚。
        await pause_schedule_for_upload(db, product)

    object_name = f"{uuid.uuid4().hex}{extension}"
    relative_path = f"{_UPLOAD_SUB_DIR}/{object_name}"
    (_original_upload_dir() / object_name).write_bytes(data)

    try:
        archive, merge_report = await schedule_excel_service.create_archive(
            db,
            product_code=product,
            file_name=filename,
            sheet_name=parsed["sheet_name"],
            original_path=relative_path,
            rows=parsed["rows"],
            merges=parsed["merges"],
            col_widths=parsed["col_widths"],
            row_count=parsed["row_count"],
            col_count=parsed["col_count"],
            created_by=current_user.id if current_user else None,
            history_fix=allow_history_fix,
            history_fix_reason=history_fix_reason,
        )
    except ValueError as exc:  # noqa: BLE001 - 存档校验失败统一转业务错误
        # 建档失败：清掉本次已落盘的原件，不留无存档引用的孤儿文件
        # （object_name 为 uuid 命名，仅指向本次上传写入的文件）
        (_original_upload_dir() / object_name).unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if merge_report.get("corrected"):
        await record_audit_log(
            db,
            action="schedule_excel_history_fix",
            user_id=current_user.id if current_user else None,
            resource_type="schedule_excel_archive",
            resource_id=archive.id,
            new_value={"changes": merge_report["discarded_changes"]},
            extra={
                "reason": history_fix_reason,
                "product_code": product,
                "file_name": filename,
            },
        )
    payload = schedule_excel_service.serialize_archive(
        archive,
        created_by_name=current_user.name if current_user else None,
    )
    payload["merge"] = merge_report
    if disable_auto_sync:
        # 旧版接口也会返回存档成功，前端只有收到明确回执才能提示已关闭。
        payload["auto_sync_disabled"] = True
    # 上传后自动校验（FA）：辅助能力，存档已成功，校验故障不阻断响应
    if product in schedule_validation_service.VALIDATION_PRODUCTS:
        try:
            payload["validation"] = (
                await schedule_validation_service.build_validation_report(
                    db, archive, now=datetime.now(BEIJING_TZ).replace(tzinfo=None)
                )
            )
        except Exception:  # noqa: BLE001 - 校验为辅助能力，报告降级为提示重试
            logger.exception(
                "schedule validation failed after archive created",
                extra={"archive_id": str(archive.id), "product_code": product},
            )
            degraded_text = (
                "存档已成功，但排产校验未能执行；"
                "请稍后在存档列表点「校验」重试"
            )
            payload["validation"] = {
                "scope": None,
                "coverage": None,
                "issues": [
                    {
                        "level": "info",
                        "rule": "validation_failed",
                        "text": degraded_text,
                        "block": None,
                        "date": None,
                        "tank_no": None,
                        "batch_no": None,
                    }
                ],
                "summary": {"warn": 0, "info": 1},
                "constraints": None,
            }
    message = "排产 Excel 已存档"
    if merge_report.get("corrected"):
        message = (
            "排产 Excel 已存档，已按新文件修正历史 "
            f"{len(merge_report['discarded_changes'])} 处"
        )
    return success_response(data=payload, message=message)


@router.post(
    "/schedule-excel/batch-number-check",
    summary="检查 FA 排产草稿的批号冲突",
    response_model=ApiResponseEnvelope[ScheduleBatchNumberReport],
)
async def check_schedule_batch_numbers(
    draft_files: Annotated[list[UploadFile], File(min_length=1, max_length=2)],
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> ApiResponseEnvelope[ScheduleBatchNumberReport]:
    _require_visible_product("FA")
    items, _ = await schedule_excel_service.list_archives(
        db, page=1, page_size=1, product_code="FA"
    )
    inputs = [
        BatchCheckInput(
            source=BatchCheckSource(
                kind="archive",
                file_name=archive.file_name,
                sheet_name=archive.sheet_name,
                archived_at=archive.created_at,
                archived_by=owner,
            ),
            rows=archive.rows,
        )
        for archive, owner in items
    ]

    for file in draft_files:
        filename = validate_upload_metadata(
            file,
            allowed_extensions=_ALLOWED_EXTENSIONS,
            allowed_mimes=_ALLOWED_MIMES,
        )
        data = await file.read(_MAX_UPLOAD_BYTES + 1)
        if len(data) > _MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="每份排产草稿不能超过 1MB")
        try:
            parsed = await run_in_threadpool(
                schedule_excel_service.parse_workbook_bytes, data
            )
        except (
            BadZipFile,
            InvalidFileException,
            XLRDError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
        ) as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "error_code": "SCHEDULE_DRAFT_UNREADABLE",
                    "message": "无法读取排产草稿",
                },
            ) from exc
        inputs.append(
            BatchCheckInput(
                source=BatchCheckSource(
                    kind="draft", file_name=filename, sheet_name=parsed["sheet_name"],
                ),
                rows=parsed["rows"],
            )
        )

    grants = (
        await PagePermissionService().effective_grants(db, user=current_user)
        if current_user is not None else []
    )
    check_reductions = any(
        grant.page_key == "production:anomalies"
        and {"access", "query"}.issubset(grant.permissions)
        and (grant.visible_sections is None or "FA" in grant.visible_sections)
        for grant in grants
    )
    report = await check_batch_numbers(db, inputs, check_reductions=check_reductions)
    return ApiResponseEnvelope(data=report)


@router.get("/schedule-excel", summary="排产计划存档列表")
async def list_schedule_excel_archives(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    product: str = Query("FA", min_length=1, max_length=32, description="产品代码"),
) -> Any:
    _require_visible_product(product)
    items, total = await schedule_excel_service.list_archives(
        db, page=page, page_size=page_size, product_code=product
    )
    # 修正记录并轨展示：在列表项上挂历史修正审计摘要（点开看原因与逐格改动）
    fix_map = await schedule_excel_service.list_history_fixes(
        db, [archive.id for archive, _name in items]
    )
    # 累计口径：当前产品全部历史修正次数（列表项只含当前页存档的记录）
    history_fix_total = await schedule_excel_service.count_history_fixes(
        db, product
    )
    return paginated_response(
        [
            {
                **schedule_excel_service.serialize_archive_summary(
                    archive, created_by_name=name
                ),
                "history_fixes": fix_map.get(archive.id, []),
            }
            for archive, name in items
        ],
        page=page,
        page_size=page_size,
        total=total,
        extra_meta={"history_fix_total": history_fix_total},
    )


@router.get("/schedule-excel/{archive_id}", summary="排产计划存档详情（含完整表格）")
async def get_schedule_excel_archive(
    archive_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    archive = await schedule_excel_service.get_archive(db, archive_id)
    if archive is None:
        raise HTTPException(status_code=404, detail="存档记录不存在")
    _require_visible_product(archive.product_code)
    created_by_name = await schedule_excel_service.get_user_name(
        db, archive.created_by
    )
    return success_response(
        data=schedule_excel_service.serialize_archive(
            archive, created_by_name=created_by_name
        )
    )


@router.get(
    "/schedule-excel/{archive_id}/file",
    summary="下载排产 Excel 原件",
)
async def download_schedule_excel_file(
    archive_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> FileResponse:
    archive = await schedule_excel_service.get_archive(db, archive_id)
    if archive is None:
        raise HTTPException(status_code=404, detail="存档记录不存在")
    _require_visible_product(archive.product_code)
    path = _ensure_archive_file(archive.original_path)
    return FileResponse(
        path,
        media_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            if path.suffix == ".xlsx"
            else "application/vnd.ms-excel"
        ),
        filename=archive.file_name,
    )


@router.delete("/schedule-excel/{archive_id}", summary="删除排产计划存档")
async def delete_schedule_excel_archive(
    archive_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
) -> Any:
    archive = await schedule_excel_service.get_archive(db, archive_id)
    if archive is None:
        raise HTTPException(status_code=404, detail="存档记录不存在")
    _require_visible_product(archive.product_code)
    await schedule_excel_service.delete_archive(
        db, archive, deleted_by=current_user.id if current_user else None
    )
    return success_response(data=None, message="存档已删除")


@router.get(
    "/schedule-excel/{archive_id}/validation",
    summary="排产存档校验报告（实时计算，当前仅 FA）",
)
async def get_schedule_validation_report(
    archive_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    archive = await schedule_excel_service.get_archive(db, archive_id)
    if archive is None:
        raise HTTPException(status_code=404, detail="存档记录不存在")
    _require_visible_product(archive.product_code)
    if archive.product_code not in schedule_validation_service.VALIDATION_PRODUCTS:
        raise HTTPException(
            status_code=400, detail="排产校验当前仅支持 FA 产线"
        )
    report = await schedule_validation_service.build_validation_report(
        db, archive, now=datetime.now(BEIJING_TZ).replace(tzinfo=None)
    )
    summary = report.get("summary") or {}
    warn_count = int(summary.get("warn") or 0)
    info_count = int(summary.get("info") or 0)
    message = (
        f"发现 {warn_count} 个疑似问题、{info_count} 个提示"
        if warn_count or info_count
        else "未发现问题"
    )
    return success_response(data=report, message=message)


@router.get("/schedule-constraints", summary="排产约束配置（按产品）")
async def get_schedule_constraints(
    db: AsyncSession = Depends(get_db),
    product: str = Query("FA", min_length=1, max_length=32, description="产品代码"),
) -> Any:
    _require_visible_product(product)
    item = await schedule_validation_service.get_constraint_setting(db, product)
    data = (
        schedule_validation_service.serialize_constraint_setting(item)
        if item
        else schedule_validation_service.empty_constraint_setting(product)
    )
    return success_response(data=data)


@router.post("/schedule-constraints", summary="保存排产约束配置（按产品）")
async def save_schedule_constraints(
    body: ScheduleConstraintBody,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser = None,
    product: str = Query("FA", min_length=1, max_length=32, description="产品代码"),
) -> Any:
    _require_visible_product(product)
    if product not in schedule_validation_service.VALIDATION_PRODUCTS:
        raise HTTPException(
            status_code=400, detail="排产约束配置当前仅支持 FA 产线"
        )
    try:
        item = await schedule_validation_service.upsert_constraint_setting(
            db,
            product_code=product,
            standard_cycle_hours=body.standard_cycle_hours,
            cycle_tolerance_hours=body.cycle_tolerance_hours,
            max_cycle_hours=body.max_cycle_hours,
            turnaround_hours=body.turnaround_hours,
            monthly_dump_target=body.monthly_dump_target,
            updated_by=current_user.id if current_user else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(
        data=schedule_validation_service.serialize_constraint_setting(item),
        message="排产约束已保存",
    )
