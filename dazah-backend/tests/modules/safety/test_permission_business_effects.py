from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from urllib.parse import unquote
from uuid import uuid4

import pytest

from app.modules.safety.api import special_operation_reports as reports
from app.modules.safety.service.target_import import (
    AgreementImportRow,
    AgreementImportService,
)
from app.modules.safety.template_export import converter


@pytest.mark.asyncio
@pytest.mark.parametrize("signed_date", [None, date(2026, 12, 18)])
async def test_import_new_agreement_preserves_signature(signed_date):
    service = AgreementImportService(Mock())
    service.service = AsyncMock()
    service.service.get_by_key.return_value = None
    row = AgreementImportRow(
        year=2026,
        department="生产",
        position="班长",
        category="岗位员工",
        party_a="甲",
        party_b="乙",
        signed_date=signed_date,
        expires_date=None,
        remark="",
    )
    report = await service.commit([row], uuid4())
    assert not report.errors
    assert report.created == 1
    payload = service.service.create_agreement.await_args.args[0]
    assert payload.signed_date == signed_date
    assert payload.status == ("signed" if signed_date else "unsigned")


@pytest.mark.asyncio
async def test_ledger_filename_is_unicode_safe(monkeypatch):
    monkeypatch.setattr(
        reports.SpecialOperationReportService,
        "export_ledger_excel",
        AsyncMock(return_value=b"workbook"),
    )
    response = await reports.export_special_operation_ledger(
        reports.LedgerExportRequest(), db=Mock(), current_user=None
    )
    assert response.body == b"workbook"
    header = response.headers["content-disposition"]
    assert header.isascii()
    assert unquote(header).startswith("attachment; filename*=UTF-8''特殊作业台账_")
    assert header.endswith(".xlsx")


def test_headless_pdf_conversion_uses_isolated_profiles(tmp_path, monkeypatch):
    profiles = set()

    def run(args, **kwargs):
        assert "--headless" in args
        assert "SAL_USE_VCLPLUGIN" not in kwargs.get("env", {})
        assert kwargs["check"]
        profiles.add(
            next(x for x in args if x.startswith("-env:UserInstallation=file:"))
        )
        Path(args[-1]).with_suffix(".pdf").write_bytes(b"%PDF")

    monkeypatch.setattr(converter.subprocess, "run", run)
    service = converter.ExcelToPdfConverter(soffice_path=__file__)
    for i in range(2):
        src = tmp_path / f"ledger-{i}.xlsx"
        src.touch()
        dst = tmp_path / f"export-{i}.pdf"
        assert service.convert(src, dst) == dst
        assert dst.read_bytes() == b"%PDF"
    assert len(profiles) == 2
