"""Authorize and stage a single attachment for a disposable local process."""

import asyncio
import signal
import sys
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.platform.identity.models import User

from .models import AgentAttachment, AgentMessage
from .runtime_models import RuntimeRun
from .runtime_sandbox_process import MAX_INPUT_BYTES
from .runtime_store import ACTIVE
from .tools import ToolContext, agent_tool

SANDBOX_INSPECT = "agent.inspect_attachment"
ENTRYPOINT = Path(__file__).with_name("runtime_sandbox_process.py").resolve()
WALL_SECONDS = 3.0
MAX_OUTPUT_BYTES = 1024

SandboxCode = Literal[
    "sandbox_unavailable", "sandbox_denied", "sandbox_input_too_large",
    "sandbox_timeout", "sandbox_result_invalid",
]


class SandboxError(Exception):
    def __init__(self, code: SandboxCode) -> None:
        super().__init__(code)
        self.code = code


class AttachmentInspectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attachment_id: UUID


class AttachmentInspection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    bytes: int = Field(ge=0, le=MAX_INPUT_BYTES)
    lines: int = Field(ge=0, le=MAX_INPUT_BYTES)
    words: int = Field(ge=0, le=MAX_INPUT_BYTES)


def _attachments(run: RuntimeRun) -> tuple[ColumnElement[bool], ...]:
    return (
        AgentAttachment.user_id == run.user_id,
        AgentAttachment.session_id == run.session_id,
        AgentAttachment.message_id == run.message_id,
        AgentAttachment.is_deleted.is_(False),
        AgentAttachment.extracted_text.is_not(None),
    )


async def list_sandbox_inputs(
    db: AsyncSession, run: RuntimeRun
) -> list[dict[str, str]]:
    rows = (await db.execute(
        select(AgentAttachment.id, AgentAttachment.filename)
        .where(*_attachments(run))
        .order_by(AgentAttachment.created_at, AgentAttachment.id)
        .limit(5)
    )).all()
    return [{"attachment_id": str(row.id), "filename": row.filename} for row in rows]


async def inspect_text(
    text: str, *, timeout: float = WALL_SECONDS
) -> AttachmentInspection:
    if sys.platform != "linux":
        raise SandboxError("sandbox_unavailable")
    data = text.encode("utf-8")
    if len(data) > MAX_INPUT_BYTES:
        raise SandboxError("sandbox_input_too_large")

    with TemporaryDirectory(prefix="dazah-sandbox-") as workspace:
        try:
            (Path(workspace) / "input.txt").write_bytes(data)
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-I", "-S", str(ENTRYPOINT), workspace,
                cwd=workspace,
                env={},
                close_fds=True,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except OSError as exc:
            raise SandboxError("sandbox_unavailable") from exc
        try:
            async with asyncio.timeout(timeout):
                assert proc.stdout is not None
                try:
                    out = await proc.stdout.readexactly(MAX_OUTPUT_BYTES + 1)
                except asyncio.IncompleteReadError as exc:
                    out = exc.partial
                else:
                    raise SandboxError("sandbox_result_invalid")
                status = await proc.wait()
        except TimeoutError as exc:
            raise SandboxError("sandbox_timeout") from exc
        finally:
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.kill()
                # Drain the pipe after killing so an overproducing child also reaps.
                await proc.communicate()
    if status == -signal.SIGXCPU:
        raise SandboxError("sandbox_timeout")
    if status != 0:
        raise SandboxError(
            "sandbox_unavailable" if status == 70 else "sandbox_denied"
        )
    try:
        return AttachmentInspection.model_validate_json(out)
    except ValidationError as exc:
        raise SandboxError("sandbox_result_invalid") from exc


async def _authorized_attachment(
    context: ToolContext, attachment_id: UUID
) -> tuple[str, str]:
    request = context.raw_request
    binding = request.execution_context
    if (
        not get_settings().AGENT_RUNTIME_SANDBOX_ENABLED
        or request.subject.source != "web"
        or binding.get("source") != "runtime"
        or not binding.get("child_id")
        or context.user is None
    ):
        raise HTTPException(403, "沙箱工具要求已授权的 Agent 子任务")
    run = await context.db.get(RuntimeRun, request.trace_id)
    if (
        run is None or run.status not in ACTIVE
        or run.impersonated
        or run.user_id != context.user.id
        or run.tenant_id != request.subject.tenant_id
        or run.session_id != context.session_id
        or run.session_version != context.user.session_version
        or run.fence != binding.get("sandbox_fence")
        or run.lease_until is None or run.lease_until <= datetime.now(UTC)
    ):
        raise HTTPException(403, "沙箱任务授权无效")
    result = (await context.db.execute(
        select(AgentAttachment.filename, AgentAttachment.extracted_text)
        .join(AgentMessage, AgentMessage.id == AgentAttachment.message_id)
        .join(User, User.id == AgentAttachment.user_id)
        .where(
            AgentAttachment.id == attachment_id,
            *_attachments(run),
            User.status == "active",
            User.is_deleted.is_(False),
            User.session_version == run.session_version,
            func.coalesce(User.tenant_key, "default") == run.tenant_id,
            AgentMessage.is_deleted.is_(False),
            AgentMessage.message_metadata["grant_version"].as_integer()
            == User.grant_version,
        )
    )).one_or_none()
    if result is None or result.extracted_text is None:
        raise HTTPException(403, "附件不在当前任务的授权范围内")
    return result.filename, result.extracted_text


@agent_tool(
    name=SANDBOX_INSPECT,
    summary="在隔离沙箱统计当前消息附件文本的字节数、行数和词数",
    input_model=AttachmentInspectionInput,
    workflow_allowed=False,
    result_kind="statistics",
    risk_level="low",
)
async def inspect_attachment(
    context: ToolContext, data: AttachmentInspectionInput
) -> dict[str, str | int]:
    filename, content = await _authorized_attachment(context, data.attachment_id)
    result = await inspect_text(content)
    return {"filename": filename, **result.model_dump()}
