"""Certificate dashboard API routes."""

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser
from app.core.response import success_response
from app.modules.registration.api._common import (
    XLSX_MEDIA_TYPE,
    TemporaryExportResponse,
)
from app.modules.registration.api._common import (
    require_user as _require_user,
)
from app.modules.registration.schemas.certificate import (
    CertificateEntryCreate,
    CertificateEntryResponse,
    CertificateEntryUpdate,
    CertificateReminderDispatchReviewPage,
    CertificateReminderRecipientOption,
    CertificateReminderReviewInput,
    CertificateReminderReviewResult,
    CertificateReminderSettingResponse,
    CertificateReminderSettingUpdate,
    CertificateReminderTestRequest,
    CertificateReminderTestResult,
    CertificateSheetDetail,
    CertificateWorkbookDetail,
    CertificateWorkbookImportResult,
    CertificateWorkbookOverview,
)
from app.modules.registration.service.certificate import CertificateWorkbookService
from app.modules.registration.service.certificate_reminder_review import (
    list_certificate_reminder_reviews,
    review_certificate_reminder,
)
from app.modules.registration.workbook_error_contract import (
    RegistrationWorkbookErrorCode,
    workbook_import_errors,
)
from app.shared.schemas import ApiResponseEnvelope

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get(
    "/overview",
    summary="获取证书管理仪表盘总览",
    response_model=ApiResponseEnvelope[CertificateWorkbookOverview],
)
async def get_certificate_overview(
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    _require_user(current_user)
    overview = await CertificateWorkbookService(db).get_overview()
    return success_response(data=overview)


@router.get(
    "/workbook",
    summary="获取整本药政证书台账详情",
    response_model=ApiResponseEnvelope[CertificateWorkbookDetail],
)
async def get_certificate_workbook(
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    _require_user(current_user)
    detail = await CertificateWorkbookService(db).get_workbook_detail()
    return success_response(data=detail)


@router.post(
    "/workbook/import",
    summary="导入整本药政证书台账",
    response_model=ApiResponseEnvelope[CertificateWorkbookImportResult],
    responses=workbook_import_errors(RegistrationWorkbookErrorCode.CERTIFICATE_NAME_REQUIRED),
)
async def import_certificate_workbook(
    current_user: CurrentUser,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
) -> Any:
    _require_user(current_user)
    result = await CertificateWorkbookService(db).import_workbook(file)
    return success_response(message="导入成功", data=result)


@router.get("/workbook/export", summary="导出整本药政证书台账")
async def export_certificate_workbook(
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    _require_user(current_user)
    file_path, download_name = await CertificateWorkbookService(db).export_workbook()
    return TemporaryExportResponse(file_path, download_name, media_type=XLSX_MEDIA_TYPE)


@router.get(
    "/reminder-settings",
    summary="获取证书到期提醒配置",
    response_model=ApiResponseEnvelope[CertificateReminderSettingResponse],
)
async def get_certificate_reminder_settings(
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    _require_user(current_user)
    settings = await CertificateWorkbookService(db).get_reminder_settings()
    return success_response(data=settings)


@router.get(
    "/reminder-recipients",
    summary="获取证书到期提醒可选通知人",
    response_model=ApiResponseEnvelope[list[CertificateReminderRecipientOption]],
)
async def list_certificate_reminder_recipients(
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    _require_user(current_user)
    items = await CertificateWorkbookService(db).list_reminder_recipient_options()
    return success_response(data=items)


@router.put(
    "/reminder-settings",
    summary="更新证书到期提醒配置",
    response_model=ApiResponseEnvelope[CertificateReminderSettingResponse],
)
async def update_certificate_reminder_settings(
    data: CertificateReminderSettingUpdate,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    _require_user(current_user)
    settings = await CertificateWorkbookService(db).update_reminder_settings(data)
    return success_response(message="提醒配置已保存", data=settings)


@router.post(
    "/reminder-settings/test",
    summary="发送证书到期提醒测试消息",
    response_model=ApiResponseEnvelope[CertificateReminderTestResult],
)
async def test_certificate_reminder_settings(
    data: CertificateReminderTestRequest,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    _require_user(current_user)
    result = await CertificateWorkbookService(db).send_test_notification(
        recipient_open_id=data.recipient_open_id,
        header_template=data.header_template,
        footer_template=data.footer_template,
    )
    return success_response(data=CertificateReminderTestResult(**result))


@router.get(
    "/reminder-dispatches",
    summary="查询证书提醒待核对批次",
    response_model=ApiResponseEnvelope[CertificateReminderDispatchReviewPage],
)
async def list_certificate_reminder_dispatches(
    current_user: CurrentUser,
    page: int = Query(1, ge=1, le=1_000_000),
    page_size: int = Query(20, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> Any:
    _require_user(current_user)
    items = await list_certificate_reminder_reviews(db, page=page, page_size=page_size)
    return success_response(data=items)


@router.post(
    "/reminder-dispatches/{dispatch_id}/review",
    summary="记录证书提醒发送核对结果",
    response_model=ApiResponseEnvelope[CertificateReminderReviewResult],
)
async def review_certificate_reminder_dispatch(
    dispatch_id: uuid.UUID,
    data: CertificateReminderReviewInput,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    actor_id = _require_user(current_user)
    result = await review_certificate_reminder(db, dispatch_id, actor_id, data)
    return success_response(message="核对结果已记录", data=result)


@router.get(
    "/sheets/{sheet_key}",
    summary="获取证书管理子表详情",
    response_model=ApiResponseEnvelope[CertificateSheetDetail],
)
async def get_certificate_sheet_detail(
    sheet_key: str,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    _require_user(current_user)
    detail = await CertificateWorkbookService(db).get_sheet_detail(sheet_key)
    return success_response(data=detail)


@router.post(
    "/entries",
    summary="新增证书台账记录",
    response_model=ApiResponseEnvelope[CertificateEntryResponse],
)
async def create_certificate_entry(
    data: CertificateEntryCreate,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    _require_user(current_user)
    entry = await CertificateWorkbookService(db).create_entry(data)
    return success_response(message="新增成功", data=entry)


@router.put(
    "/entries/{entry_id}",
    summary="编辑证书台账记录",
    response_model=ApiResponseEnvelope[CertificateEntryResponse],
)
async def update_certificate_entry(
    entry_id: uuid.UUID,
    data: CertificateEntryUpdate,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    _require_user(current_user)
    entry = await CertificateWorkbookService(db).update_entry(entry_id, data)
    return success_response(message="更新成功", data=entry)


@router.delete("/entries/{entry_id}", summary="删除证书台账记录")
async def delete_certificate_entry(
    entry_id: uuid.UUID,
    current_user: CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Any:
    _require_user(current_user)
    await CertificateWorkbookService(db).delete_entry(entry_id)
    return success_response(message="删除成功")
