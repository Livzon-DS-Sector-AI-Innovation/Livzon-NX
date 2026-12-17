"""Preview and manage the owner's personal reminders through versioned automation."""

import re
from hashlib import sha256
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.identity.models import User

from .automation_schema import AutomationDefinitionV1, AutomationStatus, ManualTaskStep
from .automation_service import AgentAutomationService
from .models import AgentAutomation, AgentAutomationTrigger
from .schemas import AgentAutomationTriggerCreate, AgentAutomationUpdate
from .tools import BusinessPreviewChanged

ReminderRepeat = Literal["weekdays", "daily"]
_TIME = r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"
_ZONE = r"^[A-Za-z_]+/[A-Za-z_]+$"
_CRON = re.compile(r"([0-5]?[0-9]) ([01]?[0-9]|2[0-3]) \* \* (\*|1-5)")


class ReminderFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("timezone", check_fields=False)
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                ZoneInfo(value)
            except ZoneInfoNotFoundError as exc:
                raise ValueError("无效的提醒时区") from exc
        return value


class ScheduledReminderInput(ReminderFields):
    title: str = Field(min_length=1, max_length=200, description="用户指定的提醒事项")
    time: str = Field(pattern=_TIME, description="HH:mm")
    repeat: ReminderRepeat = Field(description="工作日为 weekdays，每天为 daily")
    timezone: str = Field(default="Asia/Shanghai", max_length=64, pattern=_ZONE)

    def trigger(self) -> AgentAutomationTriggerCreate:
        hour, minute = map(int, self.time.split(":"))
        days = "1-5" if self.repeat == "weekdays" else "*"
        return AgentAutomationTriggerCreate(
            trigger_type="schedule",
            timezone=self.timezone,
            schedule={"kind": "cron", "cron": f"{minute} {hour} * * {days}"},
        )


class ReminderChange(ReminderFields):
    automation_id: UUID | None = Field(
        default=None,
        description="从本人自动化查询结果取得的提醒 ID",
    )
    reminder_title: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        description="原提醒的完整标题",
    )
    action: Literal["pause", "resume", "update"]
    title: str | None = Field(default=None, min_length=1, max_length=200)
    time: str | None = Field(default=None, pattern=_TIME, description="HH:mm")
    repeat: ReminderRepeat | None = None
    timezone: str | None = Field(default=None, max_length=64, pattern=_ZONE)

    @model_validator(mode="after")
    def validate_change(self) -> "ReminderChange":
        if (self.automation_id is None) == (self.reminder_title is None):
            raise ValueError("请提供提醒 ID 或完整标题，两者只填一项")
        has_changes = any((self.title, self.time, self.repeat, self.timezone))
        if has_changes != (self.action == "update"):
            raise ValueError("修改提醒时须指定新设置，暂停或恢复时只提供提醒 ID")
        return self

    def apply_to(self, current: ScheduledReminderInput) -> ScheduledReminderInput:
        return ScheduledReminderInput.model_validate(
            {
                **current.model_dump(),
                **self.model_dump(
                    include=set(ScheduledReminderInput.model_fields),
                    exclude_none=True,
                ),
            }
        )


class ConfirmedReminderChange(ReminderChange):
    automation_id: UUID
    basis: str = Field(pattern=r"^[0-9a-f]{64}$")


class ReminderPreview(BaseModel):
    summary: str
    confirmation_arguments: dict[str, JsonValue] | None
    display_arguments: dict[str, JsonValue]


class ReminderChangeResult(BaseModel):
    id: UUID
    title: str
    time: str
    repeat: ReminderRepeat
    timezone: str
    status: str


