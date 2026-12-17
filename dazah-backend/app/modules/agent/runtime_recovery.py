"""Deterministic recovery policy and its append-only Run audit records."""

from dataclasses import dataclass
from typing import Literal

from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .runtime_models import RuntimeEvent, RuntimeRun
from .runtime_store import record

MAX_AUTOMATIC_ATTEMPTS = 5
MAX_ATTEMPTS_PER_FAULT = 3
RecoveryStage = Literal[
    "plan", "read", "respond", "purchase_evidence", "purchase_receipt",
]

_TRANSIENT = frozenset({
    "model_output_invalid", "model_rate_limited", "model_unavailable",
    "tool_result_invalid", "tool_unavailable", "vision_unavailable",
    "tool_parameters_invalid", "tool_result_too_large", "recovery_timeout",
    "purchase_evidence_unavailable",
    "purchase_result_unknown",
})
_DENIED = frozenset({
    "access_revoked", "grant_changed", "tool_denied", "purchase_access_denied",
    "sandbox_denied",
})
_GRAPH_OPERATIONS = {
    "plan": "retry_planner", "read": "retry_failed_reads", "respond": "retry_reply",
}
_DIAGNOSES = {
    "model_unconfigured": "当前没有可用的模型配置。恢复后可从失败步骤继续。",
    "model_endpoint_invalid": (
        "模型服务地址不可用，请联系管理员检查地址和网络配置。恢复后可从失败步骤继续。"
    ),
    "model_rate_limited": "模型暂时限流。已保留原任务和已完成的查询。",
    "model_output_invalid": "模型输出未通过校验。已保留原任务和已完成的查询。",
    "tool_unavailable": "当前查询工具不可用。已保留原任务和已完成的查询。",
    "tool_result_invalid": "查询结果未通过校验。已保留原任务和已完成的查询。",
    "tool_parameters_invalid": "查询参数未通过工具校验。",
    "tool_result_too_large": "查询结果超出当前任务可处理的范围。",
}


@dataclass(frozen=True)
class RecoveryAction:
    automatic: bool
    manual: Literal["retry", "recheck", "cancel"]
    operation: str
    diagnosis: str


def recovery_action(
    stage: RecoveryStage, code: str, retryable: bool
) -> RecoveryAction:
    if code in _DENIED:
        return RecoveryAction(False, "cancel", "stop", "当前授权不足，任务已停止执行。")
    if code == "tool_budget_exhausted":
        return RecoveryAction(False, "cancel", "stop", "当前任务已达到工具调用上限。")
    if stage == "purchase_receipt":
        return RecoveryAction(
            retryable, "recheck", "check_purchase_receipt",
            "采购提交结果尚未核实。系统仅按原操作编号查询单据。",
        )
    if stage == "purchase_evidence":
        diagnosis = (
            "无法核实物料、库存时效、单位或采购在途状态。"
            if code == "purchase_evidence_invalid"
            else "补货依据暂时不可用。恢复后将重新读取库存和采购依据。"
        )
        return RecoveryAction(
            retryable and code in _TRANSIENT, "retry", "refresh_purchase_evidence",
            diagnosis,
        )
    return RecoveryAction(
        retryable and code in _TRANSIENT, "retry", _GRAPH_OPERATIONS[stage],
        _DIAGNOSES.get(code, "当前步骤未通过，已保留原任务和已完成的查询。"),
    )


async def recovery_events(db: AsyncSession, run: RuntimeRun) -> list[RuntimeEvent]:
    return list(await db.scalars(
        select(RuntimeEvent)
        .where(
            RuntimeEvent.run_id == run.id,
            RuntimeEvent.kind.in_({
                "recovering", "recovery_attempt", "recovery_verified",
                "recovery_failed",
            }),
        )
        .order_by(RuntimeEvent.sequence.desc())
    ))


def _has_event(events: list[RuntimeEvent], kind: str, occurrence: str) -> bool:
    return any(
        event.kind == kind and event.data.get("occurrence") == occurrence
        for event in events
    )


async def begin_recovery(
    db: AsyncSession,
    run: RuntimeRun,
    *,
    occurrence: str,
    stage: RecoveryStage,
    code: str,
    retryable: bool,
    previous: str | None = None,
    operation_id: str | None = None,
) -> bool:
    """Caller owns the fenced Run lock. A replay keeps the same budget decision."""
    events = await recovery_events(db, run)
    if _has_event(events, "recovering", occurrence):
        return _has_event(events, "recovery_attempt", occurrence)
    action = recovery_action(stage, code, retryable)
    fingerprint = f"{stage}:{code}"
    attempts = [event for event in events if event.kind == "recovery_attempt"]
    permitted = action.automatic and len(attempts) < MAX_AUTOMATIC_ATTEMPTS and sum(
        event.data.get("fingerprint") == fingerprint for event in attempts
    ) < MAX_ATTEMPTS_PER_FAULT
    if previous and not _has_event(events, "recovery_verified", previous):
        record(db, run, "recovery_failed", {"occurrence": previous, "fault_code": code})
    run.status = "recovering"
    run.version += 1
    run.fault_code = code
    record(db, run, "recovering", {
        "occurrence": occurrence, "fault_code": code, "stage": stage,
        "operation": action.operation, "diagnosis": action.diagnosis,
        "side_effect": "unknown" if stage == "purchase_receipt" else "none",
        "next_action": action.manual,
        "operation_id": operation_id,
        "budget_exhausted": action.automatic and not permitted,
    })
    if permitted:
        record(db, run, "recovery_attempt", {
            "occurrence": occurrence, "fingerprint": fingerprint,
            "operation": action.operation, "attempt": len(attempts) + 1,
        })
    return permitted


async def verify_recovery(db: AsyncSession, run: RuntimeRun, occurrence: str) -> None:
    events = await recovery_events(db, run)
    if not _has_event(events, "recovering", occurrence) or _has_event(
        events, "recovery_verified", occurrence
    ):
        return
    record(db, run, "recovery_verified", {"occurrence": occurrence})
    if run.status == "recovering":
        run.status = "running"
    run.version += 1
    run.fault_code = None


async def handoff_details(
    db: AsyncSession, run: RuntimeRun, occurrence: str
) -> dict[str, JsonValue]:
    events = await recovery_events(db, run)
    fault = next((
        event for event in events
        if event.kind == "recovering" and event.data.get("occurrence") == occurrence
    ), None)
    if fault is None:
        return {"fault_code": run.fault_code, "next_action": "retry"}
    return {
        "fault_id": str(fault.id),
        "fault_code": fault.data["fault_code"],
        "diagnosis": fault.data["diagnosis"],
        "next_action": fault.data["next_action"],
        "side_effect": fault.data["side_effect"],
        "operation_id": fault.data["operation_id"],
        "budget_exhausted": fault.data["budget_exhausted"],
        "automatic_attempts": sum(
            event.kind == "recovery_attempt" for event in events
        ),
    }
