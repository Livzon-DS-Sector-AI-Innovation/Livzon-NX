import base64
import json
import uuid
from datetime import UTC, datetime
from io import BytesIO
from types import SimpleNamespace as _SimpleNamespace
from typing import Any, cast

import pytest
from docx import Document
from fastapi import HTTPException, status

from app.core.llm import LLMProviderError
from app.core.llm.exceptions import LLMEndpointError
from app.modules.agent.schemas import (
    AgentAttachmentIn,
    AgentBackendV2Event,
    AgentChatRequest,
    AgentToolExecuteRequest,
    AgentTrustedSubject,
)
from app.modules.agent.service import (
    HUMAN_DECISION_REQUIRED_MESSAGE,
    AgentService,
    normalize_agent_basic_command,
)
from app.modules.procurement.contract_generator import generate_contract
from app.modules.procurement.schemas import ContractGenerateRequest

SimpleNamespace: Any = _SimpleNamespace


class AllowAllAccessScopeService:
    async def require_tool_access(self: Any, *args: Any, **kwargs: Any) -> Any:
        return None


class FakeDb:
    committed = False

    def __init__(self: Any) -> None:
        self.added = []  # type: ignore[var-annotated]

    async def commit(self: Any) -> None:
        self.committed = True

    async def flush(self: Any) -> None:
        return None

    async def scalar(self: Any, _query: Any) -> Any:
        return None

    async def get(self: Any, model: Any, item_id: Any) -> Any:
        return SimpleNamespace(
            id=item_id,
            role="admin",
            status="active",
            is_deleted=False,
            tenant_key="test",
        )

    def add(self: Any, item: Any) -> None:
        self.added.append(item)


def _subject() -> AgentTrustedSubject:
    return AgentTrustedSubject(
        tenant_id="test",
        user_id=uuid.uuid4(),
        source="internal",
    )


@pytest.mark.parametrize(
    "command",
    ["/new", "/restart", "/reset", "/新建会话"],
)
def test_session_reset_command_aliases(command: str) -> None:
    assert normalize_agent_basic_command(command) == "new"


def test_basic_help_and_status_commands() -> None:
    assert normalize_agent_basic_command(" /HELP ") == "help"
    assert normalize_agent_basic_command("/status") == "status"
    assert normalize_agent_basic_command("普通问题") is None
    assert normalize_agent_basic_command("/restrat") is None


@pytest.mark.anyio
async def test_restart_command_archives_old_web_session_and_creates_new_one() -> None:
    user_id = uuid.uuid4()
    old_session: Any = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=user_id,
        status="active",
        context={"channel": "web"},
        updated_by=user_id,
    )
    new_session: Any = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=user_id,
        status="active",
        context={"channel": "web"},
        updated_by=user_id,
    )
    archived: list[uuid.UUID] = []
    messages: list[SimpleNamespace] = []

    class ResetRepository:
        async def get_session(self: Any, _db: Any, session_id: Any) -> Any:
            return old_session if session_id == old_session.id else None

        async def archive_session(
            self: Any, _db: Any, *, session: Any, user_id: Any
        ) -> Any:
            session.status = "archived"
            archived.append(session.id)
            return session

        async def create_session(
            self: Any, _db: Any, *, user_id: Any, context: Any, title: Any
        ) -> Any:
            new_session.user_id = user_id
            new_session.context = context
            new_session.title = title
            return new_session

        async def add_message(
            self: Any,
            _db: Any,
            *,
            session_id: Any,
            role: Any,
            content: Any,
            metadata: Any,
            user_id: Any,
        ) -> Any:
            item: Any = SimpleNamespace(
                id=uuid.uuid4(),
                session_id=session_id,
                role=role,
                content=content,
                message_metadata=metadata,
                created_at=datetime.now(UTC),
            )
            messages.append(item)
            return item

        async def list_messages(self: Any, _db: Any, *, session_id: Any) -> Any:
            return [item for item in messages if item.session_id == session_id]

    service = AgentService(SimpleNamespace())
    service.repo = cast(Any, ResetRepository)()
    current_user: Any = SimpleNamespace(id=user_id, grant_version=0)

    session, history, _message = await service._prepare_chat_context(
        object(),  # type: ignore[arg-type]
        request=AgentChatRequest(
            session_id=old_session.id,
            message="/restart",
            context={"channel": "web"},
        ),
        current_user=current_user,
    )

    assert archived == [old_session.id]
    assert old_session.status == "archived"
    assert session.id == new_session.id
    assert history[-1]["content"] == "/restart"


