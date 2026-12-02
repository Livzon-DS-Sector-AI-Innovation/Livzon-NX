"""Certificate management repository."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import Row, asc, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.registration.models import (
    RegistrationCertificateEntry,
    RegistrationCertificateReminderNotification,
    RegistrationCertificateReminderSetting,
)
from app.modules.registration.page_scope import visible_sheet_keys
from app.modules.registration.repository.workbook_versions import lock_workbook_writes


class RegistrationCertificateRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def serialize_write(self) -> None:
        await lock_workbook_writes(self.session, "certificate-management")

    async def has_stored_records(self) -> bool:
        return bool(
            await self.session.scalar(
                select(exists().select_from(RegistrationCertificateEntry))
            )
        )

    async def get_by_id(self, entry_id: UUID) -> RegistrationCertificateEntry | None:
        result = await self.session.execute(
            select(RegistrationCertificateEntry).where(
                RegistrationCertificateEntry.id == entry_id,
                RegistrationCertificateEntry.is_deleted.is_(False),
                RegistrationCertificateEntry.sheet_key.in_(
                    await visible_sheet_keys(self.session, "certificate-management")
                ),
            )
        )
        return result.scalar_one_or_none()

    async def list_entries(
        self,
        *,
        sheet_key: str | None = None,
        keyword: str | None = None,
        expiry_status: str | None = None,
        entry_ids: tuple[UUID, ...] | None = None,
    ) -> list[RegistrationCertificateEntry]:
        stmt = select(RegistrationCertificateEntry).where(
            RegistrationCertificateEntry.is_deleted.is_(False),
            RegistrationCertificateEntry.sheet_key.in_(
                await visible_sheet_keys(self.session, "certificate-management")
            ),
        )

        if sheet_key:
            stmt = stmt.where(RegistrationCertificateEntry.sheet_key == sheet_key)
        if entry_ids is not None:
            stmt = stmt.where(RegistrationCertificateEntry.id.in_(entry_ids))
            stmt = stmt.execution_options(populate_existing=True)

        if keyword:
            like_keyword = f"%{keyword}%"
            stmt = stmt.where(
                or_(
                    RegistrationCertificateEntry.certificate_name.ilike(like_keyword),
                    RegistrationCertificateEntry.certificate_number.ilike(like_keyword),
                    RegistrationCertificateEntry.issuing_authority.ilike(like_keyword),
                    RegistrationCertificateEntry.product_scope.ilike(like_keyword),
                    RegistrationCertificateEntry.remarks.ilike(like_keyword),
                )
            )

        if expiry_status:
            if expiry_status == "已过期":
                stmt = stmt.where(RegistrationCertificateEntry.expiry_date.is_not(None))
            elif expiry_status == "90天内到期":
                stmt = stmt.where(RegistrationCertificateEntry.expiry_date.is_not(None))

        stmt = stmt.order_by(
            asc(RegistrationCertificateEntry.sheet_key),
            asc(RegistrationCertificateEntry.source_sequence),
            asc(RegistrationCertificateEntry.created_at),
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def create_entry(
        self,
        entry: RegistrationCertificateEntry,
    ) -> RegistrationCertificateEntry:
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def get_next_source_sequence(self, sheet_key: str) -> int:
        result = await self.session.execute(
            select(func.max(RegistrationCertificateEntry.source_sequence)).where(
                RegistrationCertificateEntry.is_deleted.is_(False),
                RegistrationCertificateEntry.sheet_key.in_(
                    await visible_sheet_keys(self.session, "certificate-management")
                ),
                RegistrationCertificateEntry.sheet_key == sheet_key,
            )
        )
        current_max = result.scalar()
        if current_max is None:
            return 1
        return int(current_max) + 1

    async def create_records(
        self,
        entries: list[RegistrationCertificateEntry],
    ) -> None:
        if entries:
            self.session.add_all(entries)
            await self.session.flush()

    async def get_reminder_setting(
        self,
    ) -> RegistrationCertificateReminderSetting | None:
        result = await self.session.execute(
            select(RegistrationCertificateReminderSetting)
            .where(RegistrationCertificateReminderSetting.is_deleted.is_(False))
            .order_by(asc(RegistrationCertificateReminderSetting.created_at))
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def save_reminder_setting(
        self,
        *,
        setting: RegistrationCertificateReminderSetting | None,
        is_enabled: bool,
        reminder_days: int,
        recipient_open_id: str | None,
        recipient_name: str | None,
        recipient_department: str | None,
        header_template: str | None = None,
        footer_template: str | None = None,
    ) -> RegistrationCertificateReminderSetting:
        if setting is None:
            setting = RegistrationCertificateReminderSetting(
                is_enabled=is_enabled,
                reminder_days=reminder_days,
                recipient_open_id=recipient_open_id,
                recipient_name=recipient_name,
                recipient_department=recipient_department,
                header_template=header_template,
                footer_template=footer_template,
            )
            self.session.add(setting)
        else:
            setting.is_enabled = is_enabled
            setting.reminder_days = reminder_days
            setting.recipient_open_id = recipient_open_id
            setting.recipient_name = recipient_name
            setting.recipient_department = recipient_department
            setting.header_template = header_template
            setting.footer_template = footer_template

        await self.session.flush()
        result = await self.session.execute(
            select(RegistrationCertificateReminderSetting).where(
                RegistrationCertificateReminderSetting.id == setting.id
            )
        )
        return result.scalar_one()

    async def list_active_reminder_expiries(
        self,
        entry_ids: tuple[UUID, ...],
        recipient_open_id: str,
        reminder_days: int,
    ) -> Sequence[tuple[UUID, str | None]]:
        notification = RegistrationCertificateReminderNotification
        claims = await self.session.execute(
            select(notification.entry_id, notification.expiry_date).where(
                notification.entry_id.in_(entry_ids),
                notification.recipient_open_id == recipient_open_id,
                notification.reminder_days == reminder_days,
                notification.cancelled_at.is_(None),
            )
        )
        return claims.tuples().all()

    async def create_reminder_notifications(
        self,
        notifications: list[RegistrationCertificateReminderNotification],
    ) -> list[RegistrationCertificateReminderNotification]:
        if not notifications:
            return []
        self.session.add_all(notifications)
        await self.session.flush()
        return notifications

    async def list_unconfirmed_reminders(
        self, dispatch_id: UUID
    ) -> list[RegistrationCertificateReminderNotification]:
        notification = RegistrationCertificateReminderNotification
        rows = await self.session.scalars(
            select(notification).where(
                notification.dispatch_id == dispatch_id,
                notification.cancelled_at.is_(None),
                notification.notified_at.is_(None),
            )
        )
        return list(rows)

    async def list_dispatches_for_review(
        self, cutoff: datetime, *, page: int, page_size: int
    ) -> tuple[Sequence[Row[tuple[UUID | None, str | None, datetime, int]]], int]:
        notice = RegistrationCertificateReminderNotification
        batches = (
            select(
                notice.dispatch_id,
                func.max(notice.recipient_name).label("recipient_name"),
                func.min(notice.created_at).label("attempted_at"),
                func.count().label("record_count"),
            )
            .where(
                notice.dispatch_id.is_not(None),
                notice.notified_at.is_(None),
                notice.cancelled_at.is_(None),
            )
            .group_by(notice.dispatch_id)
            .having(func.max(notice.created_at) <= cutoff)
            .subquery()
        )
        rows = await self.session.execute(
            select(batches)
            .order_by(batches.c.attempted_at.desc(), batches.c.dispatch_id.desc())
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
        total = await self.session.scalar(select(func.count()).select_from(batches))
        return rows.tuples().all(), int(total or 0)

    async def update_entry(
        self,
        entry: RegistrationCertificateEntry,
        data: dict[str, object | None],
    ) -> RegistrationCertificateEntry:
        for key, value in data.items():
            if hasattr(entry, key):
                setattr(entry, key, value)
        await self.session.flush()
        result = await self.session.execute(
            select(RegistrationCertificateEntry).where(
                RegistrationCertificateEntry.id == entry.id
            )
        )
        return result.scalar_one()

    async def soft_delete(self, entry: RegistrationCertificateEntry) -> None:
        entry.is_deleted = True
        await self.session.flush()

    async def replace_all_entries(
        self,
        entries: list[RegistrationCertificateEntry],
    ) -> int:
        sheet_keys = await visible_sheet_keys(self.session, "certificate-management")
        archived = (
            update(RegistrationCertificateEntry)
            .where(
                RegistrationCertificateEntry.is_deleted.is_(False),
                RegistrationCertificateEntry.sheet_key.in_(sheet_keys),
            )
            .values(is_deleted=True)
            .returning(RegistrationCertificateEntry.id)
            .cte()
        )
        replaced = await self.session.scalar(select(func.count()).select_from(archived))
        await self.create_records(entries)
        return int(replaced or 0)
