"""日报导出与页面共用同一版本的数据。"""

from html import escape
from io import BytesIO
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.modules.production.daily_report_service import DailyReport


def sections(report: DailyReport) -> dict[str, list[list[Any]]]:
    tables: dict[str, list[list[Any]]] = {
        "放罐汇总": [
            [
                "车间",
                "产品",
                "计划批次",
                "实放批次",
                "当日产量 (kg)",
                "月累计 (kg)",
                "待核对事项",
            ]
        ],
        "批次明细": [
            [
                "产品",
                "批号",
                "发酵罐",
                "进罐",
                "放罐",
                "当日产量 (kg)",
                "来源",
                "状态",
                "核对原因",
            ]
        ],
        "排产变动": [["产品", "批号", "工段", "变动", "原安排", "新安排", "处理状态"]],
        "异常登记": [["产品", "批号", "罐号", "工段", "类型", "原因", "备注"]],
    }
    for item in report.content.items:
        tables["放罐汇总"].append(
            [
                item.workshop,
                item.name,
                item.planned,
                item.actual,
                item.output,
                item.month_output,
                "\n".join(item.pending),
            ]
        )
        for b in item.batches:
            tanks = b.actual_tanks or [
                e.tank_no for e in b.events if e.stage == "ferment" and e.tank_no
            ]
            tables["批次明细"].append(
                [
                    item.name,
                    b.batch_no,
                    ("、".join(tanks) + ("（飞书）" if b.actual_tanks else "（排产）"))
                    if item.product == "FA" and tanks
                    else "、".join(tanks),
                    b.inoculated_at,
                    b.dumped_at,
                    b.yield_kg
                    if (b.dumped_at or "")[:10] == report.content.day.isoformat()
                    else None,
                    b.yield_source,
                    b.data_status,
                    b.review_reason,
                ]
            )
        for c in item.changes:
            status = (
                "已恢复"
                if c.restored
                else "已说明"
                if c.explained
                else "不用处理"
                if c.dismissed
                else "待处理"
            )
            tables["排产变动"].append(
                [
                    item.name,
                    c.batch_no,
                    c.stage_label,
                    c.change_label,
                    c.old_at,
                    c.new_at,
                    status,
                ]
            )
        for a in item.anomalies:
            tables["异常登记"].append(
                [
                    item.name,
                    a.batch_no,
                    a.tank_no,
                    a.stage_label,
                    a.anomaly_type_label,
                    a.reason,
                    a.remark,
                ]
            )
    return tables


async def export_report(report: DailyReport, kind: str) -> bytes:
    rev = next((v for v in report.versions if v.version == report.version), None)
    title = f"生产日报  {report.content.day}  "
    title += (
        f"V{rev.version}  {rev.author}  "
        f"{rev.created_at.astimezone(ZoneInfo('Asia/Shanghai')):%Y-%m-%d %H:%M}  "
        f"{rev.reason}"
        if rev
        else "实时数据"
    )
    tables = sections(report)
    if kind == "xlsx":
        book = Workbook()
        for index, (name, rows) in enumerate(tables.items()):
            ws = book.active if index == 0 else book.create_sheet()
            assert ws is not None
            ws.title = name
            ws.freeze_panes = "C3"
            ws.merge_cells(
                start_row=1, start_column=1, end_row=1, end_column=len(rows[0])
            )
            for col in range(1, len(rows[0]) + 1):
                ws.column_dimensions[get_column_letter(col)].width = (
                    40 if col == len(rows[0]) else 21
                )
            for i, values in enumerate([[title], *rows], 1):
                for j, val in enumerate(values, 1):
                    cell = ws.cell(i, j, val)
                    if isinstance(val, str):
                        cell.data_type = "s"
                    cell.alignment = Alignment(wrap_text=True, vertical="center")
                    if i <= 2:
                        cell.fill = PatternFill("solid", fgColor="174D70")
                        cell.font = Font(bold=True, color="FFFFFF")
        buf = BytesIO()
        book.save(buf)
        return buf.getvalue()
    html = """<!doctype html><meta charset="utf-8"><style>
    body{font:12px sans-serif;color:#143653}
    table{width:100%;border-collapse:collapse}
    td,th{border:1px solid #bccad5;padding:6px;
    white-space:pre-wrap;overflow-wrap:anywhere}
    th{background:#dfedf5}tr{break-inside:avoid}h2{break-after:avoid}</style>"""
    html += f"<h1>{escape(title)}</h1>"
    for name, rows in tables.items():
        html += (
            f"<h2>{name}</h2><table><thead><tr>"
            + "".join(f"<th>{s}</th>" for s in rows[0])
            + "</tr></thead><tbody>"
        )
        for values in rows[1:]:
            html += (
                "<tr>"
                + "".join(
                    f"<td>{escape(str(v)) if v is not None else '—'}</td>"
                    for v in values
                )
                + "</tr>"
            )
        html += "</tbody></table>"
    return await render_pdf(html)


async def render_pdf(html: str) -> bytes:
    from playwright.async_api import Error, async_playwright

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            try:
                page = await browser.new_page(java_script_enabled=False)
                await page.set_content(html)
                return await page.pdf(
                    format="A4",
                    landscape=True,
                    print_background=True,
                    margin={
                        "top": "12mm",
                        "bottom": "12mm",
                        "left": "12mm",
                        "right": "12mm",
                    },
                )
            finally:
                await browser.close()
    except Error as exc:
        raise HTTPException(503, "PDF 渲染不可用，请稍后重试或导出 Excel") from exc
