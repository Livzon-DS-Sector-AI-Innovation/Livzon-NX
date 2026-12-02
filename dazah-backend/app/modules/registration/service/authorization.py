"""Registration business workflows live here."""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import re
import subprocess
import sys
import uuid
import zipfile
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache, partial
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic
from typing import TypedDict
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppException, NotFoundException
from app.modules.registration.models import (
    AuthorizationFdaEntry,
    AuthorizationLedgerMain,
    AuthorizationLedgerUpdate,
    AuthorizationLetter,
    SupplementaryReply,
)
from app.modules.registration.repository import (
    AuthorizationFdaRepository,
    AuthorizationLedgerRepository,
    AuthorizationLetterRepository,
    SupplementaryReplyRepository,
)
from app.modules.registration.schemas import (
    AuthorizationFdaEntryCreate,
    AuthorizationFdaEntryUpdate,
    AuthorizationFdaRecord,
    AuthorizationLedgerGroupedOverview,
    AuthorizationLedgerMainCreate,
    AuthorizationLedgerMainRead,
    AuthorizationLedgerMainUpdate,
    AuthorizationLedgerRecord,
    AuthorizationLedgerUpdateCreate,
    AuthorizationLedgerUpdateRead,
    AuthorizationLedgerUpdateUpdate,
    AuthorizationLetterCreate,
    AuthorizationLetterListItem,
    AuthorizationLetterResponse,
    AuthorizationMaterialListItem,
    AuthorizationMaterialSummary,
    AuthorizationOverview,
    AuthorizationProductDetail,
    ProductInfo,
    SupplementaryReplyListItem,
    SupplementaryReplyResponse,
)
from app.modules.registration.service import authorization_sources
from app.modules.registration.service.authorization_export import (
    AuthorizationExportArtifact,
    convert_authorization_doc_to_docx,
    render_fda_export,
    render_market_export,
)
from app.modules.registration.service.authorization_sources import (
    AuthorizationSource,
    AuthorizationSourceCategory,
    AuthorizationSourceFile,
    AuthorizationSourceScan,
    classify_authorization_source,
    inspect_authorization_source_file,
    scan_authorization_source_files,
)
from app.modules.registration.service.authorization_word import (
    AuthorizationWordFormat,
    AuthorizationWordTable,
    detect_authorization_word_format,
    read_authorization_docx,
    replace_authorization_docx_text,
)
from app.modules.registration.service.document_files import (
    DocumentDownload,
    DocumentFileReadError,
    DocumentFileSnapshot,
    copy_document_file,
    download_stored_document,
    stage_document_download,
    store_document_files,
)
from app.modules.registration.service.export_files import (
    cleanup_export_directory,
    render_temporary_export,
)

logger = logging.getLogger(__name__)

_WORD_READ_TIMEOUT_SECONDS = 120
_AUTHORIZATION_RETRY_DELAY_SECONDS = 30
_AUTHORIZATION_INDEX_CACHE_SIZE = 4

type _AuthorizationIndexKey = tuple[Path, AuthorizationSourceScan]


@dataclass(slots=True)
class _AuthorizationContentIndex:
    overview: AuthorizationOverview
    products: list[ProductInfo]
    details: dict[str, AuthorizationProductDetail]
    failed_categories: set[AuthorizationSourceCategory]


@dataclass(slots=True)
class _AuthorizationFileRecords:
    fda: list[AuthorizationFdaRecord] = field(default_factory=list)
    ledger: list[AuthorizationLedgerRecord] = field(default_factory=list)


@dataclass(slots=True)
class _AuthorizationIndexEntry:
    result: _AuthorizationContentIndex
    retry_at: float | None
    parsed_files: dict[AuthorizationSourceFile, _AuthorizationFileRecords]


_authorization_index_cache: OrderedDict[
    _AuthorizationIndexKey, _AuthorizationIndexEntry
] = OrderedDict()
_authorization_index_lock = Lock()


class _ProductState(TypedDict):
    is_fda: bool
    file_count: int
    fda_records: list[AuthorizationFdaRecord]
    ledger_records: list[AuthorizationLedgerRecord]
    markets: set[str]


# 固定原料药企业
API_COMPANY = "珠海保税区丽珠合成制药有限公司"
WORD_TABLE_CELL_SEPARATOR = "\n\x07"

# 品种登记号对照表
REGISTRATION_NUMBERS: dict[str, str] = {
    "阿魏酸钠": "Y20190001800",
    "艾普拉唑": "Y20190009784",
    "艾普拉唑钠": "Y20170001429",
    "奥美拉唑钠": "Y20190006673",
    "丙氨酰谷氨酰胺": "Y20190002584",
    "布南色林": "Y20210001289",
    "丹曲林钠": "Y20170001099",
    "丁苯酞": "Y20170001569",
    "厄贝沙坦": "Y20190001962",
    "更昔洛韦": "Y20190008005",
    "枸酸铋钾 (干品)": "Y20200001089",
    "枸橼酸铋钾 (湿品)": "Y20190003316",
    "枸橼酸铋雷尼替丁 (1:1)": "Y20190005110",
    "枸橼酸铋雷尼替丁 (1:1.1)": "Y20190001948",
    "桂利嗪": "Y20190007743",
    "酒石酸托特罗定": "Y20190001881",
    "卡维地洛": "Y20190001959",
    "磷酸川芎嗪": "Y20190007731",
    "硫酸钾": "Y20230000325",
    "硫酸头孢匹罗": "Y20190002699",
    "氯雷他定": "Y20190008122",
    "马来酸氟伏沙明": "Y20170001958",
    "马来酸茚达特罗": "Y20220000555",
    "舒巴坦钠": "Y20190001952",
    "他唑巴坦": "Y20190003875",
    "头孢地嗪钠": "Y20190001846",
    "头孢呋辛钠": "Y20190009596",
    "头孢曲松钠": "Y20190009444",
    "头孢他啶/碳酸钠": "Y20190006854",
    "头孢他啶": "Y20190007742",
    "无水碳酸钠": "Y20190006967",
    "盐酸哌罗匹隆 (新工艺)": "Y20220000720",
    "盐酸哌罗匹隆": "Y20190006883",
    "盐酸头孢吡肟": "Y20190001951",
    "盐酸伊托必利": "Y20190001876",
    "阿立哌唑": "Y20230000505",
    "盐酸鲁拉西酮": "Y20230001106",
    "棕榈酸帕利哌酮": "Y20240000016",
}


