"""设备台账 Word 导入：解析文档内的台账表格。

Word 版台账与 Excel 版同构（表头 + 数据行）：把文档里含「设备编号」表头的
表格展开成二维网格，交给与 Excel 相同的列映射和增量导入流程。

- 合并单元格：横向跨列、纵向跨行的合并区域以锚点值填充到区域内每一格，
  与 Excel 导入的合并单元格行为一致；
- 多表格：文档中每个含台账表头的表格都参与导入（如按类别分表），快照按
  文档顺序堆叠；不含台账表头的表格（封面信息、说明表）忽略；
- 老格式：.doc / .wps 先经 LibreOffice 转为 .docx 再解析。
"""
from __future__ import annotations

import io
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from docx import Document
from docx.oxml.simpletypes import ST_Merge
from docx.table import Table, _Cell

from app.core.exceptions import AppException

LEGACY_WORD_SUFFIXES = frozenset({".doc", ".wps"})
WORD_SUFFIXES = frozenset({".docx"}) | LEGACY_WORD_SUFFIXES

# 镜像中的 LibreOffice 经 conversion_limit.py 限流：并发占满或排队超时返回 75
CONVERSION_BUSY_EXIT_CODE = 75
CONVERSION_TIMEOUT_SECONDS = 60

# EMU（Word 表格列宽单位）→ 前端快照使用的像素宽度
_EMU_PER_PIXEL = 9525


@dataclass(frozen=True)
class WordTableGrid:
    """Word 表格展开后的二维网格（合并区域已填充）。"""

    rows: list[list[str]]
    merges: list[dict[str, Any]]
    col_widths: list[int]


@dataclass(frozen=True)
class WordLedger:
    """Word 文档中的台账：供导入的网格与供回看的快照。"""

    # 表头 + 各台账表格的数据行（重复表头已去掉）
    grid: list[list[str]]
    # 快照：各台账表格按文档顺序堆叠，含表头上方的标题行
    rows: list[list[str]]
    merges: list[dict[str, Any]]
    col_widths: list[int]
    sheet_name: str


def normalize_header(value: str) -> str:
    """表头比对前的归一（Excel 与 Word 共用）：去掉全部空白。"""
    return "".join(value.split())


def header_row_index(rows: list[list[str]], header_key: str) -> int | None:
    """返回首个含指定表头的行号；没有则返回 None。"""
    key = normalize_header(header_key)
    return next(
        (
            index
            for index, row in enumerate(rows)
            if any(normalize_header(cell) == key for cell in row)
        ),
        None,
    )


def _square(rows: list[list[str]]) -> list[list[str]]:
    """各行补齐到最大列数，保证网格是矩形。"""
    width = max((len(row) for row in rows), default=0)
    return [row + [""] * (width - len(row)) for row in rows]


def _merge_region(row: int, column: int, span: int) -> dict[str, Any]:
    return {
        "s": {"r": row, "c": column},
        "e": {"r": row, "c": column + span - 1},
    }


def _table_grid(table: Table) -> WordTableGrid:
    """把 Word 表格展开成二维网格，横向跨列与纵向跨行的合并以锚点值填充。

    python-docx 的 cell() 每次调用都重建单元格对象，无法据此识别纵向合并；
    因此直接按表格 XML 的行、单元格遍历。
    """
    rows: list[list[str]] = []
    merges: list[dict[str, Any]] = []
    # 起始列 → (锚点文本, 合并区域)：供下一行的纵向续接格取值与延长
    anchors: dict[int, tuple[str, dict[str, Any]]] = {}
    for row in table._tbl.tr_lst:
        values: list[str] = []
        next_anchors: dict[int, tuple[str, dict[str, Any]]] = {}
        column = 0
        for tc in row.tc_lst:
            span = tc.grid_span
            text = _Cell(tc, table).text.strip()
            anchor = anchors.get(column)
            if tc.vMerge == ST_Merge.CONTINUE and anchor is not None:
                text, merge = anchor
                merge["e"]["r"] = len(rows)
                next_anchors[column] = anchor
            elif tc.vMerge == ST_Merge.RESTART:
                merge = _merge_region(len(rows), column, span)
                merges.append(merge)
                next_anchors[column] = (text, merge)
            elif span > 1:
                merges.append(_merge_region(len(rows), column, span))
            values.extend([text] * span)
            column += span
        rows.append(values)
        anchors = next_anchors
    return WordTableGrid(
        rows=_square(rows),
        merges=merges,
        col_widths=[
            int(column.width / _EMU_PER_PIXEL) if column.width else 0
            for column in table.columns
        ],
    )