class FakeAgentRepository:
    def __init__(self: Any) -> None:
        self.session = SimpleNamespace(
            id=uuid.uuid4(),
            user_id=None,
            context={},
            title=None,
        )
        self.messages = []  # type: ignore[var-annotated]
        self.tool_calls = []  # type: ignore[var-annotated]
        self.confirmations = {}  # type: ignore[var-annotated]

    async def create_session(
        self: Any, db: Any, *, user_id: Any, context: Any, title: Any
    ) -> Any:
        self.session.user_id = user_id
        self.session.context = context
        self.session.title = title
        return self.session

    async def get_session(self: Any, db: Any, session_id: Any) -> Any:
        return self.session if self.session.id == session_id else None

    async def add_message(
        self: Any,
        db: Any,
        *,
        session_id: Any,
        role: Any,
        content: Any,
        metadata: Any = None,
        user_id: Any = None,
    ) -> Any:
        message: Any = SimpleNamespace(
            id=uuid.uuid4(),
            session_id=session_id,
            role=role,
            content=content,
            message_metadata=metadata or {},
            created_at=datetime.now(UTC),
            user_id=user_id,
        )
        self.messages.append(message)
        return message

    async def list_messages(
        self: Any, db: Any, *, session_id: Any, limit: Any = 20
    ) -> Any:
        return self.messages[-limit:]

    async def list_session_attachments(
        self: Any, db: Any, *, session_id: Any, user_id: Any, limit: Any = 50
    ) -> Any:
        return []

    async def create_tool_call(
        self: Any,
        db: Any,
        *,
        session_id: Any,
        operation: Any,
        request_payload: Any,
    ) -> Any:
        call: Any = SimpleNamespace(
            session_id=session_id,
            operation=operation,
            request_payload=request_payload,
            status="started",
            response_payload=None,
            error_message=None,
        )
        self.tool_calls.append(call)
        return call

    async def finish_tool_call(
        self: Any,
        db: Any,
        call: Any,
        *,
        status: Any,
        response_payload: Any = None,
        error_message: Any = None,
    ) -> Any:
        call.status = status
        call.response_payload = response_payload
        call.error_message = error_message
        return call

    async def create_confirmation(
        self: Any,
        db: Any,
        *,
        session_id: Any,
        user_id: Any,
        operation: Any,
        summary: Any,
        risk_level: Any,
        request_payload: Any,
        expires_at: Any,
    ) -> Any:
        confirmation: Any = SimpleNamespace(
            id=uuid.uuid4(),
            is_deleted=False,
            session_id=session_id,
            user_id=user_id,
            operation=operation,
            summary=summary,
            risk_level=risk_level,
            status="pending",
            request_payload=request_payload,
            expires_at=expires_at,
        )
        self.confirmations[confirmation.id] = confirmation
        return confirmation

    async def get_confirmation(self: Any, db: Any, confirmation_id: Any) -> Any:
        return self.confirmations.get(confirmation_id)

    async def get_confirmation_for_update(
        self: Any, db: Any, confirmation_id: Any
    ) -> Any:
        return self.confirmations.get(confirmation_id)

    async def mirror_external_confirmation(self: Any, db: Any, **values: Any) -> Any:
        confirmation_id = values.pop("confirmation_id")
        existing = self.confirmations.get(confirmation_id)
        if existing is not None:
            return existing
        confirmation: Any = SimpleNamespace(
            id=confirmation_id,
            is_deleted=False,
            status="pending",
            **values,
        )
        self.confirmations[confirmation_id] = confirmation
        return confirmation

    async def finish_external_confirmation(
        self: Any,
        db: Any,
        confirmation: Any,
        *,
        status: Any,
        result_payload: Any,
        user_id: Any,
    ) -> Any:
        confirmation.status = status
        confirmation.result_payload = result_payload
        confirmation.updated_by = user_id
        return confirmation

    async def expire_confirmation(
        self: Any, db: Any, confirmation: Any, *, user_id: Any
    ) -> Any:
        confirmation.status = "expired"
        confirmation.updated_by = user_id
        return confirmation

    async def list_pending_confirmations(
        self: Any,
        db: Any,
        *,
        session_id: Any = None,
        user_id: Any = None,
    ) -> Any:
        now = datetime.now(UTC)
        return [
            confirmation
            for confirmation in self.confirmations.values()
            if confirmation.status == "pending"
            and confirmation.expires_at > now
            and (session_id is None or confirmation.session_id == session_id)
            and (user_id is None or confirmation.user_id == user_id)
        ]


