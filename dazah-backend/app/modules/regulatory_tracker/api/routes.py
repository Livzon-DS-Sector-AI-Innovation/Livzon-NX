"""Regulatory Tracker API routes."""

import uuid
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import RequiredUser
from app.core.response import success_response
from app.modules.regulatory_tracker import repository as repo
from app.modules.regulatory_tracker.schemas import (
    RegulatoryTrackerNotificationSettingUpdate,
    RegulatoryTrackerNotificationTestRequest,
    RegulatoryTrackerNotificationTestResult,
    TrackerLedgerDetailRead,
    TrackerLedgerDetailResponse,
    TrackerLedgerItemRead,
    TrackerLedgerListResponse,
    TrackerLedgerPageRead,
    TrackerManualSyncStateRead,
)
from app.modules.regulatory_tracker.schemas.notification import (
    RegulatoryTrackerNotificationRecipientRead,
    RegulatoryTrackerNotificationSettingRead,
    RegulatoryTrackerNotificationStatusRead,
)
from app.modules.regulatory_tracker.schemas.tracker_page import (
    TrackerAnalysisJobAccepted,
    TrackerAnalysisJobRead,
    TrackerSummaryBackfillCursor,
    TrackerSummaryBackfillJobAccepted,
    TrackerSummaryBackfillJobRead,
    TrackerSyncStartRead,
)
from app.modules.regulatory_tracker.services.document_jobs import (
    get_analysis_job,
    get_summary_backfill_job,
    submit_batch_analysis,
    submit_single_analysis,
    submit_summary_backfill,
)
from app.modules.regulatory_tracker.services.manual_sync_service import (
    get_manual_sync_status,
    start_manual_sync,
)
from app.modules.regulatory_tracker.services.notification_service import (
    RegulatoryTrackerNotificationService,
)
from app.shared.schemas import ApiResponseEnvelope

router = APIRouter()

def _default_recent_week_start() -> date:
    return date.today() - timedelta(days=6)


def _default_recent_week_end() -> date:
    return date.today()


def _contains_cjk(text: str | None) -> bool:
    if not isinstance(text, str) or not text.strip():
        return False
    return any("\u4e00" <= char <= "\u9fff" for char in text)


def _resolve_display_summary(document: object) -> str | None:
    ai_summary: Any = getattr(document, "ai_summary", None)
    summary_text: Any = getattr(document, "summary_text", None)
    for candidate in (ai_summary, summary_text):
        if isinstance(candidate, str) and _contains_cjk(candidate):
            return candidate.strip()
    for candidate in (summary_text, ai_summary):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return None


def _build_tracker_ledger_item(document: object) -> TrackerLedgerItemRead:
    payload = TrackerLedgerItemRead.model_validate(document).model_dump()
    payload["summary_text"] = _resolve_display_summary(document)
    return TrackerLedgerItemRead.model_validate(payload)


def _normalize_ai_key_points(value: object) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, list):
        return [str(item) for item in value if item is not None]
    if isinstance(value, dict):
        normalized: list[str] = []
        for item in value.values():
            if isinstance(item, list):
                normalized.extend(str(entry) for entry in item if entry is not None)
            elif item is not None:
                normalized.append(str(item))
        return normalized or None
    return [str(value)]


def _build_tracker_ledger_detail(document: object) -> TrackerLedgerDetailRead:
    detail_payload = TrackerLedgerDetailRead.model_validate(document).model_dump()
    detail_payload["ai_key_points"] = _normalize_ai_key_points(
        getattr(document, "ai_key_points", None)
    )
    detail_payload["summary_text"] = _resolve_display_summary(document)
    return TrackerLedgerDetailRead.model_validate(detail_payload)


# ============ 统计摘要 ============


@router.get("/regulatory-tracker/summary", summary="法规追踪统计摘要")
async def get_summary(db: AsyncSession = Depends(get_db)) -> Any:
    """
    返回法规追踪统计信息：
    - totalCount: 文档总数
    - todayNewCount: 今日新增数
    - unreadNewCount: 未读新增数
    - lastSyncTime: 最近同步时间
    - lastSyncStatus: 最近同步状态
    """
    stats = await repo.get_summary_stats(db)
    return {
        "code": 200,
        "message": "success",
        "data": stats,
    }


