"""October daily energy workbook, expressed in monthly grid coordinates.

Row 2 is the first day. Date-dependent changes follow the original day of
month, including earlier power rows. Only formula columns are included.
"""

from functools import lru_cache

from openpyxl.utils.cell import column_index_from_string, get_column_letter

from app.modules.energy.ledger_formula_links import LinkedFormula, Position, sheet_key
from app.modules.energy.ledger_report_headers import report_headers
from app.modules.energy.ledger_schemas import WorkbookReport
from app.modules.energy.ledger_source_policy import LEGACY_DAILY_USAGE_SHEET


def _deltas(source: str, columns: str, row: int, start: int) -> dict[str, str]:
    return {
        get_column_letter(index): f"{source}!{col}{row + 1}-{source}!{col}{row}"
        for index, col in enumerate(columns.split(), start)
    }


@lru_cache(maxsize=31)
def october_formulas(day: int) -> dict[str, dict[str, str]]:
    """Return Excel expressions by sheet and column. Never include example values."""
    r = day + 1
    water = _deltas(
        "饮用水码", "N B C D E F G H I J L M O P Q R S T U V W X Y Z AA", r, 3
    )
    water.update(
        B=f"C{r}+L{r}",
        AB="+".join(f"{col}{r}" for col in "DEFGIJKMNRSTUVWXYL"),
        AC=f"B{r}-AB{r}",
    )
    steam = _deltas(
        "蒸汽码",
        "AC AD B C D E F G H I J K L M N O P Q R S T U V W X Y AA AB AE AF AG AH",
        r,
        2,
    )
    for col in ("AF", "AG"):
        steam[col] = f"({steam[col]})*1000*3600/2756.4/1000"
    deducted = (
        "D E F G H I J K L M N R S T V W Z AB"
        if day == 11
        else "D E F H I J K L M N R S T V W Z AB G"
    )
    steam["AH"] = f"B{r}+C{r}" + "".join(f"-{col}{r}" for col in deducted.split())
    steam["AI"] = f"W{r}-X{r}" + (f"-Y{r}" if day >= 30 else "")
    chilled = _deltas("冰水码", "B C E F G H I J K L M N O P D", r, 4)
    chilled.update(
        B=f"F{r}+H{r}+J{r}+L{r}" + (f"+N{r}" if day < 28 else ""),
        C=f"D{r}+E{r}+P{r}+Q{r}",
    )
    air = _deltas("空气码", "B C D E", r, 3)
    air["B"] = f"C{r}+D{r}+E{r}+F{r}"
    circulating = _deltas("循环水码", "B C D E G H I J K", r, 3)
    circulating["B"] = "+".join(f"{col}{r}" for col in "CDEFGHIJ")

    # Several workshops reference the prior reading from different cutoffs,
    # and use a second day of lag on the 31st.
    def power(col: str, cutoff: int) -> str:
        return f"电量!{col}{r - int(day >= cutoff) - int(day == 31)}"

    return {
        LEGACY_DAILY_USAGE_SHEET: {
            "B": steam["B"],
            "C": steam["C"],
            "D": f"B{r}+C{r}",
            "E": f"C{r}/D{r}",
            "F": f"电量!B{r}",
            "G": f"饮用水量!B{r}",
            "H": f"空气量!B{r}",
            "I": f"冰水量!B{r}",
            "J": f"循环水量!B{r}",
        },
        "电量": {
            "B": f"AR{r}+AS{r}",
            "AO": f"SUM(C{r}:AM{r})",
            "AP": f"B{r}-AO{r}",
            "AQ": f"SUM(AO{r}:AP{r})",
        },
        "饮用水量": water,
        "蒸汽量": steam,
        "冰水量": chilled,
        "空气量": air,
        "循环水量": circulating,
        "101车间": {
            "B": f"饮用水量!R{r}",
            "C": f"电量!N{r - int(day >= 15)}",
            "D": f"蒸汽量!D{r}",
            "F": f"空气量!C{r}",
            "G": f"冰水量!N{r}",
            "H": f"循环水量!G{r}",
        },
        "102-1车间": {
            "B": f"饮用水量!S{r}",
            "C": power("O", 18),
            "D": f"蒸汽量!F{r}",
            "F": f"空气量!D{r}",
        },
        "103-1车间": {
            "B": f"饮用水量!D{r}",
            "C": power("Q", 18),
            "D": f"蒸汽量!R{r}",
            "E": f"空气量!E{r}",
            "G": f"冰水量!F{r}",
            "H": f"循环水量!C{r}",
        },
        "103-2车间": {
            "B": f"饮用水量!E{r}+饮用水量!F{r}",
            "C": power("R", 3),
            "D": f"蒸汽量!S{r}",
            "F": f"空气量!F{r}",
            "G": f"冰水量!H{r}",
            "H": f"循环水量!D{r}",
        },
        "201-1车间": {
            "B": f"饮用水量!V{r}",
            "C": power("W", 2),
            "D": f"蒸汽量!I{r}",
            "F": f"冰水量!L{r}-冰水量!R{r}" if day < 25 else f"冰水量!D{r}",
            "G": f"循环水量!H{r}",
        },
        "201-2车间": {
            "B": f"饮用水量!J{r}",
            "C": f"电量!X{r}"
            if day < 3
            else f"电量!X{r - 1}+电量!Y{r - 1}+电量!AC{r - 1}",
            "D": f"蒸汽量!J{r}",
            "F": f"冰水量!R{r}" if day < 12 else f"冰水量!E{r}",
            "G": f"循环水量!K{r}",
        },
        "203-1车间": {"B": f"饮用水量!G{r}", "C": power("AD", 2), "D": f"蒸汽量!T{r}"},
        "203-2车间": {
            "B": f"饮用水量!I{r}",
            "D": f"蒸汽量!V{r}",
            "F": f"循环水量!E{r}",
        },
        "203-3车间": {
            "B": f"电量!AD{r}" if day == 1 else power("V", 2) + "+" + power("AI", 2),
            "C": f"蒸汽量!X{r}",
        },
    }


