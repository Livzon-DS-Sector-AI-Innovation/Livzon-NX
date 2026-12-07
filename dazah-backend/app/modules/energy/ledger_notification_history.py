"""Recover historical notification timestamps from recorded ledger events."""

from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.energy.entry_card_schedule import EntryCardRun
from app.modules.energy.ledger_models import (
    EnergyLedgerRevision,
    EnergyNotificationRun,
    EnergyReading,
)
from app.modules.energy.ledger_schemas import NotificationResponse

ReadingVersion = tuple[UUID, date, int]
ReadingAudit = tuple[EnergyReading, EnergyLedgerRevision]


def _historical_send_time(run: EnergyNotificationRun) -> datetime | None:
    if not run.message_id or run.updated_at <= run.created_at:
        return None
    if run.status in {"received", "completed", "submission_failed"}:
        # Queue and submission bound the send time when both fall in one minute.
        queued_minute = run.created_at.replace(second=0, microsecond=0)
        if queued_minute == run.updated_at.replace(second=0, microsecond=0):
            return queued_minute
    return None


def _reading_versions(card: EntryCardRun) -> set[ReadingVersion]:
    return {
        (field.point_id, card.reading_date, field.version + 1)
        for field in card.fields.values()
    }


async def restore_notification_history(
    db: AsyncSession,
    records: Sequence[tuple[EnergyNotificationRun, NotificationResponse]],
) -> None:
    candidates = []
    for run, result in records:
        if run.is_deleted:
            continue
        if result.sent_at is None:
            result.sent_at = _historical_send_time(run)
        if (
            result.saved_at is None
            and result.is_entry_card
            and run.status == "completed"
        ):
            card = EntryCardRun.model_validate(run.definition)
            if card.fields:
                candidates.append((run, result, card))
    if not candidates:
        return

    keys = {key for _, _, card in candidates for key in _reading_versions(card)}
    rows = await db.execute(
        select(EnergyReading, EnergyLedgerRevision)
        .join(EnergyLedgerRevision, EnergyLedgerRevision.entity_id == EnergyReading.id)
        .where(
            EnergyReading.point_id.in_({point_id for point_id, _, _ in keys}),
            EnergyReading.reading_date.in_(
                {reading_date for _, reading_date, _ in keys}
            ),
            EnergyLedgerRevision.version.in_({version for _, _, version in keys}),
            EnergyLedgerRevision.entity_kind == "reading",
            EnergyLedgerRevision.is_deleted.is_(False),
        )
    )
    revisions: dict[ReadingVersion, list[ReadingAudit]] = defaultdict(list)
    for reading, revision in rows.tuples():
        key = (reading.point_id, reading.reading_date, revision.version)
        if key in keys:
            revisions[key].append((reading, revision))

    for run, result, card in candidates:
        versions = _reading_versions(card)
        earliest = max(run.created_at, result.sent_at or run.created_at)
        audit_times = set()
        submission_times = []
        for key in versions:
            matches = revisions[key]
            if len(matches) != 1:
                break
            reading, revision = matches[0]
            payload = revision.payload
            if (
                revision.created_by != card.target
                or payload.get("source") != "feishu"
                or payload.get("draft") is not False
                or payload.get("dataset") != card.dataset
                or payload.get("reading_date") != card.reading_date.isoformat()
                or not earliest <= revision.created_at <= run.updated_at
            ):
                break
            audit_times.add(revision.created_at)
            if (
                reading.version == revision.version
                and reading.source == "feishu"
                and reading.updated_by == card.target
                and reading.submitted_at is not None
                and reading.submitted_at >= revision.created_at
            ):
                submission_times.append(reading.submitted_at)
        else:
            # All inputs from one card were written in one database transaction.
            if len(audit_times) == 1:
                result.saved_at = (
                    max(submission_times)
                    if len(submission_times) == len(versions)
                    else audit_times.pop()
                )
