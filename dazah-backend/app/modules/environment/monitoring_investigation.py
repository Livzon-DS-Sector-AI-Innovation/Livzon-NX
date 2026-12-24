"""把飞书卡片上的调查说明写回监测通知，并在监测页列出。"""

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
from app.modules.environment.models import (
    MonitoringNotification,
    MonitoringRecipient,
    MonitoringStation,
)
from app.modules.environment.monitoring_cards import (
    INVESTIGATION_LIMIT,
    MODULE,
    investigation_card,
)
from app.modules.environment.monitoring_factors import FACTORS
from app.modules.safety.feishu.event_client import on_event
from app.platform.identity.models import User

logger = logging.getLogger(__name__)
SHANGHAI = ZoneInfo("Asia/Shanghai")
def notification_window(begin: date | None, end: date | None) -> tuple[date, date]:
    today = datetime.now(SHANGHAI).date()
    end_day = end or today
    begin_day = begin or (end_day - timedelta(days=6))
    if begin_day > end_day:
        raise AppException(status_code=422, message="开始日期不能晚于结束日期")
    if end_day > today:
        raise AppException(status_code=422, message="结束日期不能晚于今天")
    return begin_day, end_day


async def list_notifications(
    session: AsyncSession,
    *,
    mn: str,
    begin: date | None = None,
    end: date | None = None,
) -> list[dict[str, str | None]]:
    begin_day, end_day = notification_window(begin, end)
    station = (
        (
            await session.execute(
                select(MonitoringStation).where(
                    MonitoringStation.mn == mn,
                    MonitoringStation.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .first()
    )
    rows = (
        (
            await session.execute(
                select(MonitoringNotification)
                .where(
                    MonitoringNotification.station_mn == mn,
                    MonitoringNotification.is_deleted.is_(False),
                    MonitoringNotification.notify_day >= begin_day,
                    MonitoringNotification.notify_day <= end_day,
                )
                .order_by(MonitoringNotification.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    station_name = station.name if station is not None else mn
    return [_notification_out(row, station_name) for row in rows]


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
                select(MonitoringNotification)
                .where(
                    MonitoringNotification.id == row_id,
                    MonitoringNotification.is_deleted.is_(False),
                )
                .with_for_update()
            )
        )
        .scalars()
        .first()
    )
    if row is None:
        return {"toast": {"type": "error", "content": "通知记录不存在"}}
    allowed = (
        (
            await session.execute(
                select(MonitoringRecipient).where(
                    MonitoringRecipient.station_mn == row.station_mn,
                    MonitoringRecipient.feishu_open_id == open_id,
                    MonitoringRecipient.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .first()
    )
    if allowed is None:
        return {"toast": {"type": "error", "content": "只有该站点的通知接收人可以提交"}}
    if row.investigation_text:
        return {
            "toast": {"type": "info", "content": "调查说明已提交"},
            "card": {
                "type": "raw",
                "data": investigation_card(
                    str(row.id),
                    row.detail,
                    submitted=row.investigation_text,
                    submitter=row.investigated_name,
                ),
            },
        }
    name = await _operator_name(session, open_id, allowed.display_name)
    row.investigation_text = explanation
    row.investigated_by = open_id
    row.investigated_name = name
    row.investigated_at = datetime.now(UTC)
    await session.commit()
    return {
        "toast": {"type": "success", "content": "调查说明已写回平台"},
        "card": {
            "type": "raw",
            "data": investigation_card(
                str(row.id),
                row.detail,
                submitted=explanation,
                submitter=name,
            ),
        },
    }


@on_event("card.action.trigger")
async def handle_monitoring_investigation(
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
        logger.exception("监测调查说明提交失败")
        return {"toast": {"type": "error", "content": "提交失败，请稍后重试"}}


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
    prefix = "env_investigate|"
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


def _notification_out(
    row: MonitoringNotification, station_name: str
) -> dict[str, str | None]:
    factor = FACTORS.get(row.factor_code)
    investigated_at = None
    if row.investigated_at is not None:
        moment = row.investigated_at
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        investigated_at = moment.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")
    data_time = None
    if row.data_time is not None:
        moment = row.data_time
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        data_time = moment.astimezone(SHANGHAI).strftime("%Y-%m-%d %H:%M")
    return {
        "id": str(row.id),
        "station_mn": row.station_mn,
        "station_name": station_name,
        "factor_code": row.factor_code,
        "factor_name": factor.name if factor is not None else row.factor_code,
        "condition": row.condition,
        "detail": row.detail,
        "data_time": data_time,
        "investigation_text": row.investigation_text,
        "investigated_name": row.investigated_name,
        "investigated_at": investigated_at,
        "success": "1" if row.success else "0",
    }
