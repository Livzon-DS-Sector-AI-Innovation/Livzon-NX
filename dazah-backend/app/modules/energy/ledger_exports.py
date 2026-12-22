"""Export monthly dataset cells without conflating blank, zero or quality state."""

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import Cell
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font
from openpyxl.utils.cell import get_column_letter
from openpyxl.worksheet._write_only import WriteOnlyWorksheet

from app.modules.energy.ledger_fields import workbook_field_label
from app.modules.energy.ledger_schemas import WorkbookCell, WorkbookReport

STATUS_LABELS = {
    "complete": "完整",
    "adjusted": "已调整",
    "unconfigured": "待确认配置",
    "not_applicable": "不适用",
    "missing_reading": "待补数",
    "missing_dependency": "待补数",
    "reading_rollback": "读数回退",
    "configuration_conflict": "配置冲突",
    "abnormal_usage": "用量超出阈值",
    "abnormal_dependency": "",
    "zero_denominator": "不适用",
    "out_of_range": "超出计量范围",
    "invalid_meter_event": "换表记录无效",
    "pending_review": "待核对",
    "source_blank": "原表空白",
    "source_date_conflict": "引用日期需核对",
    "source_formula_error": "原表公式需核对",
    "source_formula_cycle": "原表循环引用",
    "source_missing_sheet": "原表缺少引用表",
    "source_non_numeric": "原表非数值",
    "negative_usage": "用量为负，需核对",
}


def export_value(cell: WorkbookCell) -> tuple[Decimal | None, str]:
    """An unaccepted source result must retain its review state in Excel too."""
    label = STATUS_LABELS.get(cell.status, cell.status)
    comparison = cell.provenance.get("source_comparison")
    if cell.status != "pending_review" or not isinstance(comparison, dict):
        return cell.value, label
    reported = comparison.get("reported_value")
    if not isinstance(reported, str):
        return cell.value, label
    try:
        number = Decimal(reported)
    except InvalidOperation:
        return cell.value, label
    if not number.is_finite() or abs(number) >= Decimal("1e20"):
        return cell.value, label
    reason = STATUS_LABELS.get(str(comparison.get("calculation_status")), "来源待核对")
    system = (
        str(cell.calculated_value)
        if cell.calculated_value is not None
        else f"无法重算（{reason}）"
        if reason
        else "无法重算"
    )
    difference = comparison.get("difference")
    return number, (
        f"{label}；系统计算值：{system}；差异（原表－系统）："
        f"{difference if difference is not None else '无法计算'}"
    )


def export_cell(sheet: WriteOnlyWorksheet, cell: WorkbookCell) -> Cell:
    if cell.edit_input and cell.edit_input.kind == "text":
        result = WriteOnlyCell(sheet, value=cell.edit_input.content)
        result.data_type = "s"
        return result
    value = cell.value
    result = WriteOnlyCell(
        sheet,
        value=float(value)
        if value is not None and len(value.normalize().as_tuple().digits) <= 15
        else str(value)
        if value is not None
        else None,
    )
    if cell.edit_input and cell.edit_input.kind == "formula":
        result.comment = Comment(cell.edit_input.content, "Dazah")
    return result


def build_workbook_export(reports: list[WorkbookReport]) -> bytes:
    workbook = Workbook(write_only=True)
    for report in reports:
        sheet = workbook.create_sheet(report.dataset)
        # Keep a blank monthly template reusable for coordinate-based imports.
        blank_template = bool(report.columns) and all(
            cell.status == "source_blank"
            for row in report.rows
            for cell in row.cells.values()
        )
        if report.numbers_only or report.custom or blank_template:
            sheet.freeze_panes = "B2"
            columns = {int(column.key): column.label for column in report.columns}
            positions = range(2, max(columns, default=1) + 1)
            source_headers = dict(enumerate(report._source_headers, 1))
            headings = [
                WriteOnlyCell(sheet, value=workbook_field_label(label))
                for label in [
                    "日期",
                    *(
                        columns.get(index, source_headers.get(index, ""))
                        if report.edit_version
                        else source_headers.get(index, columns.get(index, ""))
                        for index in positions
                    ),
                ]
            ]
            for heading in headings:
                heading.data_type = "s"
                heading.font = Font(bold=True)
            sheet.append(headings)
            for row in report.rows:
                sheet.append(
                    [
                        row.date,
                        *(
                            None
                            if index not in columns
                            else export_cell(sheet, row.cells[str(index)])
                            if row.cells[str(index)].edit_input
                            else row.cells[str(index)].value
                            for index in positions
                        ),
                    ]
                )
            continue
        sheet.freeze_panes = "B2"
        sheet.column_dimensions["A"].width = 14
        sheet.row_dimensions[1].height = 48
        for index, column in enumerate(report.columns):
            sheet.column_dimensions[get_column_letter(2 + index * 2)].width = 30
            sheet.column_dimensions[get_column_letter(3 + index * 2)].width = 24
        sheet.auto_filter.ref = (
            f"A1:{get_column_letter(1 + len(report.columns) * 2)}{len(report.rows) + 1}"
        )

        def append(
            values: Sequence[str | float | datetime | WorkbookCell | None],
            *,
            header: bool = False,
        ) -> None:
            cells = []
            for index, value in enumerate(values):
                cell = (
                    export_cell(sheet, value)
                    if isinstance(value, WorkbookCell)
                    else WriteOnlyCell(sheet, value=value)
                )
                cell.alignment = Alignment(
                    horizontal="center"
                    if header or (index > 0 and index % 2 == 0)
                    else "right"
                    if index > 0
                    else "left",
                    vertical="center",
                    wrap_text=header or (index > 0 and index % 2 == 0),
                )
                if header:
                    cell.font = Font(bold=True)
                if isinstance(value, str):
                    cell.data_type = "s"
                elif isinstance(value, datetime):
                    cell.number_format = "yyyy-mm-dd"
                elif isinstance(value, float):
                    cell.number_format = (
                        "#,##0" if value.is_integer() else "#,##0.########"
                    )
                cells.append(cell)
            sheet.append(cells)

        append(
            ["日期"]
            + [
                label
                for column in report.columns
                for label in [
                    workbook_field_label(column.label),
                    f"{workbook_field_label(column.label)}·状态",
                ]
            ],
            header=True,
        )
        for row in report.rows:
            values: list[str | float | datetime | WorkbookCell | None] = [
                datetime.combine(row.date, datetime.min.time())
            ]
            for column in report.columns:
                cell = row.cells[column.key]
                number, status = export_value(cell)
                values.extend(
                    [
                        cell
                        if cell.edit_input
                        and cell.edit_input.kind in {"text", "formula"}
                        else None
                        if number is None
                        else float(number)
                        if len(number.normalize().as_tuple().digits) <= 15
                        else str(number),
                        status,
                    ]
                )
            append(values)
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()
