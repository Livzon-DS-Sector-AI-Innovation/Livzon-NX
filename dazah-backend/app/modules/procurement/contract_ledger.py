"""采购合同台账：绑定飞书电子表格，同步全部子表，按年筛选。"""

from __future__ import annotations

import calendar
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from uuid import UUID
from weakref import WeakKeyDictionary

import httpx
from sqlalchemy import delete, desc, func, nullslast, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.procurement.models import ContractLedgerConfig, ContractLedgerRow
from app.platform.integrations.feishu.client import FeishuApiError, FeishuClient
from app.platform.integrations.feishu.sheets import (
    column_letter,
    list_workbook_sheets,
    parse_sheet_token,
    read_sheet_range,
    read_sheet_rows,
)

logger = logging.getLogger(__name__)

CONFIG_KEY = "contract-ledger"
# 2020 年台账不在合同汇总展示。
HIDDEN_LEDGER_YEARS = (2020,)
SYNC_LEASE = timedelta(minutes=3)
HEADER_SCAN_ROWS = 8
HEADER_FIELDS = {
    "序号": "serial_no",
    "签订日期": "signed_on_text",
    "合同名称": "contract_name",
    "合同对象": "counterparty",
    "合同号": "contract_number",
    "合同总价": "total_amount",
    "合同列不含税金额": "amount_excluding_tax",
    "不含税金额": "amount_excluding_tax",
    "合同对象纳税人识别号": "taxpayer_id",
    "签订人": "signer",
    "备注": "remark",
    "税率": "tax_rate",
}
FIELD_LIMITS = {
    "serial_no": 32,
    "signed_on_text": 32,
    "contract_name": 255,
    "counterparty": 255,
    "contract_number": 128,
    "total_amount": 64,
    "amount_excluding_tax": 64,
    "taxpayer_id": 64,
    "signer": 64,
    "remark": 2000,
    "tax_rate": 32,
    "sheet_name": 128,
}
DATE_PATTERN = re.compile(r"(\d{4})\s*[./\-年]\s*(\d{1,2})\s*[./\-月]\s*(\d{1,2})")


class ContractLedgerError(Exception):
    """可以原样返回给调用方的台账错误。"""

    status_code = 502

    def __init__(self, message: str) -> None:
        self.public_message = message
        super().__init__(message)


class ContractLedgerValidationError(ContractLedgerError):
    status_code = 422


class ContractLedgerNotConfiguredError(ContractLedgerError):
    status_code = 404


class ContractLedgerConflictError(ContractLedgerError):
    status_code = 409


class ContractLedgerTimeoutError(ContractLedgerError):
    status_code = 504


@dataclass(frozen=True)
class ParsedLedgerRow:
    sheet_id: str
    sheet_name: str
    source_row: int
    serial_no: str
    signed_on: date | None
    signed_on_text: str
    year: int | None
    month: int | None
    contract_name: str
    counterparty: str
    contract_number: str
    total_amount: str
    amount_excluding_tax: str
    taxpayer_id: str
    signer: str
    remark: str
    tax_rate: str


@dataclass(frozen=True)
class LedgerProbe:
    source_url: str
    spreadsheet_token: str
    spreadsheet_title: str
    sheets: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_url": self.source_url,
            "spreadsheet_token": self.spreadsheet_token,
            "spreadsheet_title": self.spreadsheet_title,
            "sheets": self.sheets,
        }


def parse_signed_date(value: str) -> date | None:
    match = DATE_PATTERN.search(value.strip())
    if match is None:
        return None
    year, month, day = (int(match.group(index)) for index in range(1, 4))
    try:
        return date(year, month, day)
    except ValueError:
        return None


def header_mapping(grid: list[list[str]]) -> tuple[int, dict[str, int]] | None:
    """在表头前几行里定位合同台账列。标题行不算表头。"""
    for index, row in enumerate(grid[:HEADER_SCAN_ROWS]):
        mapping: dict[str, int] = {}
        for column, cell in enumerate(row):
            field = HEADER_FIELDS.get(cell.strip())
            if field and field not in mapping:
                mapping[field] = column
        if "contract_name" in mapping and "signed_on_text" in mapping:
            return index, mapping
    return None


def sheet_has_ledger_header(grid: list[list[str]]) -> bool:
    return header_mapping(grid) is not None


def _cell(row: list[str], mapping: dict[str, int], field: str) -> str:
    index = mapping.get(field)
    if index is None or index >= len(row):
        return ""
    return row[index].strip()


def _clip(value: str, field: str) -> str:
    limit = FIELD_LIMITS[field]
    return value.strip()[:limit]