def _slugify_material_id(relative_path: str) -> str:
    return hashlib.md5(relative_path.encode("utf-8")).hexdigest()


def _powershell_quote(value: str) -> str:
    return value.replace("'", "''")


def _normalize_inline_text(value: str) -> str:
    sanitized = value.replace("\x07", " ")
    return re.sub(r"\s+", " ", sanitized).strip()


def _normalize_lines(value: str) -> list[str]:
    lines: list[str] = []
    for line in value.split("\n"):
        normalized = _normalize_inline_text(line)
        if normalized:
            lines.append(normalized)
    return lines


def _fit_row(row: list[str], size: int) -> list[str]:
    cleaned = [_normalize_inline_text(cell) for cell in row]
    if len(cleaned) >= size:
        head = cleaned[: size - 1]
        tail = " ".join(cell for cell in cleaned[size - 1 :] if cell)
        return head + [tail]
    return cleaned + [""] * (size - len(cleaned))


def _is_generic_trailing_note(value: str) -> bool:
    normalized = _normalize_inline_text(value)
    return normalized.startswith("注明：收回授权时")


def _merge_remark(base: str | None, extra: str) -> str:
    normalized_base = _normalize_inline_text(base or "")
    normalized_extra = _normalize_inline_text(extra)
    if not normalized_base or normalized_base in {"-", "—"}:
        return normalized_extra
    if not normalized_extra:
        return normalized_base
    return f"{normalized_base} {normalized_extra}".strip()


@lru_cache(maxsize=128)
def _read_word_content_cached(
    selected: DocumentFileSnapshot, suffix: str,
) -> AuthorizationWordTable:
    with TemporaryDirectory(prefix="registration-auth-read-") as directory:
        workspace = Path(directory)
        staging = workspace / "source"
        staging.mkdir()
        staged_file = staging / f"input{selected.path.suffix}"
        copy_document_file(selected, staged_file)
        if suffix == ".docx":
            return read_authorization_docx(staged_file)
        if suffix == ".doc" and sys.platform != "win32":
            converted = workspace / "document.docx"
            if not convert_authorization_doc_to_docx(staged_file, converted):
                raise RuntimeError("旧版授权 Word 文件转换失败")
            return read_authorization_docx(converted)
        return _read_legacy_word_content(staged_file)


def _read_legacy_word_content(file_path: Path) -> AuthorizationWordTable:
    quoted_path = _powershell_quote(str(file_path))
    script = (
        "$ErrorActionPreference = 'Stop'; "
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        "$word = $null; $doc = $null; "
        "try { "
        "$word = New-Object -ComObject Word.Application; "
        "$word.Visible = $false; "
        "$word.DisplayAlerts = 0; "
        f"$doc = $word.Documents.Open('{quoted_path}', $false, $true); "
        "$text = $doc.Content.Text; "
        "Write-Output $text "
        "} finally { "
        "if ($null -ne $doc) { "
        "try { $doc.Close([ref]0) } catch {}; "
        "try { [System.Runtime.Interopservices.Marshal]::ReleaseComObject($doc)"
        " | Out-Null } catch {} "
        "}; "
        "if ($null -ne $word) { "
        "try { $word.Quit() } catch {}; "
        "try { [System.Runtime.Interopservices.Marshal]::ReleaseComObject($word)"
        " | Out-Null } catch {} "
        "} "
        "}"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=_WORD_READ_TIMEOUT_SECONDS,
    )
    if result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, "Word")
    return _legacy_authorization_table(result.stdout)


def _read_word_content(source_file: AuthorizationSourceFile) -> AuthorizationWordTable:
    # Aliases with the same format can share the result for the checked physical file.
    return _read_word_content_cached(
        source_file.snapshot, source_file.source_path.suffix.lower(),
    )


def _parse_word_table(raw_text: str) -> tuple[list[str], list[list[str]], list[str]]:
    normalized_text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    prefix_lines: list[str] = []
    rows: list[list[str]] = []
    trailing_lines: list[str] = []
    table_started = False

    for chunk in re.split(r"\n\x07\n+", normalized_text):
        if not chunk.strip():
            continue

        if WORD_TABLE_CELL_SEPARATOR not in chunk:
            lines = _normalize_lines(chunk)
            if not lines:
                continue
            if table_started:
                trailing_lines.extend(lines)
            else:
                prefix_lines.extend(lines)
            continue

        raw_cells = chunk.split(WORD_TABLE_CELL_SEPARATOR)
        first_cell_lines = _normalize_lines(raw_cells[0])
        cells: list[str] = []

        if not table_started:
            prefix_lines.extend(first_cell_lines[:-1])
            cells.append(first_cell_lines[-1] if first_cell_lines else "")
            table_started = True
        else:
            cells.append(_normalize_inline_text(raw_cells[0].replace("\n", " ")))

        for raw_cell in raw_cells[1:]:
            cells.append(_normalize_inline_text(raw_cell.replace("\n", " ")))

        while cells and not cells[-1]:
            cells.pop()

        if any(cells):
            rows.append(cells)

    return prefix_lines, rows, trailing_lines


def _legacy_authorization_table(raw_text: str) -> AuthorizationWordTable:
    _, rows, trailing_lines = _parse_word_table(raw_text)
    return AuthorizationWordTable(rows, trailing_lines, grid_aligned=False)


