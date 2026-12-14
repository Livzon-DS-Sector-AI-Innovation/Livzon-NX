"""到设定时间后，每个车间只发给自己的接收人。"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.core.exceptions import AppException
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
from app.platform.integrations.feishu.auth import FeishuAuth
from app.platform.integrations.feishu.im import send_feishu_message
from app.platform.scheduler import ScheduleConfig, ScheduleStrategy, TaskDefinition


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
            if text and not await _send(token, people, text):
                continue
            sent.add(table_id)
        model.notify_sent = {"day": today.isoformat(), "tables": sorted(sent)}
        if day_is_complete(set(grouped), sent):
            model.last_notified_on = today
        await session.commit()


async def _send(token: str, people: list[dict[str, str]], text: str) -> bool:
    payload = json.dumps({"text": text}, ensure_ascii=False)
    for person in people:
        try:
            await send_feishu_message(
                tenant_access_token=token,
                receive_id=person["feishu_open_id"],
                msg_type="text",
                content=payload,
            )
        except Exception:
            return False
    return True


async def _table_notice(
    session: AsyncSession, table: dict[str, str], today: date
) -> str:
    try:
        view = await _load_view(session, table["table_id"])
    except AppException:
        day = today.isoformat()
        return f"{table['tab_name']} {day}\n未巡查\n- 巡查记录没有读到"
    return _workshop_notice(table["tab_name"], view, today)


inspection_notification_task = TaskDefinition(
    name="environment.inspection_notify",
    schedule=ScheduleConfig(strategy=ScheduleStrategy.CRON, expression="* * * * *"),
    coro=run_inspection_notifications,
    timeout_seconds=180,
    module="environment",
)