def parse_ledger_grid(
    *,
    sheet_id: str,
    sheet_name: str,
    grid: list[list[str]],
) -> list[ParsedLedgerRow]:
    located = header_mapping(grid)
    if located is None:
        return []
    header_index, mapping = located
    parsed: list[ParsedLedgerRow] = []
    for offset, row in enumerate(grid[header_index + 1 :], start=header_index + 2):
        contract_name = _cell(row, mapping, "contract_name")
        contract_number = _cell(row, mapping, "contract_number")
        counterparty = _cell(row, mapping, "counterparty")
        total_amount = _cell(row, mapping, "total_amount")
        if not any((contract_name, contract_number, counterparty, total_amount)):
            continue
        signed_text = _cell(row, mapping, "signed_on_text")
        signed_on = parse_signed_date(signed_text)
        parsed.append(
            ParsedLedgerRow(
                sheet_id=sheet_id,
                sheet_name=_clip(sheet_name, "sheet_name"),
                source_row=offset,
                serial_no=_clip(_cell(row, mapping, "serial_no"), "serial_no"),
                signed_on=signed_on,
                signed_on_text=_clip(signed_text, "signed_on_text"),
                year=signed_on.year if signed_on else None,
                month=signed_on.month if signed_on else None,
                contract_name=_clip(contract_name, "contract_name"),
                counterparty=_clip(counterparty, "counterparty"),
                contract_number=_clip(contract_number, "contract_number"),
                total_amount=_clip(total_amount, "total_amount"),
                amount_excluding_tax=_clip(
                    _cell(row, mapping, "amount_excluding_tax"),
                    "amount_excluding_tax",
                ),
                taxpayer_id=_clip(_cell(row, mapping, "taxpayer_id"), "taxpayer_id"),
                signer=_clip(_cell(row, mapping, "signer"), "signer"),
                remark=_clip(_cell(row, mapping, "remark"), "remark"),
                tax_rate=_clip(_cell(row, mapping, "tax_rate"), "tax_rate"),
            )
        )
    return parsed


_CELL_REF = re.compile(r"\$?([A-Z]{1,3})\$?(\d+)")
_RANGE_ROW = re.compile(r"![A-Z]+(\d+)")


@dataclass(frozen=True)
class LedgerDeleteMatch:
    sheet_row: int | None
    ambiguous: bool


def appended_row_number(payload: dict[str, Any]) -> int | None:
    """从飞书追加结果里取出新行的行号。"""
    updates = payload.get("updates")
    text = ""
    if isinstance(updates, dict):
        text = str(updates.get("updatedRange") or "")
    if not text:
        text = str(payload.get("tableRange") or "")
    match = _RANGE_ROW.search(text)
    if match is None:
        return None
    return int(match.group(1))


def sheet_rows_from_find(payload: dict[str, Any]) -> list[int]:
    result = payload.get("find_result")
    cells: Any = []
    if isinstance(result, dict):
        cells = result.get("matched_cells") or []
    elif isinstance(payload.get("matched_cells"), list):
        cells = payload.get("matched_cells")
    rows: list[int] = []
    for cell in cells if isinstance(cells, list) else []:
        match = _CELL_REF.search(str(cell))
        if match is not None:
            rows.append(int(match.group(2)))
    return sorted(set(rows))


def _same_ledger_row(
    cells: list[str],
    mapping: dict[str, int],
    *,
    contract_number: str,
    contract_name: str,
    signed_on_text: str,
    counterparty: str,
) -> bool:
    number = _cell(cells, mapping, "contract_number")
    name = _cell(cells, mapping, "contract_name")
    signed = _cell(cells, mapping, "signed_on_text")
    party = _cell(cells, mapping, "counterparty")
    if contract_number:
        if number != contract_number:
            return False
    elif name != contract_name:
        return False
    if contract_name and name and name != contract_name:
        return False
    if signed_on_text and signed:
        same_text = signed == signed_on_text
        same_date = parse_signed_date(signed) == parse_signed_date(signed_on_text)
        if not same_text and not same_date:
            return False
    if counterparty and party and party != counterparty:
        return False
    return True


def match_ledger_delete_row(
    header_grid: list[list[str]],
    candidates: list[tuple[int, list[str]]],
    *,
    contract_number: str,
    contract_name: str,
    signed_on_text: str,
    counterparty: str,
    source_row: int,
) -> LedgerDeleteMatch:
    """在候选行里确定要删除的飞书行。多条相同且对不上记录行号时拒绝删除。"""
    located = header_mapping(header_grid)
    if located is None:
        return LedgerDeleteMatch(sheet_row=None, ambiguous=False)
    header_index, mapping = located
    matches = [
        sheet_row
        for sheet_row, cells in candidates
        if sheet_row > header_index + 1
        and _same_ledger_row(
            cells,
            mapping,
            contract_number=contract_number,
            contract_name=contract_name,
            signed_on_text=signed_on_text,
            counterparty=counterparty,
        )
    ]
    if source_row in matches:
        return LedgerDeleteMatch(sheet_row=source_row, ambiguous=False)
    if len(matches) == 1:
        return LedgerDeleteMatch(sheet_row=matches[0], ambiguous=False)
    if len(matches) > 1:
        return LedgerDeleteMatch(sheet_row=None, ambiguous=True)
    return LedgerDeleteMatch(sheet_row=None, ambiguous=False)


