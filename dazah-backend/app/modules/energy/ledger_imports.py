"""Bounded XLSX preview; source literals are imported only after explicit mapping."""

import hashlib
import io
import re
import zipfile
from collections import Counter
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import openpyxl
from openpyxl.utils.datetime import WINDOWS_EPOCH, from_excel
from pydantic import JsonValue
from sqlalchemy import select

from app.core.exceptions import AppException
from app.modules.energy.ledger_fields import workbook_field_label
from app.modules.energy.ledger_models import (
    EnergyImportBatch,
    EnergyMeterPoint,
    EnergyReading,
)
from app.modules.energy.ledger_schemas import (
    DirectReadingValue,
    DirectReadingWrite,
    ImportConfirm,
    ImportResponse,
    MeterDefinition,
    NumberImportConfirm,
)
from app.modules.energy.ledger_service import EnergyLedgerService, affected_dates

if TYPE_CHECKING:
    from app.modules.energy.ledger_template import TemplateDraftResponse
from app.modules.energy.ledger_source_policy import (
    SOURCE_CATEGORIES as SOURCE_CATEGORIES,
)
from app.modules.energy.ledger_source_policy import (
    calculated_columns as calculated_columns,
)
from app.modules.energy.ledger_source_policy import (
    input_column_allowed as input_column_allowed,
)

IMPORT_POLICY_VERSION = 8


def validate_import_period(start: date | None, end: date | None) -> None:
    if start is not None and end is not None and end < start:
        raise AppException(422, "有效结束日期不能早于开始日期")


def in_import_period(day: date, start: date | None, end: date | None) -> bool:
    return (start is None or day >= start) and (end is None or day <= end)


def parse_source_date(
    value: object, year: int, epoch: datetime = WINDOWS_EPOCH
) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if re.match(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}", text):
            try:
                return datetime.fromisoformat(text).date()
            except ValueError:
                return None
        match = re.fullmatch(r"(?:(\d{4})[-/.年])?(\d{1,2})[-/.月](\d{1,2})日?", text)
        if match:
            try:
                return date(int(match[1] or year), int(match[2]), int(match[3]))
            except ValueError:
                return None
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 20000 <= value <= 100000
    ):
        converted = from_excel(value, epoch)
        return converted.date() if isinstance(converted, datetime) else None
    return None


def validate_xlsx_archive(content: bytes) -> None:
    if len(content) > 10 * 1024 * 1024:
        raise AppException(413, "Excel 文件不能超过 10 MiB")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if (
                sum(item.file_size for item in archive.infolist()) > 100 * 1024 * 1024
                or len(archive.infolist()) > 2000
            ):
                raise AppException(413, "Excel 解压内容超过允许上限")
    except zipfile.BadZipFile as exc:
        raise AppException(422, "文件不是有效的 XLSX 工作簿") from exc


