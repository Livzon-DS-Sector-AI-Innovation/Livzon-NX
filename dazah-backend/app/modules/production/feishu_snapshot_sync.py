"""Source-scoped persistence for production Feishu snapshots."""

import hashlib
import logging
import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy import inspect, text
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.secrets import decrypt_secret
from app.modules.production.production_feishu_client import (
    ProductionFeishuClient,
    read_record_snapshot,
)
from app.modules.production.production_feishu_models import ProductionFeishuConfig

logger = logging.getLogger(__name__)
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")


def snapshot_source_key(config: ProductionFeishuConfig) -> str:
    """Match the persisted attribution key without retaining raw credentials."""
    digest = hashlib.sha256()
    for value in (config.app_id, config.bitable_app_token, config.table_id):
        encoded = value.encode("utf-8")
        digest.update(f"{len(encoded)}:".encode("ascii"))
        digest.update(encoded)
    return digest.hexdigest()


async def sync_owned_snapshot(
    config: ProductionFeishuConfig,
    session: AsyncSession,
    *,
    table: str,
    project: Callable[[dict[str, Any]], dict[str, Any] | None],
) -> dict[str, int]:
    """Serialize reads and writes, attributing updates and removals to one source."""
    if not _IDENTIFIER.fullmatch(table):
        raise ValueError("无效的生产快照目标表")

    # Starting the lock before the remote read prevents a stale snapshot from
    # overtaking another run on the same destination. The caller ends the transaction.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"production.feishu_snapshot:{table}"},
    )
    source_key = snapshot_source_key(config)
    state = inspect(config, raiseerr=False)
    if state is not None and state.persistent:
        # Event receipts reference this configuration while a snapshot runs.
        await session.refresh(config, with_for_update={"key_share": True})
        if source_key != snapshot_source_key(config):
            raise RuntimeError("生产飞书同步来源已变更，请重新发起同步")

    client = ProductionFeishuClient(
        config.app_id,
        decrypt_secret(config.encrypted_app_secret),
        config.bitable_app_token,
    )
    snapshot = await read_record_snapshot(client, config.table_id)
    stats = {"created": 0, "updated": 0, "deleted": 0, "legacy_unassigned": 0}
    if not snapshot:
        return stats

    # The unassigned legacy row is a candidate only when the source was
    # unambiguous at migration time and the current snapshot confirms its ID.
    can_assign_legacy = config.legacy_snapshot_source_key == source_key
    records = await session.execute(
        text(f"""
            SELECT id, is_deleted, feishu_record_id, feishu_source_key
            FROM production.{table}
            WHERE feishu_record_id = ANY(:ids)
              AND (feishu_source_key = :source_key OR feishu_source_key IS NULL)
            FOR UPDATE
        """),
        {"ids": list(snapshot), "source_key": source_key},
    )
    owned: dict[str, tuple[UUID, bool]] = {}
    legacy: dict[str, tuple[UUID, bool]] = {}
    for row_id, is_deleted, record_id, row_source in records:
        (legacy if row_source is None else owned)[record_id] = (row_id, is_deleted)

    for record_id, item in snapshot.items():
        mapped = project(item)
        if not mapped:
            continue
        row = owned.get(record_id)
        if row is None and record_id in legacy:
            if not can_assign_legacy:
                stats["legacy_unassigned"] += 1
                continue
            row = legacy[record_id]
        if row and row[1]:
            continue
        if any(not _IDENTIFIER.fullmatch(column) for column in mapped):
            raise ValueError("无效的生产快照字段映射")

        if row:
            assignments = ", ".join(f"{column} = :{column}" for column in mapped)
            await session.execute(
                text(f"""
                    UPDATE production.{table}
                    SET {assignments}, feishu_source_key = :source_key WHERE id = :id
                """),
                {"id": row[0], "source_key": source_key, **mapped},
            )
            stats["updated"] += 1
        else:
            columns = ", ".join(mapped)
            values = ", ".join(f":{column}" for column in mapped)
            await session.execute(
                text(f"""
                    INSERT INTO production.{table}
                        (id, feishu_record_id, feishu_source_key, {columns})
                    VALUES (gen_random_uuid(), :record_id, :source_key, {values})
                """),
                {"record_id": record_id, "source_key": source_key, **mapped},
            )
            stats["created"] += 1

    removed = await session.execute(
        text(f"""
            UPDATE production.{table} SET is_deleted = true
            WHERE feishu_source_key = :source_key AND is_deleted = false
              AND feishu_record_id IS NOT NULL AND feishu_record_id != ALL(:ids)
        """),
        {"source_key": source_key, "ids": list(snapshot)},
    )
    if isinstance(removed, CursorResult):
        stats["deleted"] = removed.rowcount
    if stats["legacy_unassigned"]:
        logger.warning(
            "生产飞书同步跳过来源未确认的历史记录：table=%s count=%d",
            table,
            stats["legacy_unassigned"],
        )
    return stats
