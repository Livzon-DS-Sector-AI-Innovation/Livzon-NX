"""Per-sheet dispatch configuration and durable daily scheduling."""

from datetime import date, datetime, time, timedelta
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.energy.entry_card_signals import EntryCardStage, wake_entry_card_stage
from app.modules.energy.entry_card_sources import entry_card_source
from app.modules.energy.ledger_entry import source_fields
from app.modules.energy.ledger_models import EnergyBotConfig, EnergyNotificationRun
from app.modules.energy.ledger_notifications import bot_config
from app.modules.energy.ledger_schemas import (
    BotDefinition,
    DirectReadingValue,
    EntryCardFieldOption,
    EntryCardPerson,
    EntryCardRouting,
    EntryCardSchedule,
    EntryCardSend,
    EntryCardSettings,
    EntryCardSettingsWrite,
    LedgerSchema,
)
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.ledger_source_policy import SOURCE_CATEGORIES
from app.modules.energy.ledger_workbook import EnergyWorkbookService
from app.modules.energy.ledger_workbook_edits import sheet_key
from app.platform.identity.models import User
from app.platform.identity.public_api import (
    active_user_with_page_permission,
    list_active_user_options,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")
SETTINGS_NAME = "entry-schedules"
ENTRY_CARD_KIND: Literal["entry_card"] = "entry_card"


class EntryCardPlan(EntryCardSchedule):
    active_since: datetime


class StoredEntryCardSettings(LedgerSchema):
    version: int = 0
    schedules: list[EntryCardPlan] = Field(default_factory=list)


class EntryCardField(LedgerSchema):
    point_id: UUID
    version: int


class EntryCardRun(LedgerSchema):
    # Outbox history can contain retired storage keys that must never be sent again.
    model_config = ConfigDict(extra="ignore")

    kind: Literal["entry_card"] = ENTRY_CARD_KIND
    dataset: str = Field(min_length=1, max_length=100)
    workbook_mode: bool = Field(default=False, exclude_if=lambda value: not value)
    reading_date: date
    target: UUID
    point_ids: list[UUID] | None = Field(
        default=None, exclude_if=lambda ids: ids is None
    )
    dispatch: Literal["manual", "daily"]
    app_id: str | None = None
    recipient_name: str | None = None
    feishu_user_id: str | None = None
    part_number: int | None = Field(
        default=None, ge=1, exclude_if=lambda number: number is None
    )
    part_count: int | None = Field(
        default=None, ge=2, exclude_if=lambda count: count is None
    )
    fields: dict[str, EntryCardField] = Field(default_factory=dict)
    card_payload: str | None = None
    values: list[DirectReadingValue] = Field(default_factory=list)
    sent_at: AwareDatetime | None = None
    saved_at: AwareDatetime | None = None
    receipt_attempts: int = 0
    receipt_pending: bool = False
    receipt_failed: bool = Field(default=False, exclude_if=lambda value: not value)
    receipt_retries: int = Field(default=0, exclude_if=lambda value: not value)


async def entry_actor(db: AsyncSession, user_id: UUID) -> User | None:
    user = await active_user_with_page_permission(
        db, user_id, "energy:reports", "operate"
    )
    return user if user and user.feishu_user_id else None


async def _settings_row(db: AsyncSession) -> EnergyBotConfig | None:
    rows = await db.scalars(
        select(EnergyBotConfig).where(EnergyBotConfig.name == SETTINGS_NAME)
    )
    return rows.one_or_none()


def _stored(row: EnergyBotConfig | None) -> StoredEntryCardSettings:
    return (
        StoredEntryCardSettings.model_validate(row.definition)
        if row
        else StoredEntryCardSettings()
    )


async def read_entry_card_settings(
    service: EnergyLedgerService, now: datetime
) -> EntryCardSettings:
    db = service.db
    settings = _stored(await _settings_row(db))
    people = await list_active_user_options(db, require_feishu_user_id=True)
    dates: dict[str, date] = {
        plan.dataset: _plan_date(plan, now) for plan in settings.schedules
    }
    workbook = EnergyWorkbookService(service)
    meters = await source_fields(service)
    fields: dict[str, list[EntryCardFieldOption]] = {}
    for name in SOURCE_CATEGORIES:
        day = dates.get(name, now.astimezone(SHANGHAI).date())
        edits = await workbook.edits(day.year, day.month)
        source = await entry_card_source(edits, name, meters)
        fields[name] = list(source.options.values())
    return EntryCardSettings(
        version=settings.version,
        schedules=[
            EntryCardSchedule.model_validate(item.model_dump(exclude={"active_since"}))
            for item in settings.schedules
        ],
        people=[
            EntryCardPerson(
                id=person.id, name=person.name, department=person.department
            )
            for person in people
        ],
        field_options=fields,
    )


def _targets(routing: EntryCardRouting) -> list[tuple[UUID, list[UUID] | None]]:
    if routing.recipient_id is not None:
        return [(routing.recipient_id, None)]
    return [(item.recipient_id, item.point_ids) for item in routing.assignments]


async def _validate_fields(
    service: EnergyLedgerService, dataset: str, routing: EntryCardRouting, day: date
) -> None:
    if not routing.assignments:
        return
    if dataset in SOURCE_CATEGORIES:
        edits = await EnergyWorkbookService(service).edits(day.year, day.month)
        source = await entry_card_source(
            edits, dataset, await source_fields(service, dataset)
        )
        available = {item.point_id for item in source.options.values()}
        selected = {point for item in routing.assignments for point in item.point_ids}
        if selected <= available:
            return
    raise AppException(
        422,
        "所选字段不属于该原始数据表或已不可填报，请重新分配",
        detail={"error_code": "ENERGY_ENTRY_CARD_FIELDS_INVALID"},
    )


async def _require_recipient(db: AsyncSession, user_id: UUID) -> User:
    actor = await entry_actor(db, user_id)
    if actor is None:
        raise AppException(
            422,
            "收件人需绑定飞书用户 ID 并具有能源报表操作权限",
            detail={"error_code": "ENERGY_ENTRY_CARD_RECIPIENT_INVALID"},
        )
    return actor


async def save_entry_card_settings(
    service: EnergyLedgerService, payload: EntryCardSettingsWrite, now: datetime
) -> EntryCardSettings:
    await service.repo.serialize_write()
    db = service.db
    row = await _settings_row(db)
    current = _stored(row)
    if current.version != payload.version:
        raise AppException(
            409,
            "填报计划已被修改，请重新载入后保存",
            detail={"error_code": "ENERGY_ENTRY_CARD_SETTINGS_CHANGED"},
        )
    previous = {item.dataset: item for item in current.schedules}
    schedules: list[EntryCardPlan] = []
    for item in payload.schedules:
        targets = _targets(item)
        if not targets and item.send_time is None:
            continue
        saved = previous.get(item.dataset)
        if saved and saved.model_dump(exclude={"active_since"}) == item.model_dump():
            schedules.append(saved)
            continue
        await _validate_fields(service, item.dataset, item, _plan_date(item, now))
        for recipient_id, _ in targets:
            await _require_recipient(db, recipient_id)
        schedules.append(EntryCardPlan(**item.model_dump(), active_since=now))
    updated = StoredEntryCardSettings(version=current.version + 1, schedules=schedules)
    if row is None:
        row = EnergyBotConfig(
            id=uuid4(), name=SETTINGS_NAME, created_by=service.actor_id
        )
        db.add(row)
    row.definition = updated.model_dump(mode="json")
    row.updated_by = service.actor_id
    service.revision(
        "entry_card_schedule", row, updated.version, row.definition, "更新飞书填报计划"
    )
    await db.flush()
    return await read_entry_card_settings(service, now)


def _plan_date(plan: EntryCardSchedule, now: datetime) -> date:
    return now.astimezone(SHANGHAI).date() - timedelta(days=int(plan.previous_day))


def due_entry_cards(plan: EntryCardPlan, now: datetime) -> list[EntryCardRun]:
    if not plan.send_time:
        return []
    local_now = now.astimezone(SHANGHAI)
    due_at = datetime.combine(
        local_now.date(), time.fromisoformat(plan.send_time), SHANGHAI
    )
    if not plan.active_since <= due_at <= local_now:
        return []
    return [
        EntryCardRun(
            dataset=plan.dataset,
            reading_date=_plan_date(plan, now),
            target=recipient_id,
            point_ids=point_ids,
            dispatch="daily",
        )
        for recipient_id, point_ids in _targets(plan)
    ]


async def queue_daily_entry_cards(db: AsyncSession, now: datetime) -> None:
    config = await bot_config(db)
    if not config or not BotDefinition.model_validate(config.definition).enabled:
        return
    scheduled_day = now.astimezone(SHANGHAI).date()
    for plan in _stored(await _settings_row(db)).schedules:
        runs = due_entry_cards(plan, now)
        if not runs:
            continue
        # Keep the historical daily key as the transaction's claim for the whole table.
        key = f"entry-card:{scheduled_day}:{plan.dataset}"
        if await _enqueue(db, runs[0], delivery_key=key) is not None:
            for run in runs[1:]:
                await _enqueue(db, run, delivery_key=f"{key}:{run.target}")


async def queue_manual_entry_cards(
    service: EnergyLedgerService, payload: EntryCardSend, now: datetime
) -> list[EnergyNotificationRun]:
    db = service.db
    if payload.reading_date > now.astimezone(SHANGHAI).date():
        raise AppException(
            422,
            "填报日期不能晚于今天",
            detail={"error_code": "ENERGY_ENTRY_CARD_DATE_IN_FUTURE"},
        )
    config = await bot_config(db)
    if not config or not BotDefinition.model_validate(config.definition).enabled:
        raise AppException(
            409,
            "请先启用能源飞书机器人",
            detail={"error_code": "ENERGY_ENTRY_CARD_BOT_DISABLED"},
        )
    routing: EntryCardRouting = payload
    if not _targets(payload):
        plans = _stored(await _settings_row(db)).schedules
        routing = next(
            (item for item in plans if item.dataset == payload.dataset), payload
        )
    targets = _targets(routing)
    if not targets:
        raise AppException(
            422,
            "收件人需绑定飞书用户 ID 并具有能源报表操作权限",
            detail={"error_code": "ENERGY_ENTRY_CARD_RECIPIENT_INVALID"},
        )
    await _validate_fields(service, payload.dataset, routing, payload.reading_date)
    recipients = [
        (await _require_recipient(db, recipient_id), point_ids)
        for recipient_id, point_ids in targets
    ]
    if payload.dataset not in SOURCE_CATEGORIES:
        day = payload.reading_date
        edits = await EnergyWorkbookService(service).edits(day.year, day.month)
        if not edits.feishu_configured(sheet_key(payload.dataset)):
            raise AppException(
                422,
                "该月报表没有配置飞书填报字段",
                detail={
                    "error_code": "ENERGY_ENTRY_CARD_WORKBOOK_FIELDS_MISSING",
                },
            )
    rows: list[EnergyNotificationRun] = []
    for actor, point_ids in recipients:
        data = EntryCardRun(
            dataset=payload.dataset,
            reading_date=payload.reading_date,
            target=actor.id,
            point_ids=point_ids,
            dispatch="manual",
            recipient_name=actor.name,
        )
        row = await _enqueue(db, data, manager_id=service.actor_id)
        if row is None:
            raise AppException(409, "填报卡片已加入发送队列")
        rows.append(row)
    return rows


async def _enqueue(
    db: AsyncSession,
    data: EntryCardRun,
    *,
    delivery_key: str | None = None,
    manager_id: UUID | None = None,
) -> EnergyNotificationRun | None:
    row_id = uuid4()
    statement = (
        insert(EnergyNotificationRun)
        .values(
            id=row_id,
            task_id=row_id,
            delivery_key=delivery_key or f"entry-card:manual:{row_id}",
            status="pending",
            attempts=0,
            definition=data.model_dump(mode="json"),
            created_by=manager_id,
            updated_by=manager_id,
        )
        .on_conflict_do_nothing(index_elements=[EnergyNotificationRun.delivery_key])
        .returning(EnergyNotificationRun)
    )
    row = await db.scalar(statement)
    if isinstance(row, EnergyNotificationRun):
        await wake_entry_card_stage(db, EntryCardStage.SEND)
        return row
    return None