def inspect_xlsx(
    content: bytes,
    year: int,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, JsonValue]:
    validate_import_period(start_date, end_date)
    if not 2000 <= year <= 2100:
        raise AppException(422, "导入年份须在 2000 至 2100 年之间")
    validate_xlsx_archive(content)
    try:
        workbook = openpyxl.load_workbook(
            io.BytesIO(content), read_only=True, data_only=False, keep_links=False
        )
    except (zipfile.BadZipFile, OSError, KeyError, ValueError) as exc:
        raise AppException(422, "文件不是有效的 XLSX 工作簿") from exc
    sheets: list[JsonValue] = []
    warnings: list[JsonValue] = []
    formulas: list[JsonValue] = []
    formula_count = 0
    source_cell_count = 0
    try:
        for sheet in workbook:
            sheet.reset_dimensions()
            source_grid: list[JsonValue] = []
            cells: list[JsonValue] = []
            headers: list[JsonValue] = []
            computed: set[int] = set()
            row_dates: list[JsonValue] = []
            for row_index, row in enumerate(sheet.iter_rows(), 1):
                if row_index > 5000 or len(row) > 200:
                    raise AppException(413, "每张工作表最多 5000 行、200 列")
                # Excel formatting often extends hundreds of otherwise empty
                # rows. Preserve cell coordinates without counting that padding.
                source_values: list[JsonValue] = [
                    cell.value.isoformat()
                    if isinstance(cell.value, (date, datetime))
                    else cell.value
                    if isinstance(cell.value, (str, int, float, bool))
                    or cell.value is None
                    else str(cell.value)
                    for cell in row
                ]
                while source_values and source_values[-1] is None:
                    source_values.pop()
                source_cell_count += len(source_values)
                if source_cell_count > 100000:
                    raise AppException(413, "原表快照最多保留100000个单元格")
                source_grid.append(source_values)
                if row_index == 1:
                    headers = [
                        workbook_field_label(str(cell.value or "")) for cell in row
                    ]
                    computed.update(calculated_columns(sheet.title, headers))
                if (
                    row_index == 2
                    and sheet.title in {"日总量", "日用量"}
                    and parse_source_date(row[0].value if row else None, year) is None
                ):
                    for index, cell in enumerate(row):
                        if cell.value is not None and index < len(headers):
                            headers[index] = workbook_field_label(str(cell.value))
                day = parse_source_date(row[0].value if row else None, year)
                formula_count += sum(cell.data_type == "f" for cell in row)
                if day:
                    row_dates.append({"row": row_index, "date": day.isoformat()})
                if day and not in_import_period(day, start_date, end_date):
                    computed.update(
                        cell.column
                        for cell in row
                        if cell.data_type == "f" and isinstance(cell.column, int)
                    )
                    continue
                for cell in row:
                    if cell.data_type == "f":
                        if isinstance(cell.column, int):
                            computed.add(cell.column)
                        if day and len(formulas) < 10000:
                            formulas.append(
                                {
                                    "sheet": sheet.title,
                                    "cell": cell.coordinate,
                                    "formula": str(cell.value),
                                    "date": day.isoformat() if day else None,
                                }
                            )
                    elif (
                        day
                        and cell.value is not None
                        and isinstance(cell.column, int)
                        and cell.column > 1
                    ):
                        try:
                            value = Decimal(str(cell.value).strip())
                        except InvalidOperation:
                            warnings.append(f"{sheet.title}!{cell.coordinate} 不是数值")
                            continue
                        if value.is_finite():
                            cells.append(
                                {
                                    "date": day.isoformat(),
                                    "column": cell.column,
                                    "value": str(value),
                                    "cell": cell.coordinate,
                                }
                            )
            while source_grid and not source_grid[-1]:
                source_grid.pop()
            seen_dates: dict[str, int] = {}
            for item in row_dates:
                if not isinstance(item, dict):
                    continue
                day_text = str(item["date"])
                if day_text in seen_dates:
                    warnings.append(
                        f"{sheet.title} 的 {day_text} 重复出现在第"
                        f"{seen_dates[day_text]}、{item['row']}行，须核对原表日期"
                    )
                seen_dates[day_text] = int(str(item["row"]))
            sheets.append(
                {
                    "name": sheet.title,
                    "category": SOURCE_CATEGORIES.get(sheet.title),
                    "headers": headers,
                    "cells": cells,
                    "row_dates": row_dates,
                    "source_grid": source_grid,
                    "calculated_columns": [column for column in sorted(computed)],
                    "input_columns": [
                        column
                        for column in range(2, len(headers) + 1)
                        if input_column_allowed(sheet.title, headers, column, computed)
                    ],
                }
            )
    finally:
        workbook.close()
    from app.modules.energy.ledger_source_workbook import SourceWorkbook, source_period

    period = source_period({"sheets": sheets})
    payload: dict[str, JsonValue] = {
        "year": year,
        "policy_version": IMPORT_POLICY_VERSION,
        "report_period": f"{period[0]:04}-{period[1]:02}" if period else None,
        "start_date": start_date.isoformat() if start_date else None,
        "end_date": end_date.isoformat() if end_date else None,
        "sheets": sheets,
        "formulas": formulas,
        "warnings": warnings,
        "notes": [
            "原表逐格保留日期引用、公式与手填值；21表按原公式计算，结果值不重复导入原始计量点。",
            "原始字段及固定公式从工作簿识别，请核对来源列与公式识别结果。",
            "大罐数量不属于导入或填报项目。",
            *(
                ["文件未保留公式；结果表仅作核对，不作为人工修正或原始读数导入。"]
                if not formulas
                else []
            ),
        ],
    }
    try:
        source = SourceWorkbook.from_payload(payload, period=period)
    except ValueError as exc:
        raise AppException(422, str(exc)) from exc
    errors: Counter[str] = Counter()
    for formula in formulas:
        if not isinstance(formula, dict):
            continue
        sheet_name, address = str(formula["sheet"]), str(formula["cell"])
        evaluated = source.result(sheet_name, address)
        if evaluated.status != "complete":
            errors[evaluated.status] += 1
            if sum(errors.values()) <= 30:
                warnings.append(
                    f"{sheet_name}!{address} 原公式需核对（{evaluated.status}）："
                    f"{formula['formula']}"
                )
    payload["formula_summary"] = {
        "total": len(formulas),
        "workbook_total": formula_count,
        "errors": dict(errors),
    }
    from app.modules.energy.ledger_fields import build_field_mappings

    payload["field_mapping_version"] = 1
    payload["field_mappings"] = list(build_field_mappings(payload))
    return payload


