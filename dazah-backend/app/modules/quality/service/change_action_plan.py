"""Change action plan service layer."""

from __future__ import annotations

import ast
import html
import logging
import uuid
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppException, ForbiddenException, NotFoundException
from app.modules.quality import repository
from app.modules.quality.feishu_notification import (
    send_user_card_with_message_id,
    update_card,
)
from app.modules.quality.models import ChangeActionPlan
from app.modules.quality.page_access import (
    assert_quality_record_department,
    current_change_ledger_type,
    quality_record_page_scope,
)
from app.modules.quality.schemas.change_action_plan import (
    ChangeActionPlanDeleteResult,
    ChangeActionPlanDetail,
    ChangeActionPlanPersonOption,
    ChangeActionPlanReminderConfirmResult,
    ChangeActionPlanReminderRunResult,
    ChangeActionPlanSyncResult,
    CreateChangeActionPlanRequest,
    UpdateChangeActionPlanRequest,
)
from app.modules.quality.service.feishu_record_deletion import (
    FeishuDeleteOutcomeUnknown,
    delete_audited_feishu_record,
)
from app.modules.quality.service.quality_change import resolve_change_ledger_type
from app.modules.quality.service.quality_notification_settings import (
    DEFAULT_LEAD_DAYS,
    ChangeActionPlanDueConfig,
    load_change_action_plan_due_config,
)
from app.platform.audit.service import record_audit_log
from app.platform.identity.data_scope import DepartmentScope
from app.platform.integrations.feishu.bitable import (
    BitableClient,
    _to_ms_timestamp,
    fields_need_union_user_id,
)
from app.platform.integrations.feishu.client import FeishuApiError
from app.platform.integrations.feishu.contact import get_all_users

logger = logging.getLogger(__name__)
settings = get_settings()

_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

FINISHED_PLAN_STATUSES = ("已完成", "已关闭", "已确认")

_PLAN_FEISHU_FIELDS = {
    "project_name": "项目名称",
    "change_code": "变更控制号",
    "related_work": "涉及工作",
    "status": "状态",
    "delay_flag": "未完成是否延期",
    "deadline_date": "项目截止时间",
    "delayed_deadline_date": "延期后的日期",
}
_PLAN_DATE_FIELDS = {"deadline_date", "delayed_deadline_date"}
_PLAN_PEOPLE_FIELDS = {"owner": "总负责人", "director": "部门负责人"}


def _source_key(client: BitableClient, table_id: str) -> str:
    return sha256(f"{client.app_token}\0{table_id}".encode()).hexdigest()


def _record_version(record: dict[str, Any]) -> datetime | None:
    value = record.get("last_modified_time")
    if type(value) is not int or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value / 1000, tz=UTC)
    except (OSError, OverflowError, ValueError):
        return None


def _parse_date_value(value: Any) -> date | None:
    if value in (None, "", []):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value) / 1000, tz=_SHANGHAI_TZ).date()
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if raw.isdigit():
            return datetime.fromtimestamp(int(raw) / 1000, tz=_SHANGHAI_TZ).date()
        return date.fromisoformat(raw.replace("/", "-"))
    return None


def _extract_user_info(value: Any) -> tuple[str | None, str | None, str | None]:
    if value in (None, "", []):
        return None, None, None
    if isinstance(value, list) and value:
        first = value[0]
        if isinstance(first, dict):
            return (
                first.get("name") or first.get("en_name") or first.get("display_name"),
                first.get("id")
                or first.get("user_id")
                or first.get("open_id")
                or first.get("union_id"),
                first.get("avatar_url") or None,
            )
        return str(first), None, None
    if isinstance(value, dict):
        return (
            value.get("name") or value.get("display_name"),
            value.get("id") or value.get("user_id") or value.get("open_id"),
            value.get("avatar_url") or None,
        )
    return str(value), None, None


def _normalize_feishu_text(value: Any) -> str | None:
    if value in (None, "", []):
        return None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if raw.startswith("[{") or raw.startswith("{"):
            try:
                parsed = ast.literal_eval(raw)
            except (ValueError, SyntaxError):
                return raw
            normalized = _normalize_feishu_text(parsed)
            return normalized if normalized not in (None, "") else raw
        return raw
    if isinstance(value, list):
        parts = []
        for item in value:
            normalized = _normalize_feishu_text(item)
            if normalized:
                parts.append(normalized)
        return "".join(parts).strip() or None
    if isinstance(value, dict):
        text_value = value.get("text")
        if isinstance(text_value, str) and text_value.strip():
            return text_value.strip()
        name_value = (
            value.get("name") or value.get("display_name") or value.get("en_name")
        )
        if isinstance(name_value, str) and name_value.strip():
            return name_value.strip()
        if "link" in value and isinstance(value["link"], str) and value["link"].strip():
            return value["link"].strip()
        return None
    return str(value).strip() or None


async def _build_user_field(
    db: AsyncSession,
    user_id: str | None,
) -> list[dict[str, str]] | None:
    from app.modules.quality.service.person_directory import resolve_person_write_id

    resolved_user_id = await resolve_person_write_id(db, user_id)
    if not resolved_user_id:
        return None
    return [{"id": resolved_user_id}]


def _normalize_search_value(value: Any) -> str:
    return str(value or "").strip().lower()


def _match_person_score(user: dict[str, Any], keyword: str) -> int | None:
    name = _normalize_search_value(user.get("name"))
    if not name or not user.get("open_id"):
        return None

    if name == keyword:
        return 0
    if name.startswith(keyword):
        return 1
    if keyword in name:
        return 2

    # 拼音/英文名匹配（en_name，如 ZhenNingNing）
    en_name = _normalize_search_value(user.get("en_name"))
    if en_name:
        if en_name.startswith(keyword):
            return 1
        if keyword in en_name:
            return 2

    secondary_fields = (
        user.get("mobile"),
        user.get("email"),
        user.get("job_title"),
        user.get("employee_no"),
    )
    if any(keyword in _normalize_search_value(field) for field in secondary_fields):
        return 3

    return None


