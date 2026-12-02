"""Deliver committed offboarding writes and material notices."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.hr.feishu_settings_service import get_hr_feishu_app_credentials
from app.modules.hr.models import Employee, OffboardingRecord
from app.modules.hr.offboarding_bitable import deliver_pending_offboarding_bitable
from app.modules.hr.repository import OffboardingRecordRepository
from app.platform.identity.public_api import resolve_feishu_notification_recipient
from app.platform.integrations.feishu import notification

logger = logging.getLogger(__name__)

_MATERIALS_TITLE = "离职单填写模版请查收！"
_MATERIALS_CONTENT = """请按模版规范填写以下离职材料：

• 附表6：员工离职申请单
• 附表7：员工离职面谈表
• 附表8：员工离职清退表

（请到人力资源部领取纸质表单）

来自：离职资料领取登记表"""
_SEND_TIMEOUT = 30
_RETRY_WINDOW = timedelta(minutes=59)


def _key(*parts: str) -> str:
    return sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def queue_offboarding_materials(record: OffboardingRecord, employee: Employee) -> None:
    if employee.feishu_open_id:
        record.materials_delivery_target = {
            "recipient_key": _key(str(employee.id), employee.feishu_open_id),
        }
        record.materials_delivery_pending = True


def _mark_for_review(record: OffboardingRecord, reason: str) -> None:
    record.materials_delivery_pending = False
    logger.warning(
        "HR offboarding materials need review: record_id=%s reason=%s",
        record.id,
        reason,
    )


async def _deliver_materials(db: AsyncSession, record_id: UUID) -> None:
    record = await OffboardingRecordRepository(db).get_by_id(record_id, for_update=True)
    if (
        record is None
        or not record.materials_delivery_pending
        or record.feishu_delete_pending
    ):
        return
    if record.materials_sent:
        record.materials_delivery_pending = False
        return
    target = record.materials_delivery_target
    employee = record.employee
    if (
        not target
        or not employee
        or not employee.feishu_open_id
        or (target["recipient_key"] != _key(str(employee.id), employee.feishu_open_id))
    ):
        _mark_for_review(record, "recipient_changed")
        return

    attempted_at = record.materials_delivery_attempted_at
    if attempted_at and datetime.now(UTC) >= attempted_at + _RETRY_WINDOW:
        _mark_for_review(record, "retry_window_expired")
        return
    app_id, app_secret = await get_hr_feishu_app_credentials(db)
    if not app_id or not app_secret:
        return
    recipient = await resolve_feishu_notification_recipient(
        db, employee.feishu_open_id, "open_id"
    )
    if recipient is None:
        return
    dispatch_key = _key(app_id, *recipient, _MATERIALS_TITLE, _MATERIALS_CONTENT)
    if attempted_at is None:
        record.materials_delivery_target = {**target, "dispatch_key": dispatch_key}
        record.materials_delivery_attempted_at = datetime.now(UTC)
        await db.commit()
        await _deliver_materials(db, record_id)
        return
    if target.get("dispatch_key") != dispatch_key:
        _mark_for_review(record, "destination_or_content_changed")
        return
    if datetime.now(UTC) >= attempted_at + _RETRY_WINDOW:
        _mark_for_review(record, "retry_window_expired")
        return

    async with asyncio.timeout(_SEND_TIMEOUT):
        message_id = await notification.send_user_card_with_message_id(
            recipient[0],
            _MATERIALS_TITLE,
            _MATERIALS_CONTENT,
            receive_id_type=recipient[1],
            app_id=app_id,
            app_secret=app_secret,
            request_uuid=str(
                uuid5(NAMESPACE_URL, f"hr:offboarding:materials:{record_id}")
            ),
        )
    if (
        isinstance(message_id, str)
        and message_id.startswith("om_")
        and 3 < len(message_id) <= 128
        and message_id.strip() == message_id
    ):
        record.materials_message_id = message_id
        record.materials_sent = True
        # Match the existing timezone-naive ledger column.
        record.materials_sent_at = datetime.now()
        record.materials_delivery_pending = False


async def deliver_pending_offboarding_materials(db: AsyncSession) -> None:
    for record_id in await OffboardingRecordRepository(db).pending_materials_ids():
        try:
            await _deliver_materials(db, record_id)
            await db.commit()
        except Exception as exc:
            await db.rollback()
            logger.warning(
                "HR offboarding materials delivery failed: record_id=%s error=%s",
                record_id,
                type(exc).__name__,
            )


async def _delivery_loop(deliver: Callable[[AsyncSession], Awaitable[None]]) -> None:
    from app.core.database import async_session_factory

    while True:
        try:
            async with async_session_factory() as db:
                await deliver(db)
        except Exception as exc:
            logger.warning(
                "HR offboarding delivery worker failed: %s", type(exc).__name__
            )
        await asyncio.sleep(60)


async def offboarding_delivery_loop() -> None:
    from app.modules.hr.employee_retirement import deliver_pending_employee_retirements

    async with asyncio.TaskGroup() as group:
        group.create_task(_delivery_loop(deliver_pending_offboarding_materials))
        group.create_task(_delivery_loop(deliver_pending_offboarding_bitable))
        group.create_task(_delivery_loop(deliver_pending_employee_retirements))
