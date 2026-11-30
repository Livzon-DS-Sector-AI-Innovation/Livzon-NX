"""Per-sheet dispatch configuration and durable daily scheduling."""

from datetime import date, datetime, time, timedelta
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.energy.ledger_models import EnergyBotConfig, EnergyNotificationRun
from app.modules.energy.ledger_notifications import bot_config
from app.modules.energy.ledger_schemas import (
    BotDefinition,
    DirectReadingValue,
    EntryCardPerson,
    EntryCardSchedule,
    EntryCardSend,
    EntryCardSettings,
    EntryCardSettingsWrite,
    EntryDataset,
    LedgerSchema,
)
from app.modules.energy.ledger_service import EnergyLedgerService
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
    kind: Literal["entry_card"] = ENTRY_CARD_KIND
    dataset: EntryDataset
    reading_date: date
    target: UUID
    dispatch: Literal["manual", "daily"]
    app_id: str | None = None
    recipient_name: str | None = None
    feishu_user_id: str | None = None
    fields: dict[str, EntryCardField] = Field(default_factory=dict)
    card_content: str | None = None
    values: list[DirectReadingValue] = Field(default_factory=list)
    receipt_attempts: int = 0
    receipt_pending: bool = False


async def entry_actor(db: AsyncSession, user_id: UUID) -> User | None:
    user = await active_user_with_page_permission(
        db, user_id, "energy:entry", "operate"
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


async def read_entry_card_settings(db: AsyncSession) -> EntryCardSettings:
    settings = _stored(await _settings_row(db))
    people = await list_active_user_options(db, require_feishu_user_id=True)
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
    )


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
        if item.recipient_id is None:
            continue
        saved = previous.get(item.dataset)
        if saved and saved.model_dump(exclude={"active_since"}) == item.model_dump():
            schedules.append(saved)
            continue
        if await entry_actor(db, item.recipient_id) is None:
            raise AppException(
                422,
                f"{item.dataset}收件人需绑定飞书用户 ID 并具有原始数据填写权限",
                detail={"error_code": "ENERGY_ENTRY_CARD_RECIPIENT_INVALID"},
            )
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
    return await read_entry_card_settings(db)


def due_entry_card(plan: EntryCardPlan, now: datetime) -> EntryCardRun | None:
    if not (plan.send_time and plan.recipient_id):
        return None
    local_now = now.astimezone(SHANGHAI)
    due_at = datetime.combine(
        local_now.date(), time.fromisoformat(plan.send_time), SHANGHAI
    )
    if not plan.active_since <= due_at <= local_now:
        return None
    return EntryCardRun(
        dataset=plan.dataset,
        reading_date=local_now.date() - timedelta(days=int(plan.previous_day)),
        target=plan.recipient_id,
        dispatch="daily",
    )


async def queue_daily_entry_cards(db: AsyncSession, now: datetime) -> None:
    config = await bot_config(db)
    if not config or not BotDefinition.model_validate(config.definition).enabled:
        return
    for plan in _stored(await _settings_row(db)).schedules:
        run = due_entry_card(plan, now)
        if run:
            await _enqueue(db, run, scheduled_day=now.astimezone(SHANGHAI).date())


async def queue_manual_entry_card(
    service: EnergyLedgerService, payload: EntryCardSend, now: datetime
) -> EnergyNotificationRun:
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
    plan = next(
        (
            item
            for item in _stored(await _settings_row(db)).schedules
            if item.dataset == payload.dataset
        ),
        None,
    )
    actor = (
        await entry_actor(db, plan.recipient_id) if plan and plan.recipient_id else None
    )
    if not actor:
        raise AppException(
            422,
            "请保存具有原始数据填写权限的飞书收件人",
            detail={"error_code": "ENERGY_ENTRY_CARD_RECIPIENT_INVALID"},
        )
    data = EntryCardRun(
        dataset=payload.dataset,
        reading_date=payload.reading_date,
        target=actor.id,
        dispatch="manual",
        recipient_name=actor.name,
    )
    row = await _enqueue(db, data, manager_id=service.actor_id)
    if row is None:
        raise AppException(409, "填报卡片已加入发送队列")
    return row


async def _enqueue(
    db: AsyncSession,
    data: EntryCardRun,
    *,
    scheduled_day: date | None = None,
    manager_id: UUID | None = None,
) -> EnergyNotificationRun | None:
    row_id = uuid4()
    key = (
        f"entry-card:{scheduled_day}:{data.dataset}"
        if scheduled_day
        else f"entry-card:manual:{row_id}"
    )
    statement = (
        insert(EnergyNotificationRun)
        .values(
            id=row_id,
            task_id=row_id,
            delivery_key=key,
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
    return row if isinstance(row, EnergyNotificationRun) else None
