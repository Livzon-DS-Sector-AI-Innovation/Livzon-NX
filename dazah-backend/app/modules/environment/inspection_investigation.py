"""把飞书卡片上的调查说明写回巡查通知，并在巡查页列出。"""

from __future__ import annotations

import json
import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.core.exceptions import AppException
from app.modules.environment.inspection_ledger import _row, _stored_recipients
from app.modules.environment.models import (
    InspectionLedgerConfig,
    InspectionNotification,
)
from app.modules.environment.monitoring_cards import (
    INVESTIGATION_LIMIT,
    investigation_card,
)
from app.modules.safety.feishu.event_client import on_event
from app.platform.identity.models import User

logger = logging.getLogger(__name__)
SHANGHAI = ZoneInfo("Asia/Shanghai")
MODULE = "environment_inspection"
ACTION_PREFIX = "env_inspect"
CARD_TITLE = "巡查异常调查"


def notification_window(begin: date | None, end: date | None) -> tuple[date, date]:
    today = datetime.now(SHANGHAI).date()
    end_day = end or today
    begin_day = begin or (end_day - timedelta(days=6))
    if begin_day > end_day:
        raise AppException(status_code=422, message="开始日期不能晚于结束日期")
    if end_day > today:
        raise AppException(status_code=422, message="结束日期不能晚于今天")
    return begin_day, end_day


def inspection_card(
    notification_id: str,
    markdown: str,
    *,
    submitted: str = "",
    submitter: str = "",
) -> dict[str, Any]:
    return investigation_card(
        notification_id,
        markdown,
        submitted=submitted,
        submitter=submitter,
        title=CARD_TITLE,
        module=MODULE,
        action_prefix=ACTION_PREFIX,
    )


async def list_notifications(
    session: AsyncSession,
    *,
    table_id: str,
    begin: date | None = None,
    end: date | None = None,
) -> list[dict[str, str | None]]:
    begin_day, end_day = notification_window(begin, end)
    rows = (
        (
            await session.execute(
                select(InspectionNotification)
                .where(
                    InspectionNotification.table_id == table_id,
                    InspectionNotification.is_deleted.is_(False),
                    InspectionNotification.notify_day >= begin_day,
                    InspectionNotification.notify_day <= end_day,
                )
                .order_by(InspectionNotification.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [_notification_out(row) for row in rows]


async def submit_investigation(
    session: AsyncSession,
    *,
    notification_id: str,
    open_id: str,
    text: str,
) -> dict[str, Any]:
    explanation = text.strip()
    if not explanation:
        return {"toast": {"type": "error", "content": "请填写调查说明"}}
    if len(explanation) > INVESTIGATION_LIMIT:
        return {"toast": {"type": "error", "content": "调查说明不能超过 1000 字"}}
    try:
        row_id = UUID(notification_id)
    except ValueError:
        return {"toast": {"type": "error", "content": "通知记录不存在"}}
    row = (
        (
            await session.execute(
                select(InspectionNotification)
                .where(
                    InspectionNotification.id == row_id,
                    InspectionNotification.is_deleted.is_(False),
                )
                .with_for_update()
            )
        )
        .scalars()
        .first()
    )
    if row is None:
        return {"toast": {"type": "error", "content": "通知记录不存在"}}
    recipient = _recipient_for(await _row(session), row.table_id, open_id)
    if recipient is None:
        return {"toast": {"type": "error", "content": "只有该车间的通知接收人可以提交"}}
    if row.investigation_text:
        return {
            "toast": {"type": "info", "content": "调查说明已提交"},
            "card": {
                "type": "raw",
                "data": inspection_card(
                    str(row.id),
                    row.detail,
                    submitted=row.investigation_text,
                    submitter=row.investigated_name,
                ),
            },
        }
    name = await _operator_name(session, open_id, recipient)
    row.investigation_text = explanation
    row.investigated_by = open_id
    row.investigated_name = name
    row.investigated_at = datetime.now(UTC)
    await session.commit()
    return {
        "toast": {"type": "success", "content": "调查说明已写回平台"},
        "card": {
            "type": "raw",
            "data": inspection_card(
                str(row.id),
                row.detail,
                submitted=explanation,
                submitter=name,
            ),
        },
    }


@on_event("card.action.trigger")
async def handle_inspection_investigation(
    event: dict[str, Any],
) -> dict[str, Any] | None:
    value = _parse_action(event)
    if value is None:
        return None
    action = event.get("action") if isinstance(event.get("action"), dict) else {}
    form = action.get("form_value") if isinstance(action, dict) else None
    text = ""
    if isinstance(form, dict):
        raw = form.get("investigation")
        if isinstance(raw, str):
            text = raw
    open_id = _operator_open_id(event)
    try:
        async with async_session_factory() as session:
            return await submit_investigation(
                session,
                notification_id=str(value.get("id") or ""),
                open_id=open_id,
                text=text,
            )
    except Exception:
        logger.exception("巡查调查说明提交失败")
        return {"toast": {"type": "error", "content": "提交失败，请稍后重试"}}


def _recipient_for(
    model: InspectionLedgerConfig | None, table_id: str, open_id: str
) -> str | None:
    for person in _stored_recipients(model):
        if person["table_id"] == table_id and person["feishu_open_id"] == open_id:
            return person["display_name"]
    return None


def _parse_action(event: dict[str, Any]) -> dict[str, Any] | None:
    action = event.get("action")
    if not isinstance(action, dict):
        return None
    raw = action.get("value")
    value: object = raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except json.JSONDecodeError:
            value = None
    if isinstance(value, dict) and value.get("module") == MODULE:
        return value
    name = str(action.get("name") or "")
    prefix = f"{ACTION_PREFIX}|"
    if name.startswith(prefix):
        return {"module": MODULE, "act": "investigate", "id": name[len(prefix) :]}
    return None


def _operator_open_id(event: dict[str, Any]) -> str:
    operator = event.get("operator")
    if isinstance(operator, dict):
        open_id = str(operator.get("open_id") or "")
        if open_id:
            return open_id
    nested = event.get("event")
    if isinstance(nested, dict):
        inner = nested.get("operator")
        if isinstance(inner, dict):
            return str(inner.get("open_id") or "")
    return ""


async def _operator_name(session: AsyncSession, open_id: str, fallback: str) -> str:
    user = (
        (
            await session.execute(
                select(User).where(
                    User.feishu_open_id == open_id,
                    User.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .first()
    )
    if user is not None and user.name.strip():
        return user.name.strip()[:100]
    return (fallback or "接收人")[:100]


def _notification_out(row: InspectionNotification) -> dict[str, str | None]:
    investigated_at = None
    if row.investigated_at is not None:
        moment = row.investigated_at
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        investigated_at = moment.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")
    return {
        "id": str(row.id),
        "table_id": row.table_id,
        "workshop": row.workshop,
        "notify_day": row.notify_day.isoformat(),
        "detail": row.detail,
        "investigation_text": row.investigation_text,
        "investigated_name": row.investigated_name,
        "investigated_at": investigated_at,
        "success": "1" if row.success else "0",
    }
