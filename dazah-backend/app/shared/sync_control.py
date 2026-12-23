"""Schedule overrides and audit history for module-owned sync operations."""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.core.exceptions import AppException
from app.core.models import SourceSyncLog as Log
from app.core.models import SourceSyncPolicy as Policy
from app.platform.identity.data_scope import current_page_actor
from app.shared.feishu_sync_status import (
    FeishuSyncSource,
    SyncChange,
    SyncObservation,
    sync_issue,
)

LOCAL = timezone(timedelta(hours=8))
MANUAL = "手动同步"
DEFAULT = "默认定时"
CUSTOM = "定时同步"
EVENT = "变更触发"
FULL = "全量对账"
EDIT = "策略修改"
CONFIG = "连接设置"

# Only these fixed descriptions may reach the history and manual-sync responses.
_ARCHIVE_DETAILS = {
    "initial": "首次同步成功，已生成存档",
    "archived": "排产已更新，已生成新存档",
    "unchanged": "排产内容无变化，未重复存档",
    "snapshot": "已生成单表快照，整本导出待重试",
    "pending_export": "内容无变化，整本导出待重试",
    "recovered": "已补齐原存档的整本 Excel，未新增存档",
}


def next_run(
    now: datetime, minutes: int | None, daily_at: str | None
) -> datetime | None:
    if daily_at:
        hour, minute = map(int, daily_at.split(":"))
        at = now.astimezone(LOCAL).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        return at if at > now else at + timedelta(days=1)
    return now + timedelta(minutes=minutes) if minutes else None


def describe(enabled: bool, minutes: int | None, daily_at: str | None) -> str:
    mode = (
        f"每天 {daily_at}"
        if daily_at
        else f"每 {minutes} 分钟"
        if minutes
        else "消息或变更触发"
    )
    return mode if enabled else f"关闭（{mode}）"


def operator() -> str:
    actor = current_page_actor.get()
    return str(getattr(actor, "name", None) or getattr(actor, "id", None) or "系统")[
        :128
    ]


def log_change(
    db: AsyncSession, key: str, detail: str, *, trigger: str = CONFIG
) -> None:
    now = datetime.now(UTC)
    db.add(
        Log(
            source=key,
            trigger=trigger,
            actor=operator(),
            started_at=now,
            ended_at=now,
            success=True,
            detail=detail,
        )
    )


async def change(
    db: AsyncSession, key: str, source: FeishuSyncSource, body: SyncChange
) -> None:
    if source.state in ("missing", "disabled"):
        raise AppException(409, "请先配置并启用数据源")
    if source.event_only and (body.minutes is not None or body.daily_at is not None):
        raise AppException(422, "消息或变更触发的来源不支持定时")
    await db.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended("policy:" + key, 0)))
    )
    policy = await db.get(Policy, key, populate_existing=True)
    if not policy:
        policy = Policy(
            source=key,
            enabled=source.automatic,
            minutes=source.minutes,
            daily_at=source.daily_at,
        )
        db.add(policy)
    before = describe(policy.enabled, policy.minutes, policy.daily_at)
    if body.enabled is not None:
        policy.enabled = body.enabled
    if body.minutes is not None or body.daily_at is not None:
        policy.minutes = body.minutes
        policy.daily_at = body.daily_at
    policy.changed_at = datetime.now(UTC)
    policy.next_due = (
        next_run(policy.changed_at, policy.minutes, policy.daily_at)
        if policy.enabled
        else None
    )
    after = describe(policy.enabled, policy.minutes, policy.daily_at)
    log_change(db, key, f"{before} → {after}", trigger=EDIT)
    await db.flush()


async def due(db: AsyncSession, module: str) -> list[str]:
    return list(
        await db.scalars(
            select(Policy.source)
            .where(
                Policy.source.startswith(module + ":"),
                Policy.enabled.is_(True),
                Policy.next_due <= func.now(),
            )
            .order_by(Policy.next_due)
        )
    )


async def allowed_event(db: AsyncSession, key: str) -> bool:
    policy = await db.get(Policy, key)
    return policy is None or policy.enabled


def summarize(value: Any) -> tuple[int | None, str | None]:
    if not isinstance(value, dict):
        return None, None
    if (
        value.get("error")
        or value.get("success") is False
        or value.get("status") == "failed"
    ):
        return None, sync_issue(str(value.get("error") or value.get("message") or ""))
    children = [summarize(v) for v in value.values() if isinstance(v, dict)]
    problem = next((issue for _, issue in children if issue), None)
    if problem:
        return None, problem
    for field in ("row_count", "rows", "total_rows", "total", "batches", "count"):
        if type(value.get(field)) is int:
            return int(value[field]), None
    counts = [
        value[k]
        for k in ("created", "updated", "inserted")
        if type(value.get(k)) is int
    ]
    counts = counts or [count for count, _ in children if count is not None]
    return (sum(counts) if counts else None), None