async def preview_import(
    service: EnergyLedgerService,
    content: bytes,
    year: int,
    start_date: date | None = None,
    end_date: date | None = None,
    *,
    numbers_only: bool = False,
) -> ImportResponse:
    from app.modules.energy.ledger_numbers import (
        NUMBER_IMPORT,
        NUMBER_IMPORT_VERSION,
        inspect_numbers,
    )

    validate_import_period(start_date, end_date)
    if numbers_only:
        await service.require_report_import()
    else:
        await service.require_manager()
    await service.repo.serialize_write()
    prefix = f"{IMPORT_POLICY_VERSION}:{year}:{start_date}:{end_date}:"
    if numbers_only:
        prefix = f"{NUMBER_IMPORT}:{NUMBER_IMPORT_VERSION}:{prefix}"
    digest = hashlib.sha256(prefix.encode() + content).hexdigest()
    existing = await service.db.scalar(
        select(EnergyImportBatch).where(EnergyImportBatch.content_hash == digest)
    )
    if existing:
        return ImportResponse(
            id=existing.id, status=existing.status, payload=existing.payload
        )
    from asyncio import to_thread

    inspect = inspect_numbers if numbers_only else inspect_xlsx
    payload = await to_thread(inspect, content, year, start_date, end_date)
    item = EnergyImportBatch(
        id=uuid4(),
        content_hash=digest,
        status="preview",
        payload=payload,
        created_at=datetime.now(UTC),
        created_by=service.actor_id,
    )
    service.db.add(item)
    await service.db.flush()
    return ImportResponse(id=item.id, status=item.status, payload=item.payload)


