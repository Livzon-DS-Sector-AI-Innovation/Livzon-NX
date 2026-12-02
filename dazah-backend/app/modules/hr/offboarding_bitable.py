"""Deliver committed offboarding records to their configured Bitable."""

import json
import logging
from datetime import date
from functools import partial
from hashlib import sha256
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.hr.feishu.bitable import (
    BitableClient,
    confirm_bitable_delete,
    feishu_table_key,
)
from app.modules.hr.models import OffboardingRecord, OffboardingWriteIssue
from app.platform.integrations.feishu.fields import extract_text

logger = logging.getLogger(__name__)


def _digest(value: object) -> str:
    return sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def offboarding_field_key(value: object) -> str:
    """Compare supported Bitable scalar and rich-text read representations."""
    if value is None or value == "" or value == []:
        return _digest(None)
    if isinstance(value, list) and all(
        isinstance(part, dict) and part.get("type", "text") == "text"
        and isinstance(part.get("text"), str) for part in value
    ):
        return offboarding_field_key("".join(part["text"] for part in value))
    if (
        isinstance(value, dict) and value.get("type", "text") == "text"
        and isinstance(value.get("text"), str)
    ):
        return offboarding_field_key(value["text"])
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if type(value) in (str, int):
        return _digest(value)
    return _digest({"unsupported_value": value})


def _matches_fields(values: object, expected: dict[str, str]) -> bool:
    return isinstance(values, dict) and all(
        offboarding_field_key(values.get(field)) == key
        for field, key in expected.items()
    )


async def confirm_offboarding_update(
    client: BitableClient, table_id: str, record: OffboardingRecord,
) -> bool:
    record_id = record.feishu_record_id
    fields = record.feishu_update_fields
    source_key = feishu_table_key(client.app_token, table_id)
    if not record_id or not fields or record.feishu_write_source_key != source_key:
        return False
    observed = await client.get_record(table_id, record_id)
    return observed is not None and _matches_fields(
        observed["fields"],
        {field: offboarding_field_key(value) for field, value in fields.items()},
    )


async def _update_confirmed_link(
    client: BitableClient, table_id: str, record_id: str,
    fields: dict[str, str | int | None], baseline: dict[str, str],
) -> OffboardingWriteIssue | None:
    observed = await client.get_record(table_id, record_id)
    if observed is None:
        return OffboardingWriteIssue.TARGET_MISSING
    expected = {field: offboarding_field_key(value) for field, value in fields.items()}
    current = {
        field: offboarding_field_key(observed["fields"].get(field)) for field in fields
    }
    patch = {
        field: value for field, value in fields.items()
        if current[field] != expected[field]
    }
    if not patch:
        return None
    if patch.keys() - baseline.keys():
        return OffboardingWriteIssue.MISSING_BASELINE
    if any(current[field] != baseline[field] for field in patch):
        return OffboardingWriteIssue.FIELD_CHANGED
    receipt = await client.update_record(table_id, record_id, patch)
    if _confirmed_id(receipt.get("record_id")) != record_id:
        raise AppException(status_code=502, message="飞书离职记录更新回执与目标不符")
    confirmed = receipt.get("fields")
    if (
        not isinstance(confirmed, dict) or not fields.keys() <= confirmed.keys()
        or not _matches_fields(confirmed, expected)
    ):
        latest = await client.get_record(table_id, record_id)
        confirmed = latest["fields"] if latest else None
    if not _matches_fields(confirmed, expected):
        raise AppException(status_code=502, message="飞书离职记录更新字段未确认")
    return None


def offboarding_feishu_identity(fields: dict[str, Any]) -> tuple[str, str, str]:
    from app.modules.hr.service import _parse_date

    number = extract_text(fields.get("工号")).strip()
    if isinstance(fields.get("工号"), float) and fields["工号"].is_integer():
        number = str(int(fields["工号"]))
    name = extract_text(fields.get("姓名")).strip()
    day = _parse_date(fields.get("最后工作日"))
    return number, name, day.isoformat() if day else ""


def _confirmed_id(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 32
        or value.strip() != value
    ):
        raise AppException(status_code=502, message="飞书离职记录写入结果待核对")
    return value


