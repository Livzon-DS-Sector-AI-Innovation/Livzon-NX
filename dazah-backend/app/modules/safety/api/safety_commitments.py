"""Safety API — 安全承诺日报与信息卡端点（应急〔2018〕74号 承诺公告制度）。"""

from __future__ import annotations

from datetime import date as date_type
from datetime import timedelta, timezone
from typing import Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import CurrentUser, get_current_user
from app.core.exceptions import NotFoundException
from app.modules.safety.models import SafetyCommitmentReport
from app.modules.safety.schemas.safety_commitment import (
    RiskAssessmentResponse,
    SafetyCommitmentCardCreateRequest,
    SafetyCommitmentCardItem,
    SafetyCommitmentCardListResponse,
    SafetyCommitmentCardUpdateRequest,
    SafetyCommitmentPublishRequest,
    SafetyCommitmentReportItem,
    SafetyCommitmentReportResponse,
    SafetyCommitmentUpdateRequest,
)
from app.modules.safety.service import safety_commitment as commitment_service
from app.modules.safety.service import safety_commitment_risk
from app.shared.schemas import ApiResponseEnvelope

_CN_TZ = timezone(timedelta(hours=8))

safety_commitments_router = APIRouter()


def _current_user_id(current_user: CurrentUser) -> UUID | None:
    return getattr(current_user, "id", None)