async def confirm_import(
    service: EnergyLedgerService,
    batch_id: UUID,
    payload: ImportConfirm | NumberImportConfirm,
) -> ImportResponse:
    from app.modules.energy.ledger_numbers import NUMBER_IMPORT, count_new_numbers

    if isinstance(payload, NumberImportConfirm):
        await service.require_report_import()
    else:
        await service.require_manager()
    await service.repo.serialize_write()
    batch = await service.repo.get(EnergyImportBatch, batch_id)
    if batch.payload.get("import_mode") == NUMBER_IMPORT:
        if not isinstance(payload, NumberImportConfirm):
            raise AppException(422, "请直接确认导入 Excel 数值")
        if batch.status != "imported":
            count = await count_new_numbers(service.db, batch)
            batch.status = "imported"
            batch.updated_by = service.actor_id
            batch.payload = {**batch.payload, "imported_count": count}
            service.revision(
                "import", batch, 1, {"imported_count": count}, payload.reason
            )
            await service.db.flush()
        return ImportResponse(id=batch.id, status=batch.status, payload=batch.payload)
    if not isinstance(payload, ImportConfirm):
        raise AppException(422, "请重新预览 Excel 数值")
    confirmation = hashlib.sha256(payload.model_dump_json().encode()).hexdigest()
    confirmations = batch.payload.get("confirmations", [])
    if isinstance(confirmations, list) and confirmation in confirmations:
        return ImportResponse(id=batch.id, status=batch.status, payload=batch.payload)
    keys = [(mapping.sheet, mapping.column) for mapping in payload.mappings]
    if len(set(keys)) != len(keys) or len(
        {mapping.point_id for mapping in payload.mappings}
    ) != len(keys):
        raise AppException(422, "来源列和目标计量点必须一一对应")
    sheets = batch.payload.get("sheets", [])
    if not isinstance(sheets, list):
        raise AppException(422, "导入预览已失效")
    start_value, end_value = (
        batch.payload.get("start_date"),
        batch.payload.get("end_date"),
    )
    start_date = (
        date.fromisoformat(start_value) if isinstance(start_value, str) else None
    )
    end_date = date.fromisoformat(end_value) if isinstance(end_value, str) else None
    validate_import_period(start_date, end_date)
    values: dict[tuple[str, date], list[DirectReadingValue]] = {}
    affected: set[date] = set()
    from app.modules.energy.ledger_source_workbook import source_period

    period = source_period(batch.payload)
    # Dates with formulas/literal results still need facts even when their
    # manual input cells are empty (common at the end of these monthly files).
    for sheet in sheets:
        if not isinstance(sheet, dict) or "source_grid" not in sheet:
            continue
        dated = sheet.get("row_dates", [])
        if not isinstance(dated, list):
            continue
        for entry in dated:
            if not isinstance(entry, dict) or not isinstance(entry.get("date"), str):
                continue
            day = date.fromisoformat(str(entry["date"]))
            if (day.year, day.month) == period and in_import_period(
                day, start_date, end_date
            ):
                affected.add(day)
    for mapping in payload.mappings:
        meter = await service.repo.get(EnergyMeterPoint, mapping.point_id)
        definition = MeterDefinition.model_validate(meter.definition)
        source = next(
            (
                sheet
                for sheet in sheets
                if isinstance(sheet, dict) and sheet.get("name") == mapping.sheet
            ),
            None,
        )
        if source is None or mapping.sheet not in SOURCE_CATEGORIES:
            raise AppException(422, "只能导入六类原始填写表，汇总表仅作核对")
        headers = source.get("headers")
        computed_values = source.get("calculated_columns", [])
        computed = (
            {column for column in computed_values if isinstance(column, int)}
            if isinstance(computed_values, list)
            else set()
        )
        if not isinstance(headers, list) or not input_column_allowed(
            mapping.sheet, headers, mapping.column, computed
        ):
            raise AppException(422, "所选列属于自动计算或待确认字段，不能导入原始读数")
        if SOURCE_CATEGORIES[mapping.sheet] != definition.category:
            raise AppException(422, "来源与计量点的能源类别不一致")
        expected_type = "direct" if mapping.sheet == "电量" else "counter"
        if definition.reading_type != expected_type:
            raise AppException(422, "五类表码须为累计读数，电量须为每日直接用量")
        from app.modules.energy.ledger_fields import (
            build_field_mappings,
            mapping_matches_column,
        )

        field_mappings = build_field_mappings(batch.payload)
        same_physical_field = (
            definition.source_sheet == mapping.sheet
            and definition.source_column == mapping.column
        )
        if not same_physical_field and not (
            mapping_matches_column(
                field_mappings, definition, mapping.sheet, mapping.column
            )
            if field_mappings
            else definition.source_sheet == mapping.sheet
            and definition.source_column == mapping.column
        ):
            raise AppException(422, "来源与计量点已确认的原表字段不一致")
        cells = source.get("cells", [])
        if not isinstance(cells, list):
            continue
        matched = 0
        for cell in cells:
            if not isinstance(cell, dict) or cell.get("column") != mapping.column:
                continue
            day = date.fromisoformat(str(cell["date"]))
            if not in_import_period(day, start_date, end_date):
                continue
            matched += 1
            affected.update(affected_dates(day, definition))
            value = Decimal(str(cell["value"]))
            if value < 0:
                raise AppException(422, "原始读数不能为负数")
            existing = await service.db.scalar(
                select(EnergyReading).where(
                    EnergyReading.point_id == meter.id,
                    EnergyReading.reading_date == day,
                )
            )
            if existing and existing.value is not None:
                if existing.value != value:
                    raise AppException(
                        409,
                        f"{definition.name} 在 {day} 已有不同数据，导入未写入任何记录",
                    )
                continue
            if existing:
                raise AppException(409, "来源日期已有填写草稿，请先处理草稿后重试导入")
            values.setdefault((mapping.sheet, day), []).append(
                DirectReadingValue(point_id=meter.id, value=value, version=0)
            )
        if not matched:
            raise AppException(422, "选定来源列没有可导入的原始数值")
    from app.modules.energy.ledger_entry import write_entries

    for (dataset, day), entries in values.items():
        await write_entries(
            service,
            DirectReadingWrite(
                dataset=dataset, reading_date=day, values=entries, reason=payload.reason
            ),
            source="import",
            recalculate=False,
        )
    batch.status = "imported"
    batch.payload = {
        **batch.payload,
        "imported_count": int(str(batch.payload.get("imported_count", 0)))
        + sum(len(entries) for entries in values.values()),
        "confirmations": [
            *(confirmations if isinstance(confirmations, list) else []),
            confirmation,
        ],
    }
    service.revision(
        "import",
        batch,
        1,
        {
            "mappings": [item.model_dump(mode="json") for item in payload.mappings],
            "imported_count": sum(len(entries) for entries in values.values()),
        },
        payload.reason,
    )
    await service.db.flush()
    # The selected source must already be imported when facts are rebuilt.
    # Recalculate once per date after all six input tables have been written.
    await service.rebuild(affected)
    return ImportResponse(id=batch.id, status=batch.status, payload=batch.payload)