async def _find_record(
    client: BitableClient, table_id: str, lookup: list[str], identity_key: str
) -> str | None:
    column, value = lookup
    rows = await client.search_records(
        table_id,
        filter_obj={
            "conjunction": "and",
            "conditions": [{"field_name": column, "operator": "is", "value": [value]}],
        },
    )
    matched = [
        row["record_id"]
        for row in rows
        if _digest(offboarding_feishu_identity(row["fields"])) == identity_key
    ]
    if len(matched) > 1:
        raise AppException(status_code=409, message="飞书离职记录无法唯一确认")
    return _confirmed_id(matched[0]) if matched else None


def pending_identity_key(record: OffboardingRecord) -> str | None:
    if not record.feishu_write_pending or record.feishu_record_id:
        return None
    if record.feishu_create_attempt:
        return record.feishu_create_attempt["identity_key"]
    from app.modules.hr.service import OffboardingRecordService

    return _digest(
        offboarding_feishu_identity(OffboardingRecordService.offboarding_feishu_fields(record))
    )


def get_feishu_identity_key(identity: tuple[str, str, str]) -> str:
    return _digest(identity)


async def delete_offboarding_feishu_row(
    client: BitableClient, table_id: str, record: OffboardingRecord,
) -> None:
    record_id = record.feishu_record_id
    if not record_id or record.feishu_write_source_key != feishu_table_key(
        client.app_token, table_id
    ):
        raise AppException(status_code=409, message="离职表关联来源待核对")
    await confirm_bitable_delete(client, table_id, record_id)
    record.feishu_delete_confirmed = True


async def delete_offboarding_duplicate(
    client: BitableClient,
    table_id: str,
    record: OffboardingRecord,
    keeper: OffboardingRecord | None,
) -> None:
    """Confirm absence or verify both sides of an automatic delete."""
    from app.modules.hr.service import (
        _offboarding_event,
        _parse_date,
    )

    record_id = record.feishu_record_id
    if not record_id or not record.can_auto_dedup:
        raise AppException(status_code=409, message="自动去重记录来源待核对")
    current = await client.get_record(table_id, record_id)
    if current is None:
        record.feishu_delete_confirmed = True
        return

    event = _offboarding_event(record)
    fields = current["fields"]
    if not all(event) or offboarding_feishu_identity(fields) != event:
        raise AppException(status_code=409, message="飞书待去重记录已变化")
    if (
        keeper is None
        or keeper.feishu_delete_pending
        or keeper.feishu_write_pending
        or _offboarding_event(keeper) != event
        or (
            keeper.employee_id is not None
            and record.employee_id is not None
            and keeper.employee_id != record.employee_id
        )
    ):
        raise AppException(status_code=409, message="离职去重保留记录待核对")

    hire_dates = {
        record.hire_date, keeper.hire_date, _parse_date(fields.get("入职日期"))
    }
    if keeper.feishu_record_id:
        if (
            keeper.feishu_write_source_key != record.feishu_write_source_key
            or keeper.feishu_record_id == record_id
        ):
            raise AppException(status_code=409, message="离职去重保留记录来源待核对")
        retained = await client.get_record(table_id, keeper.feishu_record_id)
        if retained is None or offboarding_feishu_identity(retained["fields"]) != event:
            raise AppException(status_code=409, message="飞书去重保留记录待核对")
        hire_dates.add(_parse_date(retained["fields"].get("入职日期")))
    elif keeper.can_auto_dedup:
        raise AppException(status_code=409, message="离职去重保留记录来源待核对")
    if len(hire_dates - {None}) > 1:
        raise AppException(status_code=409, message="离职去重任职记录已变化")
    await delete_offboarding_feishu_row(client, table_id, record)


