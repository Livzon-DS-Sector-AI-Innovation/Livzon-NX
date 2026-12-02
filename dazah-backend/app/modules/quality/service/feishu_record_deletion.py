from __future__ import annotations

import logging
import uuid
from contextlib import suppress

import httpx
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException, NotFoundException
from app.platform.audit.service import record_audit_log
from app.platform.identity.data_scope import current_page_actor
from app.platform.integrations.feishu.bitable import BitableClient
from app.platform.integrations.feishu.client import FeishuApiError

logger = logging.getLogger(__name__)


class FeishuDeleteOutcomeUnknown(AppException):
    def __init__(self) -> None:
        super().__init__(
            status_code=502,
            message="飞书删除结果待核对，请确认记录状态后再决定是否重试",
        )


def _feishu_delete_error(error: Exception) -> tuple[AppException, dict[str, str | int]]:
    if isinstance(error, FeishuApiError):
        result: dict[str, str | int] = {"status": "failed", "provider_code": error.code}
        if error.code == 1254043:
            return NotFoundException(resource="飞书记录"), result
        return AppException(message="飞书拒绝删除该记录，请核对后再试"), result
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        if 400 <= status < 500 and status != 408:
            return (
                AppException(
                    status_code=429 if status == 429 else 400,
                    message="飞书拒绝删除该记录，请核对后再试",
                ),
                {"status": "failed", "provider_http_status": status},
            )
        return FeishuDeleteOutcomeUnknown(), {
            "status": "unknown",
            "provider_http_status": status,
        }
    return FeishuDeleteOutcomeUnknown(), {
        "status": "unknown",
        "error_type": type(error).__name__,
    }


async def delete_audited_feishu_record(
    db: AsyncSession,
    *,
    client: BitableClient,
    entity_code: str,
    table_id: str,
    record_id: str,
    actor_user_id: uuid.UUID | None = None,
) -> None:
    """Audit a physical deletion after the owning service has resolved its target."""
    actor = current_page_actor.get()
    user_id = actor_user_id
    if user_id is None and actor is not None:
        user_id = actor.id
    resource_type = f"quality.feishu.{entity_code}"
    target = {"feishu_record_id": record_id, "feishu_table_id": table_id}
    # GMP 删除留痕：先提交发起记录，进程中断时也保留待核对的操作。
    attempt = await record_audit_log(
        db,
        action="feishu_record_delete_requested",
        user_id=user_id,
        resource_type=resource_type,
        extra={**target, "status": "requested"},
    )
    attempt_id = str(attempt.id)
    await db.commit()

    public_error: AppException | None = None
    outcome: dict[str, str | int]
    try:
        receipt = await client.delete_record(table_id, record_id, retry=False)
    except Exception as error:
        public_error, outcome = _feishu_delete_error(error)
    else:
        deleted = receipt.get("deleted")
        reported_id = receipt.get("record_id")
        if reported_id == record_id and deleted is True:
            outcome = {"status": "succeeded"}
        elif reported_id == record_id and deleted is False:
            public_error = AppException(message="飞书未删除该记录，请核对后再试")
            outcome = {"status": "failed", "reason": "not_deleted"}
        else:
            public_error = FeishuDeleteOutcomeUnknown()
            outcome = {"status": "unknown", "reason": "unconfirmed_receipt"}

    try:
        await record_audit_log(
            db,
            action="feishu_record_delete_result",
            user_id=user_id,
            resource_type=resource_type,
            new_value=outcome,
            extra={**target, "attempt_id": attempt_id, "status": outcome["status"]},
        )
        await db.commit()
    except Exception as error:
        # 发起记录已提交。回执写入失败不改变已确认的远端结果。
        logger.error(
            "Feishu delete audit write failed: attempt_id=%s outcome=%s error_type=%s",
            attempt_id,
            outcome["status"],
            type(error).__name__,
        )
        with suppress(SQLAlchemyError):
            await db.rollback()
    if public_error is not None:
        raise public_error from None