def _split_company_and_country(value: str) -> tuple[str | None, str | None]:
    normalized = _normalize_inline_text(value)
    if not normalized:
        return None, None
    if "/" in normalized:
        company_name, country = normalized.rsplit("/", 1)
        return _normalize_inline_text(company_name), _normalize_inline_text(country)
    return normalized, None


def _parse_fda_records(
    table: AuthorizationWordTable,
) -> tuple[list[AuthorizationFdaRecord], str | None]:
    rows = table.rows
    if not rows:
        return [], None

    records: list[AuthorizationFdaRecord] = []
    previous_company: str | None = None
    previous_address: str | None = None
    previous_reference: str | None = None
    has_number_column = bool(
        rows and rows[0] and rows[0][0].strip().lower() in {"no.", "no", "序号"}
    )

    for row in rows[1:]:
        normalized_row = [_normalize_inline_text(cell) for cell in row]
        if has_number_column and (table.grid_aligned or len(normalized_row) >= 7):
            cells = _fit_row(normalized_row[1:], 6)
        elif (
            not table.grid_aligned
            and len(normalized_row) == 4
            and not normalized_row[0]
        ):
            cells = [
                "",
                "",
                "",
                normalized_row[1],
                normalized_row[2],
                normalized_row[3],
            ]
        elif (
            not table.grid_aligned
            and len(normalized_row) == 5
            and not normalized_row[0]
        ):
            cells = [
                "",
                "",
                normalized_row[1],
                normalized_row[2],
                normalized_row[3],
                normalized_row[4],
            ]
        else:
            cells = _fit_row(normalized_row, 6)

        company_name = cells[0] or previous_company
        address = cells[1] or previous_address
        reference_number = cells[2] or previous_reference
        loa_date = cells[3] or None
        submission_date = cells[4] or None
        referenced_sections = cells[5] or None

        if not any(
            [
                company_name,
                address,
                reference_number,
                loa_date,
                submission_date,
                referenced_sections,
            ]
        ):
            continue

        if cells[0]:
            previous_company = cells[0]
        if cells[1]:
            previous_address = cells[1]
        if cells[2]:
            previous_reference = cells[2]

        records.append(
            AuthorizationFdaRecord(
                sequence=len(records) + 1,
                company_name=company_name or "",
                address=address,
                reference_number=reference_number,
                loa_date=loa_date,
                submission_date=submission_date,
                referenced_sections=referenced_sections,
            )
        )

    note_lines = [
        line for line in table.trailing_lines if not _is_generic_trailing_note(line)
    ]
    note = " ".join(note_lines) if note_lines else None
    return records, note


def _parse_ledger_records(
    table: AuthorizationWordTable,
) -> tuple[list[AuthorizationLedgerRecord], str | None]:
    rows = table.rows
    if not rows:
        return [], None

    records: list[AuthorizationLedgerRecord] = []
    for row in rows[1:]:
        normalized_row = [_normalize_inline_text(cell) for cell in row]
        present = [value for value in normalized_row if value]
        if not present:
            continue

        positioned_record = (
            table.grid_aligned
            and len(normalized_row) >= 7
            and normalized_row[1]
            and any(normalized_row[2:7])
        )
        if len(present) < 7 and not positioned_record:
            if records:
                note_text = " ".join(present)
                last_record = records[-1]
                last_record.remarks = _merge_remark(last_record.remarks, note_text)
            continue

        cells = _fit_row(normalized_row if table.grid_aligned else present, 9)
        if not any(cells):
            continue

        company_name, country = _split_company_and_country(cells[3])
        records.append(
            AuthorizationLedgerRecord(
                sequence=cells[0] or str(len(records) + 1),
                authorization_file_name=cells[1] or "",
                quality_standard=cells[2] or None,
                company_name=company_name,
                country=country,
                customer_code=cells[4] or None,
                purpose=cells[5] or None,
                authorization_date=cells[6] or None,
                handler=cells[7] or None,
                remarks=cells[8] or None,
            )
        )

    note_lines = [
        line for line in table.trailing_lines if not _is_generic_trailing_note(line)
    ]
    note = " ".join(note_lines) if note_lines else None
    return records, note


def _read_authorization_file_records(
    source_file: AuthorizationSourceFile, source: AuthorizationSource
) -> _AuthorizationFileRecords:
    table = _read_word_content(source_file)
    expects_table = source.category in {
        AuthorizationSourceCategory.FDA,
        AuthorizationSourceCategory.LEDGER,
    }
    if expects_table and table.grid_aligned and not table.rows:
        raise ValueError("授权名册或台账缺少记录表格")
    if source.category is AuthorizationSourceCategory.FDA:
        fda_records, _note = _parse_fda_records(table)
        return _AuthorizationFileRecords(fda=fda_records)

    ledger_records, note = _parse_ledger_records(table)
    if note and ledger_records:
        last_record = ledger_records[-1]
        last_record.remarks = _merge_remark(last_record.remarks, note)
    for record in ledger_records:
        record.market_name = source.market_name or "未分类"
    return _AuthorizationFileRecords(ledger=ledger_records)


