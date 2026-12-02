"""Import/export keeps the workbook boundary and persisted result aligned."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from openpyxl import Workbook, load_workbook
from starlette.types import Message

from app.modules.registration.api._common import (
    XLSX_MEDIA_TYPE,
    TemporaryExportResponse,
)
from app.modules.registration.service import declaration_progress as progress
from app.modules.registration.service import export_files, workbook_templates


@pytest.mark.asyncio
async def test_import_and_export_respect_workbook_permission_and_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    template = progress.DECLARATION_PROGRESS_SHEET_TEMPLATES[0]
    definition = progress.DeclarationProgressSheetDefinition(
        worksheet_title=template.worksheet_title,
        sheet_key=template.sheet_key,
        sheet_name=template.sheet_name,
        sheet_title=template.sheet_title,
        supports_sub_records=template.supports_sub_records,
        columns=progress._build_columns(template),
    )
    workbook = Workbook()
    workbook.active.title = "Sheet1"
    sheet = workbook.create_sheet(template.worksheet_title)
    sheet.cell(5, 1).value = "旧数据"
    stream = BytesIO()
    workbook.save(stream)
    content = stream.getvalue()
    workbook.close()

    config_path = tmp_path / "configured" / "declaration.xlsx"
    monkeypatch.setattr(progress, "_get_workbook_path", lambda: config_path)
    monkeypatch.setattr(
        progress, "read_upload_secure",
        AsyncMock(return_value=("declaration.xlsx", content)),
    )
    permissions: list[str] = []

    @asynccontextmanager
    async def authorize(_session: object, workbook_key: str, action: str):
        assert workbook_key == "declaration-progress"
        permissions.append(action)
        yield

    monkeypatch.setattr(progress, "authorized_workbook", authorize)

    def read_versions(path: Path):
        assert path.read_bytes() == content
        return [SimpleNamespace(sheet_key=definition.sheet_key, version_number=1)]

    monkeypatch.setattr(progress, "_load_versions_from_workbook_path", read_versions)
    monkeypatch.setattr(
        progress, "_parse_workbook_definitions", lambda: ([definition], None)
    )
    session = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    service = progress.DeclarationProgressWorkbookService(session)
    service.repository = SimpleNamespace(
        serialize_write=AsyncMock(),
        has_stored_records=AsyncMock(return_value=True),
        replace_all_versions=AsyncMock(),
        list_versions=AsyncMock(return_value=[]),
    )

    imported = await service.import_workbook(
        SimpleNamespace(filename="declaration.xlsx")
    )
    assert imported.imported_records == 1
    assert imported.sheet_record_counts == {definition.sheet_key: 1}
    assert config_path.read_bytes() == content
    service.repository.replace_all_versions.assert_awaited_once()
    session.commit.assert_awaited_once()

    legacy = load_workbook(config_path)
    legacy.create_sheet("旧模板附页")["A1"] = "附页内容"
    legacy.save(config_path)
    legacy.close()

    export_dir = tmp_path / "export"

    def make_export_dir(*, prefix: str, dir: Path | None = None) -> str:
        assert prefix == "declaration-progress-export-"
        export_dir.mkdir()
        return str(export_dir)

    monkeypatch.setattr(progress.tempfile, "mkdtemp", make_export_dir)
    exported_path, name = await service.export_workbook()
    service.repository.list_versions.assert_awaited_once_with()
    assert name == progress.DECLARATION_PROGRESS_EXPORT_NAME
    exported = load_workbook(exported_path)
    try:
        assert exported.sheetnames == [template.worksheet_title]
        assert exported[template.worksheet_title].cell(5, 1).value is None
    finally:
        exported.close()
    assert permissions == ["bulk_import", "sensitive_export"]


@pytest.mark.asyncio
async def test_import_rolls_back_failed_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    @asynccontextmanager
    async def authorize(_session: object, _workbook_key: str, _action: str):
        yield

    monkeypatch.setattr(progress, "authorized_workbook", authorize)
    monkeypatch.setattr(
        progress,
        "read_upload_secure",
        AsyncMock(return_value=("declaration.xlsx", b"test")),
    )
    monkeypatch.setattr(
        progress, "_load_versions_from_workbook_path", lambda _path: []
    )
    monkeypatch.setattr(
        progress, "_get_workbook_path", lambda: tmp_path / "unused.xlsx"
    )
    seed_versions = [SimpleNamespace(version_number=1)]
    monkeypatch.setattr(progress, "_load_seed_versions", lambda: seed_versions)
    session = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    service = progress.DeclarationProgressWorkbookService(session)
    service.repository = SimpleNamespace(
        serialize_write=AsyncMock(),
        has_stored_records=AsyncMock(return_value=False),
        create_records=AsyncMock(),
        replace_all_versions=AsyncMock(side_effect=RuntimeError("write failed")),
    )

    with pytest.raises(RuntimeError, match="write failed"):
        await service.import_workbook(SimpleNamespace(filename="declaration.xlsx"))
    service.repository.create_records.assert_awaited_once_with(seed_versions)
    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()
    assert not (tmp_path / "unused.xlsx").exists()


@pytest.mark.asyncio
async def test_import_preserves_template_published_by_concurrent_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    @asynccontextmanager
    async def authorize(_session: object, _workbook_key: str, _action: str):
        yield

    destination = tmp_path / "templates" / "declaration.xlsx"
    original_exists = Path.exists

    def exists_with_concurrent_publisher(path: Path) -> bool:
        found = original_exists(path)
        if path == destination and not found:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"concurrent template")
        return found

    monkeypatch.setattr(Path, "exists", exists_with_concurrent_publisher)
    monkeypatch.setattr(progress, "authorized_workbook", authorize)
    monkeypatch.setattr(
        progress, "read_upload_secure",
        AsyncMock(return_value=("upload.xlsx", b"upload")),
    )
    monkeypatch.setattr(progress, "_load_versions_from_workbook_path", lambda _path: [])
    monkeypatch.setattr(progress, "_get_workbook_path", lambda: destination)
    session = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock())
    service = progress.DeclarationProgressWorkbookService(session)
    service.repository = SimpleNamespace(
        serialize_write=AsyncMock(),
        has_stored_records=AsyncMock(return_value=True),
        replace_all_versions=AsyncMock(),
    )

    await service.import_workbook(SimpleNamespace(filename="upload.xlsx"))
    session.commit.assert_awaited_once()
    assert destination.read_bytes() == b"concurrent template"
    assert list(destination.parent.iterdir()) == [destination]


@pytest.mark.asyncio
async def test_template_link_failure_exposes_no_partial_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    destination = tmp_path / "templates" / "certificate.xlsx"

    def fail_publish(source: Path, target: Path) -> None:
        assert source.read_bytes() == b"complete workbook"
        assert target == destination and not target.exists()
        raise OSError("synthetic filesystem failure")

    monkeypatch.setattr(workbook_templates.os, "link", fail_publish)
    await workbook_templates.publish_import_template(
        destination, b"complete workbook", workbook_key="certificate-management",
    )
    assert list(destination.parent.iterdir()) == []
    assert "workbook=certificate-management error=OSError" in caplog.text
    assert "synthetic filesystem failure" not in caplog.text


@pytest.mark.asyncio
async def test_export_cleans_directory_when_loading_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    @asynccontextmanager
    async def authorize(_session: object, _workbook_key: str, _action: str):
        yield

    template_path = tmp_path / "source.xlsx"
    template_path.write_bytes(b"test workbook")
    export_dir = tmp_path / "export-error"

    def make_export_dir(*, prefix: str, dir: Path | None = None) -> str:
        assert prefix == "declaration-progress-export-"
        export_dir.mkdir()
        return str(export_dir)

    def fail_loading(_path: Path):
        raise OSError("test export load error")

    monkeypatch.setattr(progress, "authorized_workbook", authorize)
    monkeypatch.setattr(progress, "_get_workbook_path", lambda: template_path)
    monkeypatch.setattr(progress, "_parse_workbook_definitions", lambda: ([], None))
    monkeypatch.setattr(progress.tempfile, "mkdtemp", make_export_dir)
    monkeypatch.setattr(progress, "load_workbook", fail_loading)
    service = progress.DeclarationProgressWorkbookService(SimpleNamespace())
    service.ensure_seeded = AsyncMock()

    with pytest.raises(OSError, match="test export load error"):
        await service.export_workbook()
    assert not export_dir.exists()
    assert template_path.read_bytes() == b"test workbook"


@pytest.mark.asyncio
@pytest.mark.parametrize("delivery", ["success", "invalid_range", "interrupted"])
async def test_download_cleans_export_directory_on_every_response_exit(
    tmp_path: Path, delivery: str,
) -> None:
    directory = tmp_path / "download"
    directory.mkdir()
    exported = directory / "export.xlsx"
    exported.write_bytes(b"workbook bytes")
    messages: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request"}

    async def send(message: Message) -> None:
        assert exported.exists()
        if delivery == "interrupted" and message["type"] == "http.response.body":
            raise OSError("test disconnected client")
        messages.append(message)

    response = TemporaryExportResponse(
        exported, "申报进度.xlsx", media_type=XLSX_MEDIA_TYPE,
    )
    headers = [(b"range", b"bytes=999-")] if delivery == "invalid_range" else []
    scope = {
        "type": "http", "method": "GET", "headers": headers,
        "extensions": {"http.response.pathsend": {}},
    }
    if delivery == "interrupted":
        with pytest.raises(OSError, match="test disconnected client"):
            await response(scope, receive, send)
    else:
        await response(scope, receive, send)
    assert not directory.exists()
    assert messages[0]["status"] == (416 if delivery == "invalid_range" else 200)
    if delivery == "success":
        assert messages[-1]["body"] == b"workbook bytes"


@pytest.mark.asyncio
async def test_export_cancellation_waits_for_the_file_writer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    directory = tmp_path / "cancelled"

    def make_export_dir(*, prefix: str, dir: Path | None = None) -> str:
        directory.mkdir()
        return str(directory)

    monkeypatch.setattr(export_files.tempfile, "mkdtemp", make_export_dir)
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = Event()
    written = Event()

    def save(path: Path) -> None:
        loop.call_soon_threadsafe(started.set)
        assert release.wait(timeout=5)
        path.write_bytes(b"completed workbook")
        written.set()

    async def generate() -> None:
        with export_files.temporary_export_path(
            "registration-test-", "draft.xlsx",
        ) as out:
            await export_files.save_export_workbook(SimpleNamespace(save=save), out)

    export = asyncio.create_task(generate())
    try:
        await asyncio.wait_for(started.wait(), timeout=5)
        export.cancel()
        await asyncio.sleep(0)
        assert directory.exists() and not export.done()
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await export
    assert written.is_set()
    assert not directory.exists()
