import asyncio
from io import BytesIO
from pathlib import Path

import pytest
from httpx import AsyncClient, Response
from openpyxl import Workbook, load_workbook
from sqlalchemy import Select

from app.core.database import get_db
from app.main import app
from app.modules.registration.models import (
    RegistrationDeclarationProgressWorkbookVersion,
    RegistrationProjectLedgerVersion,
)
from app.modules.registration.service import declaration_progress, project_ledger


@pytest.mark.asyncio
@pytest.mark.parametrize("family", ("project-ledger", "declaration-progress"))
async def test_export_keeps_a_single_committed_workbook_across_import(
    family: str,
    client: AsyncClient,
    mirror_session_factory,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    if family == "project-ledger":
        model = RegistrationProjectLedgerVersion
        module = project_ledger
        header_row, data_row = 2, 3
        sheets = {
            title: ["序号", "项目名称", "产品"]
            for title in project_ledger.PROJECT_LEDGER_SHEET_CONFIG
        }
    else:
        model = RegistrationDeclarationProgressWorkbookVersion
        module = declaration_progress
        header_row = declaration_progress.DECLARATION_PROGRESS_HEADER_ROW
        data_row = declaration_progress.DECLARATION_PROGRESS_DATA_START_ROW
        sheets = {
            template.worksheet_title: template.column_labels
            for template in declaration_progress.DECLARATION_PROGRESS_SHEET_TEMPLATES
        }

    def build_workbook(path: Path, label: str) -> None:
        workbook = Workbook()
        workbook.remove(workbook.active)
        for title, headers in sheets.items():
            sheet = workbook.create_sheet(title)
            sheet.cell(1, 1, title)
            for index, header in enumerate(headers, start=1):
                sheet.cell(header_row, index, header)
            sheet.cell(data_row, 1, 1)
            sheet.cell(data_row, 2, label)
        workbook.save(path)
        workbook.close()

    original, replacement = tmp_path / "original.xlsx", tmp_path / "replacement.xlsx"
    build_workbook(original, "旧批次")
    build_workbook(replacement, "新批次")
    monkeypatch.setattr(module, "_get_workbook_path", lambda: original)
    path = f"/api/v1/registration/{family}/workbook"

    async def import_workbook(workbook_path: Path) -> None:
        result = await client.post(
            f"{path}/import",
            files={"file": (workbook_path.name, workbook_path.read_bytes())},
        )
        assert result.status_code == 200, result.text
        assert result.json()["data"]["imported_records"] == len(sheets)

    await import_workbook(original)
    first_read = asyncio.Event()
    resume_export = asyncio.Event()

    async def request_session():
        async with mirror_session_factory() as session:
            execute = session.execute

            async def observe_select(statement, *args, **kwargs):
                result = await execute(statement, *args, **kwargs)
                if (
                    isinstance(statement, Select)
                    and any(
                        col["expr"] is model for col in statement.column_descriptions
                    )
                    and not first_read.is_set()
                ):
                    first_read.set()
                    await resume_export.wait()
                return result

            session.execute = observe_select
            yield session
            await session.commit()

    monkeypatch.setitem(app.dependency_overrides, get_db, request_session)
    async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
        export = tasks.create_task(client.get(f"{path}/export"))
        try:
            await first_read.wait()
            await import_workbook(replacement)
        finally:
            resume_export.set()

    def read_sheet_markers(response: Response) -> list[str]:
        assert response.status_code == 200
        exported = load_workbook(BytesIO(response.content), data_only=True)
        try:
            return [exported[title].cell(data_row, 2).value for title in sheets]
        finally:
            exported.close()

    assert read_sheet_markers(export.result()) == ["旧批次"] * len(sheets)
    latest = await client.get(f"{path}/export")
    assert read_sheet_markers(latest) == ["新批次"] * len(sheets)
