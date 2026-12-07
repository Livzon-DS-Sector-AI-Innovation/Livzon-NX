"""Evaluate bounded source formulas and preserve their cell-level evidence."""

import ast
import operator
import re
from collections import Counter
from collections.abc import Iterable
from copy import copy
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, localcontext

from openpyxl.formula.translate import Translator
from openpyxl.utils.cell import column_index_from_string, get_column_letter
from pydantic import JsonValue

from app.modules.energy.ledger_calculations import Observation, counter_delta
from app.modules.energy.ledger_fields import (
    build_field_mappings,
    definition_key,
    definition_label,
    find_field,
    normalize_label,
)
from app.modules.energy.ledger_fields import (
    canonical_sheet as canonical_sheet,
)
from app.modules.energy.ledger_schemas import (
    MeterDefinition,
    RuleDefinition,
    UsageReview,
    WorkbookCell,
)
from app.modules.energy.ledger_source_policy import (
    DAILY_USAGE_SHEET,
    SOURCE_CATEGORIES,
    USAGE_SHEETS,
    WORKSHOP_SHEETS,
    temperature,
)

REFERENCE = re.compile(
    r"(?:(?P<sheet>'(?:[^']|'')+'|[\w.]+)!)?"
    r"\$?(?P<column>[A-Z]{1,3})\$?(?P<row>\d+)"
)
GRID_REFERENCE = re.compile(
    r"(?<![\w.])" + REFERENCE.pattern + r"(?![\w.(])", re.IGNORECASE
)
ADDRESS = re.compile(r"([A-Z]{1,3})([1-9]\d{0,3})")
MAX_CELLS = 100_000


def source_period(payload: dict[str, JsonValue]) -> tuple[int, int] | None:
    """Identify the report month, keeping adjacent dates as formula context."""
    explicit = payload.get("report_period")
    if isinstance(explicit, str) and re.fullmatch(r"\d{4}-\d{2}", explicit):
        year, month = (int(part) for part in explicit.split("-"))
        if 2000 <= year <= 2100 and 1 <= month <= 12:
            return year, month
    sheets = payload.get("sheets")
    counts: Counter[tuple[int, int]] = Counter()
    if isinstance(sheets, list):
        for sheet in sheets:
            rows = sheet.get("row_dates") if isinstance(sheet, dict) else None
            if not isinstance(rows, list):
                continue
            for item in rows:
                if isinstance(item, dict) and isinstance(item.get("date"), str):
                    day = date.fromisoformat(str(item["date"]))
                    counts[day.year, day.month] += 1
    return max(counts, key=lambda period: (counts[period], period)) if counts else None


@dataclass(frozen=True)
class SourceSheet:
    headers: list[str]
    grid: list[list[JsonValue]]
    dates: dict[date, int]


class SourceFormulaError(ValueError):
    def __init__(self, status: str) -> None:
        self.status = status
        super().__init__(status)


