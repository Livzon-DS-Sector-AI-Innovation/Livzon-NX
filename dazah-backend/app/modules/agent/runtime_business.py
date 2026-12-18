"""Prepare and validate explicitly confirmed business operations."""

from uuid import UUID

from dazah_agent_runtime.workflow import ProposedWrite, RecoverableAgentError
from fastapi import HTTPException
from pydantic import BaseModel, JsonValue, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redaction import redact_sensitive
from app.platform.identity.models import User
from app.platform.identity.page_policy import get_page_definition

from .models import AgentConfirmation
from .runtime_models import RuntimeInteraction, RuntimeRun
from .runtime_store import page_sharing_read_only, payload_hash, utcnow
from .schemas import AgentToolExecuteRequest, AgentTrustedSubject
from .service import AgentService
from .tools import AgentToolSpec, tool_registry


class RuntimeToolPreview(BaseModel):
    summary: str
    confirmation_arguments: dict[str, JsonValue] | None
    display_arguments: dict[str, JsonValue]
    plan_id: UUID | None = None


def write_tool(operation: str) -> AgentToolSpec | None:
    spec = tool_registry.get(operation)
    if (
        spec and spec.write and spec.confirmation_required
        and spec.runtime_write and not spec.human_decision_required
        and not spec.sensitive_action
        and (
            spec.module or (spec.runtime_write == "transaction" and not spec.page_keys)
        )
    ):
        return spec
    return None


def business_hash(
    confirmation: AgentConfirmation, user: User, spec: AgentToolSpec,
) -> str:
    return payload_hash([
        str(confirmation.id), confirmation.request_payload, user.grant_version,
        spec.capability_version, spec.runtime_write,
    ])


async def prepare_business_write(
    db: AsyncSession, service: AgentService, run: RuntimeRun, user: User,
    proposal: ProposedWrite,
) -> tuple[dict[str, JsonValue], AgentConfirmation | None]:
    spec = write_tool(proposal.operation)
    if spec is None or run.impersonated or page_sharing_read_only(run):
        raise RecoverableAgentError("business_write_denied")
    request = AgentToolExecuteRequest(
        operation=spec.name,
        subject=AgentTrustedSubject(
            tenant_id=run.tenant_id, user_id=user.id, source="web",
        ),
        session_id=run.session_id, trace_id=run.id,
        execution_context={"source": "runtime", "page_key": proposal.page_key},
    )
    preview: RuntimeToolPreview | None = None
    arguments = proposal.arguments
    try:
        if spec.runtime_preview:
            reader = tool_registry.get(spec.runtime_preview)
            if reader is None or reader.write or reader.module != spec.module:
                raise RecoverableAgentError("business_write_denied")
            query = reader.input_model.model_validate(arguments).model_dump(mode="json")
            result = await service.execute_tool(db, request=request.model_copy(update={
                "operation": reader.name, "params": query,
            }))
            if not result.ok or result.requires_confirmation:
                raise RecoverableAgentError("business_write_denied")
            preview = RuntimeToolPreview.model_validate(result.data)
            if preview.confirmation_arguments is None:
                return {"summary": preview.summary}, None
            arguments = preview.confirmation_arguments
        validated = spec.input_model.model_validate(arguments)
    except ValidationError as exc:
        raise RecoverableAgentError("tool_parameters_invalid") from exc
    arguments = validated.model_dump(mode="json", exclude_none=True)
    if arguments != redact_sensitive(arguments):
        raise RecoverableAgentError("business_write_denied")
    request.params = arguments
    page_key = proposal.page_key
    if spec.module:
        grant = await service.tool_executor._resolve_tool_page_grant(
            db, spec=spec, request=request, validated=validated, user=user,
        )
        if grant:
            page_key = grant.page_key
        if page_key is None and len(spec.page_keys) == 1:
            page_key = spec.page_keys[0]
        if page_key not in spec.page_keys:
            raise HTTPException(403, "请选择此操作对应的授权页面")
    elif page_key is not None:
        raise RecoverableAgentError("business_write_denied")
    page = get_page_definition(page_key) if page_key else None
    request.execution_context["page_key"] = page_key
    prepared = await service.execute_tool(db, request=request)
    if not prepared.requires_confirmation or prepared.confirmation is None:
        raise RecoverableAgentError("business_write_denied")
    confirmation = await db.get(AgentConfirmation, prepared.confirmation.id)
    if confirmation is None:
        raise RecoverableAgentError("business_write_denied")
    return {
        "confirmation_id": str(confirmation.id), "operation": spec.name,
        "operation_version": spec.capability_version,
        "summary": preview.summary if preview else spec.summary,
        "arguments": preview.display_arguments if preview else arguments,
        "page_key": page_key, "page_name": page.page_name if page else page_key,
        "payload_hash": business_hash(confirmation, user, spec),
        **({"plan_id": str(preview.plan_id)} if preview and preview.plan_id else {}),
        "effect": (
            "确认后只执行预览中列出的待处理项。"
            if preview else "确认后将按所示参数执行业务操作。"
        ),
    }, confirmation


async def checked_business_write(
    db: AsyncSession, service: AgentService, run: RuntimeRun,
    interaction: RuntimeInteraction, user: User,
) -> tuple[AgentConfirmation, AgentToolExecuteRequest, AgentToolSpec]:
    if interaction.decision != "confirm":
        raise RecoverableAgentError("business_write_denied")
    return await load_business_confirmation(db, service, run, interaction, user)


async def load_business_confirmation(
    db: AsyncSession, service: AgentService, run: RuntimeRun,
    interaction: RuntimeInteraction, user: User,
) -> tuple[AgentConfirmation, AgentToolExecuteRequest, AgentToolSpec]:
    value = interaction.payload.get("confirmation_id")
    if (
        run.impersonated or page_sharing_read_only(run)
        or not isinstance(value, str)
    ):
        raise RecoverableAgentError("business_write_denied")
    confirmation = await service.repo.get_confirmation_for_update(db, UUID(value))
    spec = write_tool(confirmation.operation) if confirmation else None
    if (
        confirmation is None or spec is None or confirmation.status != "pending"
        or confirmation.user_id != user.id or confirmation.session_id != run.session_id
        or confirmation.expires_at <= utcnow() or interaction.expires_at <= utcnow()
        or interaction.payload.get("payload_hash")
        != business_hash(confirmation, user, spec)
    ):
        raise RecoverableAgentError("business_confirmation_invalid")
    request = AgentToolExecuteRequest.model_validate(confirmation.request_payload)
    if (
        request.operation != confirmation.operation
        or request.trace_id != run.id or request.subject.tenant_id != run.tenant_id
        or request.subject.user_id != user.id or request.session_id != run.session_id
    ):
        raise RecoverableAgentError("business_write_denied")
    return confirmation, request, spec