def standard_layout(report: WorkbookReport) -> bool:
    headers = report_headers(report.dataset)
    if not headers or report.custom:
        return False
    if report.numbers_only:
        return report._source_headers == headers
    labels = {int(field.key): field.label for field in report.columns}
    return all(
        labels.get(j) == (label or f"{get_column_letter(j)}列")
        for j, label in enumerate(headers[1:], 2)
    )


# Historical exceptions only. These coordinates in the October 2026 source
# contain literal corrections instead of formulas. Never copy their values or
# suppress a formula in an empty cell or a subsequent month.
_OCTOBER_LITERALS = {
    LEGACY_DAILY_USAGE_SHEET: {("H", 27)},
    "饮用水量": {("E", 18), ("U", 23), ("X", 23), ("N", 27), ("J", 29), ("H", 30)},
    "蒸汽量": {("O", 12), ("W", 16), ("AF", 22)}
    | {("Y", d) for d in range(1, 32) if d != 26},
    "冰水量": {("J", 8)},
    "空气量": {("C", 27), ("D", 27)},
    "循环水量": {("C", 1), ("D", 28)},
    "101车间": {("G", 26), ("F", 27)},
}


def add_defaults(
    report: WorkbookReport, links: dict[Position, LinkedFormula]
) -> list[str]:
    # Formula-bearing imports retain their literal overrides. Only value-only
    # snapshots need to have their stored results replaced on read.
    name = sheet_key(report.dataset)
    if name not in october_formulas(1) or not standard_layout(report):
        return []
    formula_batches = {
        cell.provenance.get("source_batch_id")
        for row in report.rows
        for cell in row.cells.values()
        if cell.provenance.get("formula")
    }
    literals = (
        _OCTOBER_LITERALS.get(name, set())
        if (report.year, report.month) == (2026, 10)
        else set()
    )
    expressions = []
    for row in report.rows:
        day = row.date.day
        for col, body in october_formulas(day)[name].items():
            pos = f"{col}{day + 1}"
            if (name, pos) in links:
                continue
            key = str(column_index_from_string(col))
            cell = row.cells[key]
            if cell.value is not None and (col, day) in literals:
                continue
            if cell.provenance.get("formula") or cell.provenance.get("review"):
                continue
            if cell.status not in {"unconfigured", "source_blank"} and not (
                cell.provenance.get("source_kind") == "excel"
                and cell.provenance.get("source_batch_id") not in formula_batches
            ):
                continue
            formula = "=" + body
            links[name, pos] = LinkedFormula(formula, pos, formula, template=True)
            expressions.append(formula)
    return expressions