class PolicyOnlyAgentService(AgentService):
    async def _call_hermes(self: Any, **kwargs: Any) -> Any:
        raise AssertionError("policy-blocked messages must not reach Hermes")


def _direct_image_request() -> tuple[AgentChatRequest, list[dict[str, Any]]]:
    raw = b"\x89PNG\r\n\x1a\nimage"
    encoded = base64.b64encode(raw).decode()
    return (
        AgentChatRequest(
            message="请分析这些附件",
            attachments=[
                AgentAttachmentIn(
                    filename="现场.png",
                    content_type="image/png",
                    size=len(raw),
                    data_base64=encoded,
                )
            ],
        ),
        [
            {
                "attachment_id": str(uuid.uuid4()),
                "filename": "现场.png",
                "content_type": "image/png",
                "size": len(raw),
                "kind": "image",
                "data_base64": encoded,
            }
        ],
    )


def test_direct_vision_route_is_limited_to_analysis_only_images() -> None:
    image = [{"kind": "image", "content_type": "image/png"}]
    document = [
        {"kind": "image", "content_type": "image/png"},
        {"kind": "document", "content_type": "text/plain"},
    ]

    assert AgentService._should_direct_vision_analyze("请分析图片", image) is True
    assert (
        AgentService._should_direct_vision_analyze("请根据图片查询库存", image)
        is False
    )
    assert (
        AgentService._should_direct_vision_analyze(
            "search inventory from this image", image
        )
        is False
    )
    assert AgentService._should_direct_vision_analyze("请分析附件", document) is False






@pytest.mark.anyio
async def test_direct_vision_allows_public_model_and_sanitizes_endpoint_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = AgentService(settings=SimpleNamespace(), repo=FakeAgentRepository())
    _, prepared = _direct_image_request()

    async def blocked(*args: Any, **kwargs: Any) -> str:
        selection = kwargs["model_selection"]
        assert selection.should_redact and not selection.internal_only
        raise LLMEndpointError("synthetic-private-address")

    monkeypatch.setattr(
        "app.modules.agent.service.llm_client", SimpleNamespace(chat_vision=blocked)
    )
    with pytest.raises(HTTPException) as exc_info:
        await service._call_direct_vision(message="分析图片", attachments=prepared)
    assert exc_info.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert "地址" in exc_info.value.detail
    assert "synthetic-private-address" not in exc_info.value.detail


@pytest.mark.anyio
async def test_direct_vision_preserves_provider_timeout_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = AgentService(settings=SimpleNamespace(), repo=FakeAgentRepository())
    _, prepared = _direct_image_request()

    async def timeout(
        _prompt: str, _image_urls: list[str], **_kwargs: Any
    ) -> str:
        raise LLMProviderError("provider timeout", status_code=504)

    monkeypatch.setattr("app.modules.agent.service.llm_client.chat_vision", timeout)

    with pytest.raises(HTTPException) as exc_info:
        await service._call_direct_vision(
            message="请分析图片",
            attachments=prepared,
        )

    assert exc_info.value.status_code == status.HTTP_504_GATEWAY_TIMEOUT
    assert exc_info.value.detail == (
        "视觉模型响应超时，请稍后重试或适当增加模型超时时间。"
    )


class StreamingAgentService(AgentService):
    async def _call_hermes_stream(self: Any, **kwargs: Any) -> Any:
        trace_id = uuid.uuid4()
        run_id = uuid.uuid4()
        yield AgentBackendV2Event(
            trace_id=trace_id,
            run_id=run_id,
            sequence=1,
            type="accepted",
            data={},
        )
        yield AgentBackendV2Event(
            trace_id=trace_id,
            run_id=run_id,
            sequence=2,
            type="text_delta",
            data={"text": "你好，"},
        )
        yield AgentBackendV2Event(
            trace_id=trace_id,
            run_id=run_id,
            sequence=3,
            type="ping",
            data={"ts": 1},
        )
        yield AgentBackendV2Event(
            trace_id=trace_id,
            run_id=run_id,
            sequence=4,
            type="text_delta",
            data={"text": "我正在查询。"},
        )
        yield AgentBackendV2Event(
            trace_id=trace_id,
            run_id=run_id,
            sequence=5,
            type="finished",
            data={
                "message": "你好，我正在查询。",
                "pending_confirmations": [],
                "tool_trace": [{"tool": "search"}],
            },
        )


