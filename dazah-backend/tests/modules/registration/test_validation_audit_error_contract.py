import asyncio
import json
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, event, select
from sqlalchemy.exc import DBAPIError

from app.core import database
from app.core.database import get_db
from app.core.llm import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.main import app
from app.modules.registration.api import validation_audit as api
from app.modules.registration.models.validation_audit import (
    ValidationAuditFile,
    ValidationAuditIssue,
    ValidationAuditReport,
    ValidationAuditTask,
)
from app.modules.registration.service import validation_audit


@pytest.fixture
async def audit_http(monkeypatch):
    prefix = "/api/v1/registration/validation-audit"
    test_app = FastAPI(exception_handlers=app.exception_handlers)
    test_app.include_router(api.router, prefix=prefix)
    test_app.dependency_overrides[get_db] = lambda: None
    service = validation_audit.ValidationAuditService.__new__(
        validation_audit.ValidationAuditService
    )
    task = SimpleNamespace(
        id=uuid4(),
        audit_mode="protocol",
        status="draft",
        product_name="产品",
        method_name="方法",
        report_path=None,
    )
    service.get_task = AsyncMock(return_value=task)
    service.file_repo = SimpleNamespace(
        list_by_task_id=AsyncMock(return_value=[]), update_parse_result=AsyncMock()
    )
    service.task_repo = SimpleNamespace(update=AsyncMock())
    service.report_repo = SimpleNamespace(get_by_task_id=AsyncMock(return_value=None))
    monkeypatch.setattr(api, "ValidationAuditService", lambda _: service)
    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test"
    ) as client:
        yield client, f"{prefix}/tasks/{task.id}", service, task


async def test_validation_import_http_errors_and_mixed_batch(
    audit_http,
    monkeypatch,
    tmp_path,
) -> None:
    client, path, service, task = audit_http
    monkeypatch.setattr(validation_audit, "MAX_UPLOAD_FILES", 1)
    monkeypatch.setattr(validation_audit, "_task_storage_path", lambda *_: tmp_path)
    valid = ("files", ("ok.pdf", b"%PDF-1.4 test", "application/pdf"))
    invalid = ("files", ("bad.txt", b"text", "text/plain"))
    service.session = SimpleNamespace(commit=AsyncMock())

    async def create_file(record):
        record.id = uuid4()
        return record

    service.file_repo.create = AsyncMock(side_effect=create_file)
    rejected = await client.post(
        f"{path}/files", data={"file_type": "report"}, files=[valid, invalid]
    )
    assert rejected.status_code == rejected.json()["code"] == 400
    assert rejected.json()["detail"] == {"error_code": "VALIDATION_AUDIT_FILE_LIMIT"}
    service.file_repo.create.assert_not_awaited()
    service.session.commit.assert_not_awaited()

    monkeypatch.setattr(validation_audit, "MAX_UPLOAD_FILES", 20)
    mixed = await client.post(
        f"{path}/files", data={"file_type": "report"}, files=[valid, invalid]
    )
    assert mixed.status_code == 200
    success, failure = mixed.json()["data"]
    assert success["status"] == "success"
    assert failure == {
        "status": "failed",
        "filename": "bad.txt",
        "status_code": 415,
        "error": "文件格式不受支持",
    }
    service.file_repo.create.assert_awaited_once()
    service.session.commit.assert_awaited_once()
    record = service.file_repo.create.await_args.args[0]
    assert (record.task_id, record.original_filename, record.file_type) == (
        str(task.id),
        "ok.pdf",
        "report",
    )
    assert (success["file_id"], success["file_size"]) == (str(record.id), 13)
    assert Path(record.file_path).read_bytes() == b"%PDF-1.4 test"


