"""Confirm Feishu record writes and retain the audit trail for native forms."""

from __future__ import annotations

import logging
import uuid
from contextlib import suppress
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.platform.audit.service import record_audit_log
from app.platform.identity.data_scope import current_page_actor
from app.platform.integrations.feishu.bitable import BitableClient
from app.platform.integrations.feishu.client import FeishuApiError

logger = logging.getLogger(__name__)


class FeishuWriteOutcomeUnknown(AppException):
    def __init__(
        self,
        message: str = "飞书未确认写入结果，请核对后再操作",
        status_code: int = 502,
    ) -> None:
        super().__init__(status_code=status_code, message=message)


async def write_feishu_record(
    client: BitableClient,
    table_id: str,
    fields: dict[str, Any],
    user_id_type: str,
    *,
    record_id: str | None = None,
    client_token: str | None = None,
) -> dict[str, Any]:
    """Send one write and normalize its receipt before handing it to callers."""
    try:
        if record_id is None:
            receipt = await client.create_record(
                table_id,
                fields,
                user_id_type=user_id_type,
                retry=False,
                client_token=client_token,
            )
        else:
            receipt = await client.update_record(
                table_id, record_id, fields, user_id_type=user_id_type, retry=False
            )
    except FeishuApiError as exc:
        if client_token and exc.code in (1255006, 1254608):
            raise FeishuWriteOutcomeUnknown(
                "飞书未返回同一记录的新建回执，请先核对原记录", status_code=409
            ) from None
        if exc.code == 1255040:
            raise FeishuWriteOutcomeUnknown() from None
        if exc.code == 1254066:
            raise AppException(
                status_code=502,
                message="飞书拒绝写入人员字段，请核对所选人员（1254066）",
            ) from None
        raise AppException(
            status_code=502, message=f"飞书拒绝记录写入（{exc.code}）"
        ) from None
    except Exception as exc:
        logger.warning("Feishu write outcome unknown: %s", type(exc).__name__)
        raise FeishuWriteOutcomeUnknown() from None

    if not isinstance(receipt, dict):
        raise FeishuWriteOutcomeUnknown()
    returned_id = receipt.get("record_id")
    if record_id is None:
        if not isinstance(returned_id, str) or not returned_id.strip():
            raise FeishuWriteOutcomeUnknown("飞书未确认新建记录标识，请先核对飞书记录")
        return receipt
    if returned_id is not None and returned_id != record_id:
        raise FeishuWriteOutcomeUnknown("飞书回执记录标识与更新目标不符，请核对记录")
    return {**receipt, "record_id": record_id}


async def write_audited_feishu_record(
    db: AsyncSession,
    *,
    client: BitableClient,
    entity_code: str,
    table_id: str,
    fields: dict[str, Any],
    user_id_type: str,
    actor_user_id: uuid.UUID | None = None,
    record_id: str | None = None,
) -> dict[str, Any]:
    """Commit the request audit before a native write, then record its outcome."""
    actor = current_page_actor.get()
    user_id = (
        actor_user_id if actor_user_id is not None else actor.id if actor else None
    )
    resource_type = f"quality.feishu.{entity_code}"
    operation = "create" if record_id is None else "update"
    target = {
        "feishu_table_id": table_id,
        "fields": sorted(fields),
        "operation": operation,
    }
    if record_id is not None:
        target["feishu_record_id"] = record_id
    try:
        attempt = await record_audit_log(
            db,
            action="feishu_record_write_requested",
            user_id=user_id,
            resource_type=resource_type,
            extra={**target, "status": "requested"},
        )
        attempt_id = str(attempt.id)
        await db.commit()
    except SQLAlchemyError:
        with suppress(SQLAlchemyError):
            await db.rollback()
        raise AppException(
            message="暂时无法保存飞书写入审计，请稍后重试", status_code=503
        ) from None

    outcome: dict[str, Any]
    error: AppException | None = None
    receipt: dict[str, Any] = {}
    try:
        receipt = await write_feishu_record(
            client, table_id, fields, user_id_type, record_id=record_id
        )
    except AppException as exc:
        error = exc
        action = "feishu_record_write_result"
        outcome = {
            "status": "unknown"
            if isinstance(exc, FeishuWriteOutcomeUnknown)
            else "failed"
        }
    else:
        action = (
            "feishu_record_created" if record_id is None else "feishu_record_updated"
        )
        outcome = {"status": "succeeded", "feishu_record_id": receipt["record_id"]}

    try:
        await record_audit_log(
            db,
            action=action,
            user_id=user_id,
            resource_type=resource_type,
            extra={**target, **outcome, "attempt_id": attempt_id},
        )
        await db.commit()
    except Exception as exc:
        logger.error(
            "Feishu write audit result unavailable: attempt_id=%s status=%s "
            "error_type=%s",
            attempt_id,
            outcome["status"],
            type(exc).__name__,
        )
        with suppress(SQLAlchemyError):
            await db.rollback()
    if error is not None:
        raise error from None
    return receipt