@router.post(
    "/regulatory-documents/sync",
    summary="手动触发法规站点同步",
    response_model=ApiResponseEnvelope[TrackerSyncStartRead],
    responses={409: {"description": "已有旧版抓取任务正在执行"}},
)
async def trigger_manual_sync(
    recent_days: int = Query(
        2,
        ge=1,
        le=366,
        alias="recentDays",
        description="最近抓取天数窗口",
    ),
) -> Any:
    """手动触发法规跟踪同步，后台异步执行，立即返回任务启动状态。

    通过 ``GET /regulatory-documents/sync/status`` 轮询任务进度。
    返回的 job_id 用于轮询。已有运行任务时，返回该任务的标识。
    max_wait_ms 包含该任务剩余的排队、执行和收尾时间。
    """
    return success_response(data=await start_manual_sync(recent_days))


@router.get(
    "/regulatory-documents/sync/status",
    summary="查询法规抓取任务状态",
    response_model=ApiResponseEnvelope[TrackerManualSyncStateRead],
    responses={404: {"description": "法规抓取任务不存在或已过期"}},
)
async def get_sync_status(job_id: uuid.UUID = Query(alias="jobId")) -> Any:
    """返回指定法规抓取任务的状态，结果保留 24 小时。

    ``result`` 包含已汇总的站点结果，包括部分完成和所有站点抓取失败的情况。
    已入库但自动分析未完成时，仍返回入库结果，自动分析计数为 null。
    """
    return success_response(data=await get_manual_sync_status(job_id))


@router.get(
    "/regulatory-documents/notification-status",
    summary="获取法规台账的推送状态",
    response_model=ApiResponseEnvelope[RegulatoryTrackerNotificationStatusRead],
)
async def get_notification_status(db: AsyncSession = Depends(get_db)) -> Any:
    settings = await RegulatoryTrackerNotificationService(
        db,
    ).get_notification_settings()
    return success_response(
        data=RegulatoryTrackerNotificationStatusRead(**settings.model_dump()),
    )


@router.get(
    "/regulatory-documents/notification-settings",
    summary="获取法规更新推送配置",
    response_model=ApiResponseEnvelope[RegulatoryTrackerNotificationSettingRead],
)
async def get_notification_settings(
    db: AsyncSession = Depends(get_db),
) -> Any:
    settings = await RegulatoryTrackerNotificationService(
        db
    ).get_notification_settings()
    return success_response(data=settings)


@router.get(
    "/regulatory-documents/notification-recipients",
    summary="获取法规更新推送接收人",
    response_model=ApiResponseEnvelope[list[RegulatoryTrackerNotificationRecipientRead]],
)
async def list_notification_recipients(
    db: AsyncSession = Depends(get_db),
) -> Any:
    items = await RegulatoryTrackerNotificationService(
        db
    ).list_notification_recipient_options()
    return success_response(data=[
        RegulatoryTrackerNotificationRecipientRead(**item.model_dump())
        for item in items
    ])


@router.put(
    "/regulatory-documents/notification-settings",
    summary="更新法规更新推送配置",
    response_model=ApiResponseEnvelope[RegulatoryTrackerNotificationSettingRead],
)
async def update_notification_settings(
    data: RegulatoryTrackerNotificationSettingUpdate,
    db: AsyncSession = Depends(get_db),
) -> Any:
    settings = await RegulatoryTrackerNotificationService(
        db
    ).update_notification_settings(data)
    return success_response(data=settings, message="推送配置已保存")


@router.post(
    "/regulatory-documents/notification-settings/test",
    summary="发送法规推送测试消息",
    response_model=ApiResponseEnvelope[RegulatoryTrackerNotificationTestResult],
)
async def test_notification_settings(
    data: RegulatoryTrackerNotificationTestRequest,
    db: AsyncSession = Depends(get_db),
) -> Any:
    result = await RegulatoryTrackerNotificationService(db).send_test_notification(
        recipient_open_id=data.recipient_open_id,
        header_template=data.header_template,
        footer_template=data.footer_template,
    )
    return success_response(data=RegulatoryTrackerNotificationTestResult(**result))


