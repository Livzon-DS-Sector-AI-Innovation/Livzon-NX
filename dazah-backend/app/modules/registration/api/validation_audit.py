"""Validation Audit API endpoints."""

from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import FileResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.llm import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.core.response import error_response, success_response
from app.modules.registration.schemas.validation_audit import (
    FileType,
    ValidationAuditDetailResponse,
    ValidationAuditErrorCode,
    ValidationAuditErrorResponse,
    ValidationAuditFileListItem,
    ValidationAuditIssueResponse,
    ValidationAuditReportResponse,
    ValidationAuditTaskCreate,
    ValidationAuditTaskListItem,
    ValidationAuditTaskResponse,
    ValidationAuditTaskUpdate,
    ValidationAuditUploadFailure,
    ValidationAuditUploadSuccess,
)
from app.modules.registration.service.validation_audit import ValidationAuditService
from app.platform.identity.deps import RequiredUser
from app.shared.schemas import ApiResponseEnvelope

router = APIRouter()


def _audit_error_response(*codes: ValidationAuditErrorCode) -> dict[str, Any]:
    return {
        "model": ValidationAuditErrorResponse,
        "description": f"可能的业务错误码：{', '.join(codes)}",
    }


# ── 任务管理 ──────────────────────────────────────────────


@router.post("/tasks", response_model=dict, summary="创建审核任务")
async def create_task(
    data: ValidationAuditTaskCreate,
    user: RequiredUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = ValidationAuditService(db)
    task = await service.create_task(data, created_by=user.id)
    return success_response(
        data=ValidationAuditTaskResponse.model_validate(task),
        message="创建成功",
    )


@router.get("/tasks", response_model=dict, summary="任务列表")
async def list_tasks(
    product_name: str | None = Query(None),
    source_company: str | None = Query(None),
    status: str | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = ValidationAuditService(db)
    items, total = await service.list_tasks(
        product_name=product_name,
        source_company=source_company,
        status=status,
        page=page,
        page_size=page_size,
    )
    return success_response(
        data={
            "items": [ValidationAuditTaskListItem.model_validate(i) for i in items],
            "total": total,
        },
        meta={"page": page, "page_size": page_size, "total": total},
        message="获取成功",
    )


@router.get("/tasks/{task_id}", response_model=dict, summary="任务详情")
async def get_task(
    task_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = ValidationAuditService(db)
    task = await service.get_task(task_id)
    if not task:
        return error_response(message="任务不存在", status_code=404)
    return success_response(
        data=ValidationAuditTaskResponse.model_validate(task),
        message="获取成功",
    )


@router.get(
    "/tasks/{task_id}/detail",
    response_model=ApiResponseEnvelope[ValidationAuditDetailResponse],
    summary="审核任务详情与结果",
)
async def get_detail(task_id: UUID, db: AsyncSession = Depends(get_db)) -> Any:
    detail = await ValidationAuditService(db).get_detail(task_id)
    if detail is None:
        return error_response(message="任务不存在", status_code=404)
    return success_response(data=detail, message="获取成功")


@router.put("/tasks/{task_id}", response_model=dict, summary="更新任务")
async def update_task(
    task_id: UUID,
    data: ValidationAuditTaskUpdate,
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = ValidationAuditService(db)
    task = await service.get_task(task_id, for_update=True)
    if not task:
        return error_response(message="任务不存在", status_code=404)
    updated = await service.update_task(task, data)
    return success_response(
        data=ValidationAuditTaskResponse.model_validate(updated),
        message="更新成功",
    )


@router.delete("/tasks/{task_id}", response_model=dict, summary="删除任务")
async def delete_task(
    task_id: UUID,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Any:
    service = ValidationAuditService(db)
    task = await service.get_task(task_id, for_update=True)
    if not task:
        return error_response(message="任务不存在", status_code=404)
    await service.delete_task(task)
    return success_response(message="删除成功")


# ── 文件管理 ──────────────────────────────────────────────


@router.post(
    "/tasks/{task_id}/files",
    response_model=ApiResponseEnvelope[
        list[ValidationAuditUploadSuccess | ValidationAuditUploadFailure]
    ],
    summary="上传文件",
    responses={400: _audit_error_response(ValidationAuditErrorCode.FILE_LIMIT)},
)
async def upload_files(
    task_id: UUID,
    files: list[UploadFile] = File(...),
    file_type: FileType = Form(...),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """上传审核文件。file_type: protocol / report / attachment"""
    service = ValidationAuditService(db)
    task = await service.get_task(task_id, for_update=True)
    if not task:
        return error_response(message="任务不存在", status_code=404)
    results = await service.upload_files(task, files, file_type)
    return success_response(data=results, message="上传完成")


@router.get(
    "/tasks/{task_id}/files",
    response_model=ApiResponseEnvelope[list[ValidationAuditFileListItem]],
    summary="文件列表",
)
async def list_files(
    task_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = ValidationAuditService(db)
    task = await service.get_task(task_id)
    if not task:
        return error_response(message="任务不存在", status_code=404)
    files = await service.list_files(task)
    return success_response(data=files, message="获取成功")


# ── 解析与审核 ────────────────────────────────────────────


@router.post(
    "/tasks/{task_id}/parse",
    response_model=dict,
    summary="解析文件",
    responses={
        409: _audit_error_response(ValidationAuditErrorCode.NO_FILES),
        422: _audit_error_response(ValidationAuditErrorCode.FILE_UNREADABLE),
    },
)
async def parse_files(
    task_id: UUID,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Any:
    service = ValidationAuditService(db)
    task = await service.get_task(task_id, for_update=True)
    if not task:
        return error_response(message="任务不存在", status_code=404)

    if not await service.parse_files(task):
        return error_response(
            message="审核文件无法解析",
            status_code=422,
            detail={"error_code": ValidationAuditErrorCode.FILE_UNREADABLE.value},
        )
    return success_response(
        data=ValidationAuditTaskResponse.model_validate(task), message="文件解析完成"
    )


@router.post(
    "/tasks/{task_id}/audit",
    response_model=dict,
    summary="执行审核",
    responses={
        409: _audit_error_response(
            ValidationAuditErrorCode.NO_FILES,
            ValidationAuditErrorCode.NO_PARSED_FILES,
            ValidationAuditErrorCode.REQUIRED_FILES,
            ValidationAuditErrorCode.CROSS_FILES_REQUIRED,
        ),
        429: {"description": "审核服务限流"},
        502: {"description": "审核服务返回异常"},
        503: {"description": "审核服务暂时不可用"},
    },
)
async def run_audit(
    task_id: UUID,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> Any:
    service = ValidationAuditService(db)
    task = await service.get_task(task_id, for_update=True)
    if not task:
        return error_response(message="任务不存在", status_code=404)

    try:
        await service.execute_audit(task)
    except LLMRateLimitError:
        return error_response(status_code=429, message="审核服务请求过于频繁")
    except LLMOutputError:
        return error_response(status_code=502, message="审核服务返回异常")
    except (LLMConfigError, LLMProviderError):
        return error_response(status_code=503, message="审核服务暂时不可用")
    return success_response(
        data=ValidationAuditTaskResponse.model_validate(task), message="审核完成"
    )


# ── 问题与报告 ────────────────────────────────────────────


@router.get(
    "/tasks/{task_id}/issues",
    response_model=ApiResponseEnvelope[list[ValidationAuditIssueResponse]],
    summary="问题列表",
    description=(
        "指定 report_id 时，meta.issues_recorded 表示该报告是否记录了版本问题。"
    ),
)
async def list_issues(
    task_id: UUID,
    issue_type: str | None = Query(None),
    report_id: UUID | None = Query(None, description="报告 ID，省略时返回当前问题"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = ValidationAuditService(db)
    task = await service.get_task(task_id)
    if not task:
        return error_response(message="任务不存在", status_code=404)
    issues, issues_recorded = await service.list_issues(
        task_id, issue_type=issue_type, report_id=report_id
    )
    return success_response(
        data=[ValidationAuditIssueResponse.model_validate(i) for i in issues],
        message="获取成功",
        meta={"issues_recorded": issues_recorded}
        if issues_recorded is not None
        else None,
    )


@router.get(
    "/tasks/{task_id}/report",
    response_model=ApiResponseEnvelope[ValidationAuditReportResponse],
    summary="审核报告",
)
async def get_report(
    task_id: UUID,
    report_id: UUID | None = Query(None, description="报告 ID，省略时返回最新版本"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = ValidationAuditService(db)
    task = await service.get_task(task_id)
    if not task:
        return error_response(message="任务不存在", status_code=404)
    report = await service.get_report(task_id, report_id=report_id)
    if not report:
        if report_id is not None:
            return error_response(message="报告版本不存在", status_code=404)
        return error_response(message="报告尚未生成", status_code=404)
    return success_response(
        data=ValidationAuditReportResponse.model_validate(report),
        message="获取成功",
    )


@router.post(
    "/tasks/{task_id}/export",
    response_class=Response,
    summary="导出报告",
    responses={
        200: {
            "content": {
                "text/markdown": {"schema": {"type": "string", "format": "binary"}}
            }
        }
    },
)
async def export_report(
    task_id: UUID,
    report_id: UUID | None = Query(
        None, description="待导出的报告 ID，省略时导出最新版本"
    ),
    db: AsyncSession = Depends(get_db),
) -> Any:
    service = ValidationAuditService(db)
    task = await service.get_task(task_id)
    if not task:
        return error_response(message="任务不存在", status_code=404)
    report = await service.get_report(task_id, report_id=report_id)
    if report is None and report_id is not None:
        return error_response(message="报告版本不存在", status_code=404)
    if report is None:
        return error_response(message="报告尚未生成", status_code=404)

    report_path = Path(report.report_file_path) if report.report_file_path else None
    headers = {"Cache-Control": "private, no-store"}
    if report.report_markdown:
        filename = (
            report_path.name if report_path else f"audit_report_{report.id.hex}.md"
        )
        encoded_filename = quote(filename, safe="")
        headers["Content-Disposition"] = (
            f"attachment; filename*=UTF-8''{encoded_filename}"
        )
        return Response(
            content=report.report_markdown, media_type="text/markdown", headers=headers
        )

    # Compatibility for historical reports whose content was only stored on disk.
    if report_path is None:
        return error_response(message="报告尚未生成", status_code=404)
    if not report_path.is_file():
        return error_response(message="报告文件不存在", status_code=404)

    return FileResponse(
        path=report_path,
        filename=report_path.name,
        media_type="text/markdown",
        headers=headers,
    )