class ErrorStreamingAgentService(AgentService):
    async def _call_hermes_stream(self: Any, **kwargs: Any) -> Any:
        trace_id = uuid.uuid4()
        run_id = uuid.uuid4()
        yield AgentBackendV2Event(
            trace_id=trace_id,
            run_id=run_id,
            sequence=1,
            type="accepted",
            data={},
        )
        yield AgentBackendV2Event(
            trace_id=trace_id,
            run_id=run_id,
            sequence=2,
            type="text_delta",
            data={"text": "处理中"},
        )
        yield AgentBackendV2Event(
            trace_id=trace_id,
            run_id=run_id,
            sequence=3,
            type="error",
            data={"message": "上游中断"},
        )


class CrashingStreamingAgentService(AgentService):
    async def _call_hermes_stream(self: Any, **kwargs: Any) -> Any:
        raise ValueError("internal contract mismatch")
        yield  # pragma: no cover


def parse_sse_events(frames: list[str]) -> list[tuple[str, dict[Any, Any]]]:
    events: list[Any] = []
    for frame in frames:
        event = "message"
        data_lines: list[Any] = []
        for line in frame.strip().splitlines():
            if line.startswith("event:"):
                event = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data_lines.append(line.removeprefix("data:").strip())
        if data_lines:
            events.append((event, json.loads("\n".join(data_lines))))
    return events


def test_human_decision_policy_detects_delegated_approval() -> None:
    assert AgentService._is_human_decision_required_message("帮我审批通过这条采购申请")
    assert AgentService._is_human_decision_required_message("直接驳回这个申请")
    assert AgentService._is_human_decision_required_message("请重启仓储飞书 WebSocket")
    assert AgentService._is_human_decision_required_message("请批准这条采购申请")


@pytest.mark.parametrize("message", [
    "请创建采购申请草稿，禁止审批，不要提交审批，确认前不要写入",
    "帮我创建草稿，不要直接审批或驳回",
    "请生成待确认卡片，不得执行批准",
])
def test_human_decision_policy_allows_explicitly_negated_actions(message: str) -> None:
    assert not AgentService._is_human_decision_required_message(message)


@pytest.mark.parametrize("message", [
    "不要驳回，请批准这条申请",
    "禁止重启连接，帮我审批通过申请",
    "不要只创建草稿，请直接审批",
])
def test_negation_does_not_allow_another_responsibility_action(message: str) -> None:
    assert AgentService._is_human_decision_required_message(message)


def test_human_decision_policy_allows_read_only_approval_queries() -> None:
    assert not AgentService._is_human_decision_required_message("查看待审批采购申请")
    assert not AgentService._is_human_decision_required_message(
        "给我查询待审批采购申请明细"
    )


def test_past_rejection_is_not_a_request_to_make_an_approval_decision() -> None:
    check = AgentService._is_human_decision_required_message
    assert not check("请核对驳回原因，把这张已驳回的单第1项改成3包，确认后保存")
    assert not check("把这张驳回单的数量改成3包，确认后保存")
    assert check("这张单被驳回过，帮我批准这条采购申请")
    assert check("请直接驳回这张办公用品采购申请")


def test_human_decision_policy_allows_confirmed_feishu_message_send() -> None:
    assert not AgentService._is_human_decision_required_message(
        "请通过飞书向但昊发送交互卡片，等待我点击确认执行后再发送"
    )
    assert not AgentService._is_human_decision_required_message(
        "此操作需要先生成确认卡片，不要直接执行"
    )
    assert not AgentService._is_human_decision_required_message(
        "如果我同意，请生成待确认项"
    )
















@pytest.mark.anyio
async def test_high_risk_tool_execution_returns_policy_refusal() -> None:
    repo: Any = FakeAgentRepository()
    service = AgentService(
        settings=SimpleNamespace(),
        repo=repo,
        access_scope_service=AllowAllAccessScopeService(),
    )

    response = await service.execute_tool(
        cast(Any, FakeDb)(),
        request=AgentToolExecuteRequest(
            operation="procurement.approve_purchase_request",
            params={"request_id": str(uuid.uuid4())},
            subject=_subject(),
        ),
    )

    assert response.ok is False
    assert response.requires_confirmation is False
    assert response.confirmation is None
    assert response.meta["policy"] == "human_decision_required"
    assert response.data["message"] == HUMAN_DECISION_REQUIRED_MESSAGE
    assert repo.tool_calls[0].status == "rejected_by_policy"












