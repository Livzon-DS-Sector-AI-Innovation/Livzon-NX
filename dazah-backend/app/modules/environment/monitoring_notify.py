"""Hourly notification pass over stored readings. One attempt per hit per day."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.core.database import async_session_factory
from app.modules.environment.models import (
    EnvironmentFeishuSettings,
    MonitoringNotification,
    MonitoringReading,
    MonitoringRecipient,
    MonitoringStation,
)
from app.modules.environment.monitoring_analysis import (
    RuleHit,
    SeriesPoint,
    evaluate_series,
)
from app.modules.environment.monitoring_cards import (
    investigation_card,
    notification_markdown,
)
from app.modules.environment.monitoring_factors import FACTORS
from app.platform.integrations.feishu.auth import FeishuAuth
from app.platform.integrations.feishu.im import send_feishu_message
from app.platform.scheduler import ScheduleConfig, ScheduleStrategy, TaskDefinition

SHANGHAI = ZoneInfo("Asia/Shanghai")


async def run_monitoring_notifications() -> None:
    async with async_session_factory() as session:
        from app.modules.environment.settings_service import feishu_app_credentials

        settings = (
            (
                await session.execute(
                    select(EnvironmentFeishuSettings).where(
                        EnvironmentFeishuSettings.is_deleted.is_(False)
                    )
                )
            )
            .scalars()
            .first()
        )
        credentials = await feishu_app_credentials(session)
        if credentials is None:
            return
        app_id, secret = credentials
        try:
            token = await FeishuAuth.get_tenant_access_token(app_id, secret)
        except Exception:
            return
        ratio = float(settings.anomaly_ratio) if settings is not None else 1.5
        trend_points = settings.trend_points if settings is not None else 3
        stations = (
            (
                await session.execute(
                    select(MonitoringStation).where(
                        MonitoringStation.is_deleted.is_(False)
                    )
                )
            )
            .scalars()
            .all()
        )
        recipients: dict[str, list[str]] = defaultdict(list)
        for recipient in (
            await session.execute(
                select(MonitoringRecipient).where(
                    MonitoringRecipient.is_deleted.is_(False)
                )
            )
        ).scalars():
            recipients[recipient.station_mn].append(recipient.feishu_open_id)
        hits: list[RuleHit] = []
        for station in stations:
            rows = (
                (
                    await session.execute(
                        select(MonitoringReading)
                        .where(
                            MonitoringReading.station_id == station.id,
                            MonitoringReading.granularity == "hour",
                            MonitoringReading.is_deleted.is_(False),
                        )
                        .order_by(MonitoringReading.data_time)
                    )
                )
                .scalars()
                .all()
            )
            grouped: dict[str, list[SeriesPoint]] = defaultdict(list)
            for row in rows:
                if row.value is None:
                    continue
                grouped[row.factor_code].append(
                    SeriesPoint(row.data_time, float(row.value), row.flag or "N")
                )
            for code, series in grouped.items():
                factor = FACTORS.get(code)
                hit = evaluate_series(
                    series[-12:],
                    ratio=ratio,
                    trend_points=trend_points,
                    station_mn=station.mn,
                    station_name=station.name,
                    factor_code=code,
                    factor_name=factor.name if factor else code,
                )
                if hit is not None:
                    hits.append(hit)
        today = datetime.now(SHANGHAI).date()
        today_rows = {
            notification_key_from_row(row): row
            for row in (
                await session.execute(
                    select(MonitoringNotification).where(
                        MonitoringNotification.notify_day == today,
                        MonitoringNotification.is_deleted.is_(False),
                    )
                )
            ).scalars()
        }

        for hit in hits:
            key = (hit.station_mn, hit.factor_code, hit.condition, today)
            existing = today_rows.get(key)
            if existing is not None and existing.success:
                continue
            people = recipients.get(hit.station_mn, [])
            if not people:
                continue
            detail = notification_markdown(hit)[:2000]
            notice = existing
            if notice is None:
                notice = MonitoringNotification(
                    station_mn=hit.station_mn,
                    factor_code=hit.factor_code,
                    condition=hit.condition,
                    notify_day=today,
                    success=False,
                    detail=detail,
                    data_time=hit.at,
                )
                session.add(notice)
                await session.flush()
                today_rows[key] = notice
            elif not notice.investigation_text:
                notice.detail = detail
                notice.data_time = hit.at
            card = investigation_card(
                str(notice.id),
                notice.detail,
                submitted=notice.investigation_text,
                submitter=notice.investigated_name,
            )
            delivered = True
            for open_id in people:
                try:
                    result = await send_feishu_message(
                        tenant_access_token=token,
                        receive_id=open_id,
                        msg_type="interactive",
                        content=json.dumps(card, ensure_ascii=False),
                    )
                    if result is not None and not getattr(result, "ok", True):
                        delivered = False
                except Exception:
                    delivered = False
            notice.success = delivered
        await session.commit()


def notification_key_from_row(
    row: MonitoringNotification,
) -> tuple[str, str, str, date]:
    return (row.station_mn, row.factor_code, row.condition, row.notify_day)


environment_notification_task = TaskDefinition(
    name="environment.monitoring_notify",
    schedule=ScheduleConfig(strategy=ScheduleStrategy.CRON, expression="15 * * * *"),
    coro=run_monitoring_notifications,
    timeout_seconds=180,
    module="environment",
)


