"""安全 API — 妙搭作业票只读台账端点。

原 8 大作业票引擎已下线（发起/审批/签字/交底/气体全部由飞书妙搭承接）。
本文件只提供只读能力：
- 列表 / 统计：读本地镜像（每分钟同步）
- 详情：镜像 + 按需拉妙搭详情（含手写签名图，60 秒缓存）
- PDF：代理妙搭服务端生成的票面 PDF
- 手动同步：运维与验证用
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any
from urllib.parse import quote
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user
from app.core.exceptions import AppException
from app.modules.safety.models import MiaoWorkPermit
from app.modules.safety.schemas.work_permit import (
    MiaoPermitDetailResponse,
    MiaoPermitItem,
    MiaoPermitListResponse,
    MiaoPermitStatsResponse,
    MiaoPermitStepItem,
    MiaoSyncResult,
)
from app.modules.safety.service.miao_permit_sync import (
    fetch_miao_detail,
    load_miao_config,
    sync_miao_permits,
)
from app.shared.schemas import ApiResponseEnvelope

miao_permits_router = APIRouter()

BJ = ZoneInfo("Asia/Shanghai")

# 台账状态筛选全集（无 active：妙搭用 signing=待签字/pending=审批中）
_PERMIT_STATUSES = (
    "draft",
    "signing",
    "pending",
    "approved",
    "rejected",
    "completed",
    "cancelled",
)


def _parse_dt(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _to_steps(raw: Any) -> list[MiaoPermitStepItem]:
    steps: list[MiaoPermitStepItem] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        steps.append(
            MiaoPermitStepItem(
                id=str(item.get("id") or "") or None,
                step_order=int(item.get("stepOrder") or 0),
                step_name=str(item.get("stepName") or ""),
                approver_id=str(item.get("approverId") or "") or None,
                approver_name=item.get("approverName") or None,
                sign_mode=item.get("signMode") or None,
                status=str(item.get("status") or "pending"),
                status_label=item.get("statusLabel") or None,
                comment=item.get("comment") or None,
                signed_at=_parse_dt(item.get("signedAt")),
                signature_url=item.get("signatureUrl") or None,
            )
        )
    return steps


def _to_item(row: MiaoWorkPermit) -> MiaoPermitItem:
    return MiaoPermitItem(
        id=row.id,
        permit_no=row.permit_no,
        permit_type=row.permit_type,
        permit_type_label=row.permit_type_label,
        status=row.status,
        status_label=row.status_label,
        applicant_unit=row.applicant_unit,
        work_unit=row.work_unit,
        content=row.content,
        location=row.location,
        planned_start=row.planned_start,
        planned_end=row.planned_end,
        created_at_miao=row.created_at_miao,
        created_by_miao=row.created_by_miao,
        applicant_name=row.applicant_name,
        current_step=row.current_step,
        steps=_to_steps(row.steps),
    )


def _to_detail(
    row: MiaoWorkPermit, payload: dict[str, Any] | None
) -> MiaoPermitDetailResponse:
    data = payload or {}
    steps_raw = data.get("steps")
    base = _to_item(row)
    base_fields = base.model_dump()
    base_fields.pop("steps", None)
    measure_signs: list[dict[str, Any]] = []
    for item in data.get("measureSigns") or []:
        if not isinstance(item, dict):
            continue
        measure_signs.append(
            {
                "id": item.get("id"),
                "section_key": item.get("sectionKey"),
                "item_index": item.get("itemIndex"),
                "field_key": item.get("fieldKey"),
                "label": item.get("label"),
                "measure_text": item.get("measureText"),
                "signer_kind": item.get("signerKind"),
                "signer_name": item.get("signerName"),
                "cert_type": item.get("certType"),
                "cert_no": item.get("certNo"),
                "status": item.get("status"),
                "signed_at": _parse_dt(item.get("signedAt")),
                "signature_url": item.get("signatureUrl"),
            }
        )
    return MiaoPermitDetailResponse(
        **base_fields,
        steps=_to_steps(steps_raw) if steps_raw is not None else base.steps,
        guardian_id=(str(data.get("guardianId") or "") or None),
        guardian_name=data.get("guardianName") or None,
        form_data={
            str(k): str(v)
            for k, v in (data.get("formData") or {}).items()
            if v is not None
        },
        risk_selected=[
            int(x) for x in (data.get("riskSelected") or []) if isinstance(x, int)
        ],
        measures={
            str(k): [int(x) for x in (v or []) if isinstance(x, int)]
            for k, v in (data.get("measures") or {}).items()
        },
        gas_records=[
            item for item in (data.get("gasRecords") or []) if isinstance(item, dict)
        ],
        measure_signs=measure_signs,
        logs=[item for item in (data.get("logs") or []) if isinstance(item, dict)],
        rendered=(
            data["rendered"]
            if isinstance(data.get("rendered"), dict)
            else {}
        ),
        detail_fetched_at=row.detail_fetched_at,
    )


@miao_permits_router.get(
    "/work-permits",
    response_model=ApiResponseEnvelope[MiaoPermitListResponse],
    summary="作业票台账列表（妙搭镜像）",
)
async def list_work_permits(
    permit_type: str | None = Query(default=None, max_length=8),
    status: str | None = Query(default=None, max_length=16),
    keyword: str | None = Query(default=None, max_length=100),
    created_from: date | None = Query(default=None),
    created_to: date | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[MiaoPermitListResponse]:
    if current_user is None:
        raise AppException(status_code=401, message="请先登录")
    conditions: list[ColumnElement[bool]] = [MiaoWorkPermit.is_deleted.is_(False)]
    if permit_type:
        conditions.append(MiaoWorkPermit.permit_type == permit_type.strip().upper())
    if status:
        normalized = status.strip().lower()
        if normalized not in _PERMIT_STATUSES:
            raise AppException(status_code=400, message="状态参数非法")
        conditions.append(MiaoWorkPermit.status == normalized)
    if keyword and keyword.strip():
        pattern = f"%{keyword.strip()}%"
        conditions.append(
            or_(
                MiaoWorkPermit.permit_no.ilike(pattern),
                MiaoWorkPermit.content.ilike(pattern),
                MiaoWorkPermit.location.ilike(pattern),
                MiaoWorkPermit.applicant_name.ilike(pattern),
            )
        )
    if created_from is not None:
        conditions.append(
            MiaoWorkPermit.created_at_miao
            >= datetime.combine(created_from, time.min, tzinfo=BJ)
        )
    if created_to is not None:
        conditions.append(
            MiaoWorkPermit.created_at_miao
            <= datetime.combine(created_to, time.max, tzinfo=BJ)
        )
    total = (
        await db.execute(
            select(func.count()).select_from(MiaoWorkPermit).where(*conditions)
        )
    ).scalar_one()
    rows = (
        (
            await db.execute(
                select(MiaoWorkPermit)
                .where(*conditions)
                .order_by(
                    MiaoWorkPermit.created_at_miao.desc().nulls_last(),
                    MiaoWorkPermit.permit_no.desc(),
                )
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        .scalars()
        .all()
    )
    return ApiResponseEnvelope(
        data=MiaoPermitListResponse(
            items=[_to_item(row) for row in rows],
            total=int(total or 0),
            page=page,
            page_size=page_size,
        )
    )


@miao_permits_router.get(
    "/work-permits/stats",
    response_model=ApiResponseEnvelope[MiaoPermitStatsResponse],
    summary="作业票台账统计（妙搭镜像）",
)
async def get_work_permit_stats(
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[MiaoPermitStatsResponse]:
    if current_user is None:
        raise AppException(status_code=401, message="请先登录")
    status_rows = (
        await db.execute(
            select(MiaoWorkPermit.status, func.count())
            .where(MiaoWorkPermit.is_deleted.is_(False))
            .group_by(MiaoWorkPermit.status)
        )
    ).all()
    type_rows = (
        await db.execute(
            select(MiaoWorkPermit.permit_type, func.count())
            .where(MiaoWorkPermit.is_deleted.is_(False))
            .group_by(MiaoWorkPermit.permit_type)
        )
    ).all()
    by_status = {str(k): int(v) for k, v in status_rows}
    by_type = {str(k): int(v) for k, v in type_rows}
    return ApiResponseEnvelope(
        data=MiaoPermitStatsResponse(
            total=sum(by_status.values()),
            by_status=by_status,
            by_type=by_type,
        )
    )


@miao_permits_router.get(
    "/work-permits/{permit_id}",
    response_model=ApiResponseEnvelope[MiaoPermitDetailResponse],
    summary="作业票台账详情（镜像 + 妙搭详情缓存，含签名图）",
)
async def get_work_permit_detail(
    permit_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[MiaoPermitDetailResponse]:
    if current_user is None:
        raise AppException(status_code=401, message="请先登录")
    row = (
        await db.execute(
            select(MiaoWorkPermit).where(
                MiaoWorkPermit.id == permit_id,
                MiaoWorkPermit.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise AppException(status_code=404, message="作业票不存在")
    payload = await fetch_miao_detail(db, permit_id)
    await db.refresh(row)
    return ApiResponseEnvelope(data=_to_detail(row, payload))


@miao_permits_router.get(
    "/work-permits/{permit_id}/pdf",
    response_model=None,
    summary="下载妙搭作业票 PDF（代理妙搭服务端生成，含签名图）",
)
async def download_work_permit_pdf(
    permit_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Response:
    if current_user is None:
        raise AppException(status_code=401, message="请先登录")
    row = (
        await db.execute(
            select(MiaoWorkPermit).where(
                MiaoWorkPermit.id == permit_id,
                MiaoWorkPermit.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise AppException(status_code=404, message="作业票不存在")
    config = await load_miao_config(db)
    if config is None:
        raise AppException(status_code=503, message="妙搭作业票对接未配置或未启用")
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.get(
                f"{config.base_url}/openapi/permits/{permit_id}/pdf",
                headers={"Authorization": f"Bearer {config.api_key}"},
                params={"includeSignature": "true"},
            )
    except httpx.HTTPError as exc:
        raise AppException(
            status_code=503, message=f"妙搭 PDF 服务暂时不可用（{type(exc).__name__}）"
        ) from None
    if resp.status_code in (401, 403):
        raise AppException(
            status_code=503,
            message="妙搭未授权 PDF 接口（请在妙搭侧为 API Key 增加 PDF 路径白名单）",
        )
    if resp.status_code == 404:
        raise AppException(status_code=404, message="妙搭侧作业票不存在")
    if resp.status_code != 200 or not resp.content.startswith(b"%PDF-"):
        raise AppException(status_code=502, message="妙搭 PDF 返回异常")
    filename = quote(f"{row.permit_no}.pdf")
    return Response(
        content=resp.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}"
        },
    )


@miao_permits_router.post(
    "/work-permits/mirror-sync",
    response_model=ApiResponseEnvelope[MiaoSyncResult],
    summary="手动触发妙搭作业票镜像同步",
)
async def trigger_mirror_sync(
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[MiaoSyncResult]:
    if current_user is None:
        raise AppException(status_code=401, message="请先登录")
    result = await sync_miao_permits(db)
    return ApiResponseEnvelope(data=MiaoSyncResult(**result))


__all__ = ["miao_permits_router"]