async def try_lock_source(db: AsyncSession, key: str) -> bool:
    """Exclude overlapping writes to one source until this transaction ends."""
    return bool(
        await db.scalar(
            select(
                func.pg_try_advisory_xact_lock(
                    func.hashtextextended("source:" + key, 0)
                )
            )
        )
    )


@asynccontextmanager
async def executing(key: str, trigger: str) -> AsyncIterator[Log | None]:
    # A separate transaction keeps the advisory lock across worksheet commits.
    async with async_session_factory() as guard:
        if not await try_lock_source(guard, key):
            if trigger in (MANUAL, EVENT):
                raise AppException(409, "该数据源正在同步，请稍后再试")
            yield None
            return
        policy = await guard.get(Policy, key)
        now = datetime.now(UTC)
        if (
            (trigger == DEFAULT and policy is not None)
            or (trigger in (EVENT, FULL) and policy and not policy.enabled)
            or (
                trigger == CUSTOM
                and (
                    not policy
                    or not policy.enabled
                    or not policy.next_due
                    or policy.next_due > now
                )
            )
        ):
            yield None
            return
        log = Log(
            source=key,
            trigger=CUSTOM if trigger == DEFAULT else trigger,
            actor=operator() if trigger == MANUAL else "系统",
            started_at=now,
            success=True,
        )
        try:
            yield log
        except BaseException as exc:
            log.success = False
            # 数据落库仍可能失败，不能把之前的成功说明当成失败原因。
            if log.detail in _ARCHIVE_DETAILS.values():
                log.detail = None
            log.detail = log.detail or sync_issue(
                str(getattr(exc, "message", "") or type(exc).__name__)
            )
            raise
        finally:
            log.ended_at = datetime.now(UTC)
            if trigger == CUSTOM and policy:
                from sqlalchemy import update

                await guard.execute(
                    update(Policy)
                    .where(Policy.source == key, Policy.changed_at == policy.changed_at)
                    .values(
                        next_due=next_run(log.ended_at, policy.minutes, policy.daily_at)
                    )
                )
            guard.add(log)
            await guard.commit()


def record_result(log: Log, result: Any) -> None:
    log.rows, log.detail = summarize(result)
    log.success = log.detail is None
    if log.success and isinstance(result, dict):
        status = result.get("archive_status")
        if isinstance(status, str) and status in _ARCHIVE_DETAILS:
            log.detail = _ARCHIVE_DETAILS[status]


async def enrich(db: AsyncSession, sources: Mapping[str, FeishuSyncSource]) -> None:
    if not sources:
        return
    keys = list(sources)
    for policy in await db.scalars(select(Policy).where(Policy.source.in_(keys))):
        src = sources[policy.source]
        src.automatic = policy.enabled
        src.minutes = policy.minutes
        src.daily_at = policy.daily_at
        src.next_due = policy.next_due
    ranked = (
        select(
            Log.id,
            func.row_number()
            .over(partition_by=Log.source, order_by=Log.ended_at.desc())
            .label("number"),
        )
        .where(Log.source.in_(keys))
        .subquery()
    )
    logs = await db.scalars(
        select(Log)
        .join(ranked, Log.id == ranked.c.id)
        .where(ranked.c.number <= 30)
        .order_by(Log.ended_at.desc())
    )
    for log in logs:
        src = sources[log.source]
        src.history.append(
            SyncObservation(
                label=log.trigger,
                at=log.ended_at,
                actor=log.actor,
                duration_ms=max(
                    0, int((log.ended_at - log.started_at).total_seconds() * 1000)
                ),
                result="success" if log.success else "failed",
                rows=log.rows,
                detail=log.detail if log.success else None,
                issue=log.detail if not log.success else None,
            )
        )
    for src in sources.values():
        if src.state in ("missing", "disabled"):
            src.automatic = False
            src.next_due = None
            continue
        if not src.event_only:
            src.cadence = (
                describe(True, src.minutes, src.daily_at) if src.automatic else "手动"
            )
        latest = next((r for r in src.history if r.label != EDIT), None)
        if (
            latest
            and latest.label != CONFIG
            and latest.at
            and (
                not src.records
                or not src.records[0].at
                or latest.at >= src.records[0].at
            )
        ):
            src.state = "failed" if latest.issue else "success"
            src.issue = latest.issue