async def search_change_action_plan_person_options(
    keyword: str,
    limit: int = 20,
) -> list[ChangeActionPlanPersonOption]:
    normalized_keyword = keyword.strip().lower()
    if not normalized_keyword:
        return []

    users = await get_all_users()
    matched_users: list[tuple[int, str, dict[str, Any]]] = []
    seen_open_ids: set[str] = set()

    for user in users:
        open_id = str(user.get("open_id") or "").strip()
        if not open_id or open_id in seen_open_ids:
            continue

        score = _match_person_score(user, normalized_keyword)
        if score is None:
            continue

        seen_open_ids.add(open_id)
        matched_users.append((score, str(user.get("name") or ""), user))

    matched_users.sort(key=lambda item: (item[0], item[1]))
    limited_users = matched_users[:limit]

    return [
        ChangeActionPlanPersonOption(
            open_id=str(user.get("open_id") or ""),
            name=str(user.get("name") or ""),
            user_id=str(user.get("user_id") or "") or None,
            mobile=str(user.get("mobile") or "") or None,
            email=str(user.get("email") or "") or None,
            job_title=str(user.get("job_title") or "") or None,
        )
        for _, _, user in limited_users
    ]


class ChangeActionPlanFeishuSync:
    async def _resolve_runtime(
        self, db: AsyncSession, *, direction: str = "push"
    ) -> tuple[BitableClient, str] | tuple[None, None]:
        from app.modules.quality.service import (
            quality_feishu_sync as feishu_sync_service,
        )

        runtime = await feishu_sync_service.feishu_sync._resolve_runtime(db)
        entity = runtime.get_entity_config("change_action_plan", direction=direction)
        if (
            not runtime.is_enabled()
            or not entity
            or not entity.app_token
            or not entity.table_id
        ):
            return None, None
        return (
            BitableClient(
                app_token=entity.app_token,
                app_id=runtime.app_id,
                app_secret=runtime.app_secret,
            ),
            entity.table_id,
        )

    async def build_fields(
        self,
        db: AsyncSession,
        plan: ChangeActionPlan,
        *,
        field_names: set[str] | None,
    ) -> dict[str, Any]:
        creating = not plan.feishu_record_id
        fields: dict[str, Any] = {}
        for name, label in _PLAN_FEISHU_FIELDS.items():
            if not creating and field_names is not None and name not in field_names:
                continue
            value = getattr(plan, name)
            if creating and value is None:
                continue
            fields[label] = (
                _to_ms_timestamp(value)
                if name in _PLAN_DATE_FIELDS and value
                else value
            )
        if creating:
            for role, label in _PLAN_PEOPLE_FIELDS.items():
                person = getattr(plan, f"{role}_user_id") or getattr(
                    plan, f"{role}_name"
                )
                if not person:
                    continue
                member = await _build_user_field(db, person)
                if member is None:
                    raise AppException(message=f"飞书无法识别{label}，请核对人员后重试")
                fields[label] = member
        return fields

    async def search_records(
        self,
        db: AsyncSession,
    ) -> tuple[str, list[dict[str, Any]]]:
        client, table_id = await self._resolve_runtime(db, direction="pull")
        if not client or not table_id:
            raise AppException(message="变更计划飞书回拉未启用", status_code=409)
        source_key = _source_key(client, table_id)
        # 跟随 page_token 翻页取全量，单页上限 500，超过会漏记录
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            try:
                page = await client.search_records_page(
                    table_id,
                    page_size=500,
                    page_token=page_token,
                    user_id_type="union_id",
                    automatic_fields=True,
                )
            except Exception as exc:
                logger.warning(
                    "Change action plan Feishu pull failed: error_type=%s",
                    type(exc).__name__,
                )
                raise AppException(
                    message="飞书变更计划暂时无法读取", status_code=502
                ) from None
            items.extend(page["items"])
            if not page["has_more"] or not page.get("page_token"):
                return source_key, items
            page_token = page["page_token"]

    async def _read_versioned_record(
        self, client: BitableClient, table_id: str, record_id: str, user_id_type: str
    ) -> tuple[dict[str, Any], datetime]:
        try:
            record = await client.get_record(
                table_id,
                record_id,
                user_id_type=user_id_type,
                automatic_fields=True,
                retry=False,
            )
        except Exception as exc:
            logger.warning(
                "Change plan Feishu read failed: error_type=%s", type(exc).__name__
            )
            raise AppException(message="飞书版本读取失败，请核对后重试") from None
        if record.get("record_id") != record_id:
            raise AppException(message="飞书返回的记录标识与回写目标不符")
        version = _record_version(record)
        if version is None:
            raise AppException(message="飞书未返回可确认的记录版本，请核对后重试")
        return record, version

    async def upsert_record(
        self,
        db: AsyncSession,
        plan: ChangeActionPlan,
        *,
        field_names: set[str] | None = None,
        automatic: bool,
    ) -> str | None:
        client, table_id = await self._resolve_runtime(db)
        if not client or not table_id:
            raise AppException(message="变更计划飞书同步未启用")

        source_key = _source_key(client, table_id)
        if (
            plan.feishu_source_key or plan.feishu_create_fields
        ) and plan.feishu_source_key != source_key:
            raise AppException(message="飞书表来源已变更，请核对计划关联")

        if plan.feishu_create_fields or not plan.feishu_record_id:
            return await self._recover_creation(db, plan, client, table_id, automatic)
        return await self._update_linked_record(
            db, plan, client, table_id, plan.feishu_record_id, field_names, automatic
        )

    async def _confirm_write_version(
        self,
        client: BitableClient,
        table_id: str,
        record_id: str,
        fields: dict[str, Any],
        record: dict[str, Any],
        *,
        user_id_type: str,
        before: datetime | None = None,
    ) -> datetime:
        version = _record_version(record)
        if (
            version is None
            or (before is not None and version <= before)
            or not _write_fields_match(fields, record.get("fields"))
        ):
            confirmed, version = await self._read_versioned_record(
                client, table_id, record_id, user_id_type
            )
            if (before is not None and version <= before) or not _write_fields_match(
                fields, confirmed.get("fields")
            ):
                raise AppException(message="飞书未确认回写后的字段和版本，请核对后重试")
        return version

    async def _update_linked_record(
        self,
        db: AsyncSession,
        plan: ChangeActionPlan,
        client: BitableClient,
        table_id: str,
        record_id: str,
        field_names: set[str] | None,
        automatic: bool,
    ) -> str:
        fields = await self.build_fields(db, plan, field_names=field_names)
        applied = plan.feishu_source_updated_at
        if automatic and applied is None:
            raise AppException(message="缺少已确认的飞书版本，请核对后回写")
        user_id_type = "union_id" if fields_need_union_user_id(fields) else "open_id"
        remote, before = await self._read_versioned_record(
            client, table_id, record_id, user_id_type
        )
        if applied is not None and before < applied:
            raise AppException(message="飞书返回的记录版本早于上次确认版本")
        if automatic and applied != before:
            raise AppException(message="飞书计划在上次同步后已修改，请核对后确认回写")
        plan.feishu_source_key = _source_key(client, table_id)
        if _write_fields_match(fields, remote.get("fields")):
            plan.feishu_source_updated_at = before
            return record_id
        record = await client.update_record(
            table_id,
            record_id,
            fields,
            user_id_type=user_id_type,
            retry=False,
        )
        if (record.get("record_id") or record_id) != record_id:
            raise AppException(message="飞书回执的记录标识不符，请核对回写结果")
        plan.feishu_source_updated_at = await self._confirm_write_version(
            client,
            table_id,
            record_id,
            fields,
            record,
            user_id_type=user_id_type,
            before=before,
        )
        return record_id

    async def _recover_creation(
        self,
        db: AsyncSession,
        plan: ChangeActionPlan,
        client: BitableClient,
        table_id: str,
        automatic: bool,
    ) -> str | None:
        original_fields = plan.feishu_create_fields
        if original_fields is None:
            raise AppException(message="缺少历史新建请求，请先核对飞书记录并拉取")
        if not original_fields:
            plan.feishu_create_fields = await self.build_fields(
                db, plan, field_names=None
            )
            plan.feishu_source_key = _source_key(client, table_id)
            plan.sync_status = "pending"
            plan.sync_error = None
            # Persist the exact request and destination before the first remote write.
            plan = await _commit_and_lock_plan(db, plan)
            if plan.feishu_record_id or (automatic and plan.sync_status != "pending"):
                return None
            original_fields = plan.feishu_create_fields
            if not original_fields or plan.feishu_source_key != _source_key(
                client, table_id
            ):
                raise AppException(message="飞书新建请求来源无法确认，请核对后重试")

        user_id_type = (
            "union_id" if fields_need_union_user_id(original_fields) else "open_id"
        )
        record: dict[str, Any] = {}
        record_id = plan.feishu_record_id
        if not record_id:
            try:
                record = await client.create_record(
                    table_id,
                    original_fields,
                    user_id_type=user_id_type,
                    retry=False,
                    client_token=str(plan.id),
                )
            except FeishuApiError as exc:
                if exc.code in (1255006, 1254608):
                    raise AppException(
                        message="飞书未返回已提交记录的标识，请核对原始新建结果"
                    ) from None
                raise
            returned_id = record.get("record_id")
            if not isinstance(returned_id, str) or not returned_id.strip():
                raise AppException(message="飞书未确认记录标识，请核对新建结果")
            if await repository.get_change_action_plan_by_feishu_record_id(
                db, returned_id
            ):
                raise AppException(message="飞书返回的记录已关联其他计划，请核对后重试")
            # Once a receipt supplies the identity, do not repeat POST to verify it.
            record_id = plan.feishu_record_id = returned_id

        plan.feishu_source_updated_at = await self._confirm_write_version(
            client,
            table_id,
            record_id,
            original_fields,
            record,
            user_id_type=user_id_type,
        )
        current_fields = await self.build_fields(db, plan, field_names=None)
        plan.feishu_create_fields = None
        plan.pending_feishu_fields = sorted(
            name
            for name, label in _PLAN_FEISHU_FIELDS.items()
            if current_fields[label] != original_fields.get(label)
        )
        if not plan.pending_feishu_fields:
            return record_id

        plan.sync_status = "pending"
        plan.sync_error = None
        # A subsequent PUT may fail. Preserve the recovered ID before sending it.
        plan = await _commit_and_lock_plan(db, plan)
        if plan.sync_status != "pending" or not plan.pending_feishu_fields:
            return None
        return await self._update_linked_record(
            db, plan, client, table_id, record_id, set(plan.pending_feishu_fields), True
        )

    async def delete_record(
        self,
        db: AsyncSession,
        record_id: str,
        *,
        source_key: str | None = None,
        actor_user_id: uuid.UUID | None = None,
    ) -> bool:
        client, table_id = await self._resolve_runtime(db)
        if client is None or table_id is None:
            return False
        if source_key is not None and source_key != _source_key(client, table_id):
            raise AppException(message="飞书表来源已变更，请核对计划关联")
        await delete_audited_feishu_record(
            db,
            client=client,
            entity_code="change_action_plan",
            table_id=table_id,
            record_id=record_id,
            actor_user_id=actor_user_id,
        )
        return True