async def test_validation_audit_prerequisites_and_parse_failure(
    audit_http, monkeypatch
) -> None:
    client, path, service, task = audit_http
    parse = await client.post(f"{path}/parse")
    assert parse.status_code == parse.json()["code"] == 409
    assert parse.json()["detail"] == {"error_code": "VALIDATION_AUDIT_NO_FILES"}
    audit = await client.post(f"{path}/audit")
    assert audit.status_code == audit.json()["code"] == 409
    assert audit.json()["detail"] == {"error_code": "VALIDATION_AUDIT_NO_FILES"}
    service.task_repo.update.assert_not_awaited()

    pending = SimpleNamespace(
        id=uuid4(),
        file_type="protocol",
        parse_status="pending",
        file_path="invalid.docx",
    )
    service.file_repo.list_by_task_id.return_value = [pending]

    not_parsed = await client.post(f"{path}/audit")
    assert not_parsed.status_code == not_parsed.json()["code"] == 409
    assert not_parsed.json()["detail"] == {
        "error_code": "VALIDATION_AUDIT_NO_PARSED_FILES"
    }

    def invalid_document(*args, **kwargs):
        raise ValueError("internal parser details")

    monkeypatch.setattr(
        "app.modules.registration.service.validation_audit.DocumentParser.extract_text",
        invalid_document,
    )
    unreadable = await client.post(f"{path}/parse")
    assert unreadable.status_code == unreadable.json()["code"] == 422
    assert unreadable.json()["detail"] == {
        "error_code": "VALIDATION_AUDIT_FILE_UNREADABLE"
    }
    assert "internal parser details" not in unreadable.text

    task.audit_mode = "protocol_report"
    service.file_repo.list_by_task_id.return_value = [
        SimpleNamespace(
            parse_status="completed", parsed_text="fixture", file_type="protocol"
        )
    ]
    cross = await client.post(f"{path}/audit")
    assert cross.status_code == cross.json()["code"] == 409
    assert cross.json()["detail"] == {
        "error_code": "VALIDATION_AUDIT_CROSS_FILES_REQUIRED"
    }


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (LLMRateLimitError("private"), 429),
        (LLMOutputError("private"), 502),
        (LLMConfigError("private"), 503),
        (LLMProviderError("private"), 503),
        (LLMProviderError("private timeout", status_code=504), 503),
    ],
)
async def test_validation_audit_dependency_errors_use_http_status(
    audit_http, failure, status, monkeypatch
) -> None:
    client, path, service, _ = audit_http
    service.file_repo.list_by_task_id.return_value = [
        SimpleNamespace(
            parse_status="completed", parsed_text="fixture", file_type="protocol"
        )
    ]
    chat = AsyncMock(side_effect=failure)
    monkeypatch.setattr(validation_audit, "llm_client", SimpleNamespace(chat=chat))
    response = await client.post(f"{path}/audit")
    assert response.status_code == response.json()["code"] == status
    assert "detail" not in response.json()
    assert "private" not in response.text
    chat.assert_awaited_once()


@pytest.mark.parametrize(
    ("mode", "file_states", "error_code"),
    [
        ("protocol", [("report", "completed")], "VALIDATION_AUDIT_REQUIRED_FILES"),
        ("report", [("attachment", "completed")], "VALIDATION_AUDIT_REQUIRED_FILES"),
        (
            "protocol",
            [("protocol", "completed"), ("protocol", "pending")],
            "VALIDATION_AUDIT_NO_PARSED_FILES",
        ),
        (
            "protocol_report",
            [("protocol", "completed"), ("report", "completed"), ("report", "failed")],
            "VALIDATION_AUDIT_NO_PARSED_FILES",
        ),
    ],
)
async def test_audit_requires_current_documents_for_its_mode(
    audit_http,
    mode,
    file_states,
    error_code,
    monkeypatch,
) -> None:
    client, path, service, task = audit_http
    task.audit_mode = mode
    service.file_repo.list_by_task_id.return_value = [
        SimpleNamespace(
            file_type=file_type,
            parse_status=status,
            parsed_text="known text" if status == "completed" else None,
        )
        for file_type, status in file_states
    ]
    model = AsyncMock(side_effect=LLMConfigError("unexpected call"))
    monkeypatch.setattr(validation_audit, "llm_client", SimpleNamespace(chat=model))

    response = await client.post(f"{path}/audit")

    assert response.status_code == 409
    assert response.json()["detail"] == {"error_code": error_code}
    model.assert_not_awaited()


_GOLDEN = {"golden_standard": {"summary": "标准摘要", "items": []}}
_RESULT = {
    "conclusion": "conditional_pass",
    "risk_level": "medium",
    "compliant_count": 3,
    "non_compliant_count": 1,
    "summary": "审核摘要",
    "issues": [
        {
            "issue_no": "P001",
            "dimension": "一致性",
            "check_item": "数据完整性",
            "description": "缺少来源说明",
            "issue_type": "general",
        }
    ],
}