@safety_commitments_router.get(
    "/safety-commitments/today",
    response_model=ApiResponseEnvelope[SafetyCommitmentReportResponse],
    summary="取当日安全承诺日报（不存在则惰性初始化并自动 AI 研判）",
)
async def get_today_commitment(
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[SafetyCommitmentReportResponse]:
    # 日报按北京时间自然日划分（容器为 UTC 时区，不能用 date.today()）
    report, created = await commitment_service.get_or_create_report(
        db,
        commitment_service.shanghai_today(),
        user_id=_current_user_id(current_user),
    )
    payload = SafetyCommitmentReportResponse(
        report=SafetyCommitmentReportItem(
            **commitment_service._to_item(report)
        ),
        created_today=created,
    )
    return ApiResponseEnvelope[SafetyCommitmentReportResponse](data=payload)


@safety_commitments_router.get(
    "/safety-commitments/list",
    response_model=ApiResponseEnvelope[list[SafetyCommitmentReportItem]],
    summary="安全承诺日报历史列表",
)
async def list_commitments(
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[list[SafetyCommitmentReportItem]]:
    items = await commitment_service.list_reports(db, limit=limit, offset=offset)
    payload = [SafetyCommitmentReportItem(**item) for item in items]
    return ApiResponseEnvelope[list[SafetyCommitmentReportItem]](data=payload)


@safety_commitments_router.get(
    "/safety-commitments/by-date/{report_date}",
    response_model=ApiResponseEnvelope[SafetyCommitmentReportItem],
    summary="按日期查看安全承诺日报（只读，不初始化）",
)
async def get_commitment_by_date(
    report_date: date_type,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[SafetyCommitmentReportItem]:
    item = await commitment_service.get_report_by_date(db, report_date)
    return ApiResponseEnvelope[SafetyCommitmentReportItem](
        data=SafetyCommitmentReportItem(**item)
    )


@safety_commitments_router.put(
    "/safety-commitments/{report_id}",
    response_model=ApiResponseEnvelope[SafetyCommitmentReportItem],
    summary="编辑企业状态 / 企业安全承诺正文",
)
async def update_commitment(
    report_id: UUID,
    data: SafetyCommitmentUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[SafetyCommitmentReportItem]:
    item = await commitment_service.update_report(
        db, report_id, data, user_id=_current_user_id(current_user)
    )
    return ApiResponseEnvelope[SafetyCommitmentReportItem](
        data=SafetyCommitmentReportItem(**item)
    )


@safety_commitments_router.post(
    "/safety-commitments/{report_id}/publish",
    response_model=ApiResponseEnvelope[SafetyCommitmentReportItem],
    summary="发布并推送签署（推签署卡给设置的主要负责人手写签名）",
)
async def publish_commitment(
    report_id: UUID,
    data: SafetyCommitmentPublishRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[SafetyCommitmentReportItem]:
    """平台确认并推送签署（与飞书卡片确认二选一，先到生效）。"""
    from app.core.exceptions import AppException
    from app.modules.safety.service.commitment_notify import confirm_safety

    open_id = str(getattr(current_user, "feishu_open_id", None) or "")
    if not open_id:
        raise AppException(message="当前账号未绑定飞书，无法确认")
    # 保留承诺人姓名入参（兼容旧前端），确认人取当前账号
    ok, reason = await confirm_safety(
        db,
        report_id,
        open_id,
        source="web",
        publisher_name=data.publisher_name,
    )
    if not ok:
        raise AppException(message=reason)
    report_row = await db.get(SafetyCommitmentReport, report_id)
    if report_row is None:
        raise AppException(message="安全承诺日报不存在")
    item = await commitment_service.get_report_by_date(
        db, report_row.report_date
    )
    return ApiResponseEnvelope[SafetyCommitmentReportItem](
        data=SafetyCommitmentReportItem(**item)
    )


@safety_commitments_router.get(
    "/safety-commitments/signature-image",
    summary="读取当日承诺签名图（PNG，登录态）",
)
async def get_commitment_signature_image(
    date: date_type | None = Query(default=None),
    signer: str | None = Query(default=None, description="签署人 open_id"),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Response:
    from app.modules.safety.service.commitment_signatures import (
        list_by_date,
        read_signature_image,
    )
    from app.modules.safety.service.safety_commitment import shanghai_today

    signatures = await list_by_date(db, date or shanghai_today())
    if signer:
        signatures = [s for s in signatures if s.signer_open_id == signer]
    if not signatures:
        raise NotFoundException("承诺签名")
    png = read_signature_image(signatures[0].image_key)
    if not png:
        raise NotFoundException("承诺签名图")
    return Response(content=png, media_type="image/png")


@safety_commitments_router.get(
    "/safety-commitments/signature-status",
    response_model=ApiResponseEnvelope[dict[str, Any]],
    summary="当日签署进度（签署人名单 + 各自签署状态）",
)
async def get_commitment_signature_status(
    date: date_type | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[dict[str, Any]]:
    from app.modules.safety.service.commitment_signatures import (
        signature_status,
    )
    from app.modules.safety.service.safety_commitment import shanghai_today

    status = await signature_status(db, date or shanghai_today())
    return ApiResponseEnvelope[dict[str, Any]](data=status)


@safety_commitments_router.get(
    "/safety-commitments/{report_id}/download",
    summary="下载企业安全承诺公告（含企业状态与签名图）",
)
async def download_commitment(
    report_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> Response:
    from app.modules.safety.service.commitment_signatures import (
        list_by_date,
        read_signature_image,
    )

    report = await db.get(SafetyCommitmentReport, report_id)
    if report is None or report.is_deleted:
        raise NotFoundException("安全承诺日报")
    signatures = await list_by_date(db, report.report_date)
    from app.modules.safety.service.commitment_notify import (
        get_commitment_settings,
    )
    from app.modules.safety.service.commitment_signatures import (
        resolve_signers,
    )

    # 主要负责人（承诺人）的手写签名插入正文落款
    signers = resolve_signers(await get_commitment_settings(db))
    signers_label = " / ".join(
        f"{s['role']} {s['name']}".strip() for s in signers
    )
    main_signer = next(
        (
            s
            for s in signers
            if "主要负责人" in s["role"]
        ),
        signers[0] if signers else None,
    )
    main_signature_png: bytes | None = None
    if main_signer is not None:
        main_row = next(
            (
                row
                for row in signatures
                if row.signer_open_id == main_signer["open_id"]
            ),
            None,
        )
        if main_row is not None:
            main_signature_png = read_signature_image(main_row.image_key)
    pdf_bytes = await _render_commitment_pdf(
        report, main_signature_png, signers_label
    )
    filename = f"企业安全承诺公告_{report.report_date.isoformat()}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                "attachment; filename*=UTF-8''"
                + quote(filename)
            )
        },
    )


def _commitment_pdf_html(
    report: SafetyCommitmentReport,
    main_signature_png: bytes | None,
    signers_label: str = "",
) -> str:
    """承诺公告 A4 横板 HTML：照抄风险预警平台公告样式。

    上半「生产企业状态」：装置/试生产期 + 特殊作业（仅用车间填报
    汇总里实际存在的字段：一级/二级动火、高处、受限空间）+ 承包商
    作业 + 右侧风险等级框；下半「企业承诺」：正文（占位替换后）+
    主要负责人手写签名 + 时间戳。数据一律取自车间填报汇总，不关联
    其他台账。
    """
    import base64

    from app.modules.safety.service.commitment_card_forms import (
        render_commitment_text,
    )

    es = report.enterprise_status or {}
    sw = es.get("special_work") or {}
    trial = es.get("trial_production_count", 0)

    status_rows: list[tuple[str, str]] = [
        ("生产装置总数", f"{es.get('workshop_total', 0)}套"),
        ("正在运行装置套数", f"{es.get('workshop_running', 0)}套"),
        ("已停产装置套数", f"{es.get('workshop_stopped', 0)}套"),
        ("正在开车装置套数", f"{es.get('startup_count', 0)}套"),
        ("正在停车装置套数", f"{es.get('shutdown_count', 0)}套"),
        ("企业是否处于试生产期", "是" if trial else "否"),
        ("一级动火作业", f"{sw.get('hot_work_level1', 0)}处"),
        ("二级动火作业", f"{sw.get('hot_work_level2', 0)}处"),
        ("高处作业", f"{sw.get('height_work', 0)}处"),
        ("进入受限空间作业", f"{sw.get('confined_space', 0)}处"),
        (
            "是否有承包商作业",
            "是" if es.get("contractor_work") else "否",
        ),
    ]
    items_html = "".join(
        f'<div class="st-item"><span class="st-label">{label}：</span>'
        f'<span class="st-value">{value}</span></div>'
        for label, value in status_rows
    )
    risk = report.risk_assessment or {}
    risk_level = str(risk.get("risk_level") or "").strip() or "未研判"
    risk_box = (
        '<div class="risk-box"><div class="risk-caption">风险等级</div>'
        f'<div class="risk-level">{risk_level}</div></div>'
    )

    body = (
        render_commitment_text(
            (report.commitment_text or "").strip(),
            report.publisher_name,
            report.report_date,
        )
        or ""
    ).replace("<", "&lt;")
    body_lines = [
        line
        for line in body.splitlines()
        if not line.strip().startswith(("承诺人（主要负责人）", "承诺日期"))
    ]
    body_text = "\n".join(body_lines).strip()
    publisher_name = (report.publisher_name or "").strip()
    status_label = "已签署" if main_signature_png else "待签署"
    published = ""
    if report.published_at:
        published = (
            f'<div class="meta">发布时间：'
            f"{report.published_at.astimezone(_CN_TZ).strftime('%Y-%m-%d %H:%M:%S')}"
            f" · 状态：{status_label}</div>"
        )
    stamp = ""
    if report.published_at:
        stamp = (
            '<div class="commit-line right">'
            f"{report.published_at.astimezone(_CN_TZ).strftime('%Y-%m-%d %H:%M:%S')}"
            "</div>"
        )
    sign_img = ""
    if main_signature_png:
        b64 = base64.b64encode(main_signature_png).decode("ascii")
        sign_img = (
            '<div class="sig-inline">'
            f'<img src="data:image/png;base64,{b64}" alt="signature"/>'
            "</div>"
        )
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<style>
@page {{ size: A4 landscape; margin: 10mm 12mm; }}
body {{ font-family: "Noto Sans SC", "SimSun", sans-serif; font-size: 11px;
       color: #111; }}
h1 {{ text-align: center; font-size: 20px; margin: 2px 0 4px; letter-spacing: 2px; }}
.meta {{ text-align: center; color: #666; font-size: 10px; margin-bottom: 6px; }}
.section-title {{ text-align: center; font-weight: bold; font-size: 15px;
                 margin: 10px 0 8px; border-bottom: 1px solid #999;
                 padding-bottom: 4px; }}
.status-wrap {{ display: flex; gap: 8mm; align-items: stretch; }}
.status-grid {{ flex: 1; display: grid; grid-template-columns: repeat(3, 1fr);
               gap: 8px 12px; align-content: start; }}
.st-item {{ font-size: 12px; line-height: 1.6; }}
.st-label {{ color: #333; }}
.st-value {{ font-weight: bold; }}
.risk-box {{ width: 46mm; border: 1.5px solid #444; display: flex;
            flex-direction: column; justify-content: center; align-items: center;
            padding: 10mm 4mm; }}
.risk-caption {{ font-size: 10px; color: #555; margin-bottom: 3mm; }}
.risk-level {{ font-size: 26px; font-weight: bold; letter-spacing: 2px; }}
.body-text {{ white-space: pre-wrap; line-height: 2; margin: 10px 0;
             font-size: 12px; }}
.commit-line {{ font-size: 12px; line-height: 1.9; }}
.right {{ text-align: right; }}
.sig-inline {{ text-align: right; margin: 2px 0 2px; }}
.sig-inline img {{ height: 20mm; }}
</style></head><body>
<h1>企业安全承诺公告</h1>
<div class="meta">承诺日期：{report.report_date.isoformat()}</div>
{published}
<div class="section-title">生产企业状态</div>
<div class="status-wrap">
  <div class="status-grid">{items_html}</div>
  {risk_box}
</div>
<div class="section-title">企业承诺</div>
<div class="body-text">{body_text}</div>
<div class="commit-line right">主要负责人：{publisher_name or '—'}</div>
{sign_img}
{stamp}
</body></html>"""


@safety_commitments_router.post(
    "/safety-commitments/{report_id}/risk-assessment",
    response_model=ApiResponseEnvelope[RiskAssessmentResponse],
    summary="（重新）生成当日 AI 风险研判",
)
async def regenerate_risk_assessment(
    report_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[RiskAssessmentResponse]:
    report = await db.get(SafetyCommitmentReport, report_id)
    if report is None or report.is_deleted:
        raise NotFoundException("安全承诺日报")
    updated, reason = await safety_commitment_risk.generate_risk_assessment(
        db, report
    )
    if updated is None:
        payload = RiskAssessmentResponse(success=False, message=reason or "")
        return ApiResponseEnvelope[RiskAssessmentResponse](data=payload)
    await db.commit()
    # updated_at 为服务端 onupdate 表达式，UPDATE 后属性过期；异步会话
    # 不能懒加载，序列化前显式刷新
    await db.refresh(report)
    payload = RiskAssessmentResponse(
        success=True,
        report=SafetyCommitmentReportItem(
            **commitment_service._to_item(report)
        ),
    )
    return ApiResponseEnvelope[RiskAssessmentResponse](data=payload)


# ==================== 滚动信息卡 ====================


@safety_commitments_router.get(
    "/safety-commitment-cards",
    response_model=ApiResponseEnvelope[SafetyCommitmentCardListResponse],
    summary="滚动信息卡列表（安全承诺信息 / 重大危险源信息）",
)
async def list_commitment_cards(
    card_type: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[SafetyCommitmentCardListResponse]:
    cards = await commitment_service.list_cards(db, card_type=card_type)
    payload = SafetyCommitmentCardListResponse(
        cards=[
            SafetyCommitmentCardItem(**commitment_service._card_to_item(card))
            for card in cards
        ]
    )
    return ApiResponseEnvelope[SafetyCommitmentCardListResponse](data=payload)


@safety_commitments_router.post(
    "/safety-commitment-cards",
    response_model=ApiResponseEnvelope[SafetyCommitmentCardItem],
    summary="新增滚动信息卡",
)
async def create_commitment_card(
    data: SafetyCommitmentCardCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[SafetyCommitmentCardItem]:
    item = await commitment_service.create_card(
        db, data, user_id=_current_user_id(current_user)
    )
    return ApiResponseEnvelope[SafetyCommitmentCardItem](
        data=SafetyCommitmentCardItem(**item)
    )


@safety_commitments_router.put(
    "/safety-commitment-cards/{card_id}",
    response_model=ApiResponseEnvelope[SafetyCommitmentCardItem],
    summary="编辑滚动信息卡",
)
async def update_commitment_card(
    card_id: UUID,
    data: SafetyCommitmentCardUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[SafetyCommitmentCardItem]:
    item = await commitment_service.update_card(db, card_id, data)
    return ApiResponseEnvelope[SafetyCommitmentCardItem](
        data=SafetyCommitmentCardItem(**item)
    )


@safety_commitments_router.delete(
    "/safety-commitment-cards/{card_id}",
    response_model=ApiResponseEnvelope[None],
    summary="删除滚动信息卡（软删除）",
)
async def delete_commitment_card(
    card_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: CurrentUser | None = Depends(get_current_user),
) -> ApiResponseEnvelope[None]:
    await commitment_service.delete_card(db, card_id)
    return ApiResponseEnvelope[None](data=None)


async def _render_commitment_pdf(
    report: SafetyCommitmentReport,
    main_signature_png: bytes | None,
    signers_label: str = "",
) -> bytes | None:
    """承诺公告 PDF（playwright chromium 渲染，容器内含 CJK 字体）。"""
    from playwright.async_api import async_playwright

    html = _commitment_pdf_html(
        report, main_signature_png, signers_label
    )
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            context = await browser.new_context(locale="zh-CN")
            page = await context.new_page()
            await page.set_content(html, wait_until="load")
            return await page.pdf(format="A4", print_background=True)
        finally:
            await browser.close()
