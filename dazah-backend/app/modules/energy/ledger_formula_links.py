"""Bind imported Excel addresses to dated report cells without changing the archive."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from openpyxl.utils.cell import column_index_from_string, get_column_letter

from app.modules.energy.ledger_source_policy import canonical_sheet
from app.modules.energy.ledger_source_workbook import (
    ADDRESS,
    GRID_REFERENCE,
    SourceWorkbook,
)

if TYPE_CHECKING:
    from app.modules.energy.ledger_numbers import NumberMonth

Position = tuple[str, str]
RowDates = dict[str, dict[int, date]]


def sheet_key(name: str) -> str:
    return canonical_sheet(name).casefold()


def address(day: int, column: int) -> str:
    return f"{get_column_letter(column)}{day + 1}"


@dataclass
class LinkedFormula:
    original: str
    source_cell: str
    expression: str | None
    template: bool = False


class FormulaLinks:
    def __init__(self, period: date) -> None:
        self.period = period
        self.formulas: dict[Position, LinkedFormula] = {}
        self.dependents: dict[Position, set[Position]] = defaultdict(set)

    def in_month(self, day: date) -> bool:
        return day.year == self.period.year and day.month == self.period.month

    def add(
        self, rows: RowDates, name: str, day: date, original: str, formula: str
    ) -> None:
        parts = ADDRESS.fullmatch(original)
        if not parts or not self.in_month(day) or len(formula) > 2048:
            return
        target = name, f"{parts[1]}{day.day + 1}"
        if target in self.formulas:
            return
        # Imported rows can include prior-month readings and multi-line headings.
        # Translate each worksheet independently. Never guess a missing row.
        valid = True
        translated: list[str] = []
        end = 0
        previous: tuple[str, int, int] | None = None
        expanded = 0
        for match in GRID_REFERENCE.finditer(formula):
            gap = formula[end : match.start()]
            translated.append(gap)
            end = match.end()
            token = match["sheet"]
            source = sheet_key(token.strip("'").replace("''", "'")) if token else name
            ranged = gap.strip() == ":" and previous is not None
            if ranged and not token and previous:
                source = previous[0]
            if not match["column"].isascii() or len(match["row"]) > 4:
                valid = False
                previous = None
                continue
            row = int(match["row"])
            column = column_index_from_string(match["column"])
            start = previous if ranged and previous else (source, column, row)
            previous = (source, column, row)
            dates = rows.get(source, {})
            ref = dates.get(row)
            expanded += (row - start[2] + 1) * (column - start[1] + 1)
            if (
                not ref
                or not self.in_month(ref)
                or column > 200
                or start[0] != source
                or start[2] > row
                or start[1] > column
                or expanded > 1000
            ):
                valid = False
                continue
            translated.append(match[0][: -len(match["row"])] + str(ref.day + 1))
            for r in range(start[2], row + 1):
                d = dates.get(r)
                if not d or not self.in_month(d) or ref.day - d.day != row - r:
                    valid = False
                    continue
                for j in range(start[1], column + 1):
                    self.dependents[source, address(d.day, j)].add(target)
        translated.append(formula[end:])
        self.formulas[target] = LinkedFormula(
            formula, original, "".join(translated) if valid else None
        )

    def numbers(self, month: "NumberMonth") -> None:
        for batch_id, sheets in month.formula_sheets.items():
            rows: RowDates = {}
            for sheet in sheets:
                dates = rows[sheet_key(sheet.name)] = dict(sheet.excel_dates)
                for cell in sheet.cells:
                    if cell.cell and (parts := ADDRESS.fullmatch(cell.cell)):
                        dates[int(parts[2])] = cell.date
            for sheet in sheets:
                name = sheet_key(sheet.name)
                for cell in sheet.cells:
                    if (
                        cell.cell
                        and cell.formula
                        and month.values.get(
                            (canonical_sheet(sheet.name), cell.date, cell.column)
                        )
                        == (cell, batch_id)
                    ):
                        self.add(rows, name, cell.date, cell.cell, cell.formula)
                for pos, formula in sheet.deferred.items():
                    parts = ADDRESS.fullmatch(pos)
                    if (
                        parts
                        and (day := rows[name].get(int(parts[2])))
                        and (
                            canonical_sheet(sheet.name),
                            day,
                            column_index_from_string(parts[1]),
                        )
                        not in month.values
                    ):
                        self.add(rows, name, day, pos, formula)

    def archive(self, book: SourceWorkbook, month: "NumberMonth") -> None:
        rows = {
            sheet_key(n): {r: d for d, r in s.dates.items()}
            for n, s in book.sheets.items()
        }
        for name, sheet in book.sheets.items():
            if canonical_sheet(name) in month.sheets:
                continue
            for day, r in sheet.dates.items():
                if book.calculates_on(day):
                    for j, raw in enumerate(sheet.grid[r - 1][1:], 2):
                        if isinstance(raw, str) and raw.startswith("="):
                            self.add(
                                rows,
                                sheet_key(name),
                                day,
                                f"{get_column_letter(j)}{r}",
                                raw,
                            )

    def affected(self, changed: set[Position]) -> dict[Position, LinkedFormula]:
        pending = list(changed)
        result = {}
        while pending:
            for target in self.dependents.get(pending.pop(), ()):
                if target not in changed and target not in result:
                    result[target] = self.formulas[target]
                    pending.append(target)
        return result