@pytest.mark.parametrize(
    ("responses", "calls"),
    [
        (["private material is not JSON"], 1),
        (
            [
                json.dumps(
                    {"golden_standard": {"summary": "private material", "items": [4]}}
                )
            ],
            1,
        ),
        ([json.dumps(_GOLDEN), "private material is not JSON"], 2),
        ([json.dumps(_GOLDEN), json.dumps([_RESULT])], 2),
        ([json.dumps(_GOLDEN), json.dumps({"issues": []})], 2),
        ([json.dumps(_GOLDEN), json.dumps({**_RESULT, "compliant_count": "3"})], 2),
        ([json.dumps(_GOLDEN), json.dumps({**_RESULT, "non_compliant_count": -1})], 2),
        (
            [
                json.dumps(_GOLDEN),
                json.dumps({**_RESULT, "risk_level": "private material"}),
            ],
            2,
        ),
        ([json.dumps(_GOLDEN), json.dumps({**_RESULT, "issues": [None]})], 2),
        (
            [
                json.dumps(_GOLDEN),
                json.dumps(
                    {
                        **_RESULT,
                        "issues": [{**_RESULT["issues"][0], "description": "\x00"}],
                    }
                ),
            ],
            2,
        ),
        (
            [
                json.dumps(_GOLDEN),
                json.dumps(
                    {
                        **_RESULT,
                        "issues": [{**_RESULT["issues"][0], "issue_no": "P" * 21}],
                    }
                ),
            ],
            2,
        ),
    ],
)
async def test_invalid_model_output_never_saves_audit_result(
    audit_http,
    responses,
    calls,
    monkeypatch,
    caplog,
) -> None:
    client, path, service, _ = audit_http
    service.file_repo.list_by_task_id.return_value = [
        SimpleNamespace(
            parse_status="completed", parsed_text="fixture", file_type="protocol"
        )
    ]
    service._save_report_issues = AsyncMock()
    service._render_report = AsyncMock()
    chat = AsyncMock(side_effect=responses)
    monkeypatch.setattr(validation_audit, "llm_client", SimpleNamespace(chat=chat))

    response = await client.post(f"{path}/audit")

    assert response.status_code == response.json()["code"] == 502
    assert "private material" not in response.text
    assert "private material" not in caplog.text
    assert chat.await_count == calls
    service._save_report_issues.assert_not_awaited()
    service._render_report.assert_not_awaited()


@pytest.mark.parametrize(
    ("mode", "golden_count"), [("protocol", 1), ("report", 1), ("protocol_report", 2)]
)
async def test_all_audit_modes_use_validated_structured_output(
    audit_http,
    mode,
    golden_count,
    monkeypatch,
) -> None:
    _, _, service, task = audit_http
    task.audit_mode = mode
    service.file_repo.list_by_task_id.return_value = (
        [
            SimpleNamespace(
                parse_status="completed", parsed_text=f"fixture-{kind}", file_type=kind
            )
            for kind in ("protocol", "report")
        ]
        + [
            SimpleNamespace(
                parse_status="completed", parsed_text=f"current-{kind}", file_type=kind
            )
            for kind in ("protocol", "report")
        ]
        + [
            SimpleNamespace(
                parse_status="failed", parsed_text=None, file_type="attachment"
            )
        ]
    )
    chat = AsyncMock(
        side_effect=[json.dumps(_GOLDEN)] * golden_count + [json.dumps(_RESULT)]
    )
    monkeypatch.setattr(validation_audit, "llm_client", SimpleNamespace(chat=chat))

    documents = await service._load_audit_documents(task)
    result = await service._review_documents(task, documents)

    assert result.conclusion == "conditional_pass"
    assert result.compliant_count == 3
    assert result.issues[0].issue_type == "general"
    assert chat.await_count == golden_count + 1
    assert all(
        call.kwargs["response_format"] == "json_object" for call in chat.await_args_list
    )
    assert chat.await_args.kwargs["max_tokens"] == 32768
    prompt = chat.await_args.args[0][-1]["content"]
    assert "golden_standard" in prompt
    assert "fixture-" not in prompt
    assert ("current-protocol" in prompt) is (mode in {"protocol", "protocol_report"})
    assert ("current-report" in prompt) is (mode in {"report", "protocol_report"})


@pytest.fixture
async def persisted_audit_http(
    mirror_session_factory,
    monkeypatch,
    tmp_path,
) -> None:
    async with mirror_session_factory() as session:
        task = ValidationAuditTask(
            task_name="审核任务",
            product_name="产品",
            method_name="方法",
            source_company="公司",
            audit_mode="protocol",
            status="uploaded",
        )
        session.add(task)
        await session.flush()
        task_id = task.id
        session.add(
            ValidationAuditFile(
                task_id=str(task_id),
                file_type="protocol",
                original_filename="fixture.pdf",
                file_path="fixture.pdf",
                parse_status="completed",
                parsed_text="fixture",
            )
        )
        await session.commit()

    test_app = FastAPI(exception_handlers=app.exception_handlers)
    test_app.include_router(api.router)
    monkeypatch.setattr(database, "async_session_factory", mirror_session_factory)
    monkeypatch.setattr(validation_audit, "_task_storage_path", lambda *_: tmp_path)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=test_app), base_url="http://test"
        ) as client:
            yield client, task_id
    finally:
        async with mirror_session_factory() as session:
            for model in (
                ValidationAuditFile,
                ValidationAuditIssue,
                ValidationAuditReport,
            ):
                await session.execute(delete(model).where(model.task_id == task_id))
            await session.execute(
                delete(ValidationAuditTask).where(ValidationAuditTask.id == task_id)
            )
            await session.commit()