async def prepare_import(
    service: EnergyLedgerService, batch_id: UUID
) -> "TemplateDraftResponse":
    from app.modules.energy.ledger_fields import build_field_mappings, definition_key
    from app.modules.energy.ledger_models import EnergyCalculationRule
    from app.modules.energy.ledger_schemas import RuleDefinition
    from app.modules.energy.ledger_template import extract_template

    await service.require_manager()
    await service.repo.serialize_write()
    batch = await service.repo.get(EnergyImportBatch, batch_id)
    if batch.payload.get("import_mode") == "numbers":
        raise AppException(422, "数值导入可直接确认")
    try:
        draft = extract_template(batch.payload)
    except ValueError as exc:
        raise AppException(422, "无法识别工作簿字段和公式") from exc
    points = await service.repo.all(EnergyMeterPoint)
    rules = await service.repo.all(EnergyCalculationRule)
    codes: dict[str, str] = {}
    source_bindings: dict[tuple[str, int | None], str] = {}
    for field in draft.meters:
        existing_meter = next(
            (
                item
                for item in points
                if definition_key(MeterDefinition.model_validate(item.definition))
                == definition_key(field)
            ),
            None,
        )
        if existing_meter is None:
            # Existing user-named meters retain their explicit source binding.
            existing_meter = next(
                (
                    item
                    for item in points
                    if item.definition.get("source_sheet") == field.source_sheet
                    and item.definition.get("source_column") == field.source_column
                ),
                None,
            )
        if existing_meter:
            codes["point:" + field.code] = "point:" + existing_meter.code
            source_bindings[field.source_sheet, field.source_column] = (
                "point:" + existing_meter.code
            )
            current = MeterDefinition.model_validate(existing_meter.definition)
            if field.precision > current.precision:
                existing_meter.version += 1
                existing_meter.definition = current.model_copy(
                    update={"precision": field.precision}
                ).model_dump(mode="json")
                service.revision(
                    "meter",
                    existing_meter,
                    existing_meter.version,
                    existing_meter.definition,
                    "保留原表读数精度",
                )
            continue
        field_values = field.model_dump()
        field_values.update(
            code=definition_key(field),
            enabled=True,
            active_from=date(2000, 1, 1),
            active_to=None,
        )
        new_meter = EnergyMeterPoint(
            id=uuid4(),
            code=str(field_values["code"]),
            version=1,
            definition=MeterDefinition.model_validate(field_values).model_dump(
                mode="json"
            ),
            created_by=service.actor_id,
        )
        service.db.add(new_meter)
        points.append(new_meter)
        service.revision("meter", new_meter, 1, new_meter.definition, "Excel 原始字段")
        codes["point:" + field.code] = "point:" + new_meter.code
        source_bindings[field.source_sheet, field.source_column] = (
            "point:" + new_meter.code
        )
    for formula in draft.rules:
        existing_rule = next(
            (
                item
                for item in rules
                if definition_key(RuleDefinition.model_validate(item.definition))
                == definition_key(formula)
            ),
            None,
        )
        if existing_rule:
            codes["rule:" + formula.code] = "rule:" + existing_rule.code
            source_bindings[formula.source_sheet, formula.source_column] = (
                "rule:" + existing_rule.code
            )
            continue
        formula_values = formula.model_dump()
        formula_values.update(
            code=definition_key(formula),
            enabled=True,
            active_from=date(2000, 1, 1),
            active_to=None,
        )
        formula_values["terms"] = [
            dict(term, metric_key=codes.get(term["metric_key"], term["metric_key"]))
            for term in formula_values["terms"]
        ]
        new_rule = EnergyCalculationRule(
            id=uuid4(),
            code=str(formula_values["code"]),
            version=1,
            definition=RuleDefinition.model_validate(formula_values).model_dump(
                mode="json"
            ),
            created_by=service.actor_id,
        )
        service.db.add(new_rule)
        rules.append(new_rule)
        service.revision("rule", new_rule, 1, new_rule.definition, "Excel 固定公式")
        codes["rule:" + formula.code] = "rule:" + new_rule.code
        source_bindings[formula.source_sheet, formula.source_column] = (
            "rule:" + new_rule.code
        )
    metric_keys: dict[str, str] = {}
    for point in points:
        metric_keys.setdefault(
            definition_key(MeterDefinition.model_validate(point.definition)),
            "point:" + point.code,
        )
    for rule in rules:
        metric_keys.setdefault(
            definition_key(RuleDefinition.model_validate(rule.definition)),
            "rule:" + rule.code,
        )
    batch.payload = {
        **batch.payload,
        "field_mapping_version": 1,
        "field_mappings": [
            {
                **mapping,
                "metric_key": source_bindings.get(
                    (str(mapping["source_sheet"]), int(str(mapping["source_column"]))),
                    metric_keys.get(str(mapping["business_key"])),
                ),
            }
            for mapping in build_field_mappings(batch.payload)
        ],
    }
    await service.db.flush()
    return draft