def _build_authorization_content_index(
    source_root: Path,
    files: tuple[AuthorizationSourceFile, ...],
    parsed_files: dict[AuthorizationSourceFile, _AuthorizationFileRecords],
) -> _AuthorizationContentIndex:
    product_state: dict[str, _ProductState] = {}
    failed_categories: set[AuthorizationSourceCategory] = set()

    for source_file in files:
        source = classify_authorization_source(source_file.source_path, source_root)

        state = product_state.setdefault(
            source.product_name,
            _ProductState(
                is_fda=False,
                file_count=0,
                fda_records=[],
                ledger_records=[],
                markets=set(),
            ),
        )
        state["file_count"] += 1

        records = parsed_files.get(source_file)
        if records is None:
            try:
                records = _read_authorization_file_records(source_file, source)
            except Exception as exc:
                failed_categories.add(source.category)
                relative_path = source_file.source_path.relative_to(source_root)
                logger.warning(
                    "授权书文件解析失败 material_id=%s error_type=%s",
                    _slugify_material_id(relative_path.as_posix()),
                    type(exc).__name__,
                )
                continue
            parsed_files[source_file] = records

        if source.category is AuthorizationSourceCategory.FDA:
            state["is_fda"] = True
            state["fda_records"].extend(records.fda)
        else:
            state["ledger_records"].extend(records.ledger)
            state["markets"].add(source.market_name or "未分类")

    product_summaries: list[ProductInfo] = []
    product_details: dict[str, AuthorizationProductDetail] = {}
    total_markets = 0
    total_records = 0
    fda_products = 0
    total_fda_records = 0

    for product_name, state in product_state.items():
        file_count = state["file_count"]
        fda_record_items = list(state["fda_records"])
        ledger_records = list(state["ledger_records"])
        markets = set(state["markets"])
        is_fda = state["is_fda"]

        ledger_records.sort(
            key=lambda item: (
                item.market_name or "",
                item.country or "",
                item.company_name or "",
                item.sequence,
            )
        )

        market_count = len(markets)
        record_count = len(fda_record_items) + len(ledger_records)

        detail = AuthorizationProductDetail(
            product_name=product_name,
            is_fda=is_fda,
            material_count=file_count,
            market_count=market_count,
            record_count=record_count,
            fda_record_count=len(fda_record_items),
            fda_records=fda_record_items,
            ledger_records=ledger_records,
        )
        product_details[product_name] = detail

        product_summaries.append(
            ProductInfo(
                product_name=product_name,
                is_fda=is_fda,
                material_count=file_count,
                market_count=market_count,
                record_count=record_count,
                fda_record_count=len(fda_record_items),
            )
        )

        total_markets += market_count
        total_records += record_count
        total_fda_records += len(fda_record_items)
        if is_fda:
            fda_products += 1

    product_summaries.sort(
        key=lambda item: (0 if item.is_fda else 1, item.product_name)
    )

    overview = AuthorizationOverview(
        total_products=len(product_summaries),
        total_files=len(files),
        total_markets=total_markets,
        total_records=total_records,
        fda_products=fda_products,
        fda_records=total_fda_records,
        ledger_records=total_records - total_fda_records,
    )
    return _AuthorizationContentIndex(
        overview, product_summaries, product_details, failed_categories
    )


def _get_authorization_content_index() -> _AuthorizationContentIndex:
    # One process owns a single Word-backed source and serializes index rebuilds.
    with _authorization_index_lock:
        source_root = authorization_sources.get_authorization_source_dir().absolute()
        source_scan = scan_authorization_source_files(source_root)
        key = (source_root, source_scan)
        cached = _authorization_index_cache.get(key)
        if cached is not None and (
            cached.retry_at is None or monotonic() < cached.retry_at
        ):
            _authorization_index_cache.move_to_end(key)
            return cached.result

        parsed_files = cached.parsed_files.copy() if cached is not None else {}
        result = _build_authorization_content_index(
            source_root, source_scan.files, parsed_files
        )
        retry_at = None
        if result.failed_categories:
            retry_at = monotonic() + _AUTHORIZATION_RETRY_DELAY_SECONDS
        else:
            parsed_files.clear()
        result.failed_categories.update(source_scan.failed_categories)
        _authorization_index_cache[key] = _AuthorizationIndexEntry(
            result, retry_at, parsed_files
        )
        _authorization_index_cache.move_to_end(key)
        if len(_authorization_index_cache) > _AUTHORIZATION_INDEX_CACHE_SIZE:
            _authorization_index_cache.popitem(last=False)
        return result


def _scan_authorization_materials() -> tuple[
    list[AuthorizationMaterialListItem], AuthorizationMaterialSummary
]:
    source_root = authorization_sources.get_authorization_source_dir()
    materials: list[AuthorizationMaterialListItem] = []

    for source_file in scan_authorization_source_files(source_root).files:
        file_path = source_file.source_path
        relative_path = file_path.relative_to(source_root).as_posix()
        source = classify_authorization_source(file_path, source_root)

        materials.append(
            AuthorizationMaterialListItem(
                id=_slugify_material_id(relative_path),
                product_name=source.product_name,
                category=source.category,
                market_name=source.market_name,
                is_fda=source.category is AuthorizationSourceCategory.FDA,
                file_name=file_path.name,
                file_ext=file_path.suffix.lower(),
                relative_path=relative_path,
                size_bytes=source_file.snapshot.size_bytes,
                updated_at=datetime.fromtimestamp(
                    source_file.snapshot.modified_ns / 1_000_000_000
                ),
            )
        )

    materials.sort(
        key=lambda item: (
            item.product_name,
            0 if item.is_fda else 1,
            item.category,
            item.file_name,
        )
    )

    product_flags: dict[str, bool] = {}
    for item in materials:
        product_flags[item.product_name] = (
            product_flags.get(item.product_name, False) or item.is_fda
        )

    summary = AuthorizationMaterialSummary(
        total_products=len(product_flags),
        total_files=len(materials),
        fda_products=sum(1 for is_fda in product_flags.values() if is_fda),
        fda_files=sum(1 for item in materials if item.is_fda),
    )
    return materials, summary


def _get_upload_dir() -> Path:
    """获取上传/生成文件存储目录"""
    settings = get_settings()
    upload_dir_setting = getattr(settings, "UPLOAD_DIR", "uploads")
    base = Path(upload_dir_setting)
    return base / "authorization_letters"