class SourceWorkbook:
    def __init__(
        self, sheets: dict[str, SourceSheet], period: tuple[int, int] | None = None
    ) -> None:
        self.sheets = sheets
        self.period = period
        self._cache: dict[tuple[str, str], WorkbookCell] = {}
        self._readings: dict[tuple[str, str], Observation] = {}
        self._values: dict[tuple[str, str], Decimal] = {}
        self._required_inputs: set[tuple[str, int]] = set()
        self._report_dates: dict[str, dict[int, date]] = {}
        self._optional_electricity: set[int] = set()
        self._entry_scope: tuple[date | None, date | None] = (None, None)
        self._reviews: dict[tuple[str, str], list[dict[str, JsonValue]]] = {}
        self.field_mappings: list[dict[str, JsonValue]] = []
        self._field_bindings: dict[
            tuple[str, str, int | None], dict[str, JsonValue] | None
        ] = {}

    @classmethod
    def from_payload(
        cls,
        payload: dict[str, JsonValue],
        *,
        period: tuple[int, int] | None = None,
    ) -> "SourceWorkbook":
        source = payload.get("sheets")
        if not isinstance(source, list) or len(source) > 21:
            raise ValueError("原表快照最多包含21张工作表")
        sheets: dict[str, SourceSheet] = {}
        count = 0
        for item in source:
            if not isinstance(item, dict) or "source_grid" not in item:
                continue
            name, grid, headers = (
                item.get("name"),
                item.get("source_grid"),
                item.get("headers"),
            )
            if (
                not isinstance(name, str)
                or not name
                or name in sheets
                or not isinstance(grid, list)
                or len(grid) > 5000
                or not isinstance(headers, list)
                or len(headers) > 200
            ):
                raise ValueError("原表快照结构无效或包含重复表名")
            rows: list[list[JsonValue]] = []
            for row in grid:
                if not isinstance(row, list) or len(row) > 200:
                    raise ValueError("原表快照每行最多200列")
                if any(
                    isinstance(value, (dict, list))
                    or isinstance(value, str)
                    and len(value) > 4096
                    for value in row
                ):
                    raise ValueError("原表单元格不是有效的标量")
                count += len(row)
                if count > MAX_CELLS:
                    raise ValueError("原表快照超过单次处理上限")
                rows.append(row)
            dates: dict[date, int] = {}
            ambiguous: set[date] = set()
            dated = item.get("row_dates", [])
            if not isinstance(dated, list):
                raise ValueError("原表缺少日期索引")
            for entry in dated:
                if not isinstance(entry, dict):
                    raise ValueError("原表日期索引无效")
                raw_day, row_index = entry.get("date"), entry.get("row")
                if (
                    not isinstance(raw_day, str)
                    or type(row_index) is not int
                    or not 1 <= row_index <= len(rows)
                ):
                    raise ValueError("原表日期索引超出范围")
                day = date.fromisoformat(raw_day)
                if day in dates or day in ambiguous:
                    if period is None or (day.year, day.month) == period:
                        raise ValueError("原表存在重复日期，不能任意选择日期行")
                    dates.pop(day, None)
                    ambiguous.add(day)
                    continue
                dates[day] = row_index
            sheets[name] = SourceSheet([str(x) for x in headers], rows, dates)
        workbook = cls(sheets, source_period(payload))
        workbook.field_mappings = build_field_mappings(payload)
        return workbook

    def enable_report_calculation(self, payload: dict[str, JsonValue]) -> bool:
        """Use the complete layout for workbook reporting."""
        daily = self.resolve_sheet(DAILY_USAGE_SHEET)
        if not set(
            (*SOURCE_CATEGORIES, *USAGE_SHEETS, *WORKSHOP_SHEETS, daily)
        ) <= self.sheets.keys() or not any(
            field["source_sheet"] == daily and field["kind"] == "calculated"
            for field in self.field_mappings
        ):
            return False
        self._report_dates = {
            name: {row: day for day, row in sheet.dates.items()}
            for name, sheet in self.sheets.items()
        }
        start, end = payload.get("start_date"), payload.get("end_date")
        self._entry_scope = (
            date.fromisoformat(start) if isinstance(start, str) else None,
            date.fromisoformat(end) if isinstance(end, str) else None,
        )
        electricity = self.sheets["电量"]
        self._optional_electricity = {
            column
            for column in range(2, len(electricity.headers) + 1)
            if any(
                field["source_sheet"] == "电量"
                and field["source_column"] == column
                and field["kind"] == "reading"
                for field in self.field_mappings
            )
            and not any(
                column <= len(electricity.grid[row - 1])
                and electricity.grid[row - 1][column - 1] not in (None, "")
                for day, row in electricity.dates.items()
                if self._in_report_month(day)
            )
        }
        self._cache.clear()
        self._values.clear()
        return True

    def _in_report_month(self, day: date) -> bool:
        return (day.year, day.month) == self.period

    def calculates_on(self, day: date) -> bool:
        start, end = self._entry_scope
        return bool(
            self._report_dates
            and self._in_report_month(day)
            and (start is None or day >= start)
            and (end is None or day <= end)
        )

    def report_cell(self, sheet: str, column: int, day: date) -> WorkbookCell | None:
        if not self.calculates_on(day) or (sheet, column) in self._required_inputs:
            return None
        cell = self.cell_on(sheet, column, day)
        if cell.status == "negative_usage":
            return cell.model_copy(update={"value": cell.calculated_value})
        if cell.status in {"pending_review", "reading_rollback"}:
            return cell.model_copy(update={"value": None})
        return cell

    def has_workshop_calculation(
        self, sheet: str, column: int, day: date, label: str
    ) -> bool:
        source = self.sheets.get(sheet)
        if (
            sheet not in WORKSHOP_SHEETS
            or not self.calculates_on(day)
            or source is None
            or day not in source.dates
            or not 2 <= column <= len(source.headers)
            or normalize_label(source.headers[column - 1]) != normalize_label(label)
        ):
            return False
        raw = self._raw(sheet, f"{get_column_letter(column)}{source.dates[day]}")
        if not isinstance(raw, str) or not raw.startswith("="):
            return False
        references = {str(ref["sheet"]).strip("'") for ref in REFERENCE.finditer(raw)}
        return (
            normalize_label(label) in {"电", "电量", "用电量"} and "电量" in references
        ) or (
            sheet in {"201-1车间", "201-2车间"}
            and temperature(label) == "7℃"
            and "冰水量" in references
        )

    def with_electricity_readings(
        self, readings: Iterable[tuple[int, date, Decimal, int, str]]
    ) -> "SourceWorkbook":
        """Use visible electricity readings without changing the archive."""
        source = self.sheets["电量"]
        workbook = copy(self)
        workbook._readings = self._readings.copy()
        workbook._cache = {}
        workbook._values = {}
        for column, day, value, version, label in readings:
            if (
                day in source.dates
                and 2 <= column <= len(source.headers)
                and normalize_label(source.headers[column - 1])
                == normalize_label(label)
                and ("电量", column) in self._required_inputs
                and value.is_finite()
                and abs(value) < Decimal("1e20")
            ):
                workbook.set_reading("电量", column, day, value, version=version)
        return workbook

    def _correct_workshop_chilled_formula(
        self, sheet: str, column: int, day: date, formula: str
    ) -> str:
        bad_column = {"201-1车间": "D", "201-2车间": "E"}.get(sheet)
        reference = REFERENCE.fullmatch(formula[1:].strip())
        target = self.sheets[sheet]
        chilled = self.sheets.get("冰水量")
        if (
            bad_column is None
            or reference is None
            or str(reference["sheet"]).strip("'") != "冰水量"
            or reference["column"] != bad_column
            or column > len(target.headers)
            or temperature(target.headers[column - 1]) != "7℃"
            or chilled is None
            or len(chilled.headers) < 18
        ):
            return formula
        old_label = chilled.headers[column_index_from_string(bad_column) - 1]
        r_label = normalize_label(chilled.headers[17])
        l_label = normalize_label(chilled.headers[11])
        if (
            temperature(old_label) != "-5℃"
            or temperature(r_label) != "7℃"
            or not r_label.startswith("201-2车间")
            or (
                sheet == "201-1车间"
                and (
                    temperature(l_label) != "7℃" or not l_label.startswith("新北江提炼")
                )
            )
        ):
            return formula
        row = chilled.dates.get(day)
        if row is None:
            raise SourceFormulaError("missing_dependency")
        if sheet == "201-1车间":
            return f"=冰水量!L{row}-冰水量!R{row}"
        return f"=冰水量!R{row}"

    def business_cell(
        self, definition: MeterDefinition | RuleDefinition, day: date
    ) -> WorkbookCell:
        field = self.field_for(definition)
        if field is None:
            return WorkbookCell(
                status="source_field_missing",
                provenance={
                    "business_key": definition_key(definition),
                    "business_name": definition_label(definition),
                    "source_sheet": self.resolve_sheet(definition.source_sheet),
                    "canonical_source_column": definition.source_column,
                },
            )
        column = field.get("source_column")
        if not isinstance(column, int):
            raise ValueError("原表字段映射缺少列号")
        cell = self.cell_on(str(field["source_sheet"]), column, day)
        cell.provenance.update(
            business_key=field["business_key"],
            business_sheet=field["business_sheet"],
            business_name=field["business_name"],
            source_column=column,
            canonical_source_column=definition.source_column,
        )
        return cell

    def field_for(
        self, definition: MeterDefinition | RuleDefinition
    ) -> dict[str, JsonValue] | None:
        key = definition.source_sheet, definition.name, definition.source_column
        if key not in self._field_bindings:
            self._field_bindings[key] = find_field(self.field_mappings, definition)
        return self._field_bindings[key]

    def reference_on(
        self, definition: MeterDefinition | RuleDefinition, day: date
    ) -> dict[str, JsonValue]:
        """Archive evidence only; never evaluate or apply a reported result."""
        field = self.field_for(definition)
        if field is None:
            return {}
        sheet = str(field["source_sheet"])
        source = self.sheets[sheet]
        row = source.dates.get(day)
        if row is None:
            return {}
        address = f"{get_column_letter(int(str(field['source_column'])))}{row}"
        raw = self._raw(sheet, address)
        return {
            "source_sheet": sheet,
            "source_cell": address,
            "date": day.isoformat(),
            "formula": raw if isinstance(raw, str) and raw.startswith("=") else None,
            "reported_value": str(raw)
            if raw is not None and not (isinstance(raw, str) and raw.startswith("="))
            else None,
            "business_key": field["business_key"],
            "business_name": field["business_name"],
            "source_column": field["source_column"],
        }

    def resolve_sheet(self, name: str) -> str:
        if name in self.sheets:
            return name
        return next(
            (
                item
                for item in self.sheets
                if canonical_sheet(item) == canonical_sheet(name)
            ),
            name,
        )

    def covers(self, year: int, month: int) -> bool:
        if self.period is not None:
            return self.period == (year, month)
        return any(
            day.year == year and day.month == month
            for sheet in self.sheets.values()
            for day in sheet.dates
        )

    def set_reading(
        self,
        sheet: str,
        column: int,
        day: date,
        value: Decimal,
        *,
        version: int,
        exception: dict[str, JsonValue] | None = None,
        fill_only: bool = False,
    ) -> None:
        sheet = self.resolve_sheet(sheet)
        source = self.sheets.get(sheet)
        if source is None:
            return
        if day not in source.dates:
            ordered = sorted(source.dates.items(), key=lambda item: item[1])
            if len(ordered) < 2 or day != ordered[-1][0] + timedelta(days=1):
                return
            (before_day, before_row), (last_day, last_row) = ordered[-2:]
            if last_day - before_day != timedelta(days=1) or last_row != before_row + 1:
                return
            row: list[JsonValue] = [day.isoformat()]
            template = source.grid[last_row - 1]
            for index, original in enumerate(template[1:], 2):
                row.append(
                    Translator(
                        original, origin=f"{get_column_letter(index)}{last_row}"
                    ).translate_formula(f"{get_column_letter(index)}{last_row + 1}")
                    if isinstance(original, str) and original.startswith("=")
                    else None
                )
            while len(source.grid) < last_row:
                source.grid.append([])
            if len(source.grid) > last_row:
                if any(value is not None for value in source.grid[last_row]):
                    raise ValueError("次日模板行存在未标注日期的数据，请先核对")
                source.grid[last_row] = row
            else:
                source.grid.append(row)
            source.dates[day] = last_row + 1
            if sheet in self._report_dates:
                self._report_dates[sheet][last_row + 1] = day
        address = f"{get_column_letter(column)}{source.dates[day]}"
        original = self._raw(sheet, address)
        if fill_only and original not in (None, ""):
            return
        if isinstance(original, str) and original.startswith("="):
            raise ValueError("原表公式列不能被人工读数覆盖")
        if not value.is_finite() or abs(value) >= Decimal("1e20"):
            raise ValueError("原始读数超出计量范围")
        self._readings[sheet, address] = Observation(value, version, exception or {})
        self._cache.clear()
        self._values.clear()

    def require_inputs(self, fields: set[tuple[str, int]]) -> None:
        self._required_inputs = fields
        self._cache.clear()
        self._values.clear()

    def cell_on(self, sheet: str, column: int, day: date) -> WorkbookCell:
        sheet = self.resolve_sheet(sheet)
        source = self.sheets.get(sheet)
        if source is None or day not in source.dates:
            return WorkbookCell(status="not_applicable")
        return self.result(sheet, f"{get_column_letter(column)}{source.dates[day]}")

    def set_reviews(self, reviews: list[UsageReview]) -> None:
        self._reviews.clear()
        for review in reviews:
            name = self.resolve_sheet(review.dataset)
            source = self.sheets.get(name)
            if source is None:
                continue
            for day, row in source.dates.items():
                evidence = review.evidence_on(day)
                if evidence:
                    key = name, f"{get_column_letter(review.column)}{row}"
                    self._reviews.setdefault(key, []).extend(evidence)
        self._cache.clear()
        self._values.clear()

    def _raw(self, sheet: str, address: str) -> JsonValue:
        source = self.sheets.get(sheet)
        if source is None:
            raise SourceFormulaError("source_missing_sheet")
        match = ADDRESS.fullmatch(address)
        if match is None:
            raise SourceFormulaError("source_formula_error")
        row, column = int(match[2]), column_index_from_string(match[1])
        if row > 5000 or column > 200:
            raise SourceFormulaError("source_formula_error")
        # A known worksheet's empty cells have Excel blank-reference semantics.
        if row > len(source.grid) or column > len(source.grid[row - 1]):
            return None
        return source.grid[row - 1][column - 1]

    @staticmethod
    def _number(value: JsonValue) -> Decimal:
        if isinstance(value, bool) or value is None:
            raise SourceFormulaError("source_non_numeric")
        try:
            result = Decimal(str(value).strip())
        except InvalidOperation as exc:
            raise SourceFormulaError("source_non_numeric") from exc
        if not result.is_finite() or abs(result) >= Decimal("1e20"):
            raise SourceFormulaError("out_of_range")
        return result

    def result(
        self, sheet: str, address: str, stack: tuple[tuple[str, str], ...] = ()
    ) -> WorkbookCell:
        key = sheet, address
        if key in stack or len(stack) >= 64:
            return WorkbookCell(status="source_formula_cycle")
        if key in self._cache:
            return self._cache[key].model_copy(deep=True)
        provenance: dict[str, JsonValue] = {
            "source_kind": "literal",
            "source_sheet": sheet,
            "source_cell": address,
        }
        parts = ADDRESS.fullmatch(address)
        column = column_index_from_string(parts[1]) if parts else 0
        day = self._report_dates.get(sheet, {}).get(int(parts[2])) if parts else None
        required = (sheet, column) in self._required_inputs
        try:
            raw = self._raw(sheet, address)
            if key in self._readings:
                reading = self._readings[key]
                value = reading.value
                provenance.update(source_kind="reading", version=reading.version)
                if reading.exception:
                    provenance["meter_event"] = reading.exception
            elif isinstance(raw, str) and raw.startswith("="):
                provenance.update(source_kind="formula", formula=raw)
                formula = (
                    self._correct_workshop_chilled_formula(sheet, column, day, raw)
                    if day is not None and sheet in {"201-1车间", "201-2车间"}
                    else raw
                )
                if formula != raw:
                    provenance.update(formula=formula, original_formula=raw)
                sources: list[JsonValue] = []
                provenance["sources"] = sources
                value = self._formula(sheet, formula, stack + (key,), sources, day)
            elif (
                raw is None
                or raw == ""
                or (required and day is not None and self._in_report_month(day))
            ):
                if required:
                    raise SourceFormulaError("missing_reading")
                raise SourceFormulaError("source_blank")
            else:
                value = self._number(raw)
                if day is not None and not required:
                    provenance["source_comparison"] = {
                        "reported_value": str(value),
                        "calculation_status": "unconfigured",
                        "difference": None,
                        "source": f"{sheet}!{address}",
                    }
                    provenance["reason"] = "原表手填用量需要核对读数和计算依据"
                    raise SourceFormulaError("pending_review")
            if not value.is_finite() or abs(value) >= Decimal("1e20"):
                raise SourceFormulaError("out_of_range")
            with localcontext() as context:
                context.prec = 60
                self._values[key] = value
                display_value = value.quantize(Decimal(".00000001"))
            negative_usage = False
            if day is not None and value < 0 and sheet != "电量":
                header = self.sheets[sheet].headers
                label = header[column - 1] if 0 < column <= len(header) else ""
                negative_usage = not any(
                    word in label for word in ("差值", "差额", "排空")
                )
            reviews: list[JsonValue] = list(self._reviews.get(key, []))
            dependencies = provenance.get("sources", [])
            if isinstance(dependencies, list):
                for source in dependencies:
                    pending = source.get("review") if isinstance(source, dict) else None
                    if isinstance(pending, list):
                        reviews.extend(item for item in pending if item not in reviews)
            if reviews:
                provenance["review"] = reviews
            cell = WorkbookCell(
                value=None if negative_usage else display_value,
                calculated_value=display_value,
                status="pending_review"
                if reviews
                else "negative_usage"
                if negative_usage
                else "complete",
                provenance=provenance,
            )
        except SourceFormulaError as exc:
            if required and exc.status == "source_non_numeric":
                provenance["reason"] = "必需填报字段不是有效数字"
                cell = WorkbookCell(status="pending_review", provenance=provenance)
            else:
                cell = WorkbookCell(status=exc.status, provenance=provenance)
        except (ArithmeticError, SyntaxError, RecursionError):
            cell = WorkbookCell(status="source_formula_error", provenance=provenance)
        self._cache[key] = cell
        return cell.model_copy(deep=True)

    def _formula(
        self,
        sheet: str,
        formula: str,
        stack: tuple[tuple[str, str], ...],
        evidence: list[JsonValue],
        day: date | None,
        *,
        grid: bool = False,
    ) -> Decimal:
        if len(formula) > 2048:
            raise SourceFormulaError("source_formula_error")
        references: dict[str, tuple[str, str]] = {}
        body = formula[1:]

        def replace(match: re.Match[str]) -> str:
            source = match["sheet"] or sheet
            if (
                not match["sheet"]
                and body[: match.start()].rstrip().endswith(":")
                and references
            ):
                source = references[f"cell_{len(references) - 1}"][0]
            if source.startswith("'"):
                source = source[1:-1].replace("''", "'")
            if grid:
                source = self.resolve_sheet(source)
            token = f"cell_{len(references)}"
            references[token] = source, match["column"].upper() + match["row"]
            return token

        expression = (GRID_REFERENCE if grid else REFERENCE).sub(replace, body)
        if grid:
            expression = re.sub(
                r"(?<![<>=!])=(?!=)",
                "==",
                expression.replace("<>", "!=").replace("^", "**"),
            ).strip()
        scalar_range = re.fullmatch(r"@?(cell_\d+):(cell_\d+)", expression.strip())
        if scalar_range:
            # Legacy scalar formulas use Excel's implicit intersection: take
            # the range cell on the formula's own row or column, never its sum.
            left, right = references[scalar_range[1]], references[scalar_range[2]]
            a, b = ADDRESS.fullmatch(left[1]), ADDRESS.fullmatch(right[1])
            current = ADDRESS.fullmatch(stack[-1][1]) if stack else None
            if left[0] != right[0] or a is None or b is None or current is None:
                raise SourceFormulaError("source_formula_error")
            if a.groups() == b.groups():
                address = left[1]
            elif a[1] == b[1] and int(a[2]) <= int(current[2]) <= int(b[2]):
                address = a[1] + current[2]
            elif a[2] == b[2] and (
                column_index_from_string(a[1])
                <= column_index_from_string(current[1])
                <= column_index_from_string(b[1])
            ):
                address = current[1] + a[2]
            else:
                raise SourceFormulaError("source_formula_error")
            references["cell_intersection"] = left[0], address
            expression = "cell_intersection"

        def expand(match: re.Match[str]) -> str:
            left, right = references[match[1]], references[match[2]]
            a, b = ADDRESS.fullmatch(left[1]), ADDRESS.fullmatch(right[1])
            if left[0] != right[0] or a is None or b is None:
                raise SourceFormulaError("source_formula_error")
            tokens: list[str] = []
            for row in range(int(a[2]), int(b[2]) + 1):
                for column in range(
                    column_index_from_string(a[1]), column_index_from_string(b[1]) + 1
                ):
                    if len(references) >= 1000:
                        raise SourceFormulaError("source_formula_error")
                    token = f"cell_{len(references)}"
                    references[token] = left[0], f"{get_column_letter(column)}{row}"
                    tokens.append(token)
            return ",".join(tokens)

        expression = re.sub(r"(cell_\d+):(cell_\d+)", expand, expression)
        tree = ast.parse(expression, mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 2000:
            raise SourceFormulaError("source_formula_error")

        def counter_ref(node: ast.AST) -> tuple[str, str] | None:
            if day is not None and isinstance(node, ast.Name):
                reference = references.get(node.id)
                if (
                    reference
                    and reference[0] in SOURCE_CATEGORIES
                    and reference[0] != "电量"
                ):
                    return reference
            return None

        def run(
            node: ast.AST, *, in_sum: bool = False, expected_day: date | None = None
        ) -> Decimal:
            if isinstance(node, ast.Expression):
                return run(node.body)
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                return self._number(str(node.value))
            if isinstance(node, ast.Name) and node.id in references:
                source, address = references[node.id]
                original = address
                if day is not None:
                    address = self._report_reference(
                        sheet, stack[-1][1], source, address, day, expected_day
                    )
                cell = self.result(source, address, stack)
                if not grid or len(evidence) < 20:
                    evidence.append(
                        {
                            "sheet": source,
                            "cell": address,
                            "value": str(cell.value)
                            if cell.value is not None
                            else None,
                            "status": cell.status,
                            "review": cell.provenance.get("review", []),
                            **(
                                {"original_cell": original}
                                if original != address
                                else {}
                            ),
                        }
                    )
                if grid and cell.edit_input and cell.edit_input.kind == "text":
                    if in_sum:
                        return Decimal(0)
                    raise SourceFormulaError("source_non_numeric")
                if day is not None and cell.status in {
                    "source_blank",
                    "missing_reading",
                }:
                    parts = ADDRESS.fullmatch(address)
                    if (
                        in_sum
                        and sheet == source == "电量"
                        and parts is not None
                        and column_index_from_string(parts[1])
                        in self._optional_electricity
                    ):
                        return Decimal(0)
                    raise SourceFormulaError("missing_dependency")
                if day is None and (
                    cell.status == "source_blank"
                    or (in_sum and cell.status == "source_non_numeric")
                ):
                    return Decimal(0)
                if cell.value is None:
                    raise SourceFormulaError(cell.status)
                # Excel keeps intermediate precision. Only presentation/storage
                # rounds to eight places, never a dependency feeding a formula.
                return self._values.get((source, address), cell.value)
            if isinstance(node, ast.UnaryOp) and isinstance(
                node.op, (ast.USub, ast.UAdd)
            ):
                value = run(node.operand)
                return -value if isinstance(node.op, ast.USub) else value
            if isinstance(node, ast.BinOp):
                first, second = counter_ref(node.left), counter_ref(node.right)
                if (
                    day is not None
                    and isinstance(node.op, ast.Sub)
                    and first
                    and second
                ):
                    if first[0] != second[0] or re.sub(r"\d+$", "", first[1]) != re.sub(
                        r"\d+$", "", second[1]
                    ):
                        raise SourceFormulaError("source_formula_error")
                    after = run(node.left, expected_day=day + timedelta(days=1))
                    before = run(node.right, expected_day=day)
                    observation = self._readings.get(first)
                    delta, status = counter_delta(
                        before, after, observation.exception if observation else {}
                    )
                    if delta is None:
                        raise SourceFormulaError(status)
                    return delta
                left, right = run(node.left), run(node.right)
                if isinstance(node.op, ast.Add):
                    return left + right
                if isinstance(node.op, ast.Sub):
                    return left - right
                if isinstance(node.op, ast.Mult):
                    return left * right
                if isinstance(node.op, ast.Div):
                    if not right:
                        raise SourceFormulaError("zero_denominator")
                    return left / right
                if grid and isinstance(node.op, ast.Pow) and abs(right) <= 100:
                    return left**right
            if grid and isinstance(node, ast.Compare) and len(node.ops) == 1:
                operation = {
                    ast.Eq: operator.eq,
                    ast.NotEq: operator.ne,
                    ast.Lt: operator.lt,
                    ast.LtE: operator.le,
                    ast.Gt: operator.gt,
                    ast.GtE: operator.ge,
                }.get(type(node.ops[0]))
                if operation is not None:
                    return Decimal(
                        int(operation(run(node.left), run(node.comparators[0])))
                    )
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and not node.keywords
            ):
                name = node.func.id.upper()
                if name == "SUM":
                    return sum((run(arg, in_sum=True) for arg in node.args), Decimal(0))
                if grid and name == "IF" and len(node.args) == 3:
                    return run(node.args[1] if run(node.args[0]) else node.args[2])
                if grid and name == "IFERROR" and len(node.args) == 2:
                    try:
                        return run(node.args[0])
                    except SourceFormulaError as exc:
                        if exc.status == "source_formula_cycle":
                            raise
                        return run(node.args[1])
                if grid and name in {"AVERAGE", "MIN", "MAX", "COUNT"}:
                    values = []
                    for arg in node.args:
                        if isinstance(arg, ast.Name) and arg.id in references:
                            source, address = references[arg.id]
                            cell = self.result(source, address, stack)
                            if cell.status in {
                                "source_blank",
                                "source_non_numeric",
                            } or (cell.edit_input and cell.edit_input.kind == "text"):
                                continue
                        values.append(run(arg))
                    if name == "COUNT":
                        return Decimal(len(values))
                    if name == "MIN":
                        return min(values, default=Decimal(0))
                    if name == "MAX":
                        return max(values, default=Decimal(0))
                    if not values:
                        raise SourceFormulaError("zero_denominator")
                    return sum(values, Decimal(0)) / len(values)
                if grid and name in {"ABS", "ROUND"}:
                    values = [run(arg) for arg in node.args]
                    if name == "ABS" and len(values) == 1:
                        return abs(values[0])
                    if (
                        name == "ROUND"
                        and len(values) == 2
                        and values[1] == int(values[1])
                        and abs(values[1]) <= 20
                    ):
                        return values[0].quantize(
                            Decimal(1).scaleb(-int(values[1])), rounding="ROUND_HALF_UP"
                        )
            raise SourceFormulaError("source_formula_error")

        with localcontext() as context:
            context.prec = 60
            return run(tree)

    def _report_reference(
        self,
        sheet: str,
        target: str,
        source: str,
        address: str,
        day: date,
        counter_day: date | None,
    ) -> str:
        parts = ADDRESS.fullmatch(address)
        if source not in self.sheets:
            raise SourceFormulaError("source_missing_sheet")
        if parts is None:
            raise SourceFormulaError("source_formula_error")
        is_counter = source in SOURCE_CATEGORIES and source != "电量"
        column = column_index_from_string(parts[1])
        if is_counter and (
            counter_day is None or (source, column) not in self._required_inputs
        ):
            raise SourceFormulaError("source_formula_error")
        referenced_day = self._report_dates[source].get(int(parts[2]))
        if (
            sheet in WORKSHOP_SHEETS
            and source in (*USAGE_SHEETS, "电量")
            and referenced_day is not None
            and referenced_day != day
        ):
            # Workshop allocations use the same business date as their inputs.
            row = self.sheets[source].dates.get(day)
            if row is None:
                raise SourceFormulaError("missing_dependency")
            address = f"{parts[1]}{row}"
        elif referenced_day != (counter_day or day):
            raise SourceFormulaError("source_date_conflict")
        if sheet in WORKSHOP_SHEETS and source == "冰水量":
            target_column = ADDRESS.fullmatch(target)
            target_index = (
                column_index_from_string(target_column[1]) - 1 if target_column else 0
            )
            target_headers = self.sheets[sheet].headers
            source_headers = self.sheets[source].headers
            if target_index < len(target_headers) and column <= len(source_headers):
                expected = temperature(target_headers[target_index])
                actual = temperature(source_headers[column - 1])
                if expected and actual and expected != actual:
                    raise SourceFormulaError("source_formula_error")
        return address