async def test_delete_task_acknowledges_only_committed_archive(
    persisted_audit_http,
    mirror_session_factory,
    monkeypatch,
    tmp_path,
) -> None:
    client, task_id = persisted_audit_http
    path = f"/tasks/{task_id}"
    content = b"%PDF-1.4 archived attachment"
    uploaded = await client.post(
        f"{path}/files",
        data={"file_type": "attachment"},
        files={"files": ("evidence.pdf", content, "application/pdf")},
    )
    assert uploaded.json()["data"][0]["status"] == "success"
    chat = AsyncMock(
        side_effect=[json.dumps(_GOLDEN), json.dumps(_RESULT), "# Report"] * 2
    )
    monkeypatch.setattr(validation_audit, "llm_client", SimpleNamespace(chat=chat))
    reports = []
    for version in (1, 2):
        assert (await client.post(f"{path}/audit")).status_code == 200
        report = (await client.get(f"{path}/report")).json()["data"]
        assert report["version"] == version
        reports.append(report["id"])
    detail = (await client.get(f"{path}/detail")).json()["data"]
    async with mirror_session_factory() as session:
        session.add(
            ValidationAuditIssue(
                task_id=str(task_id),
                issue_no="P900",
                dimension="一致性",
                check_item="历史检查",
                description="未归属报告的旧问题",
                issue_type="general",
            )
        )
        await session.commit()

    def fail_commit(_session):
        raise RuntimeError("archive commit failed in test")

    def failing_session_factory():
        session = mirror_session_factory()
        event.listen(session.sync_session, "before_commit", fail_commit)
        return session

    test_app = FastAPI(exception_handlers=app.exception_handlers)
    test_app.include_router(api.router)
    with monkeypatch.context() as patch:
        patch.setattr(database, "async_session_factory", failing_session_factory)
        async with AsyncClient(
            transport=ASGITransport(app=test_app, raise_app_exceptions=False),
            base_url="http://test",
        ) as archive_client:
            failed = await archive_client.delete(path)
    assert failed.status_code == 500
    assert (await client.get(f"{path}/detail")).json()["data"] == detail
    for report_id in reports:
        params = {"report_id": report_id}
        assert (await client.post(f"{path}/export", params=params)).status_code == 200
        assert (await client.get(f"{path}/issues", params=params)).status_code == 200

    child_models = (ValidationAuditFile, ValidationAuditIssue, ValidationAuditReport)
    loaded_children = []

    def observe_load(_session, instance):
        if isinstance(instance, child_models):
            loaded_children.append(instance)

    def tracked_session_factory():
        session = mirror_session_factory()
        event.listen(session.sync_session, "loaded_as_persistent", observe_load)
        return session

    with monkeypatch.context() as patch:
        patch.setattr(database, "async_session_factory", tracked_session_factory)
        deleted = await client.delete(path)
    assert deleted.status_code == 200
    assert deleted.json()["message"] == "删除成功"
    assert not loaded_children
    assert (await client.delete(path)).status_code == 404
    for read in ("detail", "files", "report", "issues"):
        assert (await client.get(f"{path}/{read}")).status_code == 404
    for report_id in reports:
        params = {"report_id": report_id}
        assert (await client.post(f"{path}/export", params=params)).status_code == 404
        assert (await client.get(f"{path}/issues", params=params)).status_code == 404

    async with mirror_session_factory() as session:
        task = await session.get(ValidationAuditTask, task_id)
        assert task is not None and task.is_deleted
        for model, expected_count in zip(child_models, (2, 3, 2), strict=True):
            rows = await session.scalars(select(model).where(model.task_id == task_id))
            retained = rows.all()
            assert len(retained) == expected_count
            assert all(row.is_deleted for row in retained)
    assert [file.read_bytes() for file in tmp_path.glob("*.pdf")] == [content]


@pytest.mark.parametrize("failure_type", [RuntimeError, asyncio.CancelledError])
async def test_upload_batch_failure_leaves_no_partial_records_or_files(
    persisted_audit_http,
    monkeypatch,
    tmp_path,
    failure_type,
) -> None:
    client, task_id = persisted_audit_http
    storage = tmp_path / "stored-uploads"
    storage.mkdir()
    monkeypatch.setattr(validation_audit, "_task_storage_path", lambda *_: storage)
    prior_file = storage / "existing.pdf"
    prior_file.write_bytes(b"%PDF-1.4 existing")
    repo = validation_audit.ValidationAuditFileRepository
    real_create = repo.create
    second_name = "第" * 251 + ".PDF"
    files = [
        ("files", ("第一份.pdf", b"%PDF-1.4 first", "application/pdf")),
        ("files", (second_name, b"%PDF-1.4 second", "application/pdf")),
    ]

    async def fail_second_write(repository, record):
        await real_create(repository, record)
        if record.original_filename == second_name:
            raise failure_type("interrupted after flush")
        return record

    url = f"/tasks/{task_id}/files"
    with monkeypatch.context() as patch:
        patch.setattr(repo, "create", fail_second_write)
        with pytest.raises(failure_type, match="interrupted after flush"):
            await client.post(url, files=files, data={"file_type": "protocol"})

    unchanged = (await client.get(url)).json()["data"]
    assert [item["original_filename"] for item in unchanged] == ["fixture.pdf"]
    assert list(storage.iterdir()) == [prior_file]
    assert prior_file.read_bytes() == b"%PDF-1.4 existing"

    retry = await client.post(url, files=files, data={"file_type": "protocol"})
    assert retry.status_code == 200
    assert [item["filename"] for item in retry.json()["data"]] == [
        "第一份.pdf",
        second_name,
    ]
    assert [item["status"] for item in retry.json()["data"]] == ["success", "success"]
    assert sorted(path.read_bytes() for path in storage.glob("*.pdf")) == [
        b"%PDF-1.4 existing",
        b"%PDF-1.4 first",
        b"%PDF-1.4 second",
    ]


