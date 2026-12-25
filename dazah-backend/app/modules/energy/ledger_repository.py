"""Native ledger persistence and transaction-scoped serialization."""

from datetime import date
from typing import TypeVar
from uuid import UUID

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.exceptions import AppException
from app.modules.energy.ledger_models import (
    EnergyLedgerRevision,
    EnergyNotificationRun,
    EnergyReading,
    LedgerBase,
)

Record = TypeVar("Record", bound=LedgerBase)


class EnergyLedgerRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def entry_counts(self, start: date, end: date) -> tuple[int, int]:
        # Preserve the report's date-only scope. Zero is a submitted value.
        result = await self.db.execute(
            select(func.count(), func.count(EnergyReading.value))
            .select_from(EnergyReading)
            .where(EnergyReading.reading_date.between(start, end))
        )
        total, completed = result.one()
        return total, completed

    async def cell_revisions(
        self,
        record_id: UUID | None,
        position: str,
        reading_id: UUID | None,
        batch_id: UUID | None,
        sheet: str,
        day: date,
        column: int,
    ) -> list[EnergyLedgerRevision]:
        revision = EnergyLedgerRevision
        conditions = []
        if record_id:
            conditions.append(
                and_(
                    revision.entity_kind == "workbook_edit",
                    revision.entity_id == record_id,
                    revision.payload["before_cells"].has_key(position),
                )
            )
        if reading_id:
            conditions.append(
                and_(
                    revision.entity_kind == "reading",
                    revision.entity_id == reading_id,
                    revision.payload["draft"].astext.is_distinct_from("true"),
                )
            )
        if batch_id:
            conditions.append(
                and_(
                    revision.entity_kind == "workbook_number",
                    revision.entity_id == batch_id,
                    revision.payload.contains(
                        {"sheet": sheet, "date": day.isoformat(), "column": column}
                    ),
                )
            )
        if not conditions:
            return []
        rows = await self.db.scalars(
            select(revision)
            .where(revision.is_deleted.is_(False), or_(*conditions))
            .order_by(revision.created_at.desc(), revision.version.desc())
            .limit(200)
        )
        return list(rows.all())

    async def entry_card_status_counts(
        self, dataset: str, month: date
    ) -> list[tuple[date, str, int]]:
        # Split cards share their original task. Only the root delivery key
        # identifies the scheduled day, including for previous-day readings.
        root = aliased(EnergyNotificationRun)
        card = EnergyNotificationRun
        prefix = "entry-card:"
        day = func.substr(root.delivery_key, len(prefix) + 1, 10)
        rows = await self.db.execute(
            select(day, card.status, func.count())
            .select_from(card)
            .join(root, root.id == card.task_id)
            .where(
                root.delivery_key.like(f"{prefix}{month:%Y-%m}-%"),
                root.definition["dataset"].astext == dataset,
                root.definition["dispatch"].astext == "daily",
                root.is_deleted.is_(False),
                card.is_deleted.is_(False),
                card.definition["kind"].astext == "entry_card",
            )
            .group_by(day, card.status)
            .order_by(day)
        )
        return [
            (date.fromisoformat(key), status, count)
            for key, status, count in rows.tuples()
        ]

    async def serialize_write(self) -> None:
        # Serializes configuration, import and reading writes across workers.
        await self.db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('energy.native-ledger'))")
        )

    async def all(self, model: type[Record]) -> list[Record]:
        result = await self.db.scalars(
            select(model)
            .where(model.is_deleted.is_(False))
            .order_by(model.created_at, model.id)
            .limit(2001)
        )
        items = list(result.all())
        if len(items) > 2000:
            raise AppException(409, "配置或任务超过单次处理上限，请缩小范围")
        return items

    async def get(self, model: type[Record], record_id: UUID) -> Record:
        item = await self.db.get(model, record_id)
        if item is None or item.is_deleted:
            raise AppException(404, "能源记录不存在")
        return item