async def _write_one(session: AsyncSession, record_id: UUID) -> None:
    from app.modules.hr.service import OffboardingRecordService, _parse_date

    service = OffboardingRecordService(session)
    await service.repo.lock_feishu_sync()
    record = await service.repo.get_by_id(record_id, for_update=True)
    if (
        record is None
        or not record.feishu_write_pending
        or record.feishu_delete_pending
        or (record.feishu_record_id and not record.feishu_update_fields)
    ):
        return
    target = await service._get_offboarding_bitable()
    if target is None:
        return
    client, table_id = target
    source_key = feishu_table_key(client.app_token, table_id)
    if record.feishu_write_source_key not in (None, source_key):
        raise AppException(status_code=409, message="离职表来源已切换，关联待核对")

    attempt = record.feishu_create_attempt
    linked_id = record.feishu_record_id
    needs_link = not linked_id or record.feishu_write_source_key is None
    fields = (
        service.offboarding_feishu_fields(record, record.employee)
        if needs_link else record.feishu_update_fields
    )
    if fields is None:
        return
    if needs_link:
        if attempt and attempt["payload_key"] != _digest(fields):
            raise AppException(status_code=409, message="原飞书离职记录创建结果待核对")
        number, name, day = offboarding_feishu_identity(fields)
        if not attempt and (not name or not day):
            raise AppException(
                status_code=409, message="离职记录缺少可核对的姓名或日期"
            )
        lookup = ["工号", number] if number else ["姓名", name]
        identity_key = (
            attempt["identity_key"] if attempt else _digest((number, name, day))
        )
        match = await _find_record(
            client,
            table_id,
            attempt["lookup"] if attempt else lookup,
            identity_key,
        )
        if linked_id and match != linked_id:
            raise AppException(status_code=409, message="飞书离职记录关联待核对")
        if match:
            observed = await client.get_record(table_id, match)
            if observed is None:
                raise AppException(status_code=409, message="飞书离职记录关联待核对")
            observed_fields = observed["fields"]
            observed_identity = offboarding_feishu_identity(observed_fields)
            local_number = (record.employee_number or "").strip()
            remote_hire_date = _parse_date(observed_fields.get("入职日期"))
            if (
                _digest(observed_identity) != identity_key
                or (local_number and observed_identity[0] != local_number)
                or (
                    remote_hire_date is not None
                    and record.hire_date is not None
                    and remote_hire_date != record.hire_date
                )
            ):
                raise AppException(status_code=409, message="飞书离职记录关联待核对")
            linked_id = match
        elif not attempt:
            record.feishu_write_source_key = source_key
            record.feishu_create_attempt = {
                "lookup": lookup,
                "identity_key": identity_key,
                "payload_key": _digest(fields),
            }
            await session.commit()
            await _write_one(session, record_id)
            return

    if linked_id:
        owner = await service.repo.get_by_feishu_record_id(
            linked_id, source_key=source_key, include_confirmed_deletes=True
        )
        if record.feishu_write_source_key is None or owner is None:
            legacy = await service.repo.get_by_feishu_record_id(
                linked_id, source_key=None
            )
        else:
            legacy = None
        if any(link and link.id != record_id for link in (owner, legacy)):
            raise AppException(status_code=409, message="飞书离职记录已关联其他档案")
        if not needs_link:
            issue = await _update_confirmed_link(
                client, table_id, linked_id, fields, record.feishu_update_baseline or {}
            )
            if issue is not None:
                if record.feishu_write_issue != issue:
                    logger.warning(
                        "HR offboarding Bitable write review: record_id=%s reason=%s",
                        record_id, issue,
                    )
                record.feishu_write_issue = issue
                return
    else:
        receipt = await client.create_record(
            table_id, fields, client_token=str(record_id)
        )
        linked_id = _confirmed_id(receipt.get("record_id"))
        record.feishu_created_by_dazah = True
    record.feishu_record_id = linked_id
    record.feishu_write_source_key = source_key
    record.feishu_synced_at = date.today()
    record.feishu_create_attempt = None
    # An unscoped legacy link must be confirmed before an explicit patch is sent.
    if needs_link and record.feishu_update_fields:
        return
    record.clear_feishu_write()


async def deliver_pending_offboarding_bitable(db: AsyncSession) -> None:
    from app.modules.hr.service import OffboardingRecordService

    service = OffboardingRecordService(db)
    queues = (
        (
            "delete",
            service.repo.pending_feishu_delete_ids,
            service.complete_pending_feishu_delete,
        ),
        ("write", service.repo.pending_feishu_ids, partial(_write_one, db)),
    )
    for operation, pending_ids, deliver in queues:
        for record_id in await pending_ids():
            try:
                await deliver(record_id)
                await db.commit()
            except AppException as exc:
                await db.rollback()
                logger.warning(
                    "HR offboarding Bitable %s pending: record_id=%s status=%s",
                    operation, record_id, exc.status_code,
                )
            except Exception as exc:
                await db.rollback()
                logger.warning(
                    "HR offboarding Bitable %s pending: record_id=%s error=%s",
                    operation,
                    record_id,
                    type(exc).__name__,
                )
