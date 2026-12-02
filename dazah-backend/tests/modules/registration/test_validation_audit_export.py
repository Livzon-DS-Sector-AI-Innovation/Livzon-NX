from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import quote
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.registration.api import validation_audit
from app.modules.registration.models.validation_audit import ValidationAuditReport
from app.modules.registration.repository.validation_audit import (
    ValidationAuditReportRepository,
)
from app.platform.identity import deps, page_policy
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.schemas import EffectivePageGrantOut, PageDataScopeInput


@pytest.mark.parametrize(
    "storage",
    ["legacy_file", "missing", "directory", "no_report", "markdown", "stale_copy"],
)
async def test_validation_audit_export_requires_sensitive_grant(
    storage: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = uuid4()
    report_id = uuid4()
    path = f"/registration/validation-audit/{task_id}"
    page_key = page_policy.page_key_for_route(path)
    assert page_key is not None
    report_file = tmp_path / "审核报告 V1.md"
    content = "# 审核结论\n\n复核意见".encode()
    if storage == "legacy_file":
        report_file.write_bytes(content)
    elif storage == "stale_copy":
        report_file.write_bytes(b"# Stale copy")
    elif storage == "directory":
        report_file.mkdir()

    app = FastAPI()
    app.include_router(
        validation_audit.router,
        prefix="/api/v1/registration/validation-audit",
        dependencies=[Depends(deps.require_module_view("registration"))],
    )
    app.dependency_overrides[get_db] = lambda: AsyncMock()
    app.dependency_overrides[deps.get_current_user] = lambda: SimpleNamespace(
        id=uuid4(), role="user"
    )
    app.dependency_overrides[deps.get_settings] = lambda: SimpleNamespace(
        effective_module_access_mode="all"
    )
    grant = EffectivePageGrantOut(
        page_key=page_key,
        module_code="registration",
        permissions=["access", "query", "operate"],
        sensitive_actions=[],
        data_scope=PageDataScopeInput(scope_type="not_applicable"),
        source="user",
    )
    monkeypatch.setattr(
        PagePermissionService, "effective_grants", AsyncMock(return_value=[grant])
    )
    monkeypatch.setattr(
        page_policy,
        "_api_catalog_provider",
        lambda: page_policy.collect_http_route_catalog(app.routes),
    )
    service = SimpleNamespace(
        get_task=AsyncMock(return_value=SimpleNamespace(id=task_id)),
        get_report=AsyncMock(
            return_value=None
            if storage == "no_report"
            else SimpleNamespace(
                id=report_id,
                report_markdown=content.decode()
                if storage in {"markdown", "stale_copy"}
                else None,
                report_file_path=None if storage == "markdown" else str(report_file),
            )
        ),
    )
    monkeypatch.setattr(validation_audit, "ValidationAuditService", lambda _db: service)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        route = f"/api/v1/registration/validation-audit/tasks/{task_id}/export"
        headers = {"X-Dazah-Page-Path": path}
        params = {"report_id": str(report_id)}
        assert (await client.get(route, headers=headers)).status_code == 405
        denied = await client.post(route, headers=headers, params=params)
        assert denied.status_code == 403
        service.get_task.assert_not_awaited()
        service.get_report.assert_not_awaited()

        grant.sensitive_actions = ["sensitive_export"]
        invalid = await client.post(
            route, headers=headers, params={"report_id": "invalid"}
        )
        assert invalid.status_code == 422
        exported = await client.post(route, headers=headers, params=params)

    service.get_report.assert_awaited_once_with(task_id, report_id=report_id)
    if storage in {"legacy_file", "markdown", "stale_copy"}:
        assert exported.status_code == 200
        assert exported.content == content
        assert exported.headers["content-type"] == "text/markdown; charset=utf-8"
        assert exported.headers["cache-control"] == "private, no-store"
        filename = (
            f"audit_report_{report_id.hex}.md"
            if storage == "markdown"
            else report_file.name
        )
        assert quote(filename) in exported.headers["content-disposition"]
        if storage == "legacy_file":
            assert report_file.read_bytes() == content
        elif storage == "stale_copy":
            assert report_file.read_bytes() == b"# Stale copy"
    else:
        assert exported.status_code == 404
        expected = "报告版本不存在" if storage == "no_report" else "报告文件不存在"
        assert exported.json() == {"code": 404, "message": expected}


async def test_report_lookup_scopes_explicit_version_to_live_reports_in_the_task(
    db_session: AsyncSession,
) -> None:
    task_id = uuid4()
    earlier = ValidationAuditReport(
        task_id=str(task_id), report_title="第一版", version=1
    )
    latest = ValidationAuditReport(
        task_id=str(task_id), report_title="第二版", version=2
    )
    deleted = ValidationAuditReport(
        task_id=str(task_id), report_title="删除版本", version=3, is_deleted=True
    )
    foreign = ValidationAuditReport(
        task_id=str(uuid4()), report_title="其他任务", version=4
    )
    db_session.add_all([earlier, latest, deleted, foreign])
    await db_session.flush()

    repo = ValidationAuditReportRepository(db_session)
    assert await repo.get_by_task_id(task_id) is latest
    assert await repo.get_by_task_id(task_id, report_id=earlier.id) is earlier
    assert await repo.get_by_task_id(task_id, report_id=deleted.id) is None
    assert await repo.get_by_task_id(task_id, report_id=foreign.id) is None
