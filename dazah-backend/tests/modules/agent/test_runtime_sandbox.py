import asyncio
import json
import sys
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.core.config import get_settings
from app.modules.agent import runtime_sandbox, runtime_store
from app.modules.agent.access_scope import AgentAccessScopeService
from app.modules.agent.models import AgentAttachment
from app.modules.agent.runtime_sandbox import (
    SANDBOX_INSPECT,
    AttachmentInspection,
    AttachmentInspectionInput,
    SandboxError,
    inspect_attachment,
    inspect_text,
    list_sandbox_inputs,
)
from app.modules.agent.schemas import (
    AgentChatRequest,
    AgentToolExecuteRequest,
    AgentTrustedSubject,
)
from app.modules.agent.tools import ToolContext, tool_registry
from app.platform.identity.models import User

LINUX = pytest.mark.skipif(sys.platform != "linux", reason="Linux sandbox")


@LINUX
async def test_inspection_runs_in_restricted_process():
    assert (await inspect_text("one two\nthree\n")).model_dump() == {
        "bytes": 14, "lines": 2, "words": 3,
    }


@LINUX
async def test_kernel_blocks_file_escape_writes_and_sockets(tmp_path):
    workspace = tmp_path / "allowed"
    workspace.mkdir()
    (workspace / "input.txt").write_bytes(b"granted")
    canary = tmp_path / "canary.txt"
    canary.write_bytes(b"ungranted")
    (workspace / "linked.txt").symlink_to(canary)
    probe = """
import json
import os
import runpy
import socket
import sys

policy = runpy.run_path(sys.argv[1])
root, outside = sys.argv[2:]
policy["isolate"](root)

def denied(action):
    try:
        fd = action()
    except PermissionError:
        return True
    if isinstance(fd, int):
        os.close(fd)
    else:
        fd.close()
    return False

fd = os.open(root + "/input.txt", os.O_RDONLY)
allowed = os.read(fd, 99) == b"granted"
os.close(fd)
result = {
    "authorized_read": allowed,
    "outside_read": denied(lambda: os.open(outside, os.O_RDONLY)),
    "parent_read": denied(lambda: os.open(root + "/../canary.txt", os.O_RDONLY)),
    "symlink_read": denied(lambda: os.open(root + "/linked.txt", os.O_RDONLY)),
    "metadata_handle": denied(lambda: os.open(outside, os.O_PATH)),
    "workspace_write": denied(
        lambda: os.open(root + "/new.txt", os.O_CREAT | os.O_WRONLY)
    ),
    "tcp": denied(lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM)),
    "udp": denied(lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM)),
    "unix": denied(lambda: socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)),
}
os.write(1, json.dumps(result).encode("ascii"))
os._exit(0)
"""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-S", "-c", probe, str(runtime_sandbox.ENTRYPOINT),
        str(workspace), str(canary), env={}, close_fds=True,
        stdout=asyncio.subprocess.PIPE,
    )
    out, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
    assert proc.returncode == 0
    assert json.loads(out) == dict.fromkeys((
        "authorized_read", "outside_read", "parent_read", "symlink_read",
        "metadata_handle", "workspace_write", "tcp", "udp", "unix",
    ), True)


@LINUX
@pytest.mark.parametrize("cancel", [False, True])
async def test_timeout_or_parent_cancellation_reaps_child_and_workspace(
    tmp_path, monkeypatch, cancel
):
    blocked = tmp_path / "blocked.py"
    blocked.write_text(
        "import runpy, sys\n"
        f"runpy.run_path({str(runtime_sandbox.ENTRYPOINT)!r})['isolate'](sys.argv[1])\n"
        "while True:\n    pass\n",
        encoding="utf-8",
    )
    spawn = asyncio.create_subprocess_exec
    started = asyncio.Event()
    seen = {}

    async def tracked(*args, **kwargs):
        proc = await spawn(*args, **kwargs)
        seen.update(proc=proc, workspace=Path(kwargs["cwd"]))
        started.set()
        return proc

    monkeypatch.setattr(runtime_sandbox, "ENTRYPOINT", blocked)
    monkeypatch.setattr(runtime_sandbox.asyncio, "create_subprocess_exec", tracked)
    job = asyncio.create_task(inspect_text("only staged data", timeout=0.3))
    await asyncio.wait_for(started.wait(), timeout=3)
    if cancel:
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
    else:
        with pytest.raises(SandboxError, match="sandbox_timeout"):
            await job
    assert seen["proc"].returncode is not None
    assert not seen["workspace"].exists()