feishu_sync = ChangeActionPlanFeishuSync()


def _write_fields_match(expected: dict[str, Any], actual: Any) -> bool:
    if not isinstance(actual, dict):
        return False
    dates = {_PLAN_FEISHU_FIELDS[name] for name in _PLAN_DATE_FIELDS}
    for label, value in expected.items():
        received = actual.get(label)
        if label in _PLAN_PEOPLE_FIELDS.values():
            if not isinstance(received, list) or len(received) != 1:
                return False
            if _extract_user_info(received)[1] != value[0]["id"]:
                return False
        elif label in dates:
            try:
                if _parse_date_value(received) != _parse_date_value(value):
                    return False
            except (ValueError, OverflowError, OSError):
                return False
        elif _normalize_feishu_text(received) != _normalize_feishu_text(value):
            return False
    return True


def _get_effective_deadline(plan: ChangeActionPlan) -> date | None:
    return plan.delayed_deadline_date or plan.deadline_date


def _is_finished(plan: ChangeActionPlan) -> bool:
    return (plan.status or "").strip() in FINISHED_PLAN_STATUSES


def _is_due_for_reminder(
    plan: ChangeActionPlan,
    *,
    today: date,
    lead_days: int = 3,
) -> bool:
    effective_deadline = _get_effective_deadline(plan)
    if not effective_deadline:
        return False
    return effective_deadline - timedelta(days=lead_days) <= today


def _was_reminded_within_interval(
    plan: ChangeActionPlan,
    *,
    today: date,
    interval_days: int = 1,
) -> bool:
    if not plan.last_reminded_at:
        return False
    reminded_date = plan.last_reminded_at.astimezone(UTC).date()
    return (today - reminded_date).days < max(interval_days, 1)


