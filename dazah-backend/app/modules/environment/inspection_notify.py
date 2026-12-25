"""到设定时间后，每个车间只发给自己的接收人。"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.core.exceptions import AppException
from app.modules.environment.inspection_investigation import inspection_card
from app.modules.environment.inspection_ledger import (
    _SHANGHAI,
    _credentials,
    _load_view,
    _row,
    _stored_recipients,
    _stored_tables,
    _workshop_notice,
    notify_is_due,
)
from app.modules.environment.models import InspectionNotification
from app.platform.integrations.feishu.auth import FeishuAuth
from app.platform.integrations.feishu.im import send_feishu_message
from app.platform.scheduler import ScheduleConfig, ScheduleStrategy, TaskDefinition

DETAIL_LIMIT = 4000


def sent_table_ids(raw: object, today: date) -> set[str]:
    if not isinstance(raw, dict) or raw.get("day") != today.isoformat():
        return set()
    tables = raw.get("tables")
    if not isinstance(tables, list):
        return set()
    return {str(item) for item in tables if item}


def day_is_complete(recipient_ids: set[str], sent: set[str]) -> bool:
    return bool(recipient_ids) and recipient_ids <= sent


async def run_inspection_notifications() -> None:
    async with async_session_factory() as session:
        model = await _row(session)
        if model is None:
            return
        now = datetime.now(_SHANGHAI)
        today = now.date()
        if not notify_is_due(model.notify_time, now, model.last_notified_on):
            return
        grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
        for person in _stored_recipients(model):
            grouped[person["table_id"]].append(person)
        if not grouped:
            return
        try:
            app_id, secret = await _credentials(session)
            token = await FeishuAuth.get_tenant_access_token(app_id, secret)
        except Exception:
            return
        sent = sent_table_ids(model.notify_sent, today)
        for table in _stored_tables(model):
            table_id = table["table_id"]
            people = grouped.get(table_id, [])
            if not people or table_id in sent:
                continue
            text = await _table_notice(session, table, today)
            if text and not await _deliver(session, token, table, today, people, text):
                continue
            sent.add(table_id)
        model.notify_sent = {"day": today.isoformat(), "tables": sorted(sent)}
        if day_is_complete(set(grouped), sent):
            model.last_notified_on = today
        await session.commit()


async def _deliver(
    session: AsyncSession,
    token: str,
    table: dict[str, str],
    today: date,
    people: list[dict[str, str]],
    text: str,
) -> bool:
    notice = await _notice_row(session, table, today, text)
    card = inspection_card(
        str(notice.id),
        notice.detail,
        submitted=notice.investigation_text,
        submitter=notice.investigated_name,
    )
    delivered = _delivered_ids(notice.delivered_open_ids)
    pending = [person for person in people if person["feishu_open_id"] not in delivered]
    delivered.update(await _send(token, pending, card))
    notice.delivered_open_ids = sorted(delivered)
    notice.success = all(person["feishu_open_id"] in delivered for person in people)
    return notice.success


async def _notice_row(
    session: AsyncSession,
    table: dict[str, str],
    today: date,
    text: str,
) -> InspectionNotification:
    existing = (
        (
            await session.execute(
                select(InspectionNotification).where(
                    InspectionNotification.table_id == table["table_id"],
                    InspectionNotification.notify_day == today,
                    InspectionNotification.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .first()
    )
    detail = text[:DETAIL_LIMIT]
    if existing is not None:
        if not existing.detail:
            existing.detail = detail
        existing.workshop = table["tab_name"]
        await session.flush()
        return existing
    notice = InspectionNotification(
        table_id=table["table_id"],
        workshop=table["tab_name"],
        notify_day=today,
        success=False,
        detail=detail,
        delivered_open_ids=[],
    )
    session.add(notice)
    await session.flush()
    return notice


def _delivered_ids(raw: object) -> set[str]:
    if not isinstance(raw, list):
        return set()
    return {str(item) for item in raw if item}


async def _send(
    token: str, people: list[dict[str, str]], card: dict[str, object]
) -> set[str]:
    payload = json.dumps(card, ensure_ascii=False)
    delivered: set[str] = set()
    for person in people:
        open_id = person["feishu_open_id"]
        try:
            result = await send_feishu_message(
                tenant_access_token=token,
                receive_id=open_id,
                msg_type="interactive",
                content=payload,
            )
            if result is None or getattr(result, "ok", True):
                delivered.add(open_id)
        except Exception:
            continue
    return delivered


async def _table_notice(
    session: AsyncSession, table: dict[str, str], today: date
) -> str:
    try:
        view = await _load_view(session, table["table_id"])
    except AppException:
        day = today.isoformat()
        return "\n".join(
            [
                f"车间：{table['tab_name']}",
                f"日期：{day}",
                "未巡查",
                f"时间：{day}",
                "项目：巡查记录",
                "判定：巡查记录没有读到",
            ]
        )
    return _workshop_notice(table["tab_name"], view, today)


inspection_notification_task = TaskDefinition(
    name="environment.inspection_notify",
    schedule=ScheduleConfig(strategy=ScheduleStrategy.CRON, expression="* * * * *"),
    coro=run_inspection_notifications,
    timeout_seconds=180,
    module="environment",
)