@pytest.mark.parametrize("extra", ["path", "url", "command", "operation"])
def test_sandbox_tool_parameters_cannot_request_other_capabilities(extra):
    with pytest.raises(ValidationError):
        AttachmentInspectionInput.model_validate(
            {"attachment_id": str(uuid4()), extra: "outside-scope"}
        )


@pytest.mark.parametrize("run_status", ["running", "recovering"])
async def test_attachment_grant_is_bound_to_original_run_and_owner(
    db_session, monkeypatch, run_status
):
    settings = get_settings().model_copy(update={"AGENT_RUNTIME_SANDBOX_ENABLED": True})
    monkeypatch.setattr(runtime_sandbox, "get_settings", lambda: settings)
    monkeypatch.setattr(AgentAccessScopeService, "get_current_scope", AsyncMock())
    owner, peer = User(name="Sandbox owner"), User(name="Sandbox peer")
    db_session.add_all([owner, peer])
    await db_session.flush()
    run = await runtime_store.create_run(
        db_session, request=AgentChatRequest(message="inspect text"),
        user=owner, key="sandbox-test", impersonated=False,
    )
    run.status, run.fence = run_status, 1
    run.lease_until = runtime_store.utcnow() + timedelta(seconds=20)

    def attachment(user_id, message_id):
        return AgentAttachment(
            id=uuid4(), session_id=run.session_id, user_id=user_id,
            message_id=message_id, filename="sample.txt", content_type="text/plain",
            size=7, kind="text", object_key=str(uuid4()),
            sha256="0" * 64, extracted_text="visible",
        )

    granted = attachment(owner.id, run.message_id)
    old = attachment(owner.id, uuid4())
    foreign = attachment(peer.id, run.message_id)
    db_session.add_all([granted, old, foreign])
    await db_session.flush()
    assert await list_sandbox_inputs(db_session, run) == [
        {"attachment_id": str(granted.id), "filename": "sample.txt"},
    ]
    request = AgentToolExecuteRequest(
        operation=SANDBOX_INSPECT, session_id=run.session_id, trace_id=run.id,
        subject=AgentTrustedSubject(
            tenant_id=run.tenant_id, user_id=owner.id, source="web"
        ),
        execution_context={"source": "runtime", "child_id": "1-1", "sandbox_fence": 1},
    )
    context = ToolContext(db_session, run.session_id, owner.id, owner, None, request)
    execute = AsyncMock(return_value=AttachmentInspection(bytes=7, lines=1, words=1))
    monkeypatch.setattr(runtime_sandbox, "inspect_text", execute)

    spec = tool_registry.require(SANDBOX_INSPECT)
    assert spec.write is False and spec.workflow_allowed is False
    for row in (old, foreign):
        with pytest.raises(HTTPException) as denied:
            await inspect_attachment(
                context, AttachmentInspectionInput(attachment_id=row.id)
            )
        assert denied.value.status_code == 403
    denied_context = replace(context, raw_request=request.model_copy(
        update={"execution_context": {"source": "admin_control_plane"}}
    ))
    with pytest.raises(HTTPException) as denied:
        await inspect_attachment(
            denied_context, AttachmentInspectionInput(attachment_id=granted.id)
        )
    assert denied.value.status_code == 403
    execute.assert_not_awaited()
    assert await inspect_attachment(
        context, AttachmentInspectionInput(attachment_id=granted.id)
    ) == {"filename": "sample.txt", "bytes": 7, "lines": 1, "words": 1}
    execute.assert_awaited_once_with("visible")