def _is_past_send_time(
    send_time: str,
    *,
    now: datetime | None = None,
) -> bool:
    """当前上海时间是否已到当天发送时间。"""
    current = now or datetime.now(_SHANGHAI_TZ)
    try:
        hour_text, minute_text = str(send_time).split(":")
        hour, minute = int(hour_text), int(minute_text)
    except (ValueError, AttributeError):
        logger.warning("变更计划提醒发送时间格式非法：%r，按已到时间处理", send_time)
        return True
    return (current.hour, current.minute) >= (hour, minute)


def _get_reminder_recipient(plan: ChangeActionPlan) -> tuple[str | None, str | None]:
    if plan.owner_user_id:
        return plan.owner_user_id, plan.owner_name
    if plan.director_user_id:
        return plan.director_user_id, plan.director_name
    return None, None


def _build_reminder_confirm_url(plan_id: uuid.UUID) -> str:
    base_url = settings.FRONTEND_URL.rstrip("/")
    return (
        f"{base_url}/api/v1/quality/change-action-plans/"
        f"{plan_id}/reminders/confirm-page"
    )


def _build_reminder_markdown(plan: ChangeActionPlan, *, lead_days: int = 3) -> str:
    deadline = _get_effective_deadline(plan)
    deadline_text = deadline.isoformat() if deadline else "未设置"
    owner_name = plan.owner_name or "未设置"
    director_name = plan.director_name or "未设置"
    return (
        f"**变更控制号：**{plan.change_code}\n"
        f"**项目名称：**{plan.project_name}\n"
        f"**涉及工作：**{plan.related_work or '（无）'}\n"
        f"**负责人：**{owner_name}\n"
        f"**部门负责人：**{director_name}\n"
        f"**截止日期：**{deadline_text}\n"
        f"当前已进入到期前 {lead_days} 天提醒窗口，请及时处理并确认。"
    )


def _build_reminder_card_payload(
    plan: ChangeActionPlan,
    *,
    confirmed: bool,
    confirmed_by: str | None = None,
    lead_days: int = 3,
) -> dict[str, Any]:
    content = _build_reminder_markdown(plan, lead_days=lead_days)
    if confirmed:
        confirmation_text = confirmed_by or "已确认"
        content = f"{content}\n\n**确认状态：**{confirmation_text}"
        return {
            "config": {"wide_screen_mode": True},
            "header": {
                "title": {"tag": "plain_text", "content": "变更计划提醒已确认"},
                "template": "green",
            },
            "elements": [
                {"tag": "markdown", "content": content},
            ],
        }

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": "变更计划到期提醒"},
            "template": "orange",
        },
        "elements": [
            {"tag": "markdown", "content": content},
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "已确认"},
                        "type": "primary",
                        "url": _build_reminder_confirm_url(plan.id),
                    }
                ],
            },
        ],
    }


async def _send_reminder_card(
    plan: ChangeActionPlan,
    *,
    fallback_recipients: list[dict[str, str | None]] | None = None,
    lead_days: int = 3,
) -> str | None:
    recipient_open_id, _ = _get_reminder_recipient(plan)
    if recipient_open_id:
        targets: list[str] = [recipient_open_id]
    else:
        # 兜底：计划未配置负责人时，发送给通知设置中的默认接收人
        targets = [
            str(item.get("open_id")).strip()
            for item in (fallback_recipients or [])
            if str(item.get("open_id") or "").strip()
        ]
    if not targets:
        logger.warning("变更计划 %s 未配置负责人飞书账号，无法发送提醒", plan.id)
        return None

    card = _build_reminder_card_payload(plan, confirmed=False, lead_days=lead_days)
    content = _build_reminder_markdown(plan, lead_days=lead_days)
    first_message_id: str | None = None
    for target in targets:
        try:
            message_id = await send_user_card_with_message_id(
                target,
                title="变更计划到期提醒",
                content=content,
                elements=card["elements"][1:],
            )
        except Exception as e:
            logger.warning("变更计划 %s 飞书提醒发送异常: %s", plan.id, e)
            continue
        if message_id:
            if first_message_id is None:
                first_message_id = message_id
        else:
            logger.warning(
                "变更计划 %s 飞书提醒发送失败（机器人可能无权限），接收人=%s",
                plan.id,
                target,
            )
    return first_message_id


async def _patch_confirmation_card(plan: ChangeActionPlan) -> None:
    if not plan.reminder_message_id:
        return
    card = _build_reminder_card_payload(
        plan,
        confirmed=True,
        confirmed_by=plan.reminder_confirmed_by,
    )
    await update_card(plan.reminder_message_id, card)


async def _resolve_plan_link(
    db: AsyncSession,
    *,
    change_id: uuid.UUID | None,
    change_code: str | None,
) -> tuple[uuid.UUID | None, str]:
    code = change_code.strip() if change_code is not None else None
    scope = await quality_record_page_scope(db)
    if change_id:
        change = await repository.get_change_by_id(db, change_id)
        if change is None:
            raise NotFoundException(resource="变更")
    else:
        change = (
            await repository.get_change_by_code_include_deleted(db, code)
            if code
            else None
        )
        if change is None:
            if current_change_ledger_type() == "file" or (
                scope is not None and not scope.is_all
            ):
                raise NotFoundException(resource="变更")
            return None, code or ""
    if change.is_deleted:
        raise NotFoundException(resource="变更")
    resolve_change_ledger_type(change.change_type)
    if scope is not None and not scope.allows(change.applicant_department):
        raise ForbiddenException(message="变更记录不在当前页面授权的部门范围内")
    if code is not None and code != change.change_code:
        raise AppException(message="变更记录与变更控制号不一致", status_code=409)
    return change.id, change.change_code


async def _get_plan_for_update(
    db: AsyncSession, plan_id: uuid.UUID
) -> ChangeActionPlan:
    scope = await quality_record_page_scope(db)
    plan = await repository.get_change_action_plan_by_id(
        db,
        plan_id,
        scope=scope or DepartmentScope(is_all=True),
        change_type=current_change_ledger_type(),
        for_update=True,
    )
    if plan is None:
        if scope is not None and (
            not scope.is_all or current_change_ledger_type() is not None
        ):
            existing = await repository.get_change_action_plan_by_id(
                db, plan_id, scope=DepartmentScope(is_all=True)
            )
            if existing is not None:
                raise ForbiddenException(message="变更计划不在当前页面授权范围内")
        raise NotFoundException(resource="变更行动计划", resource_id=str(plan_id))
    return plan