def _prepare_material_download(file_key: str) -> DocumentDownload:
    source_root = authorization_sources.get_authorization_source_dir()
    try:
        resolved_root = source_root.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        raise NotFoundException("授权书文件") from exc
    source_file = inspect_authorization_source_file(
        source_root / file_key, resolved_root,
    )
    if source_file is None:
        raise NotFoundException("授权书文件")

    parent = _get_upload_dir()
    parent.mkdir(parents=True, exist_ok=True)
    try:
        return stage_document_download(
            source_file.snapshot, source_file.resolved_path.name, parent=parent,
        )
    except DocumentFileReadError as exc:
        raise AppException(
            status_code=503, message="授权书资料暂不可用，请稍后重试",
        ) from exc


def _authorization_download_filename(path: Path, filename: str) -> str:
    try:
        with path.open("rb") as source:
            word_format = detect_authorization_word_format(source)
    except (OSError, ValueError) as exc:
        logger.warning("Generated authorization letter format is unreadable")
        raise DocumentFileReadError(
            "Could not identify authorization letter format",
        ) from exc
    return filename.removesuffix(Path(filename).suffix) + word_format


def _render_authorization_letter(
    template_data: bytes,
    replacements: list[tuple[str, str]],
) -> tuple[bytes, AuthorizationWordFormat]:
    if any(
        not isinstance(old, str) or not old or not isinstance(new, str)
        for old, new in replacements
    ):
        raise ValueError("授权书替换规则必须包含非空原文本和字符串替换值")

    word_format = detect_authorization_word_format(io.BytesIO(template_data))
    if word_format is AuthorizationWordFormat.DOC:
        return _binary_replace(template_data, replacements), word_format
    output = replace_authorization_docx_text(template_data, dict(replacements))
    return output, word_format


def _binary_replace(
    template_data: bytes,
    replacements: list[tuple[str, str]],
) -> bytes:
    """对 .doc 模板执行二进制等长替换（旧方式）"""
    data = bytearray(template_data)

    for old_text, new_text in replacements:
        old_bytes = old_text.encode("utf-16le")
        new_bytes = new_text.encode("utf-16le")

        if len(old_bytes) != len(new_bytes):
            raise ValueError(
                f"长度不匹配：'{old_text}' ({len(old_text)}字，{len(old_bytes)}字节) ->"
                f" '{new_text}' ({len(new_text)}字，{len(new_bytes)}字节)"
            )

        pos = 0
        while True:
            pos = data.find(old_bytes, pos)
            if pos == -1:
                break
            data[pos : pos + len(old_bytes)] = new_bytes
            pos += 1

    return bytes(data)


