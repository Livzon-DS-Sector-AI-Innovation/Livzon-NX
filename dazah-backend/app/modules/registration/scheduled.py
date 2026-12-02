"""Registration scheduled generators."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.registration.service.certificate import (
    CertificateReminderBatch,
    find_due_certificate_reminder_batches,
    send_certificate_reminder_batch,
)
from app.platform.scheduler import ScheduleConfig, ScheduleStrategy, TaskGenerator


class CertificateReminderGenerator(TaskGenerator):
    """Daily reminder generator for certificate expirations."""

    name = "registration.certificate_reminders"
    schedule = ScheduleConfig(
        strategy=ScheduleStrategy.FIXED_TIME,
        time_of_day="09:00",
        timezone="Asia/Shanghai",
    )

    async def find_due(self, session: AsyncSession) -> list[CertificateReminderBatch]:
        return await find_due_certificate_reminder_batches(session)

    async def execute_one(
        self, session: AsyncSession, item: CertificateReminderBatch
    ) -> None:
        await send_certificate_reminder_batch(session, item)
