"""Certificate management service."""

from __future__ import annotations

import asyncio
import logging
import re
from copy import copy
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

from fastapi import UploadFile
from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.styles import Alignment, Border, Fill, Font, Protection
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy import func, null
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppException, NotFoundException
from app.core.upload_security import read_upload_secure
from app.modules.registration.models import (
    RegistrationCertificateEntry,
    RegistrationCertificateReminderNotification,
    RegistrationCertificateReminderSetting,
)
from app.modules.registration.page_scope import (
    authorize_sheet,
    authorized_workbook,
    visible_sheet_keys,
)
from app.modules.registration.repository import RegistrationCertificateRepository
from app.modules.registration.schemas.certificate import (
    CertificateColumn,
    CertificateEntryCreate,
    CertificateEntryResponse,
    CertificateEntryUpdate,
    CertificateRecordSummary,
    CertificateReminderRecipientOption,
    CertificateReminderSettingResponse,
    CertificateReminderSettingUpdate,
    CertificateSheetDetail,
    CertificateSheetRow,
    CertificateSheetSummary,
    CertificateWorkbookDetail,
    CertificateWorkbookImportResult,
    CertificateWorkbookOverview,
    CertificateWorkbookSheet,
)
from app.modules.registration.service.export_files import (
    save_export_workbook,
    temporary_export_path,
)
from app.modules.registration.service.workbook_keys import build_workbook_key
from app.modules.registration.service.workbook_persistence import (
    ensure_workbook_seeded,
    prepare_workbook_write,
)
from app.modules.registration.service.workbook_templates import publish_import_template
from app.modules.registration.service.workbook_validation import (
    load_registration_workbook,
    retain_workbook_worksheets,
    validate_workbook_sheet_titles,
)
from app.modules.registration.workbook_error_contract import (
    RegistrationWorkbookErrorCode,
    workbook_validation_error,
)
from app.platform.identity.public_api import resolve_feishu_notification_recipient
from app.platform.integrations.feishu.notification import (
    send_user_card,
    send_user_card_with_message_id,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CertificateReminderBatch:
    recipient_open_id: str
    reminder_days: int
    entry_ids: tuple[UUID, ...]


CERTIFICATE_WORKBOOK_NAME = "2. 药政证书台账.xlsx"
CERTIFICATE_SHEET_CONFIG: tuple[dict[str, object], ...] = (
    {
        "key": "international-registration",
        "name": "国外注册",
        "columns": [
            "证照名称",
            "证书编号",
            "国家/发证机关",
            "发证日期",
            "有效期/复验期",
            "产品范围",
            "质量标准",
            "页数",
            "备注",
        ],
    },
    {
        "key": "domestic-registration",
        "name": "国内注册",
        "columns": [
            "证照名称",
            "受理号",
            "批件号",
            "编号",
            "发证机关",
            "发证日期",
            "有效期/复验期",
            "产品范围",
            "质量标准",
            "页数",
            "备注",
        ],
    },
    {
        "key": "domestic-gmp",
        "name": "国内GMP",
        "columns": [
            "证照名称",
            "编号",
            "发证机关",
            "发证日期",
            "有效期/复验期",
            "产品范围",
            "质量标准",
            "页数",
            "备注",
        ],
    },
    {
        "key": "international-gmp",
        "name": "国际GMP",
        "columns": [
            "证照名称",
            "编号",
            "国家/发证机关",
            "发证日期",
            "有效期/复验期",
            "产品范围",
            "质量标准",
            "页数",
            "备注",
        ],
    },
)
PLACEHOLDER_VALUES = {"", "-", "--", "——", "—", "/"}


def _get_certificate_workbook_path() -> Path:
    """获取证书工作簿路径，优先使用配置路径，回退到默认位置。"""
    settings = get_settings()
    workbook_dir = Path(settings.REGISTRATION_WORKBOOK_DIR)
    workbook_path = workbook_dir / settings.REGISTRATION_CERTIFICATE_WORKBOOK_NAME

    if not workbook_path.exists():
        desktop = Path.home() / "Desktop"
        legacy_path = desktop / "注册相关文件" / CERTIFICATE_WORKBOOK_NAME
        if legacy_path.exists():
            logger.warning(
                "使用桌面路径: %s，建议配置 REGISTRATION_WORKBOOK_DIR", legacy_path
            )
            return legacy_path

    return workbook_path


def _get_sheet_headers(sheet_meta: dict[str, object]) -> list[str]:
    return ["序号", *_get_sheet_columns(sheet_meta)]


def _get_sheet_columns(sheet_meta: dict[str, object]) -> list[str]:
    columns = sheet_meta.get("columns")
    if not isinstance(columns, list):
        return []
    return [str(item) for item in columns]


def _normalize_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y.%m.%d")
    if isinstance(value, date):
        return value.strftime("%Y.%m.%d")
    text = str(value).replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n")]
    return "\n".join(line for line in lines if line)


def _preserve_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y.%m.%d")
    if isinstance(value, date):
        return value.strftime("%Y.%m.%d")
    return str(value).replace("\r\n", "\n").replace("\r", "\n")


def _normalize_optional(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip()
    return None if text in PLACEHOLDER_VALUES else text


def _preserve_optional(value: str | None) -> str | None:
    if value is None:
        return None
    return value


def _is_template_placeholder_value(value: object | None) -> bool:
    if value is None:
        return False
    text = str(value)
    if not text:
        return False
    stripped = text.strip()
    if not stripped:
        return True
    if stripped in PLACEHOLDER_VALUES:
        return True
    return bool(re.fullmatch(r"[_\-\u2014/\s]+", text))


def _extract_date(value: str | None) -> date | None:
    if not value:
        return None
    normalized = value.strip()
    if normalized in PLACEHOLDER_VALUES or "长期" in normalized:
        return None
    matches = re.findall(r"(\d{4}[./-]\d{1,2}[./-]\d{1,2})", normalized)
    if not matches:
        return None
    candidate = matches[-1].replace(".", "-").replace("/", "-")
    try:
        return datetime.strptime(candidate, "%Y-%m-%d").date()
    except ValueError:
        return None


def _format_date(value: date | None) -> str | None:
    return value.strftime("%Y.%m.%d") if value else None


def _calculate_expiry_status(expiry_date: str | None) -> str:
    parsed = _extract_date(expiry_date)
    if parsed is None:
        return "无明确期限"
    delta_days = (parsed - date.today()).days
    if delta_days < 0:
        return "已过期"
    if delta_days <= 90:
        return "90天内到期"
    return "有效"


def _parse_page_count(value: str | None) -> int | None:
    if not value:
        return None
    match = re.search(r"\d+", value)
    return int(match.group()) if match else None


def _split_lines(value: str | None) -> list[str]:
    if not value:
        return []
    return [
        line.strip()
        for line in value.split("\n")
        if line.strip() and line.strip() not in PLACEHOLDER_VALUES
    ]


def _normalize_group_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", value).strip().lower()


def _get_sheet_meta(sheet_key: str) -> dict[str, object]:
    for item in CERTIFICATE_SHEET_CONFIG:
        if item["key"] == sheet_key:
            return item
    raise NotFoundException("证书子表", sheet_key)


def _get_sheet_meta_by_name(sheet_name: str) -> dict[str, object]:
    for item in CERTIFICATE_SHEET_CONFIG:
        if item["name"] == sheet_name:
            return item
    raise NotFoundException("证书子表", sheet_name)


def _extract_sequence(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, int):
        return value
    text = _normalize_text(value).strip()
    if text.isdigit():
        return int(text)
    return None


def _map_values_to_entry_payload(
    sheet_key: str,
    sheet_name: str,
    sheet_title: str,
    values: dict[str, str | None],
    *,
    source_sequence: int | None,
) -> dict[str, object | None]:
    issuing_authority = values.get("发证机关") or values.get("国家/发证机关")
    certificate_number = values.get("证书编号") or values.get("编号")
    validity_period = values.get("有效期/复验期")
    return {
        "sheet_key": sheet_key,
        "sheet_name": sheet_name,
        "sheet_title": sheet_title,
        "source_sequence": source_sequence,
        "certificate_name": _preserve_optional(values.get("证照名称")),
        "acceptance_number": _preserve_optional(values.get("受理号")),
        "approval_number": _preserve_optional(values.get("批件号")),
        "certificate_number": _preserve_optional(certificate_number),
        "issuing_authority": _preserve_optional(issuing_authority),
        "issue_date": _preserve_optional(values.get("发证日期")),
        "validity_period": _preserve_optional(validity_period),
        "expiry_date": _format_date(_extract_date(validity_period)),
        "product_scope": _preserve_optional(values.get("产品范围")),
        "quality_standard": _preserve_optional(values.get("质量标准")),
        "page_count": _parse_page_count(values.get("页数")),
        "remarks": _preserve_optional(values.get("备注")),
    }


def _build_row_values(entry: RegistrationCertificateEntry) -> dict[str, str | None]:
    if entry.sheet_key == "international-registration":
        return {
            "证照名称": entry.certificate_name,
            "证书编号": entry.certificate_number,
            "国家/发证机关": entry.issuing_authority,
            "发证日期": entry.issue_date,
            "有效期/复验期": entry.validity_period,
            "产品范围": entry.product_scope,
            "质量标准": entry.quality_standard,
            "页数": str(entry.page_count) if entry.page_count is not None else None,
            "备注": entry.remarks,
        }
    if entry.sheet_key == "domestic-registration":
        return {
            "证照名称": entry.certificate_name,
            "受理号": entry.acceptance_number,
            "批件号": entry.approval_number,
            "编号": entry.certificate_number,
            "发证机关": entry.issuing_authority,
            "发证日期": entry.issue_date,
            "有效期/复验期": entry.validity_period,
            "产品范围": entry.product_scope,
            "质量标准": entry.quality_standard,
            "页数": str(entry.page_count) if entry.page_count is not None else None,
            "备注": entry.remarks,
        }
    if entry.sheet_key == "domestic-gmp":
        return {
            "证照名称": entry.certificate_name,
            "编号": entry.certificate_number,
            "发证机关": entry.issuing_authority,
            "发证日期": entry.issue_date,
            "有效期/复验期": entry.validity_period,
            "产品范围": entry.product_scope,
            "质量标准": entry.quality_standard,
            "页数": str(entry.page_count) if entry.page_count is not None else None,
            "备注": entry.remarks,
        }
    return {
        "证照名称": entry.certificate_name,
        "编号": entry.certificate_number,
        "国家/发证机关": entry.issuing_authority,
        "发证日期": entry.issue_date,
        "有效期/复验期": entry.validity_period,
        "产品范围": entry.product_scope,
        "质量标准": entry.quality_standard,
        "页数": str(entry.page_count) if entry.page_count is not None else None,
        "备注": entry.remarks,
    }


def _build_sheet_row(entry: RegistrationCertificateEntry) -> CertificateSheetRow:
    return CertificateSheetRow(
        id=str(entry.id),
        sequence=entry.source_sequence or 0,
        values=_build_row_values(entry),
        issue_date=entry.issue_date,
        expiry_date=entry.expiry_date,
        expiry_status=_calculate_expiry_status(entry.expiry_date),
    )


def _build_record_summary(
    entry: RegistrationCertificateEntry,
) -> CertificateRecordSummary:
    return CertificateRecordSummary(
        id=str(entry.id),
        sheet_key=entry.sheet_key,
        sheet_name=entry.sheet_name,
        certificate_name=entry.certificate_name,
        certificate_number=entry.certificate_number,
        authority=entry.issuing_authority,
        issue_date=entry.issue_date,
        expiry_date=entry.expiry_date,
        expiry_status=_calculate_expiry_status(entry.expiry_date),
        product_scope=entry.product_scope,
        remarks=entry.remarks,
    )


def _build_sheet_summary(
    sheet_key: str,
    entries: list[RegistrationCertificateEntry],
) -> CertificateSheetSummary:
    meta = _get_sheet_meta(sheet_key)
    issuers = {entry.issuing_authority for entry in entries if entry.issuing_authority}
    products = {line for entry in entries for line in _split_lines(entry.product_scope)}
    return CertificateSheetSummary(
        sheet_key=sheet_key,
        sheet_name=str(meta["name"]),
        title=entries[0].sheet_title if entries else str(meta["name"]),
        total_records=len(entries),
        issuer_count=len(issuers),
        product_count=len(products),
        expired_count=sum(
            1
            for entry in entries
            if _calculate_expiry_status(entry.expiry_date) == "已过期"
        ),
        due_90_count=sum(
            1
            for entry in entries
            if _calculate_expiry_status(entry.expiry_date) == "90天内到期"
        ),
        total_pages=sum(entry.page_count or 0 for entry in entries),
    )


def _build_entry_response(
    entry: RegistrationCertificateEntry,
) -> CertificateEntryResponse:
    return CertificateEntryResponse(
        id=entry.id,
        sheet_key=entry.sheet_key,
        sheet_name=entry.sheet_name,
        sheet_title=entry.sheet_title,
        source_sequence=entry.source_sequence,
        certificate_name=entry.certificate_name,
        acceptance_number=entry.acceptance_number,
        approval_number=entry.approval_number,
        certificate_number=entry.certificate_number,
        issuing_authority=entry.issuing_authority,
        issue_date=entry.issue_date,
        validity_period=entry.validity_period,
        product_scope=entry.product_scope,
        quality_standard=entry.quality_standard,
        page_count=entry.page_count,
        remarks=entry.remarks,
        expiry_date=entry.expiry_date,
        expiry_status=_calculate_expiry_status(entry.expiry_date),
        created_at=entry.created_at,
        updated_at=entry.updated_at,
    )


_DEFAULT_REMINDER_HEADER = (
    "以下证书已进入**到期前 {reminder_days} 天**提醒窗口，请及时处理："
)
_REMINDER_PREVIEW_LIMIT = 10


def _render_template(
    template: str | None,
    default: str,
    replacements: dict[str, str],
) -> str:
    """渲染消息模板：空白回退默认文案，支持 {key} 占位符，未知占位符原样保留。"""
    text = (template or "").strip() or default
    for key, value in replacements.items():
        text = text.replace("{" + key + "}", value)
    return text


def _build_reminder_content(
    entries: list[RegistrationCertificateEntry],
    reminder_days: int,
    *,
    header_template: str | None = None,
    footer_template: str | None = None,
) -> str:
    count = len(entries)
    template_vars = {
        "date": date.today().isoformat(),
        "count": str(count),
        "reminder_days": str(reminder_days),
        "overflow_count": str(max(count - _REMINDER_PREVIEW_LIMIT, 0)),
    }
    header = _render_template(header_template, _DEFAULT_REMINDER_HEADER, template_vars)
    lines = [header, ""]
    preview_entries = entries[:_REMINDER_PREVIEW_LIMIT]
    for index, entry in enumerate(preview_entries, start=1):
        lines.append(
            "\n".join(
                [
                    f"{index}. **[{entry.sheet_name}] {entry.certificate_name}**",
                    f"   - 到期日期：{entry.expiry_date or '—'}",
                    f"   - 发证机关：{entry.issuing_authority or '—'}",
                    f"   - 产品范围：{entry.product_scope or '—'}",
                ]
            )
        )

    footer = (footer_template or "").strip()
    if footer:
        lines.extend(["", _render_template(footer, "", template_vars)])
    elif count > len(preview_entries):
        lines.extend(
            [
                "",
                f"其余还有 **{count - len(preview_entries)}** 份，"
                "请到系统 `注册管理 -> 证书管理` 查看。",
            ]
        )
    return "\n".join(lines)


def _count_due_entries_for_setting(
    entries: list[RegistrationCertificateEntry],
    reminder_days: int,
) -> int:
    count = 0
    for entry in entries:
        expiry = _extract_date(entry.expiry_date)
        if expiry is None:
            continue
        days_until_expiry = (expiry - date.today()).days
        if 0 <= days_until_expiry <= reminder_days:
            count += 1
    return count


def _parse_sheet_entries(
    worksheet: Worksheet,
    sheet_meta: dict[str, object],
) -> list[RegistrationCertificateEntry]:
    expected_headers = _get_sheet_headers(sheet_meta)
    header_row = [
        _normalize_text(worksheet.cell(row=2, column=index).value)
        for index in range(1, len(expected_headers) + 1)
    ]
    if header_row != expected_headers:
        raise workbook_validation_error(
            RegistrationWorkbookErrorCode.TEMPLATE_MISMATCH,
            f"子表《{worksheet.title}》表头不匹配",
        )

    sheet_key = str(sheet_meta["key"])
    sheet_name = str(sheet_meta["name"])
    sheet_title = _normalize_text(worksheet.cell(row=1, column=1).value) or sheet_name
    entries: list[RegistrationCertificateEntry] = []

    for row_index in range(3, worksheet.max_row + 1):
        raw_values = [
            _preserve_text(worksheet.cell(row=row_index, column=index).value)
            for index in range(1, len(expected_headers) + 1)
        ]
        normalized_values = [_normalize_text(value) for value in raw_values]
        if not any(normalized_values):
            continue

        non_sequence_values = normalized_values[1:]
        if not any(non_sequence_values):
            continue

        sequence = _extract_sequence(worksheet.cell(row=row_index, column=1).value)
        if sequence is None:
            continue

        values: dict[str, str | None] = {
            header: raw_values[index]
            for index, header in enumerate(expected_headers[1:], start=1)
        }
        payload = _map_values_to_entry_payload(
            sheet_key,
            sheet_name,
            sheet_title,
            values,
            source_sequence=sequence,
        )
        if not payload["certificate_name"]:
            raise workbook_validation_error(
                RegistrationWorkbookErrorCode.CERTIFICATE_NAME_REQUIRED,
                f"子表《{sheet_name}》第 {row_index} 行证照名称为空",
            )
        entries.append(RegistrationCertificateEntry(**payload))

    return entries


def _clear_sheet_data_area(
    worksheet: Worksheet,
    *,
    row_indexes: set[int],
    column_count: int,
) -> None:
    if not row_indexes:
        return

    target_min_row = min(row_indexes)
    target_max_row = max(row_indexes)
    for merged_range in list(worksheet.merged_cells.ranges):
        if (
            merged_range.max_row < target_min_row
            or merged_range.min_row > target_max_row
        ):
            continue
        if merged_range.min_col > column_count or merged_range.max_col < 1:
            continue
        if not any(
            merged_range.min_row <= row_index <= merged_range.max_row
            for row_index in row_indexes
        ):
            continue
        worksheet.unmerge_cells(str(merged_range))

    for row_index in sorted(row_indexes):
        for column_index in range(1, column_count + 1):
            cell = worksheet.cell(row=row_index, column=column_index)
            if isinstance(cell, MergedCell):
                continue
            cell.value = None


def _copy_row_style(
    worksheet: Worksheet, source_row: int, target_row: int, column_count: int
) -> None:
    worksheet.row_dimensions[target_row].height = worksheet.row_dimensions[
        source_row
    ].height
    for column_index in range(1, column_count + 1):
        source_cell = worksheet.cell(row=source_row, column=column_index)
        target_cell = worksheet.cell(row=target_row, column=column_index)
        target_cell.font = cast(Font, copy(source_cell.font))
        target_cell.fill = cast(Fill, copy(source_cell.fill))
        target_cell.border = cast(Border, copy(source_cell.border))
        target_cell.alignment = cast(Alignment, copy(source_cell.alignment))
        target_cell.protection = cast(Protection, copy(source_cell.protection))
        if source_cell.number_format:
            target_cell.number_format = source_cell.number_format


def _fill_certificate_sheet(
    worksheet: Worksheet,
    rows: list[dict[str, int | str | None]],
    *,
    headers: list[str],
    start_row: int,
    template_row: int,
) -> None:
    existing_row_values: dict[int, list[object | None]] = {
        row_index: [
            worksheet.cell(row=row_index, column=column_index).value
            for column_index in range(1, len(headers) + 1)
        ]
        for row_index in range(start_row, worksheet.max_row + 1)
    }
    template_fillable_rows: list[int] = []
    sequence_to_row: dict[int, int] = {}
    template_data_rows: set[int] = set()
    for row_index in range(start_row, worksheet.max_row + 1):
        sequence = _extract_sequence(worksheet.cell(row=row_index, column=1).value)
        normalized_row_values = [
            _normalize_text(worksheet.cell(row=row_index, column=column_index).value)
            for column_index in range(1, len(headers) + 1)
        ]
        is_repeat_header = normalized_row_values == headers

        if is_repeat_header:
            continue

        template_fillable_rows.append(row_index)
        if sequence is not None:
            sequence_to_row.setdefault(sequence, row_index)

        normalized_values = [
            _normalize_text(worksheet.cell(row=row_index, column=column_index).value)
            for column_index in range(2, len(headers) + 1)
        ]
        if any(normalized_values):
            template_data_rows.add(row_index)

    style_source_row = max(template_data_rows) if template_data_rows else template_row

    current_max_row = worksheet.max_row
    target_rows: list[int] = []
    used_template_rows: set[int] = set()
    rows_requiring_style_reset: set[int] = set()
    next_fallback_index = 0
    for row_values in rows:
        sequence = _extract_sequence(row_values.get("序号"))
        if sequence is not None:
            matched_row = sequence_to_row.get(sequence)
            if matched_row is not None and matched_row not in used_template_rows:
                target_rows.append(matched_row)
                used_template_rows.add(matched_row)
                if matched_row not in template_data_rows:
                    rows_requiring_style_reset.add(matched_row)
                continue

        while next_fallback_index < len(template_fillable_rows):
            candidate_row = template_fillable_rows[next_fallback_index]
            next_fallback_index += 1
            if candidate_row in used_template_rows:
                continue
            target_rows.append(candidate_row)
            used_template_rows.add(candidate_row)
            if candidate_row not in template_data_rows:
                rows_requiring_style_reset.add(candidate_row)
            break
        else:
            target_row = current_max_row + 1
            _copy_row_style(worksheet, style_source_row, target_row, len(headers))
            current_max_row = target_row
            target_rows.append(target_row)
            rows_requiring_style_reset.add(target_row)
    rows_to_clear = set(target_rows)
    rows_to_clear.update(
        row_index for row_index in template_data_rows if row_index not in target_rows
    )
    _clear_sheet_data_area(
        worksheet, row_indexes=rows_to_clear, column_count=len(headers)
    )

    for row_index in rows_requiring_style_reset:
        _copy_row_style(worksheet, style_source_row, row_index, len(headers))

    for row_values, target_row in zip(rows, target_rows, strict=False):
        for column_index, header in enumerate(headers, start=1):
            value = row_values.get(header)
            if value is None and target_row in existing_row_values:
                template_value = existing_row_values[target_row][column_index - 1]
                if _is_template_placeholder_value(template_value):
                    value = (
                        template_value
                        if isinstance(template_value, (int, str))
                        else str(template_value)
                    )
            worksheet.cell(row=target_row, column=column_index).value = value


def _load_entries_from_workbook_bytes(
    content: bytes,
    *,
    ignore_extra_sheets: bool = False,
) -> list[RegistrationCertificateEntry]:
    workbook = load_registration_workbook(BytesIO(content), data_only=True)
    try:
        validate_workbook_sheet_titles(
            workbook,
            [str(sheet_meta["name"]) for sheet_meta in CERTIFICATE_SHEET_CONFIG],
            ignored_titles=workbook.sheetnames if ignore_extra_sheets else (),
        )
        entries: list[RegistrationCertificateEntry] = []
        for sheet_meta in CERTIFICATE_SHEET_CONFIG:
            sheet_name = str(sheet_meta["name"])
            entries.extend(_parse_sheet_entries(workbook[sheet_name], sheet_meta))
        return entries
    finally:
        workbook.close()


def _load_seed_entries() -> list[RegistrationCertificateEntry]:
    workbook_path = _get_certificate_workbook_path()
    if not workbook_path.exists():
        logger.warning(
            "药政证书台账种子文件不存在（%s），跳过种子加载；请先通过页面导入台账。",
            workbook_path,
        )
        return []
    return _load_entries_from_workbook_bytes(
        workbook_path.read_bytes(), ignore_extra_sheets=True
    )


class CertificateWorkbookService:
    """证书管理业务服务。"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = RegistrationCertificateRepository(session)

    async def _list_qa_reminder_recipient_options(
        self,
    ) -> list[CertificateReminderRecipientOption]:
        from app.modules.quality.public_api import get_qa_reminder_recipients

        try:
            recipients = await get_qa_reminder_recipients(self.session)
        except Exception:
            # 降级策略：获取人员目录失败时返回空列表，不影响主流程
            logger.exception(
                "Failed to fetch QA reminder recipients from quality module"
            )
            return []

        options = [
            CertificateReminderRecipientOption(
                open_id=str(item.get("open_id") or ""),
                name=str(item.get("name") or "未命名联系人"),
                department=str(item.get("department") or "") or None,
                enterprise_email=str(item.get("enterprise_email") or "") or None,
            )
            for item in recipients
            if str(item.get("open_id") or "").strip()
        ]
        return sorted(
            options,
            key=lambda item: ((item.department or ""), item.name, item.open_id),
        )

    async def _get_qa_reminder_recipient_by_open_id(
        self,
        open_id: str,
    ) -> CertificateReminderRecipientOption | None:
        options = await self._list_qa_reminder_recipient_options()
        for item in options:
            if item.open_id == open_id:
                return item
        return None

    async def ensure_seeded(self) -> None:
        await ensure_workbook_seeded(self.session, self.repository, _load_seed_entries)

    async def _prepare_write(self) -> None:
        await prepare_workbook_write(self.repository, _load_seed_entries)

    async def get_reminder_settings(self) -> CertificateReminderSettingResponse:
        await self.ensure_seeded()
        setting = await self.repository.get_reminder_setting()

        if setting is None:
            return CertificateReminderSettingResponse(
                is_enabled=False,
                reminder_days=90,
                recipient_open_id=None,
                recipient_name=None,
                recipient_department=None,
                pending_count=0,
                header_template=None,
                footer_template=None,
            )

        pending_count = 0
        if setting.is_enabled and setting.recipient_open_id:
            due_batches = await self.find_due_reminder_batch()
            pending_count = len(due_batches[0].entry_ids) if due_batches else 0
        return CertificateReminderSettingResponse(
            is_enabled=setting.is_enabled,
            reminder_days=setting.reminder_days,
            recipient_open_id=setting.recipient_open_id,
            recipient_name=setting.recipient_name,
            recipient_department=setting.recipient_department,
            pending_count=pending_count,
            header_template=setting.header_template,
            footer_template=setting.footer_template,
        )

    async def list_reminder_recipient_options(
        self,
    ) -> list[CertificateReminderRecipientOption]:
        return await self._list_qa_reminder_recipient_options()

    async def update_reminder_settings(
        self,
        data: CertificateReminderSettingUpdate,
    ) -> CertificateReminderSettingResponse:
        await self.ensure_seeded()
        recipient_open_id = (data.recipient_open_id or "").strip() or None
        recipient_name: str | None = None
        recipient_department: str | None = None

        if data.is_enabled:
            if not recipient_open_id:
                raise AppException(message="启用自动提醒时必须选择通知人")
            recipient = await self._get_qa_reminder_recipient_by_open_id(
                recipient_open_id
            )
            if recipient is None:
                raise AppException(message="所选通知人不在 QA 联系人范围内")
            recipient_name = recipient.name
            recipient_department = recipient.department
        else:
            recipient_open_id = None

        await self.repository.serialize_write()
        setting = await self.repository.get_reminder_setting()
        await self.repository.save_reminder_setting(
            setting=setting,
            is_enabled=data.is_enabled,
            reminder_days=data.reminder_days,
            recipient_open_id=recipient_open_id,
            recipient_name=recipient_name,
            recipient_department=recipient_department,
            header_template=(data.header_template or "").strip() or None,
            footer_template=(data.footer_template or "").strip() or None,
        )
        await self.session.commit()
        return await self.get_reminder_settings()

    async def get_overview(self) -> CertificateWorkbookOverview:
        await self.ensure_seeded()
        workbook_path = _get_certificate_workbook_path()
        entries = await self.repository.list_entries()
        allowed_sheets = await visible_sheet_keys(
            self.session, "certificate-management"
        )

        sheet_summaries: list[CertificateSheetSummary] = []
        for sheet_meta in CERTIFICATE_SHEET_CONFIG:
            sheet_key = str(sheet_meta["key"])
            if sheet_key not in allowed_sheets:
                continue
            sheet_entries = [entry for entry in entries if entry.sheet_key == sheet_key]
            sheet_summaries.append(_build_sheet_summary(sheet_key, sheet_entries))

        record_summaries = [_build_record_summary(entry) for entry in entries]
        upcoming_expirations = [
            record
            for record in record_summaries
            if _extract_date(record.expiry_date) is not None
        ]
        upcoming_expirations.sort(
            key=lambda item: _extract_date(item.expiry_date) or date.max
        )

        recent_issued = [
            record
            for record in record_summaries
            if _extract_date(record.issue_date) is not None
        ]
        recent_issued.sort(
            key=lambda item: _extract_date(item.issue_date) or date.min, reverse=True
        )

        return CertificateWorkbookOverview(
            workbook_name=workbook_path.name,
            updated_at=datetime.fromtimestamp(workbook_path.stat().st_mtime)
            if workbook_path.exists()
            else None,
            total_records=len(entries),
            sheet_count=len(sheet_summaries),
            issuer_count=len(
                {
                    entry.issuing_authority
                    for entry in entries
                    if entry.issuing_authority
                }
            ),
            product_count=len(
                {
                    line
                    for entry in entries
                    for line in _split_lines(entry.product_scope)
                }
            ),
            expired_count=sum(
                1
                for entry in entries
                if _calculate_expiry_status(entry.expiry_date) == "已过期"
            ),
            due_90_count=sum(
                1
                for entry in entries
                if _calculate_expiry_status(entry.expiry_date) == "90天内到期"
            ),
            total_pages=sum(entry.page_count or 0 for entry in entries),
            sheet_summaries=sheet_summaries,
            upcoming_expirations=upcoming_expirations[:8],
            recent_issued=recent_issued[:8],
        )

    async def get_workbook_detail(self) -> CertificateWorkbookDetail:
        await self.ensure_seeded()
        workbook_path = _get_certificate_workbook_path()
        entries = await self.repository.list_entries()
        allowed_sheets = await visible_sheet_keys(
            self.session, "certificate-management"
        )

        sheets: list[CertificateWorkbookSheet] = []
        for sheet_meta in CERTIFICATE_SHEET_CONFIG:
            sheet_key = str(sheet_meta["key"])
            if sheet_key not in allowed_sheets:
                continue
            sheet_name = str(sheet_meta["name"])
            sheet_entries = [entry for entry in entries if entry.sheet_key == sheet_key]
            sheets.append(
                CertificateWorkbookSheet(
                    sheet_key=sheet_key,
                    sheet_name=sheet_name,
                    title=sheet_entries[0].sheet_title if sheet_entries else sheet_name,
                    columns=[
                        CertificateColumn(key=build_workbook_key(label), label=label)
                        for label in _get_sheet_columns(sheet_meta)
                    ],
                    rows=[_build_sheet_row(entry) for entry in sheet_entries],
                    summary=_build_sheet_summary(sheet_key, sheet_entries),
                )
            )

        return CertificateWorkbookDetail(
            workbook_name=workbook_path.name,
            updated_at=datetime.fromtimestamp(workbook_path.stat().st_mtime)
            if workbook_path.exists()
            else None,
            sheets=sheets,
        )

    async def import_workbook(
        self, upload_file: UploadFile
    ) -> CertificateWorkbookImportResult:
        async with authorized_workbook(
            self.session, "certificate-management", "bulk_import"
        ):
            filename, content = await read_upload_secure(
                upload_file,
                max_bytes=get_settings().MAX_UPLOAD_SIZE_MB * 1024 * 1024,
                allowed_extensions={".xlsx"},
                what="药政证书台账",
            )

            parsed_entries = await asyncio.to_thread(
                _load_entries_from_workbook_bytes, content
            )
            try:
                await self._prepare_write()
                replaced_count = await self.repository.replace_all_entries(
                    parsed_entries
                )
                await self.session.commit()
            except Exception:
                await self.session.rollback()
                raise

            await publish_import_template(
                _get_certificate_workbook_path(), content,
                workbook_key="certificate-management",
            )

            return CertificateWorkbookImportResult(
                workbook_name=filename,
                imported_sheet_count=len(CERTIFICATE_SHEET_CONFIG),
                imported_record_count=len(parsed_entries),
                replaced_record_count=replaced_count,
            )

    async def export_workbook(self) -> tuple[Path, str]:
        async with authorized_workbook(
            self.session, "certificate-management", "sensitive_export"
        ):
            await self.ensure_seeded()
            workbook_path = _get_certificate_workbook_path()
            if not workbook_path.exists():
                raise NotFoundException(
                    "药政证书台账文件",
                    f"{workbook_path}（请先在页面导入台账文件后再导出）",
                )

            filename = "药政证书台账-导出.xlsx"
            with temporary_export_path(
                "certificate-workbook-export-", filename,
            ) as export_path:
                workbook = await asyncio.to_thread(load_workbook, workbook_path)
                try:
                    retain_workbook_worksheets(
                        workbook,
                        [str(meta["name"]) for meta in CERTIFICATE_SHEET_CONFIG],
                    )
                    entries = await self.repository.list_entries()
                    for sheet_meta in CERTIFICATE_SHEET_CONFIG:
                        sheet_key = str(sheet_meta["key"])
                        sheet_name = str(sheet_meta["name"])
                        headers = _get_sheet_headers(sheet_meta)
                        worksheet = workbook[sheet_name]
                        sheet_entries = [
                            entry for entry in entries if entry.sheet_key == sheet_key
                        ]
                        row_values = [
                            {
                                "序号": entry.source_sequence or index,
                                **_build_row_values(entry),
                            }
                            for index, entry in enumerate(sheet_entries, start=1)
                        ]
                        _fill_certificate_sheet(
                            worksheet, row_values, headers=headers,
                            start_row=3, template_row=3,
                        )
                    await save_export_workbook(workbook, export_path)
                finally:
                    workbook.close()

            return export_path, filename

    async def get_sheet_detail(self, sheet_key: str) -> CertificateSheetDetail:
        await authorize_sheet(self.session, "certificate-management", sheet_key)
        await self.ensure_seeded()
        meta = _get_sheet_meta(sheet_key)
        entries = await self.repository.list_entries(sheet_key=sheet_key)
        summary = _build_sheet_summary(sheet_key, entries)
        return CertificateSheetDetail(
            sheet_key=sheet_key,
            sheet_name=str(meta["name"]),
            title=entries[0].sheet_title if entries else str(meta["name"]),
            source_file_name=CERTIFICATE_WORKBOOK_NAME,
            updated_at=datetime.fromtimestamp(
                _get_certificate_workbook_path().stat().st_mtime
            )
            if _get_certificate_workbook_path().exists()
            else None,
            columns=[
                CertificateColumn(key=build_workbook_key(label), label=label)
                for label in _get_sheet_columns(meta)
            ],
            rows=[_build_sheet_row(entry) for entry in entries],
            summary=summary,
        )

    async def create_entry(
        self, data: CertificateEntryCreate
    ) -> CertificateEntryResponse:
        await authorize_sheet(self.session, "certificate-management", data.sheet_key)
        await self._prepare_write()
        meta = _get_sheet_meta(data.sheet_key)
        payload = data.model_dump()
        validity_period = payload.get("validity_period")
        source_sequence = payload.get("source_sequence")
        if not source_sequence or source_sequence < 1:
            source_sequence = await self.repository.get_next_source_sequence(
                data.sheet_key
            )
        entry = RegistrationCertificateEntry(
            sheet_key=data.sheet_key,
            sheet_name=str(meta["name"]),
            sheet_title=str(meta["name"]),
            source_sequence=source_sequence,
            certificate_name=data.certificate_name,
            acceptance_number=payload.get("acceptance_number"),
            approval_number=payload.get("approval_number"),
            certificate_number=payload.get("certificate_number"),
            issuing_authority=payload.get("issuing_authority"),
            issue_date=payload.get("issue_date"),
            validity_period=validity_period,
            expiry_date=_format_date(_extract_date(validity_period)),
            product_scope=payload.get("product_scope"),
            quality_standard=payload.get("quality_standard"),
            page_count=payload.get("page_count"),
            remarks=payload.get("remarks"),
        )
        created = await self.repository.create_entry(entry)
        await self.session.commit()
        return _build_entry_response(created)

    async def update_entry(
        self, entry_id: UUID, data: CertificateEntryUpdate
    ) -> CertificateEntryResponse:
        await self._prepare_write()
        entry = await self.repository.get_by_id(entry_id)
        if entry is None:
            raise NotFoundException("证书台账记录", str(entry_id))

        payload = data.model_dump(exclude_unset=True)
        if "validity_period" in payload:
            payload["expiry_date"] = _format_date(
                _extract_date(payload.get("validity_period"))
            )

        updated = await self.repository.update_entry(entry, payload)
        await self.session.commit()
        return _build_entry_response(updated)

    async def delete_entry(self, entry_id: UUID) -> None:
        await self._prepare_write()
        entry = await self.repository.get_by_id(entry_id)
        if entry is None:
            raise NotFoundException("证书台账记录", str(entry_id))
        await self.repository.soft_delete(entry)
        await self.session.commit()

    async def _get_enabled_reminder_setting(
        self,
    ) -> RegistrationCertificateReminderSetting | None:
        setting = await self.repository.get_reminder_setting()
        if (
            setting is None
            or not setting.is_enabled
            or not (setting.recipient_open_id or "").strip()
            or setting.reminder_days <= 0
        ):
            return None
        return setting

    async def _get_expiring_entries(
        self,
        reminder_days: int,
        *,
        entry_ids: tuple[UUID, ...] | None = None,
    ) -> list[tuple[date, RegistrationCertificateEntry]]:
        entries = await self.repository.list_entries(entry_ids=entry_ids)
        today = date.today()
        due: list[tuple[date, RegistrationCertificateEntry]] = []
        for entry in entries:
            expiry = _extract_date(entry.expiry_date)
            if expiry is not None and 0 <= (expiry - today).days <= reminder_days:
                due.append((expiry, entry))
        due.sort(key=lambda pair: pair[0])
        return due

    async def _get_due_reminder_entries(
        self,
        recipient_open_id: str,
        reminder_days: int,
        *,
        entry_ids: tuple[UUID, ...] | None = None,
    ) -> list[tuple[date, RegistrationCertificateEntry]]:
        due = await self._get_expiring_entries(reminder_days, entry_ids=entry_ids)
        if not due:
            return []
        claims = await self.repository.list_active_reminder_expiries(
            tuple(entry.id for _, entry in due), recipient_open_id, reminder_days
        )
        claimed = {(entry_id, _extract_date(snapshot)) for entry_id, snapshot in claims}
        # Unreadable legacy snapshots cannot establish that a date is new.
        return [
            (expiry, entry) for expiry, entry in due
            if (entry.id, expiry) not in claimed and (entry.id, None) not in claimed
        ]

    async def find_due_reminder_batch(self) -> list[CertificateReminderBatch]:
        await self.ensure_seeded()
        setting = await self._get_enabled_reminder_setting()
        if setting is None:
            return []
        recipient_open_id = str(setting.recipient_open_id).strip()
        entries = await self._get_due_reminder_entries(
            recipient_open_id, setting.reminder_days
        )
        if not entries:
            return []
        return [
            CertificateReminderBatch(
                recipient_open_id=recipient_open_id,
                reminder_days=setting.reminder_days,
                entry_ids=tuple(entry.id for _, entry in entries),
            )
        ]

    async def _get_matching_reminder_setting(
        self, item: CertificateReminderBatch
    ) -> RegistrationCertificateReminderSetting | None:
        setting = await self._get_enabled_reminder_setting()
        if (
            setting is None
            or str(setting.recipient_open_id).strip() != item.recipient_open_id
            or setting.reminder_days != item.reminder_days
        ):
            return None
        return setting

    async def send_due_reminder_batch(self, item: CertificateReminderBatch) -> None:
        if not item.entry_ids:
            return
        await self.repository.serialize_write()
        setting = await self._get_matching_reminder_setting(item)
        if setting is None:
            return
        certificate_entries = await self._get_due_reminder_entries(
            item.recipient_open_id, item.reminder_days, entry_ids=item.entry_ids
        )
        if not certificate_entries:
            return

        dispatch_id = uuid4()
        await self.repository.create_reminder_notifications(
            [
                RegistrationCertificateReminderNotification(
                    entry_id=entry.id,
                    recipient_open_id=item.recipient_open_id,
                    recipient_name=(setting.recipient_name or "").strip() or None,
                    reminder_days=item.reminder_days,
                    expiry_date=_format_date(expiry),
                    dispatch_id=dispatch_id,
                    created_at=func.clock_timestamp(),
                    notified_at=null(),
                )
                for expiry, entry in certificate_entries
            ]
        )
        await self.session.commit()
        await self._send_claimed_reminders(item, dispatch_id)

    async def _send_claimed_reminders(
        self, item: CertificateReminderBatch, dispatch_id: UUID
    ) -> None:
        await self.repository.serialize_write()
        claims = await self.repository.list_unconfirmed_reminders(dispatch_id)
        if not claims:
            return
        setting = await self._get_matching_reminder_setting(item)
        expiring = (
            await self._get_expiring_entries(
                item.reminder_days, entry_ids=tuple(claim.entry_id for claim in claims)
            )
            if setting is not None
            else []
        )
        by_id = {claim.entry_id: claim for claim in claims}
        entries = [
            entry
            for expiry, entry in expiring
            if expiry == _extract_date(by_id[entry.id].expiry_date)
        ]
        eligible_ids = {entry.id for entry in entries}
        for claim in claims:
            if claim.entry_id not in eligible_ids:
                claim.cancelled_at = datetime.now(UTC)
        if not entries or setting is None:
            await self.session.commit()
            return

        # 发送借用质量模块飞书应用；接收人 open_id 属登录应用命名空间，
        # 须经平台标识解析换出跨应用可用的 user_id/邮箱后再发送。
        from app.modules.quality.public_api import get_module_feishu_app_credentials

        app_id, app_secret = await get_module_feishu_app_credentials(self.session)
        resolved = None
        if app_id and app_secret:
            resolved = await resolve_feishu_notification_recipient(
                self.session, item.recipient_open_id, "open_id"
            )
        if not app_id or not app_secret or resolved is None:
            for claim in claims:
                claim.cancelled_at = datetime.now(UTC)
            await self.session.commit()
            logger.warning("证书提醒缺少发送应用或接收人标识")
            return

        receive_id, receive_id_type = resolved
        content = _build_reminder_content(
            entries,
            item.reminder_days,
            header_template=setting.header_template,
            footer_template=setting.footer_template,
        )
        try:
            async with asyncio.timeout(30):
                message_id = await send_user_card_with_message_id(
                    open_id=receive_id,
                    title="证书到期提醒",
                    content=content,
                    receive_id_type=receive_id_type,
                    app_id=app_id,
                    app_secret=app_secret,
                    request_uuid=str(dispatch_id),
                )
        except TimeoutError:
            message_id = None
        if (
            not isinstance(message_id, str)
            or not message_id.startswith("om_")
            or not 3 < len(message_id) <= 128
            or message_id.strip() != message_id
        ):
            logger.warning("证书到期提醒回执待核对 dispatch_id=%s", dispatch_id)
            await self.session.commit()
            return

        confirmed_at = datetime.now(UTC)
        for entry in entries:
            claim = by_id[entry.id]
            claim.message_id = message_id
            claim.notified_at = confirmed_at
        await self.session.commit()

    async def _list_sample_entries(self) -> list[RegistrationCertificateEntry]:
        """测试消息样例：到期日最近的 3 条台账，无数据时用合成样例。"""
        entries = await self.repository.list_entries()
        dated = [
            entry for entry in entries if _extract_date(entry.expiry_date) is not None
        ]

        def _abs_days(item: RegistrationCertificateEntry) -> int:
            expiry = _extract_date(item.expiry_date)
            assert expiry is not None
            return abs((expiry - date.today()).days)

        if dated:
            return sorted(dated, key=_abs_days)[:3]

        today = date.today()
        return [
            RegistrationCertificateEntry(
                sheet_key="sample",
                sheet_name="样例子表",
                sheet_title="样例子表",
                certificate_name=f"【测试样例】证书示例 {index}",
                certificate_number=f"SAMPLE-{index:03d}",
                issuing_authority="样例发证机关",
                expiry_date=(today + timedelta(days=30 * index)).isoformat(),
                product_scope="样例产品范围",
            )
            for index in range(1, 4)
        ]

    async def send_test_notification(
        self,
        *,
        recipient_open_id: str,
        header_template: str | None = None,
        footer_template: str | None = None,
    ) -> dict[str, object]:
        """向指定接收人发送测试提醒消息；不写发送记录，不影响真实提醒幂等。"""
        normalized_open_id = (recipient_open_id or "").strip()
        if not normalized_open_id:
            raise AppException(message="测试发送前请先选择通知人")

        recipient = await self._get_qa_reminder_recipient_by_open_id(normalized_open_id)
        if recipient is None:
            # 与真实发送一致：已保存的通知人即使之后调离 QA 名单也允许测试验证
            setting = await self.repository.get_reminder_setting()
            if setting and (
                str(setting.recipient_open_id or "").strip() == normalized_open_id
            ):
                recipient = CertificateReminderRecipientOption(
                    open_id=normalized_open_id,
                    name=str(setting.recipient_name or "已配置通知人"),
                    department=str(setting.recipient_department or "") or None,
                    enterprise_email=None,
                )
        if recipient is None:
            raise AppException(message="所选通知人不在 QA 联系人范围内")

        from app.modules.quality.public_api import get_module_feishu_app_credentials

        app_id, app_secret = await get_module_feishu_app_credentials(self.session)
        if not app_id or not app_secret:
            return {
                "sent": False,
                "recipient_name": recipient.name,
                "detail": "质量模块飞书应用未配置或已停用，无法发送测试消息",
            }

        resolved = await resolve_feishu_notification_recipient(
            self.session, normalized_open_id, "open_id"
        )
        if resolved is None:
            return {
                "sent": False,
                "recipient_name": recipient.name,
                "detail": "接收人缺少可用飞书标识（平台账号未绑定飞书且无企业邮箱）",
            }

        setting = await self.repository.get_reminder_setting()
        reminder_days = setting.reminder_days if setting else 90
        receive_id, receive_id_type = resolved
        success = await send_user_card(
            open_id=receive_id,
            title="证书到期提醒（测试）",
            content=_build_reminder_content(
                await self._list_sample_entries(),
                reminder_days,
                header_template=header_template,
                footer_template=footer_template,
            ),
            receive_id_type=receive_id_type,
            app_id=app_id,
            app_secret=app_secret,
        )
        if not success:
            return {
                "sent": False,
                "recipient_name": recipient.name,
                "detail": "飞书消息发送失败，请检查质量模块飞书应用配置",
            }
        return {
            "sent": True,
            "recipient_name": recipient.name,
            "detail": f"测试消息已发送至 {recipient.name}",
        }


async def find_due_certificate_reminder_batches(
    session: AsyncSession,
) -> list[CertificateReminderBatch]:
    return await CertificateWorkbookService(session).find_due_reminder_batch()


async def send_certificate_reminder_batch(
    session: AsyncSession,
    item: CertificateReminderBatch,
) -> None:
    await CertificateWorkbookService(session).send_due_reminder_batch(item)