class AuthorizationLetterService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = AuthorizationLetterRepository(session)
        self.fda_repo = AuthorizationFdaRepository(session)
        self.ledger_repo = AuthorizationLedgerRepository(session)

    def _to_response(self, obj: AuthorizationLetter) -> AuthorizationLetterResponse:
        return AuthorizationLetterResponse.model_validate(obj)

    def _to_list_item(self, obj: AuthorizationLetter) -> AuthorizationLetterListItem:
        return AuthorizationLetterListItem.model_validate(obj)

    @staticmethod
    def _to_fda_record(obj: AuthorizationFdaEntry) -> AuthorizationFdaRecord:
        return AuthorizationFdaRecord(
            id=obj.id,
            product_name=obj.product_name,
            sequence=obj.source_sequence or 0,
            company_name=obj.company_name,
            address=obj.address,
            reference_number=obj.reference_number,
            loa_date=obj.loa_date,
            submission_date=obj.submission_date,
            referenced_sections=obj.referenced_sections,
        )

    @staticmethod
    def _to_ledger_main_read(
        obj: AuthorizationLedgerMain,
    ) -> AuthorizationLedgerMainRead:
        return AuthorizationLedgerMainRead.model_validate(obj)

    @staticmethod
    def _to_ledger_update_read(
        obj: AuthorizationLedgerUpdate,
    ) -> AuthorizationLedgerUpdateRead:
        return AuthorizationLedgerUpdateRead.model_validate(obj)

    @staticmethod
    async def get_overview() -> AuthorizationOverview:
        index = await asyncio.to_thread(_get_authorization_content_index)
        return index.overview

    @staticmethod
    async def get_product_list() -> list[ProductInfo]:
        index = await asyncio.to_thread(_get_authorization_content_index)
        return index.products

    @staticmethod
    async def get_product_detail(product_name: str) -> AuthorizationProductDetail:
        index = await asyncio.to_thread(_get_authorization_content_index)
        detail = index.details.get(product_name)
        if not detail:
            raise NotFoundException("授权书产品", product_name)
        return detail

    async def ensure_fda_seeded(self) -> None:
        if await self.fda_repo.has_entry_history():
            return

        index = await asyncio.to_thread(_get_authorization_content_index)
        if AuthorizationSourceCategory.FDA in index.failed_categories:
            # A manual entry or another importer may have committed while we
            # were reading the source. Once initialized, the ledger owns reads.
            if not await self.fda_repo.has_entry_history():
                raise AppException(
                    status_code=503, message="FDA 授权来源暂不可用，请稍后重试"
                )
            return
        entries: list[AuthorizationFdaEntry] = []
        for product_name, detail in index.details.items():
            for record in detail.fda_records:
                entries.append(
                    AuthorizationFdaEntry(
                        product_name=product_name,
                        source_sequence=record.sequence,
                        company_name=record.company_name,
                        address=record.address,
                        reference_number=record.reference_number,
                        loa_date=record.loa_date,
                        submission_date=record.submission_date,
                        referenced_sections=record.referenced_sections,
                    )
                )

        if not entries:
            return

        await self.fda_repo.lock_seed()
        if await self.fda_repo.has_entry_history():
            return

        await self.fda_repo.create_entries(entries)
        await self.session.commit()

    async def list_fda_entries(
        self,
        *,
        product_name: str | None = None,
        keyword: str | None = None,
    ) -> list[AuthorizationFdaRecord]:
        await self.ensure_fda_seeded()
        entries = await self.fda_repo.list_entries(
            product_name=product_name, keyword=keyword
        )
        return [self._to_fda_record(entry) for entry in entries]

    async def create_fda_entry(
        self,
        payload: AuthorizationFdaEntryCreate,
    ) -> AuthorizationFdaRecord:
        # A manual first entry can establish the ledger while a source import
        # is parsing. Serialize those initial writes by the same table lock.
        if not await self.fda_repo.has_entry_history():
            await self.fda_repo.lock_seed()
        entry = AuthorizationFdaEntry(
            product_name=payload.product_name,
            source_sequence=payload.source_sequence,
            company_name=payload.company_name,
            address=payload.address,
            reference_number=payload.reference_number,
            loa_date=payload.loa_date,
            submission_date=payload.submission_date,
            referenced_sections=payload.referenced_sections,
        )
        created = await self.fda_repo.create_entry(entry)
        receipt = self._to_fda_record(created)
        await self.session.commit()
        return receipt

    async def update_fda_entry(
        self,
        entry_id: UUID,
        payload: AuthorizationFdaEntryUpdate,
    ) -> AuthorizationFdaRecord:
        entry = await self.fda_repo.get_by_id(entry_id)
        if not entry:
            raise NotFoundException("FDA授权记录", str(entry_id))

        update_data = payload.model_dump(exclude_unset=True)
        updated = await self.fda_repo.update_entry(entry, update_data)
        receipt = self._to_fda_record(updated)
        await self.session.commit()
        return receipt

    async def delete_fda_entry(self, entry_id: UUID) -> None:
        entry = await self.fda_repo.get_by_id(entry_id)
        if not entry:
            raise NotFoundException("FDA授权记录", str(entry_id))
        await self.fda_repo.soft_delete(entry)
        await self.session.commit()

    async def list_grouped_ledger_mains(
        self,
        *,
        product_name: str | None = None,
        market_name: str | None = None,
        status: str | None = None,
        keyword: str | None = None,
    ) -> tuple[list[AuthorizationLedgerMainRead], AuthorizationLedgerGroupedOverview]:
        mains = await self.ledger_repo.list_main_entries(
            product_name=product_name,
            market_name=market_name,
            status=status,
            keyword=keyword,
        )
        records = [self._to_ledger_main_read(main) for main in mains]
        update_count = sum(len(record.updates) for record in records)
        overview = AuthorizationLedgerGroupedOverview(
            total_main_records=len(records),
            total_update_records=update_count,
            total_products=len(
                {record.product_name for record in records if record.product_name}
            ),
            total_markets=len(
                {record.market_name for record in records if record.market_name}
            ),
            submitted_main_records=sum(
                1 for record in records if record.status == "已递交"
            ),
            pending_main_records=sum(
                1 for record in records if record.status == "未递交"
            ),
        )
        return records, overview

    async def create_ledger_main(
        self,
        payload: AuthorizationLedgerMainCreate,
    ) -> AuthorizationLedgerMainRead:
        main_entry = AuthorizationLedgerMain(
            product_name=payload.product_name,
            market_name=payload.market_name,
            source_sequence=payload.source_sequence,
            authorization_file_name=payload.authorization_file_name,
            quality_standard=payload.quality_standard,
            company_name=payload.company_name,
            country=payload.country,
            customer_code=payload.customer_code,
            purpose=payload.purpose,
            status=payload.status or "待确认",
        )
        created_main = await self.ledger_repo.create_main_entry(main_entry)

        initial_update = AuthorizationLedgerUpdate(
            ledger_main_id=created_main.id,
            sort_order=1,
            authorization_date=payload.initial_update.authorization_date,
            handler=payload.initial_update.handler,
            remarks=payload.initial_update.remarks,
        )
        await self.ledger_repo.create_update_entry(initial_update)

        # Read back our own insert while the main and its first child are
        # still in this transaction. A later delete cannot rewrite its receipt.
        persisted = await self.ledger_repo.get_main_by_id(created_main.id)
        if persisted is None:
            raise RuntimeError("Could not read back created authorization ledger main")
        receipt = self._to_ledger_main_read(persisted)
        await self.session.commit()
        return receipt

    async def create_ledger_update(
        self,
        main_id: UUID,
        payload: AuthorizationLedgerUpdateCreate,
    ) -> AuthorizationLedgerUpdateRead:
        main_entry = await self.ledger_repo.get_main_by_id(main_id, for_update=True)
        if not main_entry:
            raise NotFoundException("授权主记录", str(main_id))

        next_sort_order = await self.ledger_repo.get_next_update_sort_order(main_id)
        update_entry = AuthorizationLedgerUpdate(
            ledger_main_id=main_id,
            sort_order=next_sort_order,
            authorization_date=payload.authorization_date,
            handler=payload.handler,
            remarks=payload.remarks,
        )
        created = await self.ledger_repo.create_update_entry(update_entry)
        receipt = self._to_ledger_update_read(created)
        await self.session.commit()
        return receipt

    async def update_ledger_main(
        self,
        main_id: UUID,
        payload: AuthorizationLedgerMainUpdate,
    ) -> AuthorizationLedgerMainRead:
        main_entry = await self.ledger_repo.get_main_by_id(main_id, for_update=True)
        if not main_entry:
            raise NotFoundException("授权主记录", str(main_id))

        updated = await self.ledger_repo.update_main_entry(
            main_entry,
            payload.model_dump(exclude_unset=True),
        )
        receipt = self._to_ledger_main_read(updated)
        await self.session.commit()
        return receipt

    async def update_ledger_update(
        self,
        update_id: UUID,
        payload: AuthorizationLedgerUpdateUpdate,
    ) -> AuthorizationLedgerUpdateRead:
        update_entry = await self.ledger_repo.get_update_for_write(update_id)
        if not update_entry:
            raise NotFoundException("授权更新记录", str(update_id))

        updated = await self.ledger_repo.update_update_entry(
            update_entry,
            payload.model_dump(exclude_unset=True),
        )
        receipt = self._to_ledger_update_read(updated)
        await self.session.commit()
        return receipt

    async def delete_ledger_main(self, main_id: UUID) -> None:
        main_entry = await self.ledger_repo.get_main_by_id(main_id, for_update=True)
        if not main_entry:
            raise NotFoundException("授权主记录", str(main_id))
        await self.ledger_repo.soft_delete_main_entry(main_entry)
        await self.session.commit()

    async def delete_ledger_update(self, update_id: UUID) -> None:
        update_entry = await self.ledger_repo.get_update_for_write(update_id)
        if not update_entry:
            raise NotFoundException("授权更新记录", str(update_id))

        active_update_count = await self.ledger_repo.count_active_updates(
            update_entry.ledger_main_id
        )
        if active_update_count <= 1:
            raise AppException(message="主记录仅剩最后一条更新，请直接删除主记录")

        await self.ledger_repo.soft_delete_update_entry(update_entry)
        await self.session.commit()

    async def export_fda_entries(
        self,
        *,
        product_name: str | None = None,
        keyword: str | None = None,
    ) -> AuthorizationExportArtifact:
        records = await self.list_fda_entries(
            product_name=product_name, keyword=keyword
        )
        if not records:
            raise AppException(message="当前筛选结果为空，无法导出")

        matched_products = sorted(
            {
                (record.product_name or "").strip()
                for record in records
                if (record.product_name or "").strip()
            }
        )
        if len(matched_products) != 1:
            raise AppException(message="请先筛选到单一产品后再导出 FDA 授权")

        return await render_temporary_export(
            partial(
                render_fda_export, product_name=matched_products[0], records=records,
            ),
            lambda artifact: cleanup_export_directory(artifact.temp_dir),
        )

    async def export_ledger_entries(
        self,
        *,
        product_name: str | None = None,
        market_name: str | None = None,
        status: str | None = None,
        keyword: str | None = None,
    ) -> AuthorizationExportArtifact:
        records, _ = await self.list_grouped_ledger_mains(
            product_name=product_name,
            market_name=market_name,
            status=status,
            keyword=keyword,
        )
        if not records:
            raise AppException(message="当前筛选结果为空，无法导出")

        matched_products = sorted(
            {
                (record.product_name or "").strip()
                for record in records
                if (record.product_name or "").strip()
            }
        )
        matched_markets = sorted(
            {
                (record.market_name or "").strip()
                for record in records
                if (record.market_name or "").strip()
            }
        )
        if len(matched_products) != 1 or len(matched_markets) != 1:
            raise AppException(message="请先筛选到单一产品和单一市场后再导出市场授权")

        return await render_temporary_export(
            partial(
                render_market_export, product_name=matched_products[0],
                market_name=matched_markets[0], records=records,
            ),
            lambda artifact: cleanup_export_directory(artifact.temp_dir),
        )

    @staticmethod
    def get_registration_number(product_name: str) -> str | None:
        """根据品种名称获取登记号"""
        return REGISTRATION_NUMBERS.get(product_name)

    @staticmethod
    async def get_material_summary() -> AuthorizationMaterialSummary:
        """获取授权书资料汇总。"""
        _, summary = await asyncio.to_thread(_scan_authorization_materials)
        return summary

    @staticmethod
    async def list_materials(
        *,
        product_name: str | None = None,
        category: str | None = None,
        is_fda: bool | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[AuthorizationMaterialListItem], int, AuthorizationMaterialSummary]:
        """按目录扫描授权书资料并返回分页结果。"""
        materials, summary = await asyncio.to_thread(_scan_authorization_materials)

        filtered = materials
        if product_name:
            keyword = product_name.strip().lower()
            filtered = [
                item for item in filtered if keyword in item.product_name.lower()
            ]
        if category:
            filtered = [item for item in filtered if item.category == category]
        if is_fda is not None:
            filtered = [item for item in filtered if item.is_fda is is_fda]

        total = len(filtered)
        start = max(page - 1, 0) * page_size
        end = start + page_size
        return filtered[start:end], total, summary

    async def download_material(self, file_key: str) -> DocumentDownload:
        return await render_temporary_export(
            partial(_prepare_material_download, file_key),
            DocumentDownload.dispose,
        )

    async def generate_letter(
        self,
        data: AuthorizationLetterCreate,
        template_data: bytes,
        template_file_name: str,
        template_placeholders: dict[str, str] | None = None,
    ) -> AuthorizationLetterResponse:
        """
        生成授权书。

        Args:
            data: 生成请求数据
            template_data: 模板文件二进制内容
            template_file_name: 模板文件名
            template_placeholders: 模板中的占位符映射 {占位符文本：替换文本}
                                   如果不传，则自动根据表单数据生成替换规则
        """
        replacements: list[tuple[str, str]] = []

        if template_placeholders:
            for placeholder, value in template_placeholders.items():
                replacements.append((placeholder, value))

        try:
            output_data, word_format = _render_authorization_letter(
                template_data, replacements,
            )
        except (ValueError, zipfile.BadZipFile) as exc:
            raise AppException(
                status_code=422, message="无法使用该 Word 模板和替换规则生成授权书",
            ) from exc

        file_id = uuid.uuid4().hex[:12]
        output_file_name = (
            f"授权书-{data.product_name}-{data.preparation_unit}{word_format}"
        )
        upload_dir = _get_upload_dir()
        output_key = f"{file_id}{word_format}"
        template_key = f"{file_id}_template{word_format}"

        letter = AuthorizationLetter(
            api_company=API_COMPANY,
            product_name=data.product_name,
            registration_number=data.registration_number,
            preparation_unit=data.preparation_unit,
            preparation_name=data.preparation_name,
            administration_route=data.administration_route,
            template_file_key=template_key,
            template_file_name=template_file_name,
            output_file_key=output_key,
            output_file_name=output_file_name,
            remarks=data.remarks,
        )
        upload_dir.mkdir(parents=True, exist_ok=True)
        async with store_document_files(self.session) as write_file:
            write_file(upload_dir / output_key, output_data)
            write_file(upload_dir / template_key, template_data)
            created = await self.repo.create(letter)
            response = self._to_response(created)
        return response

    async def get_letter(self, letter_id: UUID) -> AuthorizationLetterResponse:
        """获取单条授权书记录"""
        letter = await self.repo.get_by_id(letter_id)
        if not letter:
            raise NotFoundException("授权书记录", str(letter_id))
        return self._to_response(letter)

    async def download_letter(self, letter_id: UUID) -> DocumentDownload:
        letter = await self.repo.get_by_id(letter_id)
        if not letter:
            raise NotFoundException("授权书记录", str(letter_id))
        return await download_stored_document(
            _get_upload_dir(), letter.output_file_key, letter.output_file_name,
            missing_resource="授权书文件",
            resolve_filename=_authorization_download_filename,
        )

    async def list_letters(
        self,
        *,
        product_name: str | None = None,
        preparation_unit: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[AuthorizationLetterListItem], int]:
        """查询授权书列表"""
        letters, total = await self.repo.list_letters(
            product_name=product_name,
            preparation_unit=preparation_unit,
            page=page,
            page_size=page_size,
        )
        return [self._to_list_item(letter) for letter in letters], total

    async def delete_letter(self, letter_id: UUID) -> None:
        """删除授权书记录（软删除）"""
        letter = await self.repo.get_by_id(letter_id)
        if not letter:
            raise NotFoundException("授权书记录", str(letter_id))
        await self.repo.soft_delete(letter)