class ScheduledReminderService(AgentAutomationService):
    async def _reminder(
        self,
        db: AsyncSession,
        user: User,
        automation_id: UUID,
        *,
        for_update: bool,
    ) -> tuple[AgentAutomation, AutomationDefinitionV1, ScheduledReminderInput, str]:
        automation = await self._require_owner(
            db,
            user=user,
            automation_id=automation_id,
            for_update=for_update,
        )
        if automation.scope_type != "mine" or automation.status not in {
            AutomationStatus.ENABLED,
            AutomationStatus.PAUSED,
        }:
            raise HTTPException(409, "该任务不是可处理的个人定时提醒")
        version = await self._active_version(db, automation)
        definition = AutomationDefinitionV1.model_validate(version.definition)
        triggers = await self.repo.list_automation_triggers(
            db, automation_ids=[automation_id]
        )
        step = definition.steps[0]
        if (
            len(definition.steps) != 1
            or not isinstance(step, ManualTaskStep)
            or step.key != "reminder"
            or step.title != automation.name
            or len(triggers) != 1
        ):
            raise HTTPException(409, "该任务不是个人定时提醒")
        trigger: AgentAutomationTrigger = triggers[0]
        cron = _CRON.fullmatch(str(trigger.schedule.get("cron", "")))
        if (
            trigger.trigger_type != "schedule"
            or trigger.status != "enabled"
            or cron is None
        ):
            raise HTTPException(409, "该任务不是受支持的个人定时提醒")
        minute, hour, repeat = cron.groups()
        current = ScheduledReminderInput(
            title=step.title,
            time=f"{int(hour):02d}:{int(minute):02d}",
            repeat="weekdays" if repeat == "1-5" else "daily",
            timezone=trigger.timezone,
        )
        basis = sha256(
            f"{version.id}:{trigger.id}:{automation.status}:{current.model_dump_json()}".encode()
        ).hexdigest()
        return automation, definition, current, basis

    async def preview_reminder_change(
        self,
        db: AsyncSession,
        user: User,
        request: ReminderChange,
    ) -> ReminderPreview:
        automation_id = request.automation_id
        if automation_id is None:
            matches = await self.repo.find_owned_automation_ids(
                db,
                owner_id=user.id,
                name=request.reminder_title or "",
            )
            if len(matches) != 1:
                return ReminderPreview(
                    summary=(
                        "找到多个同名任务。请先查询本人提醒，选择要处理的那一项。"
                        if matches
                        else "未找到同名提醒。请核对提醒名称或查询本人提醒。"
                    ),
                    confirmation_arguments=None,
                    display_arguments={},
                )
            automation_id = matches[0]
        automation, _, current, basis = await self._reminder(
            db,
            user,
            automation_id,
            for_update=False,
        )
        updated = request.apply_to(current)
        if (
            request.action == "pause"
            and automation.status == AutomationStatus.PAUSED
            or request.action == "resume"
            and automation.status == AutomationStatus.ENABLED
            or request.action == "update"
            and current == updated
        ):
            return ReminderPreview(
                summary=f"「{current.title}」已是所请求的提醒设置。",
                confirmation_arguments=None,
                display_arguments={},
            )
        action = {"pause": "暂停", "resume": "恢复", "update": "修改"}[request.action]
        schedule = {"weekdays": "工作日（周一至周五）", "daily": "每天"}
        return ReminderPreview(
            summary=f"{action}个人提醒「{current.title}」",
            confirmation_arguments={
                **request.model_dump(
                    mode="json", exclude={"reminder_title"}, exclude_none=True
                ),
                "automation_id": str(automation.id),
                "basis": basis,
            },
            display_arguments={
                "事项": current.title,
                "时间": current.time,
                "重复": schedule[current.repeat],
                "时区": current.timezone,
                "当前状态": "已暂停"
                if automation.status == AutomationStatus.PAUSED
                else "已启用",
                **(
                    {
                        "修改后事项": updated.title,
                        "修改后时间": updated.time,
                        "修改后重复": schedule[updated.repeat],
                        "修改后时区": updated.timezone,
                    }
                    if request.action == "update"
                    else {}
                ),
            },
        )

    async def change_reminder(
        self,
        db: AsyncSession,
        user: User,
        request: ConfirmedReminderChange,
    ) -> ReminderChangeResult:
        async with db.begin_nested():
            automation, definition, current, basis = await self._reminder(
                db,
                user,
                request.automation_id,
                for_update=True,
            )
            if request.basis != basis:
                raise BusinessPreviewChanged()
            updated = request.apply_to(current)
            if request.action == "update":
                was_paused = automation.status == AutomationStatus.PAUSED
                step = definition.steps[0].model_copy(update={"title": updated.title})
                await self.update_automation(
                    db,
                    user=user,
                    automation_id=automation.id,
                    request=AgentAutomationUpdate(
                        definition=definition.model_copy(
                            update={
                                "name": updated.title,
                                "timezone": updated.timezone,
                                "steps": [step],
                            }
                        ),
                        triggers=[updated.trigger()],
                        change_summary="在助手中确认修改个人提醒",
                    ),
                )
                await self.confirm_automation(
                    db, user=user, automation_id=automation.id
                )
                if was_paused:
                    await self.set_enabled(
                        db,
                        user=user,
                        automation_id=automation.id,
                        enabled=False,
                    )
            else:
                if request.action == "resume":
                    # Replace the trigger so a claim from before the pause cannot
                    # create a new notification after the reminder is resumed.
                    await self.repo.replace_automation_triggers(
                        db,
                        automation=automation,
                        actor_id=user.id,
                        triggers=self._trigger_payloads([current.trigger()]),
                    )
                await self.set_enabled(
                    db,
                    user=user,
                    automation_id=automation.id,
                    enabled=request.action == "resume",
                )
            return ReminderChangeResult(
                id=automation.id,
                status=automation.status,
                **updated.model_dump(),
            )
