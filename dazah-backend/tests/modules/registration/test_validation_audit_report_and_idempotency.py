"""回归：验证审核的报告格式与问题版本归属。

1. _render_report 是自然语言 Markdown，必须显式 response_format=None，
   否则 llm_client 默认 json_object 会把报告内容损坏（AGENTS.md LLM 边界）。
2. 审核问题与其生成时的报告绑定。
"""

from __future__ import annotations

from collections import Counter
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.modules.registration.schemas.validation_audit import (
    AuditIssueItem,
    AuditResult,
    TaskConclusion,
)
from app.modules.registration.service.validation_audit import ValidationAuditService


def _make_result() -> AuditResult:
    return AuditResult(
        conclusion=TaskConclusion.CONDITIONAL_PASS,
        risk_level="medium",
        compliant_count=3,
        non_compliant_count=1,
        summary="总结",
        issues=[
            AuditIssueItem(
                issue_no="P001",
                issue_type="general",
                dimension="内容",
                check_item="检查项",
                description="描述",
                suggestion="建议",
            )
        ],
    )


def _make_task() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        task_name="任务",
        product_name="产品",
        method_name="方法",
        source_company="公司",
        audit_mode="protocol",
        conclusion=None,
        risk_level=None,
        serious_count=0,
        general_count=0,
        suggestion_count=0,
        compliant_count=0,
        non_compliant_count=0,
    )


def _make_service() -> tuple[ValidationAuditService, SimpleNamespace]:
    session = SimpleNamespace()
    service = ValidationAuditService(session)  # type: ignore[arg-type]
    return service, session


@pytest.mark.asyncio
async def test_render_report_requests_markdown_with_current_result() -> None:
    service, _ = _make_service()
    task = _make_task()
    result = _make_result()

    with patch(
        "app.modules.registration.service.validation_audit.llm_client"
    ) as fake_llm:
        fake_llm.chat = AsyncMock(return_value="# 审核报告\n\n正文内容")
        markdown = await service._render_report(
            task, result, Counter(issue.issue_type for issue in result.issues)
        )

    assert markdown.startswith("# 审核报告")
    assert fake_llm.chat.await_args.kwargs["response_format"] is None
    prompt = fake_llm.chat.await_args.args[0][-1]["content"]
    assert "conditional_pass" in prompt
    assert "P001" in prompt


@pytest.mark.asyncio
async def test_saved_issues_use_the_published_report_identity() -> None:
    service, _ = _make_service()
    task = _make_task()
    result = _make_result()
    report = SimpleNamespace(id=uuid4(), task_id=str(task.id))

    service.issue_repo.create_batch = AsyncMock()
    await service._save_report_issues(report, result)

    service.issue_repo.create_batch.assert_awaited_once()
    saved_issue = service.issue_repo.create_batch.await_args.args[0][0]
    assert (saved_issue.issue_no, saved_issue.issue_type) == ("P001", "general")
    assert (saved_issue.task_id, saved_issue.report_id) == (report.task_id, report.id)