def test_contract_generation_sample_request_is_normalized() -> None:
    service = AgentService(settings=SimpleNamespace())

    request = service._normalize_tool_request(
        AgentToolExecuteRequest(
            operation="procurement.generate_contract",
            params={"department": "行政部", "month": "2026年7月"},
            reason="生成办公用品耗材采购合同示例（行政部 2026年7月）",
            subject=_subject(),
        )
    )

    assert request.params == {}
    assert request.body["category"] == "consumables"  # type: ignore[index]
    assert request.body["title"] == "办公用品耗材采购合同"  # type: ignore[index]
    assert request.body["contract_number"].startswith("AI-CONSUMABLES-")  # type: ignore[index]
    assert request.body["items"][0]["name"] == "办公用品耗材"  # type: ignore[index]
    assert request.body["items"][0]["department"] == "行政部"  # type: ignore[index]


@pytest.mark.anyio
async def test_agent_lists_all_contract_templates_with_fields() -> None:
    repo: Any = FakeAgentRepository()
    service = AgentService(
        settings=SimpleNamespace(),
        repo=repo,
        access_scope_service=AllowAllAccessScopeService(),
    )

    response = await service.execute_tool(
        cast(Any, FakeDb)(),
        request=AgentToolExecuteRequest(
            operation="procurement.list_contract_templates",
            subject=_subject(),
        ),
    )

    templates = response.data["templates"]
    by_category = {template["category"]: template for template in templates}

    assert response.ok is True
    assert set(by_category) == {
        "fixed-assets",
        "consumables",
        "hardware",
        "raw-materials",
    }
    assert by_category["fixed-assets"]["template"]["file"] == "fixed-assets.docx"
    assert by_category["fixed-assets"]["template"]["exists"] is True
    assert by_category["fixed-assets"]["template"]["size"] > 0
    assert "contract_number" in by_category["consumables"]["required_fields"]
    assert "seller.name" in by_category["raw-materials"]["required_fields"]
    assert by_category["hardware"]["item_required_fields"] == [
        "name",
        "quantity",
        "unit_price",
    ]
    assert repo.tool_calls[0].status == "succeeded"


@pytest.mark.anyio
async def test_agent_get_contract_template_normalizes_chinese_category() -> None:
    repo: Any = FakeAgentRepository()
    service = AgentService(
        settings=SimpleNamespace(),
        repo=repo,
        access_scope_service=AllowAllAccessScopeService(),
    )

    response = await service.execute_tool(
        cast(Any, FakeDb)(),
        request=AgentToolExecuteRequest(
            operation="procurement.get_contract_template",
            params={"category": "办公用品耗材"},
            subject=_subject(),
        ),
    )

    field_names = {field["name"] for field in response.data["fields"]}

    assert response.ok is True
    assert response.data["category"] == "consumables"
    assert response.data["template"]["file"] == "consumables.docx"
    assert "buyer_invoice_recipient" in field_names


def test_contract_generation_sample_matches_template_and_exports_docx() -> None:
    service = AgentService(settings=SimpleNamespace())
    request = service._normalize_tool_request(
        AgentToolExecuteRequest(
            operation="procurement.generate_contract",
            params={"department": "行政部", "month": "2026年7月"},
            reason="生成办公用品耗材采购合同示例（行政部 2026年7月）",
            subject=_subject(),
        )
    )
    payload = ContractGenerateRequest.model_validate(request.body)

    buffer, filename, media_type = generate_contract(payload)
    document = Document(BytesIO(buffer.getvalue()))
    text = "\n".join(
        [
            *(paragraph.text for paragraph in document.paragraphs),
            *(
                cell.text
                for table in document.tables
                for row in table.rows
                for cell in row.cells
            ),
        ]
    )

    assert filename.startswith("耗材合同_")
    assert filename.endswith(".docx")
    assert media_type.endswith(
        "vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert len(buffer.getvalue()) > 1000
    assert "办公用品耗材" in text
    assert "行政部" in text


@pytest.mark.anyio
async def test_contract_generation_without_items_returns_validation_error() -> None:
    repo: Any = FakeAgentRepository()
    service = AgentService(
        settings=SimpleNamespace(AGENT_WRITE_CONFIRM_TTL_SECONDS=300),
        repo=repo,
    )

    response = await service.execute_tool(
        cast(Any, FakeDb)(),
        request=AgentToolExecuteRequest(
            operation="procurement.generate_contract",
            params={"category": "耗材"},
            reason="生成耗材采购合同",
            subject=_subject(),
        ),
    )

    assert response.ok is False
    assert response.requires_confirmation is False
    assert response.meta["validation"] == "failed"
    assert "合同明细" in response.data["message"]
    assert repo.tool_calls[0].status == "invalid_request"
