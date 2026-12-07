"""证件到期提醒的推送服务。

原作业票气体复检催办已随作业票引擎迁移妙搭而下线；本文件只保留
特种作业证件到期提醒：刷新证件状态后按里程碑天数（默认 30/15/7，
0=已过期）推送，同一证件同一节点只推一次
（special_work_certificate_reminder_log）。
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.safety.models import (
    SafetyFeishuAppSettings,
    SpecialWorkCertificate,
    SpecialWorkCertificateReminderLog,
)
from app.modules.safety.service.work_certificate import (
    certificates_due_for_expiry,
    refresh_expired_statuses,
)

logger = logging.getLogger(__name__)


async def _load_notify_settings(
    session: AsyncSession,
) -> SafetyFeishuAppSettings | None:
    result = await session.execute(
        select(SafetyFeishuAppSettings)
        .where(SafetyFeishuAppSettings.is_deleted.is_(False))
        .order_by(SafetyFeishuAppSettings.updated_at.desc())
        .limit(1)
    )
    settings_row: SafetyFeishuAppSettings | None = result.scalar_one_or_none()
    return settings_row


async def send_certificate_expiry_notifications(
    session: AsyncSession,
) -> tuple[int, list[str]]:
    """推送证件到期提醒；同一证件同一节点只推一次。"""
    from app.modules.safety.feishu.notification import (
        send_group_card,
        send_user_card,
    )

    settings_row = await _load_notify_settings(session)
    if settings_row is None or not settings_row.cert_expiry_notify_enabled:
        return 0, []

    await refresh_expired_statuses(session)
    milestones_raw = list(settings_row.cert_expiry_notify_milestones or [])
    milestones = [int(m) for m in milestones_raw if m >= 0] or [30, 15, 7]
    chat_ids = [str(c) for c in (settings_row.cert_expiry_notify_chat_ids or [])]
    user_ids = [str(u) for u in (settings_row.cert_expiry_notify_user_ids or [])]
    if not chat_ids and not user_ids:
        return 0, ["未配置提醒目标（chat_ids/user_ids 均为空）"]

    due_items = await certificates_due_for_expiry(session, milestones)
    sent = 0
    errors: list[str] = []
    for item in due_items:
        cert: SpecialWorkCertificate = item["certificate"]
        milestone: int = item["milestone_days"]
        exists = await session.execute(
            select(SpecialWorkCertificateReminderLog.id).where(
                SpecialWorkCertificateReminderLog.certificate_id == cert.id,
                SpecialWorkCertificateReminderLog.milestone_days == milestone,
                SpecialWorkCertificateReminderLog.is_deleted.is_(False),
            )
        )
        if exists.scalar_one_or_none():
            continue

        label = "已过期" if milestone == 0 else f"将于 {milestone} 天后到期"
        content = (
            f"**{cert.person_name}** 的"
            f"{cert.certificate_no or '证件'}{label}"
            f"（有效期至 {cert.expiry_date}），请及时安排复审换证。"
        )
        all_ok = True
        try:
            for chat_id in chat_ids:
                message_id = await send_group_card(
                    chat_id,
                    f"【证件到期提醒】{cert.person_name}",
                    content,
                    header_template="orange",
                )
                all_ok = all_ok and message_id is not None
            for open_id in user_ids:
                delivered = await send_user_card(
                    open_id,
                    f"【证件到期提醒】{cert.person_name}",
                    content,
                )
                all_ok = all_ok and delivered
        except Exception as exc:  # noqa: BLE001 — 单证失败不阻断
            logger.warning(
                "证件到期提醒发送失败: cert=%s", cert.id, exc_info=True
            )
            errors.append(f"{cert.person_name}: {exc}")
            continue
        if all_ok:
            session.add(
                SpecialWorkCertificateReminderLog(
                    certificate_id=cert.id,
                    milestone_days=milestone,
                )
            )
            await session.flush()
            sent += 1
    await session.commit()
    logger.info(
        "证件到期提醒推送完成: 候选=%s 成功=%s 错误=%s",
        len(due_items),
        sent,
        errors or "无",
    )
    return sent, errors


async def send_certificate_expiry_test(
    session: AsyncSession,
) -> tuple[int, list[str]]:
    """设置页「测试发送」：忽略去重记录，只发第一个到期候选。"""
    settings_row = await _load_notify_settings(session)
    if settings_row is None:
        return 0, ["尚未配置安全模块飞书应用"]
    milestones_raw = list(settings_row.cert_expiry_notify_milestones or [])
    milestones = [int(m) for m in milestones_raw if m >= 0] or [30, 15, 7]
    due_items = await certificates_due_for_expiry(session, milestones)
    if not due_items:
        return 0, ["当前没有命中提醒节点的证件"]
    cert: SpecialWorkCertificate = due_items[0]["certificate"]
    milestone = int(due_items[0]["milestone_days"])
    label = "已过期" if milestone == 0 else f"将于 {milestone} 天后到期"
    from app.modules.safety.feishu.notification import (
        send_group_card,
        send_user_card,
    )

    content = (
        f"（测试发送）**{cert.person_name}** 的证件{label}"
        f"（有效期至 {cert.expiry_date}）。"
    )
    sent = 0
    for chat_id in (str(c) for c in (settings_row.cert_expiry_notify_chat_ids or [])):
        if await send_group_card(
            chat_id,
            f"【证件到期提醒·测试】{cert.person_name}",
            content,
        ):
            sent += 1
    for open_id in (str(u) for u in (settings_row.cert_expiry_notify_user_ids or [])):
        if await send_user_card(
            open_id,
            f"【证件到期提醒·测试】{cert.person_name}",
            content,
        ):
            sent += 1
    return sent, []


__all__ = [
    "send_certificate_expiry_notifications",
    "send_certificate_expiry_test",
]