async def test_file_list_selects_the_last_upload_in_the_batch(
    persisted_audit_http,
) -> None:
    client, task_id = persisted_audit_http
    path = f"/tasks/{task_id}/files"
    files = [
        ("files", (name, b"%PDF-1.4 fixture", "application/pdf"))
        for name in ("previous.pdf", "current.pdf")
    ]
    upload = await client.post(path, files=files, data={"file_type": "protocol"})
    assert upload.status_code == 200
    selected_id = upload.json()["data"][-1]["file_id"]
    listing = await client.get(path)
    assert listing.status_code == 200
    items = listing.json()["data"]
    assert [
        (item["original_filename"], item["selected_for_audit"]) for item in items
    ] == [
        ("fixture.pdf", False),
        ("previous.pdf", False),
        ("current.pdf", True),
    ]
    assert items[-1]["id"] == selected_id
    assert items[-1]["parse_status"] == "pending"
    assert items[-2]["created_at"] < items[-1]["created_at"]


async def test_report_keeps_the_sources_used_for_each_revision(
    persisted_audit_http,
    mirror_session_factory,
    monkeypatch,
) -> None:
    client, task_id = persisted_audit_http
    async with mirror_session_factory() as session:
        session.add(
            ValidationAuditReport(
                task_id=str(task_id),
                report_title="早期报告",
                report_markdown="# 早期报告",
                version=1,
            )
        )
        await session.commit()

    path = f"/tasks/{task_id}"
    legacy = await client.get(f"{path}/report")
    assert legacy.json()["data"]["source_files"] is None
    assert (
        await client.put(path, json={"audit_mode": "protocol_report"})
    ).status_code == 200
    previous_files = (await client.get(f"{path}/files")).json()["data"]
    protocol_id = previous_files[0]["id"]
    parser = Mock(side_effect=["next text", ValueError("unreadable"), "next text"])
    monkeypatch.setattr(validation_audit.DocumentParser, "extract_text", parser)
    chat = AsyncMock(
        side_effect=[json.dumps(_GOLDEN)] * 2
        + [json.dumps(_RESULT), "# 一版"]
        + [json.dumps(_GOLDEN)] * 2
        + [json.dumps(_RESULT), "# 二版"]
    )
    monkeypatch.setattr(validation_audit, "llm_client", SimpleNamespace(chat=chat))

    async def upload(file_type, filename):
        response = await client.post(
            f"{path}/files",
            data={"file_type": file_type},
            files={"files": (filename, b"%PDF-1.4 fixture", "application/pdf")},
        )
        assert response.status_code == 200
        return response.json()["data"][0]["file_id"]

    def source(file_id, file_type, original_filename, parsed_text):
        return {
            "file_id": file_id,
            "file_type": file_type,
            "original_filename": original_filename,
            "parsed_text_sha256": sha256(parsed_text.encode()).hexdigest(),
        }

    report_id = await upload("report", "原始验证报告.pdf")
    assert (await client.post(f"{path}/parse")).status_code == 200
    assert (await client.post(f"{path}/audit")).status_code == 200
    first_sources = [
        source(protocol_id, "protocol", "fixture.pdf", "fixture"),
        source(report_id, "report", "原始验证报告.pdf", "next text"),
    ]
    first_report = (await client.get(f"{path}/report")).json()["data"]
    assert first_report["source_files"] == first_sources
    first_task = (await client.get(path)).json()["data"]
    assert first_task["status"] == "completed"

    replacement_id = await upload("protocol", "新版方案.pdf")
    assert (await client.get(f"{path}/report")).json()["data"] == first_report
    failed = await client.post(f"{path}/parse")
    assert failed.status_code == 422
    assert (await client.get(path)).json()["data"] == first_task
    parsed = await client.post(f"{path}/parse")
    assert parsed.status_code == 200
    assert parsed.json()["data"] == first_task
    detail = (await client.get(f"{path}/detail")).json()["data"]
    assert detail["task"] == first_task
    assert detail["report"] == first_report
    assert {
        file["id"] for file in detail["files"] if file["selected_for_audit"]
    } == {replacement_id, report_id}
    listed = await client.get("/tasks", params={"status": "completed"})
    assert str(task_id) in {item["id"] for item in listed.json()["data"]["items"]}
    assert (await client.post(f"{path}/audit")).status_code == 200
    second_sources = [
        source(replacement_id, "protocol", "新版方案.pdf", "next text"),
        first_sources[1],
    ]
    latest = (await client.get(f"{path}/report")).json()["data"]
    assert latest["version"] == 3
    assert latest["source_files"] == second_sources
    async with mirror_session_factory() as session:
        reports = await session.scalars(
            select(ValidationAuditReport)
            .where(ValidationAuditReport.task_id == task_id)
            .order_by(ValidationAuditReport.version)
        )
        assert [(report.version, report.source_files) for report in reports] == [
            (1, None),
            (2, first_sources),
            (3, second_sources),
        ]