def _shift_merge(merge: dict[str, Any], offset: int) -> dict[str, Any]:
    """把合并区域的行坐标整体下移 offset 行。"""
    return {
        "s": {"r": merge["s"]["r"] + offset, "c": merge["s"]["c"]},
        "e": {"r": merge["e"]["r"] + offset, "c": merge["e"]["c"]},
    }


def parse_word_ledger(data: bytes, *, header_key: str) -> WordLedger:
    """解析 Word 文档中的台账表格；没有含台账表头的表格时报错。"""
    try:
        tables = [_table_grid(table) for table in Document(io.BytesIO(data)).tables]
    except Exception as error:
        raise AppException(
            status_code=400, message=f"无法读取 Word 文档：{error}"
        ) from error
    ledger_tables: list[tuple[int, WordTableGrid, int]] = []
    for index, table in enumerate(tables, start=1):
        header_index = header_row_index(table.rows, header_key)
        if header_index is not None:
            ledger_tables.append((index, table, header_index))
    if not ledger_tables:
        raise AppException(
            status_code=400,
            message=(
                f"Word 文档中未找到台账表格（需有含「{header_key}」的表头行），"
                "请参照导入模板的列名"
            ),
        )

    # 快照按文档顺序堆叠各台账表格的全部行，合并区域随行偏移；导入网格只取
    # 表头及其后的数据行：表头上方的标题行不参与导入，后续表格的表头不重复
    rows: list[list[str]] = []
    merges: list[dict[str, Any]] = []
    grid: list[list[str]] = []
    for _, table, header_index in ledger_tables:
        merges.extend(_shift_merge(merge, len(rows)) for merge in table.merges)
        rows.extend(table.rows)
        grid.extend(
            table.rows[header_index:]
            if not grid
            else table.rows[header_index + 1 :]
        )
    first_index = ledger_tables[0][0]
    return WordLedger(
        grid=grid,
        rows=_square(rows),
        merges=merges,
        col_widths=ledger_tables[0][1].col_widths,
        sheet_name=(
            f"表格 {first_index}"
            if len(ledger_tables) == 1
            else f"{len(ledger_tables)} 个表格"
        ),
    )


def convert_legacy_word(data: bytes, suffix: str) -> bytes:
    """把 .doc / .wps 原件转成 .docx 字节；失败时给出可操作的原因。"""
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / f"ledger{suffix.lower()}"
        source.write_bytes(data)
        try:
            completed = subprocess.run(
                [
                    "soffice",
                    "--headless",
                    "--convert-to",
                    "docx",
                    "--outdir",
                    directory,
                    str(source),
                ],
                capture_output=True,
                text=True,
                timeout=CONVERSION_TIMEOUT_SECONDS,
                check=False,
            )
        except FileNotFoundError as error:
            raise AppException(
                status_code=503,
                message="文档转换服务不可用，请将文件另存为 .docx 后重试",
            ) from error
        except subprocess.TimeoutExpired as error:
            raise AppException(
                status_code=504,
                message="文档转换超时，请将文件另存为 .docx 后重试",
            ) from error
        if completed.returncode != 0:
            if completed.returncode == CONVERSION_BUSY_EXIT_CODE:
                raise AppException(status_code=503, message="文档转换繁忙，请稍后重试")
            raise AppException(
                status_code=400, message="无法转换 Word 文档，请另存为 .docx 后重试"
            )
        converted = source.with_suffix(".docx")
        if not converted.is_file():
            raise AppException(
                status_code=400, message="无法转换 Word 文档，请另存为 .docx 后重试"
            )
        return converted.read_bytes()