async def _commit_and_lock_plan(
    db: AsyncSession, plan: ChangeActionPlan
) -> ChangeActionPlan:
    plan_id = plan.id
    await db.commit()
    return await _get_plan_for_update(db, plan_id)


def _serialize_plan(plan: ChangeActionPlan) -> dict[str, Any]:
    data = ChangeActionPlanDetail.model_validate(plan).model_dump()
    if plan.sync_status == "failed" and plan.pending_feishu_fields is None:
        if not plan.feishu_record_id and plan.feishu_create_fields is None:
            data["sync_error"] = "缺少历史新建请求，请先核对飞书记录并拉取"
        else:
            data["sync_error"] = "飞书回写失败，请核对历史同步结果后重试"
    for field_name in (
        "change_code",
        "project_name",
        "related_work",
        "owner_name",
        "director_name",
        "status",
        "delay_flag",
    ):
        data[field_name] = _normalize_feishu_text(data.get(field_name))
    return data


DUE_STATUS_MAX_LEAD_DAYS = 60


async def get_change_action_plan_due_status(
    db: AsyncSession,
    *,
    lead_days: int | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """变更计划逾期/临期明细，供仪表盘卡片与弹窗共用。

    逾期：未完成且有效截止日（延期后日期优先）早于今天；
    临期：未完成且有效截止日在今天起 lead_days 天内（含当天）。
    lead_days 未传时取到期提醒配置，供卡片与提醒口径保持一致。
    """
    today = today or datetime.now(UTC).date()
    scope = await quality_record_page_scope(db)
    try:
        config = await load_change_action_plan_due_config(db)
        default_lead_days = int(config.lead_days or DEFAULT_LEAD_DAYS)
    except Exception:  # noqa: BLE001 —— 配置表异常时退回默认窗口，不阻塞仪表盘
        default_lead_days = DEFAULT_LEAD_DAYS
    window = default_lead_days if lead_days is None else int(lead_days)
    window = max(1, min(window, DUE_STATUS_MAX_LEAD_DAYS))

    items, total_count = await repository.get_change_action_plans(
        db,
        page=1,
        page_size=9999,
        scope=scope or DepartmentScope(is_all=True),
        change_type=current_change_ledger_type(),
    )
    overdue: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    confirmed_count = 0
    for plan in items:
        if plan.reminder_confirmed_at is not None:
            confirmed_count += 1
        if _is_finished(plan):
            continue
        effective_deadline = _get_effective_deadline(plan)
        if effective_deadline is None:
            continue
        days_offset = (effective_deadline - today).days
        entry = _serialize_plan(plan)
        entry["days_offset"] = days_offset
        if days_offset < 0:
            overdue.append(entry)
        elif days_offset <= window:
            due_soon.append(entry)
    overdue.sort(key=lambda entry: entry["days_offset"])
    due_soon.sort(key=lambda entry: entry["days_offset"])
    return {
        "today": today.isoformat(),
        "lead_days": window,
        "overdue": overdue,
        "due_soon": due_soon,
        "total_count": int(total_count),
        "confirmed_count": confirmed_count,
    }


async def find_due_change_action_plan_reminders(
    db: AsyncSession,
    *,
    today: date | None = None,
    respect_send_time: bool = True,
    config: ChangeActionPlanDueConfig | None = None,
) -> list[ChangeActionPlan]:
    today = today or datetime.now(UTC).date()
    notification_config = config or await load_change_action_plan_due_config(db)
    if not notification_config.is_enabled:
        logger.info("变更计划到期提醒通知已停用，跳过扫描")
        return []
    if respect_send_time and not _is_past_send_time(notification_config.send_time):
        return []

    lead_days = notification_config.lead_days
    interval_days = notification_config.repeat_interval_days
    scope = await quality_record_page_scope(db)
    items, _ = await repository.get_change_action_plans(
        db,
        page=1,
        page_size=500,
        scope=scope or DepartmentScope(is_all=True),
        change_type=current_change_ledger_type(),
    )
    due_items: list[ChangeActionPlan] = []
    for item in items:
        if not item.reminder_enabled or item.reminder_confirmed_at is not None:
            continue
        if _is_finished(item):
            continue
        if not _is_due_for_reminder(item, today=today, lead_days=lead_days):
            continue
        if _was_reminded_within_interval(
            item, today=today, interval_days=interval_days
        ):
            continue
        due_items.append(item)
    return due_items


async def send_change_action_plan_reminder(
    db: AsyncSession,
    plan: ChangeActionPlan,
    *,
    force: bool = False,
    config: ChangeActionPlanDueConfig | None = None,
) -> str | None:
    today = datetime.now(UTC).date()
    notification_config = config or await load_change_action_plan_due_config(db)
    if not notification_config.is_enabled:
        logger.warning("变更计划提醒通知已停用，跳过发送 plan=%s", plan.id)
        return None
    lead_days = notification_config.lead_days
    interval_days = notification_config.repeat_interval_days
    if not plan.reminder_enabled:
        logger.warning("变更计划 %s 未启用提醒", plan.id)
        return None
    if plan.reminder_confirmed_at is not None:
        logger.info("变更计划 %s 已确认，跳过提醒", plan.id)
        return None
    if _is_finished(plan):
        logger.info("变更计划 %s 已完成，跳过提醒", plan.id)
        return None
    if not force and not _is_due_for_reminder(plan, today=today, lead_days=lead_days):
        logger.debug("变更计划 %s 尚未进入到期前 %s 天提醒窗口", plan.id, lead_days)
        return None
    if not force and _was_reminded_within_interval(
        plan, today=today, interval_days=interval_days
    ):
        logger.debug("变更计划 %s 距上次提醒未超过间隔 %s 天", plan.id, interval_days)
        return None

    message_id = await _send_reminder_card(
        plan,
        fallback_recipients=notification_config.fallback_recipients,
        lead_days=lead_days,
    )
    if not message_id:
        return None

    await repository.update_change_action_plan(
        db,
        plan,
        {
            "reminder_status": "reminded",
            "last_reminded_at": datetime.now(UTC),
            "reminder_message_id": message_id,
        },
    )
    return message_id


async def run_change_action_plan_reminders(
    db: AsyncSession,
    *,
    today: date | None = None,
) -> ChangeActionPlanReminderRunResult:
    # 手动批量执行：忽略每日发送时间窗（立即执行），但仍受开关与提醒窗口约束
    due_items = await find_due_change_action_plan_reminders(
        db,
        today=today,
        respect_send_time=False,
    )
    reminded = 0
    failed = 0

    for item in due_items:
        try:
            await send_change_action_plan_reminder(db, item)
            reminded += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            logger.warning(
                "Failed to send change action plan reminder: plan=%s error=%s",
                item.id,
                exc,
            )

    await db.commit()
    return ChangeActionPlanReminderRunResult(
        scanned=len(due_items),
        reminded=reminded,
        failed=failed,
    )


async def send_change_action_plan_reminder_for_plan(
    db: AsyncSession,
    plan_id: uuid.UUID,
) -> dict[str, Any]:
    plan = await _get_plan_for_update(db, plan_id)

    await send_change_action_plan_reminder(db, plan, force=True)
    await db.commit()
    result = await db.execute(
        select(ChangeActionPlan).where(ChangeActionPlan.id == plan.id)
    )
    plan = result.scalar_one()
    return _serialize_plan(plan)


async def confirm_change_action_plan_reminder(
    db: AsyncSession,
    plan_id: uuid.UUID,
    *,
    confirmed_by: str,
) -> ChangeActionPlanReminderConfirmResult:
    plan = await _get_plan_for_update(db, plan_id)

    if plan.reminder_confirmed_at is None:
        confirmed_at = datetime.now(UTC)
        await repository.update_change_action_plan(
            db,
            plan,
            {
                "reminder_status": "confirmed",
                "reminder_confirmed_at": confirmed_at,
                "reminder_confirmed_by": confirmed_by,
            },
        )
        await db.commit()
        result = await db.execute(
            select(ChangeActionPlan).where(ChangeActionPlan.id == plan.id)
        )
        plan = result.scalar_one()
        await _patch_confirmation_card(plan)

    return ChangeActionPlanReminderConfirmResult(
        success=True,
        reminder_status=plan.reminder_status,
        reminder_confirmed_at=plan.reminder_confirmed_at,
        reminder_confirmed_by=plan.reminder_confirmed_by,
    )


async def render_change_action_plan_reminder_confirmation_page(
    db: AsyncSession,
    plan_id: uuid.UUID,
    *,
    confirmed_by: str,
) -> str:
    result = await confirm_change_action_plan_reminder(
        db,
        plan_id,
        confirmed_by=confirmed_by,
    )
    confirmed_by_text = html.escape(result.reminder_confirmed_by or confirmed_by)
    confirmed_at_text = (
        result.reminder_confirmed_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
        if result.reminder_confirmed_at
        else "-"
    )
    return f"""
<!DOCTYPE html>
<html lang="zh-CN">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>变更计划提醒确认</title>
    <style>
      body {{
        font-family: Arial, sans-serif;
        background: #f5f7fa;
        margin: 0;
        padding: 40px 16px;
      }}
      .card {{
        max-width: 520px;
        margin: 0 auto;
        background: #fff;
        border-radius: 12px;
        padding: 24px;
        box-shadow: 0 8px 24px rgba(0, 0, 0, 0.08);
      }}
      h1 {{
        margin: 0 0 12px;
        font-size: 24px;
        color: #1677ff;
      }}
      p {{
        margin: 8px 0;
        color: #333;
        line-height: 1.6;
      }}
    </style>
  </head>
  <body>
    <div class="card">
      <h1>已确认</h1>
      <p>变更计划提醒已确认，系统将停止后续重复提醒。</p>
      <p><strong>确认人：</strong>{confirmed_by_text}</p>
      <p><strong>确认时间：</strong>{confirmed_at_text}</p>
      <p>当前页面可直接关闭。</p>
    </div>
  </body>
</html>
"""


async def _mark_sync_success(
    db: AsyncSession, plan: ChangeActionPlan, record_id: str | None
) -> None:
    await repository.update_change_action_plan(
        db,
        plan,
        {
            "feishu_record_id": record_id or plan.feishu_record_id,
            "sync_status": "synced",
            "sync_error": None,
            "pending_feishu_fields": [],
            "feishu_create_fields": None,
            "last_synced_at": datetime.now(UTC),
        },
    )


async def _mark_sync_failed(
    db: AsyncSession, plan: ChangeActionPlan, exc: Exception
) -> None:
    if isinstance(exc, AppException):
        message = exc.message
    elif isinstance(exc, FeishuApiError) and exc.code == 1254066:
        message = "飞书拒绝人员字段，请核对所选人员后重试"
    elif isinstance(exc, FeishuApiError):
        message = "飞书拒绝变更计划写入，请核对远端数据与权限"
    else:
        message = "飞书未确认写入结果，请核对飞书记录后重试"
    logger.warning(
        "Change action plan sync failed: plan_id=%s error_type=%s",
        plan.id,
        type(exc).__name__,
    )
    await repository.update_change_action_plan(
        db,
        plan,
        {
            "sync_status": "failed",
            "sync_error": message,
        },
    )


async def _sync_plan_to_feishu(
    db: AsyncSession, plan: ChangeActionPlan, *, automatic: bool = False
) -> None:
    if automatic and plan.sync_status != "pending":
        return
    pending_fields = plan.pending_feishu_fields
    if automatic and plan.feishu_record_id and not pending_fields:
        return
    field_names = set(pending_fields) if pending_fields else None
    try:
        record_id = await feishu_sync.upsert_record(
            db, plan, field_names=field_names, automatic=automatic
        )
    except (SQLAlchemyError, NotFoundException, ForbiddenException):
        raise
    except Exception as exc:
        await _mark_sync_failed(db, plan, exc)
    else:
        if record_id is not None:
            await _mark_sync_success(db, plan, record_id)


async def _finish_plan_save(
    db: AsyncSession, plan: ChangeActionPlan, *, automatic: bool
) -> dict[str, Any]:
    # Commit local intent before Feishu can accept a write. Reacquire the row to
    # send the current pending fields if another save has already committed.
    if automatic:
        plan = await _commit_and_lock_plan(db, plan)
        await _sync_plan_to_feishu(db, plan, automatic=True)
    await db.commit()
    await db.refresh(plan)
    return _serialize_plan(plan)


async def get_change_action_plan_list(
    db: AsyncSession,
    *,
    change_id: uuid.UUID | None = None,
    change_code: str | None = None,
    project_name: str | None = None,
    related_work: str | None = None,
    owner_name: str | None = None,
    director_name: str | None = None,
    status: str | None = None,
    delay_flag: str | None = None,
    sync_status: str | None = None,
    deadline_date_from: str | None = None,
    deadline_date_to: str | None = None,
    page: int = 1,
    page_size: int = 20,
    scope: DepartmentScope | None = None,
) -> dict[str, Any]:
    if scope is None:
        scope = await quality_record_page_scope(db)
    items, total = await repository.get_change_action_plans(
        db,
        change_id=change_id,
        change_code=change_code,
        project_name=project_name,
        related_work=related_work,
        owner_name=owner_name,
        director_name=director_name,
        status=status,
        delay_flag=delay_flag,
        sync_status=sync_status,
        deadline_date_from=_parse_date_value(deadline_date_from),
        deadline_date_to=_parse_date_value(deadline_date_to),
        page=page,
        page_size=page_size,
        scope=scope or DepartmentScope(is_all=True),
        change_type=current_change_ledger_type(),
    )
    return {
        "items": [_serialize_plan(item) for item in items],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


async def get_change_action_plans_for_change(
    db: AsyncSession, change_id: uuid.UUID
) -> list[dict[str, Any]]:
    change = await repository.get_change_by_id(db, change_id)
    if not change:
        raise NotFoundException(resource="变更", resource_id=str(change_id))
    resolve_change_ledger_type(change.change_type)
    await assert_quality_record_department(db, change.applicant_department)
    items, _ = await repository.get_change_action_plans(
        db,
        change_id=change_id,
        page=1,
        page_size=200,
        change_type=current_change_ledger_type(),
    )
    return [_serialize_plan(item) for item in items]


async def create_change_action_plan_record(
    db: AsyncSession,
    data: CreateChangeActionPlanRequest,
    user_id: str,
) -> dict[str, Any]:
    change_id, change_code = await _resolve_plan_link(
        db, change_id=data.change_id, change_code=data.change_code
    )
    payload = data.model_dump()
    payload.update(change_id=change_id, change_code=change_code)
    payload["pending_feishu_fields"] = sorted(_PLAN_FEISHU_FIELDS)
    payload["feishu_create_fields"] = {}
    if user_id != "system":
        payload["created_by"] = uuid.UUID(user_id)
        payload["updated_by"] = uuid.UUID(user_id)
    plan = await repository.create_change_action_plan(db, payload)
    return await _finish_plan_save(db, plan, automatic=True)


async def update_change_action_plan_record(
    db: AsyncSession,
    plan_id: uuid.UUID,
    data: UpdateChangeActionPlanRequest,
    user_id: str,
) -> dict[str, Any]:
    plan = await _get_plan_for_update(db, plan_id)

    update_data = data.model_dump(exclude_unset=True)
    person_fields = {
        "owner_name",
        "owner_user_id",
        "director_name",
        "director_user_id",
    }
    if person_fields.intersection(update_data):
        if plan.feishu_create_fields:
            raise ValueError("飞书新建待确认，请在关联后维护负责人")
        if plan.feishu_record_id or plan.owner_user_id or plan.director_user_id:
            raise ValueError("总负责人/部门负责人请在飞书多维表中维护")
    if "change_id" in update_data or "change_code" in update_data:
        requested_id = update_data.get("change_id")
        requested_code = update_data.get(
            "change_code", None if requested_id else plan.change_code
        )
        change_id, change_code = await _resolve_plan_link(
            db, change_id=requested_id, change_code=requested_code
        )
        update_data.update(change_id=change_id, change_code=change_code)
    if user_id != "system":
        update_data["updated_by"] = uuid.UUID(user_id)
    changed_fields = {
        name
        for name in _PLAN_FEISHU_FIELDS.keys() & update_data.keys()
        if getattr(plan, name) != update_data[name]
    }
    automatic = bool(changed_fields) and plan.sync_status == "synced"
    if changed_fields:
        current_fields = plan.pending_feishu_fields
        if current_fields is not None or automatic:
            update_data["pending_feishu_fields"] = sorted(
                set(current_fields or ()) | changed_fields
            )
    if automatic:
        update_data.update(sync_status="pending", sync_error=None)
    await repository.update_change_action_plan(db, plan, update_data)
    return await _finish_plan_save(db, plan, automatic=automatic)


async def delete_change_action_plan_record(
    db: AsyncSession,
    plan_id: uuid.UUID,
    *,
    actor_user_id: uuid.UUID | None = None,
) -> ChangeActionPlanDeleteResult:
    plan = await _get_plan_for_update(db, plan_id)
    record_id = plan.feishu_record_id
    source_key = plan.feishu_source_key
    unconfirmed_creation = bool(plan.feishu_create_fields)
    if actor_user_id is not None:
        plan.updated_by = actor_user_id
    await repository.delete_change_action_plan(db, plan)
    await record_audit_log(
        db,
        action="change_action_plan_deleted",
        user_id=actor_user_id,
        resource_type="quality.change_action_plan",
        resource_id=plan_id,
        new_value={"is_deleted": True},
        extra={"feishu_record_id": record_id} if record_id else None,
    )
    await db.commit()

    if not record_id:
        return ChangeActionPlanDeleteResult(
            feishu_status="unknown" if unconfirmed_creation else "not_linked"
        )
    try:
        deleted = await feishu_sync.delete_record(
            db, record_id, source_key=source_key, actor_user_id=actor_user_id
        )
    except NotFoundException:
        return ChangeActionPlanDeleteResult(feishu_status="already_absent")
    except FeishuDeleteOutcomeUnknown:
        return ChangeActionPlanDeleteResult(feishu_status="unknown")
    except AppException:
        return ChangeActionPlanDeleteResult(feishu_status="failed")
    except Exception as error:
        await db.rollback()
        logger.warning(
            "Feishu change plan deletion did not complete: plan_id=%s error_type=%s",
            plan_id,
            type(error).__name__,
        )
        return ChangeActionPlanDeleteResult(feishu_status="unknown")
    return ChangeActionPlanDeleteResult(
        feishu_status="deleted" if deleted else "not_configured"
    )


async def sync_change_action_plan_to_feishu(
    db: AsyncSession,
    plan_id: uuid.UUID,
) -> dict[str, Any]:
    plan = await _get_plan_for_update(db, plan_id)

    await _sync_plan_to_feishu(db, plan)
    await db.commit()
    result = await db.execute(
        select(ChangeActionPlan).where(ChangeActionPlan.id == plan.id)
    )
    plan = result.scalar_one()
    return _serialize_plan(plan)


async def run_change_action_plan_reminders_now(
    db: AsyncSession,
) -> ChangeActionPlanReminderRunResult:
    return await run_change_action_plan_reminders(db)


async def sync_change_action_plans_from_feishu(
    db: AsyncSession,
    user_id: str,
) -> ChangeActionPlanSyncResult:
    scope = await quality_record_page_scope(db)
    if scope is not None and not scope.is_all:
        raise ForbiddenException(message="同步全部变更计划需要全部数据范围")
    source_key, records = await feishu_sync.search_records(db)
    synced = 0
    failed = 0
    skipped_pending = 0
    skipped_stale = 0

    for record in records:
        try:
            record_id = record.get("record_id")
            if not isinstance(record_id, str) or not record_id:
                failed += 1
                continue
            existing = await repository.get_change_action_plan_by_feishu_record_id(
                db, record_id
            )
            if existing and existing.feishu_source_key not in (None, source_key):
                await db.commit()
                failed += 1
                continue
            if existing is not None and existing.is_deleted:
                # Keep the remote ID reserved even if the physical deletion failed.
                await db.commit()
                continue
            source_version = _record_version(record)
            if (
                existing
                and existing.feishu_source_updated_at is not None
                and (
                    source_version is None
                    or source_version <= existing.feishu_source_updated_at
                )
            ):
                await db.commit()
                skipped_stale += 1
                continue
            fields = record.get("fields", {})
            # 飞书记录缺「变更控制号/项目名称」时不再跳过，按空值入库保证台账全量可见
            change_code = _normalize_feishu_text(fields.get("变更控制号")) or ""
            project_name = _normalize_feishu_text(fields.get("项目名称")) or ""
            related_work = _normalize_feishu_text(fields.get("涉及工作"))
            if existing is None and (
                await repository.has_unconfirmed_change_plan_creation(
                    db,
                    source_key,
                    {
                        _PLAN_FEISHU_FIELDS["change_code"]: change_code or None,
                        _PLAN_FEISHU_FIELDS["project_name"]: project_name or None,
                        _PLAN_FEISHU_FIELDS["related_work"]: related_work,
                    },
                )
            ):
                await db.commit()
                skipped_pending += 1
                continue
            if existing is not None and existing.feishu_create_fields:
                await db.commit()
                skipped_pending += 1
                continue

            owner_name, owner_user_id, owner_avatar_url = _extract_user_info(
                fields.get("总负责人")
            )
            director_value = fields.get("部门负责人")
            if director_value in (None, ""):
                director_value = fields.get("部门总监")
            director_name, director_user_id, director_avatar_url = _extract_user_info(
                director_value
            )
            people = {
                "owner_name": owner_name,
                "owner_user_id": owner_user_id,
                "owner_avatar_url": owner_avatar_url,
                "director_name": director_name,
                "director_user_id": director_user_id,
                "director_avatar_url": director_avatar_url,
            }
            # Only an unlinked plan may claim an incoming ID by business fields.
            if existing is None and change_code:
                existing = await repository.get_change_action_plan_by_match_fields(
                    db,
                    change_code=change_code,
                    project_name=project_name,
                    related_work=related_work,
                )
            if existing is not None and (
                existing.sync_status != "synced" or existing.pending_feishu_fields
            ):
                # A committed save can still be about to acquire the write lock.
                # Keep that attempt's version baseline until it has an outcome.
                if (
                    existing.sync_status != "pending"
                    or existing.pending_feishu_fields is None
                ):
                    await repository.update_change_action_plan(
                        db,
                        existing,
                        {
                            "feishu_record_id": record_id,
                            "feishu_source_key": source_key,
                            "feishu_source_updated_at": source_version,
                            **people,
                        },
                    )
                await db.commit()
                skipped_pending += 1
                continue

            change = (
                await repository.get_change_by_code(db, change_code)
                if change_code
                else None
            )
            payload: dict[str, Any] = {
                "change_id": change.id if change else None,
                "change_code": change_code,
                "project_name": project_name,
                "related_work": related_work,
                **people,
                "deadline_date": _parse_date_value(fields.get("项目截止时间")),
                "status": _normalize_feishu_text(fields.get("状态")),
                "delay_flag": _normalize_feishu_text(fields.get("未完成是否延期")),
                "delayed_deadline_date": _parse_date_value(fields.get("延期后的日期")),
                "feishu_record_id": record_id,
                "feishu_source_key": source_key,
                "feishu_source_updated_at": source_version,
                "sync_status": "synced",
                "sync_error": None,
                "pending_feishu_fields": [],
                "last_synced_at": datetime.now(UTC),
            }
            if user_id != "system":
                payload["updated_by"] = uuid.UUID(user_id)

            if (
                existing
                and existing.change_id
                and change is None
                and change_code
                and change_code == existing.change_code
            ):
                # Feishu can still hold the previous code after a local rename.
                linked = await repository.get_change_by_id(db, existing.change_id)
                if linked is not None:
                    payload["change_id"] = linked.id

            if existing:
                await repository.update_change_action_plan(db, existing, payload)
            else:
                if user_id != "system":
                    payload["created_by"] = uuid.UUID(user_id)
                await repository.create_change_action_plan(db, payload)
            # 逐条提交：单条失败只回滚自身，不污染 session 影响其余记录
            await db.commit()
            synced += 1
        except Exception as exc:
            try:
                await db.rollback()
            except Exception:  # noqa: BLE001 —— 回滚失败不应中断整体同步
                logger.warning("rollback 失败", exc_info=True)
            logger.warning(
                "Failed to sync change action plan from Feishu: %s", type(exc).__name__
            )
            failed += 1

    return ChangeActionPlanSyncResult(
        synced=synced,
        failed=failed,
        skipped_pending=skipped_pending,
        skipped_stale=skipped_stale,
    )