async def test_audit_failure_and_retry_preserve_committed_results(
    persisted_audit_http,
    monkeypatch,
    tmp_path,
) -> None:
    client, task_id = persisted_audit_http
    chat = AsyncMock(
        side_effect=[
            LLMConfigError("missing model"),
            json.dumps(_GOLDEN),
            json.dumps(_RESULT),
            "# 审核报告",
            json.dumps(_GOLDEN),
            json.dumps({**_RESULT, "compliant_count": True}),
            json.dumps(_GOLDEN),
            json.dumps({**_RESULT, "issues": []}),
            LLMProviderError("failed writing report"),
            json.dumps(_GOLDEN),
            json.dumps({**_RESULT, "issues": []}),
            "# Unpublished report",
            json.dumps(_GOLDEN),
            json.dumps(_RESULT),
            "# Report with unpublished issues",
        ]
    )
    monkeypatch.setattr(validation_audit, "llm_client", SimpleNamespace(chat=chat))

    base = f"/tasks/{task_id}"
    assert (await client.post(f"{base}/audit")).status_code == 503
    assert (await client.get(base)).json()["data"]["status"] == "failed"
    assert (await client.get(f"{base}/report")).status_code == 404

    completed = await client.post(f"{base}/audit")
    assert completed.status_code == 200, completed.text
    completed_task = completed.json()["data"]
    assert completed_task["status"] == "completed"
    assert completed_task["general_count"] == 1
    assert completed_task["conclusion"] == "conditional_pass"
    report = (await client.get(f"{base}/report")).json()["data"]
    issues = (await client.get(f"{base}/issues")).json()["data"]
    assert report["report_markdown"] == "# 审核报告"
    assert [issue["issue_no"] for issue in issues] == ["P001"]

    for status in (502, 503):
        assert (await client.post(f"{base}/audit")).status_code == status
        assert (await client.get(f"{base}/report")).json()["data"] == report
        assert (await client.get(f"{base}/issues")).json()["data"] == issues
        assert (await client.get(base)).json()["data"] == completed_task

    async def fail_report_save(_repo, _report):
        raise RuntimeError("report write failed")

    issue_repo = validation_audit.ValidationAuditIssueRepository
    create_batch = issue_repo.create_batch

    async def fail_after_issue_save(repo, rows):
        await create_batch(repo, rows)
        raise RuntimeError("issue write failed")

    for repository, method, failure, message in (
        (
            validation_audit.ValidationAuditReportRepository,
            "create",
            fail_report_save,
            "report write failed",
        ),
        (issue_repo, "create_batch", fail_after_issue_save, "issue write failed"),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(repository, method, failure)
            with pytest.raises(RuntimeError, match=message):
                await client.post(f"{base}/audit")
        assert (await client.get(f"{base}/report")).json()["data"] == report
        assert (await client.get(f"{base}/issues")).json()["data"] == issues
        assert (await client.get(base)).json()["data"] == completed_task
        assert list(tmp_path.glob("*.md")) == []
    assert chat.await_count == 15


async def test_parse_persists_partial_results_and_only_retries_failed_files(
    persisted_audit_http,
    mirror_session_factory,
    monkeypatch,
) -> None:
    client, task_id = persisted_audit_http
    async with mirror_session_factory() as session:
        for name in ("ready.pdf", "retry.pdf"):
            session.add(
                ValidationAuditFile(
                    task_id=str(task_id),
                    file_type="report",
                    original_filename=name,
                    file_path=name,
                    parse_status="completed" if name == "ready.pdf" else "pending",
                    parsed_text="   " if name == "ready.pdf" else None,
                )
            )
        await session.commit()

    retry_reads = 0

    def extract(filename, *, max_chars):
        nonlocal retry_reads
        if filename == "retry.pdf":
            retry_reads += 1
            if retry_reads == 1:
                raise ValueError("invalid document")
        return "parsed text"

    parser = Mock(side_effect=extract)
    monkeypatch.setattr(validation_audit.DocumentParser, "extract_text", parser)
    base = f"/tasks/{task_id}"
    files = (await client.get(f"{base}/files")).json()["data"]
    assert (
        next(file for file in files if file["original_filename"] == "ready.pdf")[
            "parse_status"
        ]
        == "failed"
    )
    first = await client.post(f"{base}/parse")
    assert first.status_code == 422
    assert first.json()["detail"] == {"error_code": "VALIDATION_AUDIT_FILE_UNREADABLE"}
    assert (await client.get(base)).json()["data"]["status"] == "failed"
    files = (await client.get(f"{base}/files")).json()["data"]
    assert {item["original_filename"]: item["parse_status"] for item in files} == {
        "fixture.pdf": "completed",
        "ready.pdf": "completed",
        "retry.pdf": "failed",
    }

    retry = await client.post(f"{base}/parse")
    assert retry.status_code == 200
    assert retry.json()["data"]["status"] == "uploaded"
    assert parser.call_count == 3
    parser.assert_called_with("retry.pdf", max_chars=80000)


async def test_concurrent_audits_publish_distinct_downloadable_versions(
    persisted_audit_http,
    mirror_session_factory,
    monkeypatch,
    tmp_path,
) -> None:
    client, task_id = persisted_audit_http
    rendering = asyncio.Event()
    release = asyncio.Event()
    render_count = 0
    responses = iter([json.dumps(_GOLDEN), json.dumps(_RESULT)] * 2)

    async def chat(_messages, *, response_format, **_kwargs):
        nonlocal render_count
        if response_format == "json_object":
            return next(responses)
        render_count += 1
        if render_count == 1:
            rendering.set()
            await release.wait()
        return f"# Report {render_count}"

    monkeypatch.setattr(validation_audit, "llm_client", SimpleNamespace(chat=chat))
    async with asyncio.timeout(10), asyncio.TaskGroup() as requests:
        first = requests.create_task(client.post(f"/tasks/{task_id}/audit"))
        try:
            await rendering.wait()
            async with mirror_session_factory() as session:
                with pytest.raises(DBAPIError) as locked:
                    await session.execute(
                        select(ValidationAuditTask)
                        .where(ValidationAuditTask.id == task_id)
                        .with_for_update(nowait=True)
                    )
                assert locked.value.orig.sqlstate == "55P03"
            second = requests.create_task(client.post(f"/tasks/{task_id}/audit"))
        finally:
            release.set()

    assert first.result().status_code == second.result().status_code == 200
    async with mirror_session_factory() as session:
        reports = (
            await session.scalars(
                select(ValidationAuditReport)
                .where(ValidationAuditReport.task_id == task_id)
                .order_by(ValidationAuditReport.version)
            )
        ).all()
        assert [(report.version, report.report_markdown) for report in reports] == [
            (1, "# Report 1"),
            (2, "# Report 2"),
        ]
        assert all(report.report_file_path is None for report in reports)
    assert list(tmp_path.glob("*.md")) == []
    exported = await client.post(f"/tasks/{task_id}/export")
    assert exported.status_code == 200
    assert exported.content == b"# Report 2"
    first_report_id = str(reports[0].id)
    displayed_export = await client.post(
        f"/tasks/{task_id}/export", params={"report_id": first_report_id}
    )
    assert displayed_export.status_code == 200
    assert displayed_export.content == b"# Report 1"
    unknown = await client.post(
        f"/tasks/{task_id}/export", params={"report_id": str(uuid4())}
    )
    assert unknown.status_code == 404


async def test_detail_shows_one_committed_result_during_reaudit(
    persisted_audit_http,
    monkeypatch,
) -> None:
    client, task_id = persisted_audit_http
    revised_issue = {
        **_RESULT["issues"][0],
        "issue_no": "P002",
        "issue_type": "serious",
    }
    revised = {
        **_RESULT,
        "conclusion": "fail",
        "risk_level": "high",
        "issues": [revised_issue],
    }
    chat = AsyncMock(
        side_effect=[
            json.dumps(_GOLDEN),
            json.dumps(_RESULT),
            "# 第一版",
            json.dumps(_GOLDEN),
            json.dumps(revised),
            "# 第二版",
        ]
    )
    monkeypatch.setattr(validation_audit, "llm_client", SimpleNamespace(chat=chat))
    path = f"/tasks/{task_id}"

    async def read_detail():
        response = await client.get(f"{path}/detail")
        assert response.status_code == 200
        return response.json()["data"]

    def result_from(detail):
        return (
            detail["task"]["conclusion"],
            detail["task"]["general_count"],
            detail["task"]["serious_count"],
            [issue["issue_no"] for issue in detail["issues"]],
            detail["report"]["version"],
            detail["report"]["report_markdown"],
        )

    before = await read_detail()
    assert before["report"] is None
    assert before["issues"] == []
    assert (await client.post(f"{path}/audit")).status_code == 200
    initial = await read_detail()
    old_result = ("conditional_pass", 1, 0, ["P001"], 1, "# 第一版")
    assert result_from(initial) == old_result
    assert initial["files"][0]["selected_for_audit"] is True
    assert "parsed_text" not in initial["files"][0]
    assert "report_file_path" not in initial["report"]

    written = asyncio.Event()
    publish = asyncio.Event()
    real_update = validation_audit.ValidationAuditTaskRepository.update

    async def update(repo, task, **changes):
        saved = await real_update(repo, task, **changes)
        if changes.get("conclusion") == "fail":
            written.set()
            await publish.wait()
        return saved

    monkeypatch.setattr(
        validation_audit.ValidationAuditTaskRepository, "update", update
    )
    async with asyncio.timeout(10), asyncio.TaskGroup() as requests:
        rerun = requests.create_task(client.post(f"{path}/audit"))
        try:
            await written.wait()
            during = await read_detail()
            assert result_from(during) == old_result
            assert during["report"]["id"] == initial["report"]["id"]
        finally:
            publish.set()

    assert rerun.result().status_code == 200
    after = await read_detail()
    assert result_from(after) == ("fail", 0, 1, ["P002"], 2, "# 第二版")
    historical = await client.get(
        f"{path}/issues", params={"report_id": initial["report"]["id"]}
    )
    assert historical.status_code == 200
    assert [issue["issue_no"] for issue in historical.json()["data"]] == ["P001"]
    assert historical.json()["meta"] == {"issues_recorded": True}
    assert historical.json()["data"][0]["report_id"] == initial["report"]["id"]
    filtered = await client.get(
        f"{path}/issues",
        params={"report_id": initial["report"]["id"], "issue_type": "serious"},
    )
    assert filtered.json()["data"] == []
    latest = await client.get(f"{path}/issues")
    assert [issue["report_id"] for issue in latest.json()["data"]] == [
        after["report"]["id"]
    ]


async def test_legacy_issues_stay_unassigned_and_a_new_empty_revision_is_known(
    persisted_audit_http,
    mirror_session_factory,
    monkeypatch,
) -> None:
    client, task_id = persisted_audit_http
    async with mirror_session_factory() as session:
        legacy_report = ValidationAuditReport(
            task_id=str(task_id), report_title="旧报告", version=1
        )
        legacy_issue = ValidationAuditIssue(
            task_id=str(task_id),
            issue_no="P900",
            dimension="一致性",
            check_item="历史检查",
            description="历史问题",
            issue_type="general",
        )
        session.add_all([legacy_report, legacy_issue])
        await session.commit()
        legacy_id = str(legacy_report.id)
        legacy_issue_id = legacy_issue.id

    path = f"/tasks/{task_id}"
    before = (await client.get(f"{path}/detail")).json()["data"]
    assert before["report"]["issues_recorded"] is False
    assert [(issue["issue_no"], issue["report_id"]) for issue in before["issues"]] == [
        ("P900", None)
    ]
    previous = await client.get(f"{path}/issues", params={"report_id": legacy_id})
    assert previous.status_code == 200
    assert previous.json()["data"] == []
    assert previous.json()["meta"] == {"issues_recorded": False}

    chat = AsyncMock(
        side_effect=[
            json.dumps(_GOLDEN),
            json.dumps({**_RESULT, "issues": [], "non_compliant_count": 0}),
            "# 无问题",
        ]
    )
    monkeypatch.setattr(validation_audit, "llm_client", SimpleNamespace(chat=chat))
    completed = await client.post(f"{path}/audit")
    assert completed.status_code == 200
    after = (await client.get(f"{path}/detail")).json()["data"]
    assert after["report"]["issues_recorded"] is True
    assert after["report"]["version"] == 2
    assert after["issues"] == []
    exact = await client.get(
        f"{path}/issues", params={"report_id": after["report"]["id"]}
    )
    assert exact.json()["data"] == []
    assert exact.json()["meta"] == {"issues_recorded": True}
    assert (
        await client.get(f"{path}/issues", params={"report_id": str(uuid4())})
    ).status_code == 404
    prior_report = await client.get(f"{path}/report", params={"report_id": legacy_id})
    assert prior_report.json()["data"]["id"] == legacy_id
    assert prior_report.json()["data"]["issues_recorded"] is False

    async with mirror_session_factory() as session:
        persisted = await session.get(ValidationAuditIssue, legacy_issue_id)
        assert persisted is not None
        assert persisted.report_id is None
        assert not persisted.is_deleted
