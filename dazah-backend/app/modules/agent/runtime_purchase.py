"""Explicit, model-independent preparation and execution of the pilot purchase."""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

from dazah_agent_runtime.workflow import RecoverableAgentError
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.platform.identity.models import User

from .models import AgentConfirmation
from .runtime_models import RuntimeInteraction, RuntimeRun
from .runtime_store import payload_hash, record, utcnow
from .schemas import AgentToolExecuteRequest, AgentTrustedSubject
from .service import AgentService

READ_STOCK = "warehouse.list_raw_materials"
READ_BASIS = "procurement.get_replenishment_basis"
SUBMIT = "procurement.submit_replenishment"
GET_RECEIPT = "procurement.get_purchase_request"


class ReplenishmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    strategy: Literal["conservative"]
    material_code: str = Field(min_length=1, max_length=64)
    department: str = Field(min_length=1, max_length=200)
    unit_price: Decimal = Field(gt=0, max_digits=14, decimal_places=4)


class Stock(BaseModel):
    code: str
    name: str
    unit: str
    available: Decimal
    safety: Decimal
    updated_at: datetime


class RequestLine(BaseModel):
    status: str
    unit: str
    quantity: Decimal


class Basis(BaseModel):
    lines: list[RequestLine]
    version: str = Field(pattern="^[a-f0-9]{64}$")


class PurchaseEvidenceError(Exception):
    pass


def tool_request(
    run: RuntimeRun, operation: str, arguments: dict[str, JsonValue]
) -> AgentToolExecuteRequest:
    return AgentToolExecuteRequest(
        operation=operation,
        params=arguments,
        session_id=run.session_id,
        trace_id=run.id,
        subject=AgentTrustedSubject(
            user_id=run.user_id,
            tenant_id=run.tenant_id,
            source="web",
        ),
        execution_context={"source": "runtime_purchase"},
    )


async def purchase_evidence(
    db: AsyncSession, service: AgentService, run: RuntimeRun, request: ReplenishmentIn
) -> dict[str, str]:
    stock = await service.execute_tool(db, request=tool_request(run, READ_STOCK, {}))
    purchase = await service.execute_tool(
        db,
        request=tool_request(
            run, READ_BASIS, request.model_dump(include={"material_code", "department"})
        ),
    )
    if not stock.ok or not purchase.ok:
        raise RecoverableAgentError("purchase_evidence_unavailable", retryable=True)
    if not isinstance(stock.data, list):
        raise PurchaseEvidenceError
    matches = [
        item
        for item in stock.data
        if isinstance(item, dict) and item.get("code") == request.material_code
    ]
    if len(matches) != 1:
        raise PurchaseEvidenceError
    try:
        inventory = Stock.model_validate(matches[0])
        basis = Basis.model_validate(purchase.data)
    except ValidationError as exc:
        raise PurchaseEvidenceError from exc
    if (
        not inventory.unit
        or not inventory.available.is_finite()
        or not inventory.safety.is_finite()
        or inventory.available < 0
        or inventory.safety <= 0
        or inventory.updated_at.tzinfo is None
        or not timedelta(0) <= utcnow() - inventory.updated_at <= timedelta(hours=24)
        or any(
            line.unit != inventory.unit
            or line.quantity < 0
            or line.status == "approved"
            for line in basis.lines
        )
    ):
        # Approved records do not carry receipt or transit state in the current source.
        raise PurchaseEvidenceError
    outstanding = sum((line.quantity for line in basis.lines), Decimal(0))
    candidate = max(Decimal(0), inventory.safety - inventory.available - outstanding)
    quantity = candidate.quantize(Decimal("0.0001"), rounding="ROUND_DOWN")
    return {
        "material_code": inventory.code,
        "material_name": inventory.name,
        "unit": inventory.unit,
        "department": request.department,
        "quantity": str(quantity),
        "unit_price": str(request.unit_price),
        "open_requested": str(outstanding),
        "strategy": request.strategy,
        "available": str(inventory.available),
        "safety": str(inventory.safety),
        "inventory_updated_at": inventory.updated_at.isoformat(),
        "purchase_basis": basis.version,
        "in_transit": "0",
    }


def preview(facts: dict[str, str]) -> str:
    return (
        f"{facts['material_name']}（{facts['material_code']}）"
        f"可用库存 {facts['available']}、"
        f"安全库存 {facts['safety']}、在途 {facts['in_transit']}、"
        f"已申请 {facts['open_requested']}，"
        f"建议补货 {facts['quantity']} {facts['unit']}。"
        f"申购部门为 {facts['department']}，填报单价 {facts['unit_price']} 元。"
    )


async def commit_purchase(
    db: AsyncSession,
    service: AgentService,
    user: User,
    run: RuntimeRun,
    interaction: RuntimeInteraction,
    facts: dict[str, str],
) -> None:
    settings = get_settings()
    if not settings.agent_procurement_write_enabled or run.impersonated:
        raise HTTPException(403, "当前环境或身份不允许执行补货写入")
    if interaction.expires_at <= utcnow():
        raise HTTPException(409, "确认已过期，请重新核对")
    expected = {**facts, "grant_version": user.grant_version}
    if interaction.payload.get("payload_hash") != payload_hash(expected):
        raise HTTPException(409, "补货依据已变更")
    arguments: dict[str, JsonValue] = {
        key: facts[key]
        for key in (
            "material_code",
            "material_name",
            "unit",
            "department",
            "quantity",
            "unit_price",
            "open_requested",
            "purchase_basis",
            "strategy",
        )
    }
    result = await service.tool_executor.execute_confirmed(
        db,
        request=tool_request(run, SUBMIT, arguments),
        current_user=user,
        confirmation=AgentConfirmation(
            id=interaction.id, session_id=run.session_id, user_id=user.id
        ),
        agent_service=service,
    )
    if (
        not result.ok
        or not isinstance(result.data, dict)
        or result.data.get("id") != str(interaction.id)
    ):
        raise RecoverableAgentError("purchase_result_unknown", retryable=True)
    status = result.data.get("status")
    if not isinstance(status, str) or not status.startswith("pending_"):
        raise RecoverableAgentError("purchase_result_unknown", retryable=True)
    record_purchase_receipt(db, run, interaction.id, status)


def record_purchase_receipt(
    db: AsyncSession, run: RuntimeRun, action_id: UUID, status: str
) -> None:
    run.status = "waiting_approval"
    run.result = {
        "purchase_request_id": str(action_id),
        "purchase_status": status,
    }
    run.lease_until = None
    run.version += 1
    record(db, run, "waiting_approval", run.result)