# ============ 法规文档列表 ============


@router.get(
    "/regulatory-documents",
    summary="法规文档列表",
    response_model=TrackerLedgerListResponse,
)
async def list_documents(
    keyword: str | None = Query(None, description="关键词搜索"),
    source_site: str | None = Query(None, alias="sourceSite", description="来源网站"),
    publish_date_from: date | None = Query(
        alias="publishDateFrom",
        default_factory=_default_recent_week_start,
        description="发布日期起始",
    ),
    publish_date_to: date | None = Query(
        alias="publishDateTo",
        default_factory=_default_recent_week_end,
        description="发布日期结束",
    ),
    capture_date_from: date | None = Query(
        None, alias="captureDateFrom", description="抓取日期起始"
    ),
    capture_date_to: date | None = Query(
        None, alias="captureDateTo", description="抓取日期结束"
    ),
    status_text: str | None = Query(None, alias="statusText", description="状态筛选"),
    classification: str | None = Query(None, description="分类筛选"),
    is_new: bool | None = Query(None, alias="isNew", description="是否新增"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, alias="pageSize", description="每页条数"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    获取法规文档列表，支持多种筛选条件和分页。
    """
    documents, total = await repo.get_documents_with_filters(
        db=db,
        keyword=keyword,
        source_site=source_site,
        publish_date_from=publish_date_from,
        publish_date_to=publish_date_to,
        capture_date_from=capture_date_from,
        capture_date_to=capture_date_to,
        status_text=status_text,
        classification=classification,
        is_new=is_new,
        page=page,
        page_size=page_size,
    )

    items = [_build_tracker_ledger_item(doc) for doc in documents]

    return TrackerLedgerListResponse(
        code=200,
        message="success",
        data=TrackerLedgerPageRead(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
            total_pages=(total + page_size - 1) // page_size if page_size > 0 else 0,
        ),
    )


# ============ 标记已读 ============


@router.patch("/regulatory-documents/{doc_id}/read", summary="标记文档已读")
async def mark_document_read(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    将指定文档标记为已读（is_new=false）。
    """
    doc = await repo.get_document_by_id(db, doc_id)
    if not doc:
        return {
            "code": 404,
            "message": "文档不存在",
            "data": None,
        }

    await repo.update_document(
        db,
        doc_id,
        {
            "is_new": False,
            "is_read": True,
        },
    )
    await db.commit()

    return {
        "code": 200,
        "message": "success",
        "data": {"id": str(doc_id)},
    }


# ============ 同步任务列表 ============


@router.get("/sync-jobs", summary="同步任务列表")
async def list_sync_jobs(
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, alias="pageSize", description="每页条数"),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    获取同步任务日志列表。
    """
    jobs, total = await repo.get_sync_jobs_list(
        db=db,
        page=page,
        page_size=page_size,
    )

    # 转换为响应格式
    items = []
    for job in jobs:
        items.append(
            {
                "id": str(job.id),
                "sourceId": str(job.source_id),
                "channelId": str(job.channel_id),
                "jobType": job.job_type,
                "startedAt": job.started_at.isoformat() if job.started_at else None,
                "finishedAt": job.finished_at.isoformat() if job.finished_at else None,
                "status": job.status,
                "totalPages": job.total_pages,
                "checkedCount": job.checked_count,
                "newCount": job.new_count,
                "updatedCount": job.updated_count,
                "errorMessage": "法规同步任务失败" if job.error_message else None,
                "createdAt": job.created_at.isoformat() if job.created_at else None,
            }
        )

    return {
        "code": 200,
        "message": "success",
        "data": {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": (total + page_size - 1) // page_size if page_size > 0 else 0,
        },
    }


# ============ AI 分析 ============


@router.post(
    "/regulatory-documents/analyze",
    summary="受理批量 AI 分析",
    response_model=ApiResponseEnvelope[TrackerAnalysisJobAccepted],
    status_code=status.HTTP_202_ACCEPTED,
)
async def trigger_ai_analysis(
    user: RequiredUser,
    limit: int = Query(10, ge=1, le=50, description="最多分析文档数量"),
) -> ApiResponseEnvelope[TrackerAnalysisJobAccepted]:
    return ApiResponseEnvelope(
        code=status.HTTP_202_ACCEPTED, data=await submit_batch_analysis(user.id, limit),
    )


@router.get(
    "/regulatory-documents/analysis-jobs/{job_id}",
    summary="查询批量 AI 分析任务",
    response_model=ApiResponseEnvelope[TrackerAnalysisJobRead],
)
async def read_batch_analysis_job(
    job_id: uuid.UUID, user: RequiredUser,
) -> ApiResponseEnvelope[TrackerAnalysisJobRead]:
    return ApiResponseEnvelope(data=await get_analysis_job(user.id, job_id))


@router.post(
    "/regulatory-documents/backfill-summaries",
    summary="受理历史法规中文摘要回填",
    response_model=ApiResponseEnvelope[TrackerSummaryBackfillJobAccepted],
    status_code=status.HTTP_202_ACCEPTED,
)
async def trigger_summary_backfill(
    user: RequiredUser,
    limit: int = Query(200, ge=1, le=1000, description="最多回填文档数量"),
    cursor: TrackerSummaryBackfillCursor | None = None,
) -> ApiResponseEnvelope[TrackerSummaryBackfillJobAccepted]:
    """省略游标时从最新文档开始，也可传入上一任务返回的 next_cursor 继续。"""
    return ApiResponseEnvelope(
        code=status.HTTP_202_ACCEPTED,
        data=await submit_summary_backfill(user.id, limit, cursor),
    )


@router.get(
    "/regulatory-documents/backfill-summaries/{job_id}",
    summary="查询法规摘要回填任务",
    response_model=ApiResponseEnvelope[TrackerSummaryBackfillJobRead],
)
async def read_summary_backfill_job(
    job_id: uuid.UUID, user: RequiredUser,
) -> ApiResponseEnvelope[TrackerSummaryBackfillJobRead]:
    return ApiResponseEnvelope(data=await get_summary_backfill_job(user.id, job_id))


@router.post(
    "/regulatory-documents/{doc_id}/analyze",
    summary="受理单个文档 AI 分析",
    response_model=ApiResponseEnvelope[TrackerAnalysisJobAccepted],
    status_code=status.HTTP_202_ACCEPTED,
)
async def analyze_single_document(
    doc_id: uuid.UUID,
    user: RequiredUser,
    db: AsyncSession = Depends(get_db),
) -> ApiResponseEnvelope[TrackerAnalysisJobAccepted]:
    return ApiResponseEnvelope(
        code=status.HTTP_202_ACCEPTED,
        data=await submit_single_analysis(db, user.id, doc_id),
    )


@router.get(
    "/regulatory-documents/{doc_id}/analysis-jobs/{job_id}",
    summary="查询单个文档 AI 分析任务",
    response_model=ApiResponseEnvelope[TrackerAnalysisJobRead],
)
async def read_single_analysis_job(
    doc_id: uuid.UUID, job_id: uuid.UUID, user: RequiredUser,
) -> ApiResponseEnvelope[TrackerAnalysisJobRead]:
    return ApiResponseEnvelope(
        data=await get_analysis_job(user.id, job_id, document_id=doc_id),
    )


@router.get(
    "/regulatory-documents/{doc_id}",
    summary="法规文档详情",
    response_model=TrackerLedgerDetailResponse,
)
async def get_document_detail(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    获取法规台账详情。
    """
    doc = await repo.get_document_by_id(db, doc_id)
    if not doc:
        return {
            "code": 404,
            "message": "文档不存在",
            "data": None,
        }

    return TrackerLedgerDetailResponse(
        code=200,
        message="success",
        data=_build_tracker_ledger_detail(doc),
    )