def _like_pattern(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def _credentials(db: AsyncSession) -> tuple[str, str]:
    """读取电子表格使用仓储模块已保存的飞书应用凭证。"""
    from app.modules.warehouse import public_api as warehouse_public_api

    credentials = await warehouse_public_api.get_active_feishu_credentials(db)
    if credentials is None:
        raise ContractLedgerValidationError(
            "仓储飞书应用尚未配置，无法读取飞书电子表格"
        )
    return credentials.app_id, credentials.app_secret


def _client(app_id: str, app_secret: str) -> FeishuClient:
    return FeishuClient(app_id=app_id, app_secret=app_secret)


async def _call_feishu[T](callback: Callable[[], Awaitable[T]]) -> T:
    try:
        return await callback()
    except httpx.TimeoutException as exc:
        raise ContractLedgerTimeoutError("飞书电子表格请求超时") from exc
    except FeishuApiError as exc:
        raise ContractLedgerError(
            "无法读取飞书电子表格，请确认应用已被加为协作者"
        ) from exc
    except httpx.HTTPStatusError as exc:
        raise ContractLedgerError("无法读取飞书电子表格") from exc
    except httpx.RequestError as exc:
        raise ContractLedgerError("无法连接飞书电子表格") from exc
    except RuntimeError as exc:
        message = str(exc).lower()
        if "not configured" in message:
            raise ContractLedgerValidationError(
                "平台尚未配置可用的飞书企业自建应用"
            ) from exc
        raise ContractLedgerError("无法读取飞书电子表格") from exc


_RELEASED_STALE_SYNC: WeakKeyDictionary[ContractLedgerConfig, bool] = (
    WeakKeyDictionary()
)


def _sync_lease_expired(config: ContractLedgerConfig) -> bool:
    return config.sync_status == "syncing" and not _sync_in_progress(config)


def consume_released_stale_sync(config: ContractLedgerConfig) -> bool:
    """读取配置时若已把过期的同步标成失败，调用方需要提交这次修改。"""
    return bool(_RELEASED_STALE_SYNC.pop(config, False))


async def get_contract_ledger_config(
    db: AsyncSession,
    *,
    for_update: bool = False,
) -> ContractLedgerConfig | None:
    statement = select(ContractLedgerConfig).where(
        ContractLedgerConfig.config_key == CONFIG_KEY,
        ContractLedgerConfig.is_deleted.is_(False),
    )
    if for_update:
        statement = statement.with_for_update()
    result = await db.execute(statement)
    config = result.scalar_one_or_none()
    if config is not None and _sync_lease_expired(config):
        config.sync_status = "error"
        config.sync_error = "同步已中断，请重新同步"
        config.sync_started_at = None
        _RELEASED_STALE_SYNC[config] = True
        await db.flush()
    return config


async def _inspect_workbook(
    client: FeishuClient,
    *,
    token: str,
    preview_only: bool,
) -> tuple[str, list[dict[str, Any]], list[ParsedLedgerRow]]:
    title, sheets = await list_workbook_sheets(client, token=token)
    if not sheets:
        raise ContractLedgerValidationError("飞书表格中没有可用工作表")
    described: list[dict[str, Any]] = []
    parsed_rows: list[ParsedLedgerRow] = []
    recognized = 0
    for sheet in sheets:
        sheet_id = str(sheet["sheet_id"])
        sheet_name = str(sheet["title"])
        end_column = column_letter(int(sheet["column_count"] or 20))
        if preview_only:
            grid = await read_sheet_range(
                client,
                token=token,
                sheet_id=sheet_id,
                cell_range=f"A1:{end_column}{HEADER_SCAN_ROWS}",
            )
            has_header = sheet_has_ledger_header(grid)
            row_count = 0
        else:
            logger.info(
                "Contract ledger reading sheet %s (%s rows)",
                sheet_name,
                sheet["row_count"],
            )
            grid = await read_sheet_rows(
                client,
                token=token,
                sheet_id=sheet_id,
                row_count=int(sheet["row_count"]),
                column_count=int(sheet["column_count"]),
            )
            rows = parse_ledger_grid(
                sheet_id=sheet_id,
                sheet_name=sheet_name,
                grid=grid,
            )
            has_header = bool(rows) or sheet_has_ledger_header(grid)
            row_count = len(rows)
            parsed_rows.extend(rows)
        if has_header:
            recognized += 1
        described.append(
            {
                "sheet_id": sheet_id,
                "sheet_name": sheet_name,
                "recognized": has_header,
                "row_count": row_count,
            }
        )
    if recognized == 0:
        raise ContractLedgerValidationError(
            "没有识别到合同台账表头，请确认表格包含签订日期和合同名称"
        )
    return title or token, described, parsed_rows


async def probe_contract_ledger(
    db: AsyncSession,
    source_url: str,
) -> LedgerProbe:
    token = parse_sheet_token(source_url)
    app_id, app_secret = await _credentials(db)

    async def _read() -> tuple[str, list[dict[str, Any]], list[ParsedLedgerRow]]:
        return await _inspect_workbook(
            _client(app_id, app_secret),
            token=token,
            preview_only=True,
        )

    title, sheets, _rows = await _call_feishu(_read)
    return LedgerProbe(
        source_url=source_url.strip(),
        spreadsheet_token=token,
        spreadsheet_title=title[:255],
        sheets=sheets,
    )


async def save_contract_ledger_config(
    db: AsyncSession,
    source_url: str,
    *,
    user_id: UUID,
) -> ContractLedgerConfig:
    probe = await probe_contract_ledger(db, source_url)
    config = await get_contract_ledger_config(db)
    url_changed = config is not None and config.source_url != probe.source_url
    if config is None:
        config = ContractLedgerConfig(
            config_key=CONFIG_KEY,
            source_url=probe.source_url,
            spreadsheet_token=probe.spreadsheet_token,
            created_by=user_id,
        )
        db.add(config)
    config.source_url = probe.source_url
    config.spreadsheet_token = probe.spreadsheet_token
    config.spreadsheet_title = probe.spreadsheet_title
    config.sheets = probe.sheets
    config.last_test_status = "success"
    config.last_test_error = ""
    config.last_tested_at = datetime.now(UTC)
    config.updated_by = user_id
    if url_changed:
        config.sync_status = "not_synced"
        config.sync_error = ""
        config.sync_started_at = None
        config.last_synced_at = None
        config.synced_row_count = 0
        await db.execute(
            delete(ContractLedgerRow).where(ContractLedgerRow.config_id == config.id)
        )
    await db.flush()
    return config


def _sync_in_progress(config: ContractLedgerConfig) -> bool:
    if config.sync_status != "syncing" or config.sync_started_at is None:
        return False
    started = config.sync_started_at
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    return datetime.now(UTC) - started < SYNC_LEASE


async def claim_contract_ledger_sync(
    db: AsyncSession,
    *,
    user_id: UUID,
) -> ContractLedgerConfig:
    config = await get_contract_ledger_config(db, for_update=True)
    if config is None or not config.spreadsheet_token:
        raise ContractLedgerNotConfiguredError("合同台账尚未配置")
    if _sync_in_progress(config):
        raise ContractLedgerConflictError("合同台账正在同步，请稍后重试")
    config.sync_status = "syncing"
    config.sync_error = ""
    config.sync_started_at = datetime.now(UTC)
    config.updated_by = user_id
    await db.flush()
    return config


async def run_contract_ledger_sync(
    db: AsyncSession,
    *,
    config_id: UUID,
    user_id: UUID,
) -> ContractLedgerConfig:
    config = await db.get(ContractLedgerConfig, config_id)
    if config is None or config.is_deleted:
        raise ContractLedgerNotConfiguredError("合同台账尚未配置")

    try:
        app_id, app_secret = await _credentials(db)

        async def _read() -> tuple[str, list[dict[str, Any]], list[ParsedLedgerRow]]:
            return await _inspect_workbook(
                _client(app_id, app_secret),
                token=config.spreadsheet_token,
                preview_only=False,
            )

        title, sheets, parsed_rows = await _call_feishu(_read)
    except ContractLedgerError as exc:
        config.sync_status = "error"
        config.sync_error = exc.public_message[:500]
        config.updated_by = user_id
        await db.flush()
        raise
    await db.execute(
        delete(ContractLedgerRow).where(ContractLedgerRow.config_id == config.id)
    )
    db.add_all(
        [
            ContractLedgerRow(
                config_id=config.id,
                sheet_id=row.sheet_id,
                sheet_name=row.sheet_name,
                source_row=row.source_row,
                serial_no=row.serial_no,
                signed_on=row.signed_on,
                signed_on_text=row.signed_on_text,
                year=row.year,
                month=row.month,
                contract_name=row.contract_name,
                counterparty=row.counterparty,
                contract_number=row.contract_number,
                total_amount=row.total_amount,
                amount_excluding_tax=row.amount_excluding_tax,
                taxpayer_id=row.taxpayer_id,
                signer=row.signer,
                remark=row.remark,
                tax_rate=row.tax_rate,
                created_by=user_id,
            )
            for row in parsed_rows
        ]
    )
    config.spreadsheet_title = title[:255]
    config.sheets = sheets
    config.sync_status = "success"
    config.sync_error = ""
    config.last_synced_at = datetime.now(UTC)
    config.synced_row_count = len(parsed_rows)
    config.updated_by = user_id
    await db.flush()
    return config


async def list_contract_ledger(
    db: AsyncSession,
    *,
    year: int | None,
    month: int | None,
    signer: str | None,
    contract_name: str | None,
    counterparty: str | None,
    all_years: bool,
    page: int,
    page_size: int,
) -> tuple[list[ContractLedgerRow], int, dict[str, Any]]:
    config = await get_contract_ledger_config(db)
    if config is None:
        return [], 0, _empty_meta()
    base = (
        ContractLedgerRow.config_id == config.id,
        ContractLedgerRow.is_deleted.is_(False),
        or_(
            ContractLedgerRow.year.is_(None),
            ContractLedgerRow.year.not_in(HIDDEN_LEDGER_YEARS),
        ),
    )
    years = [
        int(value)
        for value in (
            await db.scalars(
                select(ContractLedgerRow.year)
                .where(*base, ContractLedgerRow.year.is_not(None))
                .distinct()
                .order_by(desc(ContractLedgerRow.year))
            )
        ).all()
        if value is not None
    ]
    selected_year = year
    if not all_years and selected_year is None and years:
        selected_year = years[0]
    scoped = list(base)
    if selected_year is not None and not all_years:
        scoped.append(ContractLedgerRow.year == selected_year)
    months = [
        int(value)
        for value in (
            await db.scalars(
                select(ContractLedgerRow.month)
                .where(*scoped, ContractLedgerRow.month.is_not(None))
                .distinct()
                .order_by(ContractLedgerRow.month)
            )
        ).all()
        if value is not None
    ]
    signers = [
        value
        for value in (
            await db.scalars(
                select(ContractLedgerRow.signer)
                .where(*scoped, ContractLedgerRow.signer != "")
                .distinct()
                .order_by(ContractLedgerRow.signer)
            )
        ).all()
        if value
    ]
    filters = list(scoped)
    if month is not None:
        filters.append(ContractLedgerRow.month == month)
    signer_text = (signer or "").strip()
    if signer_text:
        filters.append(ContractLedgerRow.signer == signer_text[:64])
    name_text = (contract_name or "").strip()
    if name_text:
        filters.append(
            ContractLedgerRow.contract_name.ilike(
                _like_pattern(name_text),
                escape="\\",
            )
        )
    party_text = (counterparty or "").strip()
    if party_text:
        filters.append(
            ContractLedgerRow.counterparty.ilike(
                _like_pattern(party_text),
                escape="\\",
            )
        )
    total = int(
        await db.scalar(select(func.count(ContractLedgerRow.id)).where(*filters)) or 0
    )
    rows = list(
        (
            await db.scalars(
                select(ContractLedgerRow)
                .where(*filters)
                .order_by(
                    nullslast(ContractLedgerRow.signed_on.desc()),
                    ContractLedgerRow.sheet_name,
                    ContractLedgerRow.source_row,
                )
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        ).all()
    )
    return (
        rows,
        total,
        {
            "configured": True,
            "selected_year": None if all_years else selected_year,
            "all_years": all_years,
            "years": years,
            "months": months,
            "signers": signers,
            "spreadsheet_title": config.spreadsheet_title,
            "synced_at": (
                config.last_synced_at.isoformat() if config.last_synced_at else None
            ),
            "synced_row_count": config.synced_row_count,
            "sync_status": config.sync_status,
        },
    )


def _sheet_year(text: str) -> int:
    year = int(text)
    if year < 100:
        year += 2000
    return year


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _sheet_span(name: str) -> tuple[date, date, int] | None:
    """从子表名解析覆盖的日期范围。第三项越大，范围越窄。"""
    title = name.strip()
    ranged = re.fullmatch(r"(\d{2,4})年(\d{1,2})月-(\d{2,4})年(\d{1,2})月", title)
    if ranged:
        start = date(_sheet_year(ranged.group(1)), int(ranged.group(2)), 1)
        end = _month_end(_sheet_year(ranged.group(3)), int(ranged.group(4)))
        return start, end, 1
    same_year = re.fullmatch(r"(\d{2,4})年(\d{1,2})-(\d{1,2})月", title)
    if same_year:
        year = _sheet_year(same_year.group(1))
        start = date(year, int(same_year.group(2)), 1)
        end = _month_end(year, int(same_year.group(3)))
        return start, end, 2
    one_month = re.fullmatch(r"(\d{2,4})年(\d{1,2})月", title)
    if one_month:
        year = _sheet_year(one_month.group(1))
        month = int(one_month.group(2))
        return date(year, month, 1), _month_end(year, month), 3
    ongoing = re.fullmatch(r"(\d{2,4})年至今", title)
    if ongoing:
        year = _sheet_year(ongoing.group(1))
        return date(year, 1, 1), date(9999, 12, 31), 0
    return None


def choose_ledger_write_sheet(
    sheets: list[dict[str, Any]],
    signed_on: date | None = None,
) -> dict[str, Any] | None:
    """按签订日期选择子表。未给日期时写入名称里带「至今」的表。"""
    candidates = [
        sheet
        for sheet in sheets
        if isinstance(sheet, dict) and str(sheet.get("sheet_id") or "").strip()
    ]
    recognized = [sheet for sheet in candidates if sheet.get("recognized") is not False]
    pool = recognized or candidates
    if not pool:
        return None
    if signed_on is None:
        for sheet in pool:
            name = str(sheet.get("sheet_name") or sheet.get("title") or "")
            if "至今" in name:
                return sheet
        return pool[0]
    best: dict[str, Any] | None = None
    best_score = -1
    for sheet in pool:
        name = str(sheet.get("sheet_name") or sheet.get("title") or "")
        span = _sheet_span(name)
        if span is None or not (span[0] <= signed_on <= span[1]):
            continue
        if span[2] > best_score:
            best = sheet
            best_score = span[2]
    return best if best is not None else choose_ledger_write_sheet(pool)


def _money_text(value: Decimal) -> str:
    quantized = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"￥{quantized:,.2f}"


def _put_cell(row: list[str], mapping: dict[str, int], field: str, value: str) -> None:
    index = mapping.get(field)
    if index is None:
        return
    if index >= len(row):
        row.extend([""] * (index + 1 - len(row)))
    row[index] = value


def build_ledger_append_values(
    grid: list[list[str]],
    *,
    signed_on: date,
    contract_name: str,
    counterparty: str,
    contract_number: str,
    total_amount: Decimal | None,
    amount_excluding_tax: Decimal | None,
    taxpayer_id: str,
    signer: str,
    remark: str,
    tax_rate: Decimal | None,
) -> list[str] | None:
    """按子表真实表头排一行。页面不显示的税号和税率仍写回表格。"""
    located = header_mapping(grid)
    if located is None:
        return None
    _, mapping = located
    width = max(mapping.values()) + 1
    sample = ""
    date_index = mapping.get("signed_on_text")
    for source in grid[1:6]:
        if (
            date_index is not None
            and date_index < len(source)
            and source[date_index].strip()
        ):
            sample = source[date_index]
            break
    if "." in sample and "/" not in sample:
        signed_text = signed_on.strftime("%Y.%m.%d")
    else:
        signed_text = signed_on.strftime("%Y/%m/%d")
    row = [""] * width
    _put_cell(row, mapping, "signed_on_text", signed_text)
    _put_cell(row, mapping, "contract_name", contract_name)
    _put_cell(row, mapping, "counterparty", counterparty)
    _put_cell(row, mapping, "contract_number", contract_number)
    _put_cell(
        row,
        mapping,
        "total_amount",
        _money_text(total_amount) if total_amount is not None else "",
    )
    _put_cell(
        row,
        mapping,
        "amount_excluding_tax",
        _money_text(amount_excluding_tax) if amount_excluding_tax is not None else "",
    )
    _put_cell(row, mapping, "taxpayer_id", taxpayer_id)
    _put_cell(row, mapping, "signer", signer)
    _put_cell(row, mapping, "remark", remark)
    if tax_rate is not None:
        rate = (tax_rate / Decimal("100")).quantize(Decimal("0.0000"))
        _put_cell(row, mapping, "tax_rate", f"{rate:.4f}")
    return row


def _line_amount(
    quantity: Decimal, unit_price: Decimal, amount: Decimal | None
) -> Decimal:
    if amount is not None:
        return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return (quantity * unit_price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _sheet_row_count(sheets: list[dict[str, Any]], sheet_id: str) -> int:
    for sheet in sheets:
        if not isinstance(sheet, dict):
            continue
        if str(sheet.get("sheet_id") or "") != sheet_id:
            continue
        try:
            return int(sheet.get("row_count") or 0)
        except (TypeError, ValueError):
            return 0
    return 0


def _row_has_content(row: list[str]) -> bool:
    return any(str(cell).strip() for cell in row[:8])


async def _last_content_row(
    client: FeishuClient,
    *,
    token: str,
    sheet_id: str,
    row_count: int,
    hint: int,
) -> int:
    """从已知数据附近往后找，停在最后一行有内容的位置。"""
    limit = max(row_count, hint + 30, 2)
    pos = max(2, hint - 20)
    last = 1
    while pos <= limit:
        end = min(limit, pos + 149)

        async def _read(start: int = pos, stop: int = end) -> list[list[str]]:
            return await read_sheet_range(
                client,
                token=token,
                sheet_id=sheet_id,
                cell_range=f"A{start}:H{stop}",
            )

        grid = await _call_feishu(_read)
        found = 0
        for index, cells in enumerate(grid):
            if _row_has_content(cells):
                found = pos + index
        if found:
            last = found
        if found < end:
            break
        pos = end + 1
    return last


async def write_ledger_row_at_end(
    db: AsyncSession,
    client: FeishuClient,
    *,
    token: str,
    config_id: UUID,
    sheet_id: str,
    sheets: list[dict[str, Any]],
    values: list[str],
) -> int:
    """写到这张子表最后一行有内容的下一行，不在中间插行。"""
    hint = (
        await db.scalar(
            select(func.max(ContractLedgerRow.source_row)).where(
                ContractLedgerRow.config_id == config_id,
                ContractLedgerRow.sheet_id == sheet_id,
                ContractLedgerRow.is_deleted.is_(False),
                ContractLedgerRow.source_row > 1,
            )
        )
        or 1
    )
    last = await _last_content_row(
        client,
        token=token,
        sheet_id=sheet_id,
        row_count=_sheet_row_count(sheets, sheet_id),
        hint=int(hint),
    )
    target = last + 1
    end_column = column_letter(len(values))

    async def _put() -> dict[str, Any]:
        result = await client.request(
            "PUT",
            f"/sheets/v2/spreadsheets/{token}/values",
            json={
                "valueRange": {
                    "range": f"{sheet_id}!A{target}:{end_column}{target}",
                    "values": [values],
                }
            },
            timeout=30.0,
            retry=False,
        )
        return result if isinstance(result, dict) else {}

    await _call_feishu(_put)
    return target


async def _find_sheet_rows(
    client: FeishuClient,
    *,
    token: str,
    sheet_id: str,
    needle: str,
    row_count: int,
) -> list[int]:
    """按小段查找。整列范围飞书会直接拒绝。"""
    found: list[int] = []
    start = 1
    limit = max(row_count, 2)
    while start <= limit:
        end = min(limit, start + 119)
        cell_range = f"{sheet_id}!A{start}:H{end}"

        async def _find(target: str = cell_range) -> dict[str, Any]:
            result = await client.request(
                "POST",
                f"/sheets/v3/spreadsheets/{token}/sheets/{sheet_id}/find",
                json={
                    "find": needle,
                    "find_condition": {
                        "range": target,
                        "match_case": True,
                        "match_entire_cell": True,
                        "search_by_regex": False,
                        "include_formulas": False,
                    },
                },
                timeout=30.0,
                retry=False,
            )
            return result if isinstance(result, dict) else {}

        found.extend(sheet_rows_from_find(await _call_feishu(_find)))
        if len(set(found)) > 15:
            break
        start = end + 1
    return sorted(set(found))


async def append_generated_contract_to_ledger(
    db: AsyncSession,
    payload: Any,
) -> str:
    """把平台新生成的合同追加到飞书台账。未绑定时返回 skipped。"""
    config = await get_contract_ledger_config(db)
    if config is None or not config.spreadsheet_token:
        return "skipped"
    sheets = config.sheets if isinstance(config.sheets, list) else []
    target = choose_ledger_write_sheet(sheets, payload.contract_date)
    if target is None:
        raise ContractLedgerValidationError("合同台账没有可写入的子表")
    sheet_id = str(target["sheet_id"])
    sheet_name = str(target.get("sheet_name") or target.get("title") or "")
    app_id, app_secret = await _credentials(db)
    client = _client(app_id, app_secret)

    async def _preview() -> list[list[str]]:
        return await read_sheet_range(
            client,
            token=config.spreadsheet_token,
            sheet_id=sheet_id,
            cell_range=f"A1:{column_letter(20)}{HEADER_SCAN_ROWS}",
        )

    grid = await _call_feishu(_preview)
    total = sum(
        (
            _line_amount(item.quantity, item.unit_price, item.amount)
            for item in payload.items
        ),
        Decimal("0"),
    )
    tax_base = Decimal("1") + payload.tax_rate / Decimal("100")
    untaxed = (total / tax_base).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    values = build_ledger_append_values(
        grid,
        signed_on=payload.contract_date,
        contract_name=payload.title.strip(),
        counterparty=payload.seller.name.strip(),
        contract_number=payload.contract_number.strip(),
        total_amount=total,
        amount_excluding_tax=untaxed,
        taxpayer_id=payload.seller.tax_id.strip(),
        signer="",
        remark="",
        tax_rate=payload.tax_rate,
    )
    if values is None:
        raise ContractLedgerValidationError("合同台账表头无法识别，未写入飞书表格")
    written_row = await write_ledger_row_at_end(
        db,
        client,
        token=config.spreadsheet_token,
        config_id=config.id,
        sheet_id=sheet_id,
        sheets=sheets,
        values=values,
    )
    located = header_mapping(grid)
    signed_text = ""
    if located is not None:
        signed_text = values[located[1]["signed_on_text"]]
    signed_on = parse_signed_date(signed_text)
    db.add(
        ContractLedgerRow(
            config_id=config.id,
            sheet_id=sheet_id,
            sheet_name=_clip(sheet_name, "sheet_name"),
            source_row=written_row,
            serial_no="",
            signed_on=signed_on,
            signed_on_text=_clip(signed_text, "signed_on_text"),
            year=signed_on.year if signed_on else None,
            month=signed_on.month if signed_on else None,
            contract_name=_clip(payload.title.strip(), "contract_name"),
            counterparty=_clip(payload.seller.name.strip(), "counterparty"),
            contract_number=_clip(payload.contract_number.strip(), "contract_number"),
            total_amount=_clip(_money_text(total), "total_amount"),
            amount_excluding_tax=_clip(_money_text(untaxed), "amount_excluding_tax"),
            taxpayer_id=_clip(payload.seller.tax_id.strip(), "taxpayer_id"),
            signer="",
            remark="",
            tax_rate=_clip(f"{(payload.tax_rate / Decimal('100')):.4f}", "tax_rate"),
        )
    )
    config.synced_row_count = int(config.synced_row_count or 0) + 1
    await db.flush()
    return "written"


def _parse_optional_money(value: str) -> Decimal | None:
    text = (
        value.strip()
        .replace("￥", "")
        .replace("¥", "")
        .replace(",", "")
        .replace(" ", "")
    )
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise ContractLedgerValidationError("金额请填写数字") from exc


async def create_contract_ledger_entry(
    db: AsyncSession,
    *,
    signed_on: date,
    contract_name: str,
    counterparty: str,
    contract_number: str,
    total_amount: str,
    amount_excluding_tax: str,
    signer: str,
    remark: str,
    user_id: UUID,
) -> ContractLedgerRow:
    """在合同汇总页新建一行，并追加到飞书表格。"""
    config = await get_contract_ledger_config(db)
    if config is None or not config.spreadsheet_token:
        raise ContractLedgerNotConfiguredError(
            "合同台账尚未绑定，请先在采购设置中保存飞书表格链接"
        )
    sheets = config.sheets if isinstance(config.sheets, list) else []
    target = choose_ledger_write_sheet(sheets, signed_on)
    if target is None:
        raise ContractLedgerValidationError("合同台账没有可写入的子表")
    sheet_id = str(target["sheet_id"])
    sheet_name = str(target.get("sheet_name") or target.get("title") or "")
    app_id, app_secret = await _credentials(db)
    client = _client(app_id, app_secret)

    async def _preview() -> list[list[str]]:
        return await read_sheet_range(
            client,
            token=config.spreadsheet_token,
            sheet_id=sheet_id,
            cell_range=f"A1:{column_letter(20)}{HEADER_SCAN_ROWS}",
        )

    grid = await _call_feishu(_preview)
    total = _parse_optional_money(total_amount)
    untaxed = _parse_optional_money(amount_excluding_tax)
    values = build_ledger_append_values(
        grid,
        signed_on=signed_on,
        contract_name=contract_name.strip(),
        counterparty=counterparty.strip(),
        contract_number=contract_number.strip(),
        total_amount=total,
        amount_excluding_tax=untaxed,
        taxpayer_id="",
        signer=signer.strip(),
        remark=remark.strip(),
        tax_rate=None,
    )
    if values is None:
        raise ContractLedgerValidationError("合同台账表头无法识别，未写入飞书表格")
    written_row = await write_ledger_row_at_end(
        db,
        client,
        token=config.spreadsheet_token,
        config_id=config.id,
        sheet_id=sheet_id,
        sheets=sheets,
        values=values,
    )
    located = header_mapping(grid)
    signed_text = signed_on.strftime("%Y/%m/%d")
    if located is not None:
        signed_text = values[located[1]["signed_on_text"]]
    parsed_date = parse_signed_date(signed_text) or signed_on
    row = ContractLedgerRow(
        config_id=config.id,
        sheet_id=sheet_id,
        sheet_name=_clip(sheet_name, "sheet_name"),
        source_row=written_row,
        serial_no="",
        signed_on=parsed_date,
        signed_on_text=_clip(signed_text, "signed_on_text"),
        year=parsed_date.year,
        month=parsed_date.month,
        contract_name=_clip(contract_name.strip(), "contract_name"),
        counterparty=_clip(counterparty.strip(), "counterparty"),
        contract_number=_clip(contract_number.strip(), "contract_number"),
        total_amount=_clip(
            _money_text(total) if total is not None else "",
            "total_amount",
        ),
        amount_excluding_tax=_clip(
            _money_text(untaxed) if untaxed is not None else "",
            "amount_excluding_tax",
        ),
        taxpayer_id="",
        signer=_clip(signer.strip(), "signer"),
        remark=_clip(remark.strip(), "remark"),
        tax_rate="",
        created_by=user_id,
    )
    db.add(row)
    config.synced_row_count = int(config.synced_row_count or 0) + 1
    config.updated_by = user_id
    await db.flush()
    return row


async def _sheet_row_cells(
    client: FeishuClient,
    *,
    token: str,
    sheet_id: str,
    sheet_row: int,
) -> list[str]:
    end_column = column_letter(20)

    async def _read() -> list[list[str]]:
        return await read_sheet_range(
            client,
            token=token,
            sheet_id=sheet_id,
            cell_range=f"A{sheet_row}:{end_column}{sheet_row}",
        )

    grid = await _call_feishu(_read)
    return grid[0] if grid else []


async def delete_contract_ledger_entry(
    db: AsyncSession,
    *,
    row_id: UUID,
    user_id: UUID,
) -> tuple[ContractLedgerRow, str]:
    """删除一条合同。飞书里能唯一定位时先删表格，再从本地镜像去掉。"""
    config = await get_contract_ledger_config(db, for_update=True)
    if config is None or not config.spreadsheet_token:
        raise ContractLedgerNotConfiguredError(
            "合同台账尚未绑定，请先在采购设置中保存飞书表格链接"
        )
    if _sync_in_progress(config):
        raise ContractLedgerConflictError("合同台账正在同步，请稍后再删除")
    row = await db.get(ContractLedgerRow, row_id)
    if row is None or row.is_deleted or row.config_id != config.id:
        raise ContractLedgerNotConfiguredError("合同不存在或已删除")
    if not row.contract_number.strip() and not row.contract_name.strip():
        raise ContractLedgerValidationError("这条合同缺少合同号和名称，无法安全删除")

    app_id, app_secret = await _credentials(db)
    client = _client(app_id, app_secret)
    token = config.spreadsheet_token
    needle = row.contract_number.strip() or row.contract_name.strip()
    sheets = config.sheets if isinstance(config.sheets, list) else []

    async def _header() -> list[list[str]]:
        return await read_sheet_range(
            client,
            token=token,
            sheet_id=row.sheet_id,
            cell_range=f"A1:{column_letter(20)}{HEADER_SCAN_ROWS}",
        )

    header = await _call_feishu(_header)
    candidates: list[tuple[int, list[str]]] = []
    for sheet_row in (row.source_row - 1, row.source_row, row.source_row + 1):
        if sheet_row <= 1:
            continue
        if sheet_row <= len(header):
            candidates.append((sheet_row, header[sheet_row - 1]))
            continue
        candidates.append(
            (
                sheet_row,
                await _sheet_row_cells(
                    client,
                    token=token,
                    sheet_id=row.sheet_id,
                    sheet_row=sheet_row,
                ),
            )
        )

    def _match(items: list[tuple[int, list[str]]]) -> LedgerDeleteMatch:
        return match_ledger_delete_row(
            header,
            items,
            contract_number=row.contract_number,
            contract_name=row.contract_name,
            signed_on_text=row.signed_on_text,
            counterparty=row.counterparty,
            source_row=row.source_row,
        )

    matched = _match(candidates)
    if matched.sheet_row is None and not matched.ambiguous:
        found_rows = await _find_sheet_rows(
            client,
            token=token,
            sheet_id=row.sheet_id,
            needle=needle,
            row_count=_sheet_row_count(sheets, row.sheet_id),
        )
        if len(found_rows) > 15:
            raise ContractLedgerValidationError(
                "飞书表格里有多条相同合同，无法确定要删除哪一行"
            )
        known = {item[0] for item in candidates}
        for sheet_row in found_rows:
            if sheet_row in known or sheet_row <= 1:
                continue
            if sheet_row <= len(header):
                candidates.append((sheet_row, header[sheet_row - 1]))
                continue
            candidates.append(
                (
                    sheet_row,
                    await _sheet_row_cells(
                        client,
                        token=token,
                        sheet_id=row.sheet_id,
                        sheet_row=sheet_row,
                    ),
                )
            )
        matched = _match(candidates)
    if matched.ambiguous:
        raise ContractLedgerValidationError(
            "飞书表格里有多条相同合同，无法确定要删除哪一行"
        )
    message = "合同已从飞书台账删除"
    if matched.sheet_row is None:
        message = "飞书表格里已经没有这一行，已从页面移除"
    else:
        sheet_row = matched.sheet_row

        async def _remove() -> dict[str, Any]:
            result = await client.request(
                "DELETE",
                f"/sheets/v2/spreadsheets/{token}/dimension_range",
                json={
                    "dimension": {
                        "sheetId": row.sheet_id,
                        "majorDimension": "ROWS",
                        "startIndex": sheet_row,
                        "endIndex": sheet_row,
                    }
                },
                timeout=30.0,
                retry=False,
            )
            return result if isinstance(result, dict) else {}

        await _call_feishu(_remove)
        await db.execute(
            update(ContractLedgerRow)
            .where(
                ContractLedgerRow.config_id == config.id,
                ContractLedgerRow.sheet_id == row.sheet_id,
                ContractLedgerRow.is_deleted.is_(False),
                ContractLedgerRow.id != row.id,
                ContractLedgerRow.source_row > sheet_row,
            )
            .values(source_row=ContractLedgerRow.source_row - 1)
        )
    row.is_deleted = True
    row.updated_by = user_id
    config.synced_row_count = max(0, int(config.synced_row_count or 0) - 1)
    config.updated_by = user_id
    await db.flush()
    return row, message


def _empty_meta() -> dict[str, Any]:
    return {
        "configured": False,
        "selected_year": None,
        "all_years": False,
        "years": [],
        "months": [],
        "signers": [],
        "spreadsheet_title": "",
        "synced_at": None,
        "synced_row_count": 0,
        "sync_status": "not_synced",
    }
