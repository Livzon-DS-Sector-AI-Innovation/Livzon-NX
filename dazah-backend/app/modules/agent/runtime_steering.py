"""Versioned read-only instructions stored in the Run event ledger."""

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException

from .runtime_models import RuntimeEvent, RuntimeRun
from .runtime_store import SteeringStatus, record, utcnow

STEERING_OPENED = "steering_opened"
STEERING_QUEUED = "steering_queued"
STEERING_APPLIED = "steering_applied"
STEERING_CLOSED = "steering_closed"
STEERING_EVENTS = (STEERING_OPENED, STEERING_QUEUED, STEERING_APPLIED, STEERING_CLOSED)


class SteeringIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    expected_version: int = Field(ge=0, strict=True)
    text: str = Field(min_length=1, max_length=1000)


def _steering_events(run: RuntimeRun) -> Select[tuple[RuntimeEvent]]:
    return select(RuntimeEvent).where(
        RuntimeEvent.run_id == run.id, RuntimeEvent.is_deleted.is_(False),
        RuntimeEvent.kind.in_(STEERING_EVENTS),
    )


async def latest_steering(db: AsyncSession, run: RuntimeRun) -> RuntimeEvent | None:
    events = await db.scalars(
        _steering_events(run).order_by(RuntimeEvent.sequence.desc()).limit(1)
    )
    return events.first()


def steering_status(run: RuntimeRun, latest: RuntimeEvent | None) -> SteeringStatus:
    if (
        run.status != "running" or run.impersonated or run.replenishment is not None
        or run.lease_until is None or run.lease_until <= utcnow()
        or latest is None or latest.kind == STEERING_CLOSED
    ):
        return "unavailable"
    return "pending" if latest.kind == STEERING_QUEUED else "available"


def _conflict(code: str, message: str) -> AppException:
    return AppException(status_code=409, message=message, detail={"error_code": code})


async def submit_steering(
    db: AsyncSession, run: RuntimeRun, instruction: SteeringIn, key: str,
) -> None:
    # The caller holds the Run row lock, shared by submission and Worker boundaries.
    existing = await db.scalar(_steering_events(run).where(
        RuntimeEvent.kind == STEERING_QUEUED,
        RuntimeEvent.data["key"].as_string() == key,
    ).limit(1))
    if existing is not None:
        if (
            existing.data.get("text") == instruction.text
            and existing.data.get("expected_version") == instruction.expected_version
        ):
            return
        raise _conflict("AGENT_STEERING_KEY", "该请求标识已用于另一条补充指令")
    status = steering_status(run, await latest_steering(db, run))
    if status == "unavailable":
        raise _conflict("AGENT_STEERING_UNAVAILABLE", "此任务当前无法接收补充指令")
    if instruction.expected_version != run.version:
        raise _conflict("AGENT_STEERING_VERSION", "任务状态已变化，请核对后重新提交")
    if status == "pending":
        raise _conflict("AGENT_STEERING_PENDING", "上一条补充指令仍在等待处理")
    run.version += 1
    record(db, run, STEERING_QUEUED, {
        **instruction.model_dump(mode="json"), "key": key, "version": run.version,
    }, actor_id=run.user_id)


async def steering_at_boundary(
    db: AsyncSession, run: RuntimeRun, after: int, *,
    open_window: bool, close_window: bool,
) -> RuntimeEvent | None:
    latest = await latest_steering(db, run)
    if (
        latest is not None and latest.kind == STEERING_QUEUED
        and latest.sequence > after
    ):
        return latest
    if latest is None and open_window and run.status == "running":
        run.version += 1
        record(db, run, STEERING_OPENED, {"version": run.version})
    if close_window and latest is not None and latest.kind != STEERING_CLOSED:
        run.version += 1
        record(db, run, STEERING_CLOSED, {"version": run.version})
    return None


async def acknowledge_steering(
    db: AsyncSession, run: RuntimeRun, sequence: int,
) -> None:
    latest = await latest_steering(db, run)
    if (
        latest is not None and latest.kind == STEERING_QUEUED
        and latest.sequence == sequence
    ):
        run.version += 1
        record(
            db, run, STEERING_APPLIED,
            {"version": run.version, "instruction": sequence},
        )
