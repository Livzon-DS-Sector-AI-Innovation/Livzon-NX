"""安全承诺飞书推送：车间填报卡、汇总通知安全部与签署卡。

流程：推送时间到 → 各车间填报人收「企业状态填报卡」（一人多车间合并
一条）→ 全部填齐自动汇总 → 到汇总时间推安全部 2 条消息（各车间内容
汇总 + 预填聚合值的可编辑表单卡）→ 安全部在卡内修改提交，提交即确认
（平台页面确认先到则失效）→ 主要负责人收签署卡手写签名，签完公告生效
（技术/操作负责人只在公告里公示，不推送、不签名）。
飞书未配置或推送失败只记日志，不影响业务事务；推送目标与
开关来自 safety.feishu_app_settings（commitment_* 字段）。
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.safety.feishu.notification import send_raw_card
from app.modules.safety.models import SafetyFeishuAppSettings
from app.modules.safety.service.commitment_card_forms import (
    build_reminder_card,
    build_signature_card,
)
from app.modules.safety.service.commitment_signatures import (
    build_sign_url,
    create_sign_token,
    latest_signature,
)

CN_TZ = timezone(timedelta(hours=8))

logger = logging.getLogger(__name__)

# 与前端页面路由保持一致（74号文：每天上午10时前更新公告）
COMMITMENT_PAGE_PATH = "/safety/safety-commitment"


async def get_commitment_settings(
    db: AsyncSession,
) -> SafetyFeishuAppSettings | None:
    result = await db.execute(
        select(SafetyFeishuAppSettings)
        .where(SafetyFeishuAppSettings.is_deleted.is_(False))
        .order_by(SafetyFeishuAppSettings.updated_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


def public_base_url() -> str:
    """网页端链接的对外基础地址（与作业票免登链接同一口径）。"""
    from app.core.config import get_settings

    settings = get_settings()
    return (settings.FRONTEND_URL or settings.BACKEND_PUBLIC_URL).rstrip("/")


def _page_url() -> str:
    return f"{public_base_url()}{COMMITMENT_PAGE_PATH}"


async def push_workshop_cards(
    db: AsyncSession, report_date: str
) -> tuple[int, int, list[str]]:
    """按「人」去重推送车间填报卡：一人多车间合并为一条消息。

    返回（成功数, 失败数, 未配置填报人的车间名单）。
    """
    from app.modules.safety.service.commitment_card_forms import (
        build_multi_ws_reminder_card,
    )
    from app.modules.safety.service.commitment_workshops import (
        list_configs,
        list_fills,
    )

    configs = await list_configs(db, ensure=True, enabled_only=True)
    fills = {row.workshop_name for row in await list_fills(db, report_date)}
    missing = [c.workshop_name for c in configs if not c.reporter_open_id]

    by_person: dict[str, list[dict[str, Any]]] = {}
    names: dict[str, str] = {}
    for cfg in configs:
        oid = str(cfg.reporter_open_id or "")
        if not oid:
            continue
        by_person.setdefault(oid, []).append(
            {"workshop": cfg.workshop_name, "filled": cfg.workshop_name in fills}
        )
        names[oid] = cfg.reporter_name or ""

    sent = failed = 0
    for oid, entries in by_person.items():
        card = build_multi_ws_reminder_card(
            report_date, names.get(oid, ""), entries
        )
        if await send_raw_card(oid, card):
            sent += 1
        else:
            failed += 1
    logger.info(
        "车间填报卡推送: date=%s 人=%s 成功=%s 失败=%s 未配填报人车间=%s",
        report_date, len(by_person), sent, failed, len(missing),
    )
    return sent, failed, missing


async def push_remind_cards(
    db: AsyncSession, report_date: str
) -> tuple[int, int]:
    """催办：只给仍有未填车间的人发，一人一条（合并其未填车间）。"""
    from app.modules.safety.service.commitment_card_forms import (
        build_multi_ws_reminder_card,
    )
    from app.modules.safety.service.commitment_workshops import (
        list_configs,
        list_fills,
    )

    configs = await list_configs(db, ensure=True, enabled_only=True)
    fills = {row.workshop_name for row in await list_fills(db, report_date)}
    by_person: dict[str, list[dict[str, Any]]] = {}
    names: dict[str, str] = {}
    for cfg in configs:
        oid = str(cfg.reporter_open_id or "")
        if not oid or cfg.workshop_name in fills:
            continue
        by_person.setdefault(oid, []).append(
            {"workshop": cfg.workshop_name, "filled": False}
        )
        names[oid] = cfg.reporter_name or ""

    sent = failed = 0
    for oid, entries in by_person.items():
        card = build_multi_ws_reminder_card(
            report_date, names.get(oid, ""), entries, kind="remind"
        )
        if await send_raw_card(oid, card):
            sent += 1
        else:
            failed += 1
    logger.info(
        "车间填报催办: date=%s 人=%s 成功=%s 失败=%s",
        report_date, len(by_person), sent, failed,
    )
    return sent, failed


async def push_summary_to_safety(
    db: AsyncSession, item: dict[str, Any]
) -> tuple[int, int]:
    """到汇总推送时间后，推 2 条消息给安全部人员（按人去重）：

    ① 各车间填报内容汇总（逐车间当天提交的数据）；
    ② 与车间填报卡同结构的可编辑分步表单（预填全厂聚合值，
    安全部直接在卡内修改提交；提交即确认并推送主要负责人签署卡）。
    """
    from app.modules.safety.feishu.commitment_chat_handler import (
        start_safety_form_card,
    )
    from app.modules.safety.service.commitment_card_forms import (
        build_workshop_fills_summary_card,
    )

    settings = await get_commitment_settings(db)
    if settings is None:
        return 0, 0
    user_ids: list[str] = []
    for uid in settings.commitment_safety_user_ids or []:
        text = str(uid or "").strip()
        if text and text not in user_ids:
            user_ids.append(text)
    if not user_ids:
        logger.info("安全部人员未配置（commitment_safety_user_ids 为空），跳过汇总推送")
        return 0, 0
    report_date = str(item.get("report_date") or "")
    card_fills = build_workshop_fills_summary_card(
        report_date, item.get("workshop_summary") or []
    )
    sent = failed = 0
    for oid in user_ids:
        if await send_raw_card(oid, card_fills):
            sent += 1
        else:
            failed += 1
        try:
            card_form = await start_safety_form_card(
                db, oid, report_date, item.get("enterprise_status") or {}
            )
            if await send_raw_card(oid, card_form):
                sent += 1
            else:
                failed += 1
        except Exception:
            failed += 1
            logger.exception(
                "安全部汇总表单卡推送失败: date=%s open_id=%s", report_date, oid
            )
    logger.info(
        "汇总推送安全部: date=%s 人=%s 卡=%s 成功=%s 失败=%s",
        item.get("report_date"), len(user_ids), 2, sent, failed,
    )
    return sent, failed


async def push_announcement_if_effective(
    db: AsyncSession, report_date: str
) -> bool:
    """主要负责人签完（公告生效）后，向公告接收人推当日生效公告卡。

    每人一条 DM；当天只推一次（Redis 防重），未配置接收人时不推。
    返回是否实际触发推送。
    """
    from app.core.redis import cache_get, cache_set
    from app.modules.safety.service.commitment_card_forms import (
        build_announcement_effective_card,
        render_commitment_text,
    )
    from app.modules.safety.service.commitment_signatures import (
        signature_status,
    )
    from app.modules.safety.service.safety_commitment import (
        get_report_by_date,
    )

    key = f"commitment_announce_pushed:{report_date}"
    if await cache_get(key):
        return False
    status = await signature_status(db, report_date)
    if not status.get("all_signed"):
        return False
    settings = await get_commitment_settings(db)
    if settings is None:
        return False
    user_ids: list[str] = []
    for uid in settings.commitment_announce_user_ids or []:
        text = str(uid or "").strip()
        if text and text not in user_ids:
            user_ids.append(text)
    if not user_ids:
        logger.info(
            "承诺公告接收人未配置（commitment_announce_user_ids 为空），"
            "跳过公告生效推送"
        )
        return False
    item = await get_report_by_date(db, report_date)
    # 公告卡只放承诺正文（公告模板占位替换后的真值：包保责任人姓名/电话、
    # 在岗与承包商人数），不放企业状态统计与 AI 研判
    card = build_announcement_effective_card(
        report_date,
        str(
            item.get("commitment_text_rendered")
            or render_commitment_text(
                item.get("commitment_text"),
                item.get("publisher_name"),
                report_date,
            )
            or ""
        ),
        int(status.get("signed_count") or 0),
        int(status.get("total") or 0),
    )
    sent = failed = 0
    for oid in user_ids:
        if await send_raw_card(oid, card):
            sent += 1
        else:
            failed += 1
    await cache_set(key, "1", ex=2 * 60 * 60)
    logger.info(
        "承诺公告生效推送: date=%s 人=%s 成功=%s 失败=%s",
        report_date, len(user_ids), sent, failed,
    )
    return sent > 0


async def confirm_safety(
    db: AsyncSession,
    report_id: Any,
    open_id: str,
    source: str,
    *,
    publisher_name: str = "",
) -> tuple[bool, str]:
    """安全部确认（飞书卡片/平台二选一，先到生效，后者失效）。

    平台确认携带的承诺人（主要负责人）姓名优先于日报已有值；
    确认即发布并推送主要负责人签署卡；已确认时返回失败与原因。
    """
    from datetime import UTC
    from datetime import datetime as dt

    from app.modules.safety.models import SafetyCommitmentReport
    from app.platform.identity.models import User

    report = await db.get(SafetyCommitmentReport, report_id)
    if report is None or report.is_deleted:
        return False, "安全承诺日报不存在"
    if report.safety_confirmed_at:
        label = {"feishu": "飞书卡片", "web": "平台"}.get(
            str(report.safety_confirm_source or ""), "其他方式"
        )
        return False, f"已由{label}确认，无需重复操作"
    user_row = (
        await db.execute(select(User).where(User.feishu_open_id == open_id))
    ).scalar_one_or_none()
    name = str(getattr(user_row, "name", "") or "") or "安全部"
    report.safety_confirmed_at = dt.now(UTC)
    report.safety_confirmed_by = open_id
    report.safety_confirm_source = source
    report.status = "published"
    report.publisher_name = (
        publisher_name.strip() or report.publisher_name or name
    )
    report.published_at = report.published_at or dt.now(UTC)
    from app.platform.audit.service import record_audit_log

    try:
        await record_audit_log(
            db,
            action="confirm",
            user_id=getattr(user_row, "id", None),
            resource_type="safety_commitment_report",
            resource_id=report.id,
            new_value={
                "source": source,
                "publisher_name": report.publisher_name,
            },
        )
    except Exception:
        logger.exception("安全承诺确认审计记录失败")
    await db.commit()
    await db.refresh(report)
    from app.modules.safety.service.safety_commitment import to_item

    # 条目带展示用承诺正文（占位已替换），签署卡据此放公告全文
    await push_signature_cards(db, await to_item(db, report))
    return True, ""


async def push_signature_cards(
    db: AsyncSession, item: dict[str, Any]
) -> tuple[int, int, int]:
    """发布后向主要负责人推一张签名卡（配置谁推谁）。

    技术负责人、操作负责人只在公告里公示，不推签署卡、不签名。
    返回（成功数, 失败数, 未配置 open_id 的签署人数）：
    手写签名（免登板）或复用自己的上次签名；签完公告才生效。
    """
    from app.modules.safety.service.commitment_card_forms import (
        build_announcement_markdown,
        render_commitment_text,
    )
    from app.modules.safety.service.commitment_signatures import (
        resolve_commitment_persons,
        resolve_signing_signers,
    )
    from app.platform.identity.models import User

    settings = await get_commitment_settings(db)
    signers = resolve_signing_signers(settings)
    if not signers:
        logger.info(
            "安全承诺签署人未配置（commitment_signers 为空），跳过签署推送"
        )
        return 0, 0, 0
    from app.modules.safety.service.commitment_signatures import (
        get_by_date_and_signer,
    )

    report_date = str(item.get("report_date") or "")
    # 签署卡放承诺公告全文（生产企业状态 20 项 + 企业承诺）；承诺正文优先用
    # 后端已渲染结果，缺省时按包保三责任人配置与安全部填报人数现场替换占位
    paragraph = str(item.get("commitment_text_rendered") or "").strip()
    if not paragraph:
        paragraph = str(
            render_commitment_text(
                item.get("commitment_text"),
                item.get("publisher_name"),
                report_date,
                persons=await resolve_commitment_persons(db),
                status=item.get("enterprise_status") or {},
            )
            or ""
        ).strip()
    summary = build_announcement_markdown(item, paragraph=paragraph)
    sent = failed = unconfigured = 0
    for signer in signers:
        open_id = signer["open_id"]
        result = await db.execute(
            select(User).where(User.feishu_open_id == open_id)
        )
        user = result.scalar_one_or_none()
        name = (
            str(getattr(user, "name", "") or "") or signer["name"]
            or signer["role"]
        )
        if not signer.get("name"):
            signer["name"] = name
        token = create_sign_token(
            report_id=str(item.get("id") or ""),
            report_date=report_date,
            open_id=open_id,
            signer_name=name,
        )
        sign_url = build_sign_url(token)
        existing = await get_by_date_and_signer(db, report_date, open_id)
        reuse_available = existing is not None or bool(
            await latest_signature(db, signer_open_id=open_id)
        )
        card = build_signature_card(
            report_date,
            f"{signer['role']} {name}",
            summary,
            sign_url,
            reuse_available,
        )
        message_id = await send_raw_card(open_id, card)
        if message_id:
            sent += 1
        else:
            failed += 1
    logger.info(
        "安全承诺签署卡推送: date=%s 成功=%s 失败=%s",
        report_date, sent, failed,
    )
    _ = unconfigured
    return sent, failed, 0


async def send_test_workshop_card(db: AsyncSession, open_id: str, ws_name: str) -> bool:
    """设置页「测试发送」：向指定飞书账号推一张车间填报提醒卡样例。"""
    report_date = datetime.now(UTC).astimezone(CN_TZ).date().isoformat()
    from app.modules.safety.service.commitment_card_forms import (
        MODULE_WORKSHOP,
    )

    card = build_reminder_card(
        report_date,
        "这是一条测试消息：用于验证车间填报推送通道是否可用。",
        _page_url(),
        module=MODULE_WORKSHOP,
        ws_name=ws_name,
    )
    message_id = await send_raw_card(open_id, card)
    return bool(message_id)