def _get_reply_upload_dir() -> Path:
    """Return the private storage directory for supplementary replies."""

    settings = get_settings()
    base = Path(getattr(settings, "UPLOAD_DIR", "uploads"))
    return base / "supplementary_replies"


class SupplementaryReplyService:
    """Legacy supplementary-reply workflow kept behind current auth/routes."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = SupplementaryReplyRepository(session)

    def _to_response(self, obj: SupplementaryReply) -> SupplementaryReplyResponse:
        return SupplementaryReplyResponse.model_validate(obj)

    def _to_list_item(self, obj: SupplementaryReply) -> SupplementaryReplyListItem:
        return SupplementaryReplyListItem.model_validate(obj)

    async def generate_reply(
        self,
        notice_data: bytes,
        notice_file_name: str,
        template_data: bytes | None = None,
        template_file_name: str | None = None,
        drug_name_override: str | None = None,
        registration_number_override: str | None = None,
        acceptance_number_override: str | None = None,
        company_name_override: str | None = None,
        remarks: str | None = None,
    ) -> SupplementaryReplyResponse:
        from app.modules.registration.reply_generator import (
            generate_reply_document,
            parse_cde_notice,
        )

        parsed = await asyncio.to_thread(parse_cde_notice, notice_data)
        metadata = parsed["metadata"]
        questions = parsed["questions"]
        drug_info = {
            "drug_name": drug_name_override or metadata.get("drug_name", "未知药品"),
            "registration_number": registration_number_override
            or metadata.get("registration_number", ""),
            "acceptance_number": acceptance_number_override
            or metadata.get("acceptance_number", ""),
            "company_name": company_name_override
            or metadata.get("company_name", API_COMPANY),
            "doc_type": "补充资料",
            "application_type": "首次登记",
            "contact": "",
            "phone": "",
            "address": "",
            "zipcode": "",
            "related_no": "/",
            "email": "",
        }
        output_data = await asyncio.to_thread(
            generate_reply_document, drug_info, questions
        )

        file_id = uuid.uuid4().hex
        output_file_name = f"发补回复-{drug_info['drug_name']}.docx"
        upload_dir = _get_reply_upload_dir()
        notice_key = f"{file_id}_notice.pdf"
        output_key = f"{file_id}.docx"
        template_key = f"{file_id}_template.docx" if template_data else None
        reply = SupplementaryReply(
            drug_name=drug_info["drug_name"],
            registration_number=drug_info["registration_number"],
            acceptance_number=drug_info["acceptance_number"],
            company_name=drug_info["company_name"],
            notice_file_key=notice_key,
            notice_file_name=notice_file_name,
            template_file_key=template_key,
            template_file_name=template_file_name,
            output_file_key=output_key,
            output_file_name=output_file_name,
            question_count=len(questions),
            remarks=remarks,
        )
        upload_dir.mkdir(parents=True, exist_ok=True)
        async with store_document_files(self.session) as write_file:
            write_file(upload_dir / notice_key, notice_data)
            if template_data and template_key:
                write_file(upload_dir / template_key, template_data)
            write_file(upload_dir / output_key, output_data)
            created = await self.repo.create(reply)
            response = self._to_response(created)
        return response

    async def get_reply(self, reply_id: UUID) -> SupplementaryReplyResponse:
        reply = await self.repo.get_by_id(reply_id)
        if not reply:
            raise NotFoundException("发补回复记录", str(reply_id))
        return self._to_response(reply)

    async def list_replies(
        self,
        *,
        drug_name: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[SupplementaryReplyListItem], int]:
        replies, total = await self.repo.list_replies(
            drug_name=drug_name, page=page, page_size=page_size
        )
        return [self._to_list_item(reply) for reply in replies], total

    async def delete_reply(self, reply_id: UUID) -> None:
        reply = await self.repo.get_by_id(reply_id)
        if not reply:
            raise NotFoundException("发补回复记录", str(reply_id))
        await self.repo.soft_delete(reply)

    async def download_reply(self, reply_id: UUID) -> DocumentDownload:
        reply = await self.repo.get_by_id(reply_id)
        if not reply:
            raise NotFoundException("发补回复记录", str(reply_id))
        return await download_stored_document(
            _get_reply_upload_dir(), reply.output_file_key, reply.output_file_name,
            missing_resource="发补回复文件",
        )
