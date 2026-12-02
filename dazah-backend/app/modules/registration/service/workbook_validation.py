from collections.abc import Collection
from io import BytesIO
from pathlib import Path
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.workbook.workbook import Workbook

from app.core.exceptions import NotFoundException
from app.modules.registration.workbook_error_contract import (
    RegistrationWorkbookErrorCode,
    workbook_validation_error,
)


def load_registration_workbook(source: Path | BytesIO, *, data_only: bool) -> Workbook:
    try:
        if isinstance(source, Path):
            # A failed parse may retain the ZIP reader in its exception traceback.
            with source.open("rb") as stream:
                return load_workbook(stream, data_only=data_only)
        return load_workbook(source, data_only=data_only)
    except (
        BadZipFile,
        InvalidFileException,
        KeyError,
        OSError,
        ValueError,
        ParseError,
        SyntaxError,
    ) as exc:
        # Keep filesystem errors distinct from openpyxl's invalid-workbook error.
        if isinstance(exc, OSError) and exc.errno is not None:
            raise
        raise workbook_validation_error(
            RegistrationWorkbookErrorCode.UNREADABLE, "无法读取 Excel 工作簿"
        ) from exc


def _missing_worksheet(workbook: Workbook, sheet_titles: Collection[str]) -> str | None:
    worksheets = {sheet.title for sheet in workbook.worksheets}
    return next((title for title in sheet_titles if title not in worksheets), None)


def validate_workbook_sheet_titles(
    workbook: Workbook,
    sheet_titles: Collection[str],
    *,
    ignored_titles: Collection[str] = (),
) -> None:
    if not sheet_titles:
        raise workbook_validation_error(
            RegistrationWorkbookErrorCode.TEMPLATE_MISMATCH,
            "导入失败：模板未包含可导入的子表",
        )
    if missing := _missing_worksheet(workbook, sheet_titles):
        raise workbook_validation_error(
            RegistrationWorkbookErrorCode.TEMPLATE_MISMATCH,
            f"导入失败：缺少子表《{missing}》",
        )
    allowed = set(sheet_titles) | set(ignored_titles)
    unexpected = next(
        (title for title in workbook.sheetnames if title not in allowed), None
    )
    if unexpected:
        raise workbook_validation_error(
            RegistrationWorkbookErrorCode.TEMPLATE_MISMATCH,
            f"导入失败：存在未定义子表《{unexpected}》",
        )


def retain_workbook_worksheets(
    workbook: Workbook, sheet_titles: Collection[str]
) -> None:
    if missing := _missing_worksheet(workbook, sheet_titles):
        raise NotFoundException("工作簿子表", missing)
    if not any(
        sheet.title in sheet_titles and sheet.sheet_state == "visible"
        for sheet in workbook.worksheets
    ):
        raise NotFoundException("工作簿可导出的子表")
    for title in workbook.sheetnames:
        if title not in sheet_titles:
            workbook.remove(workbook[title])
