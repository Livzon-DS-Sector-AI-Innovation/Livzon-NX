"""培训签到表参训名单导入解析模块.

上传车间报送的 Excel 参训名单，规则优先定位姓名/部门列；规则无法定位时由 AI
兜底识别列位置。AI 只做列定位建议，绝不生成姓名；导出的每个姓名都取自
Excel 单元格原文，并经姓名形态校验与表内去重。
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field
from typing import Any

import openpyxl
from fastapi import UploadFile
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.llm import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
    llm_client,
)
from app.core.upload_security import read_upload_secure

logger = logging.getLogger(__name__)

# 表头关键词：命中即视为姓名/部门列（与笔试成绩导入的姓名关键词保持同族）
_NAME_HINTS = ("姓名", "名字", "参训人", "参加人员", "人员", "学员", "员工", "签到人")
_DEPT_HINTS = ("部门", "车间", "班组", "科室", "工段")
# 姓名列中的非人员单元格（小计行、表尾说明等）
_NAME_EXCLUDE_WORDS = ("合计", "小计", "总计", "签名", "备注", "填写", "日期", "名单")
# 无表头扫描时单列至少要命中的严格中文姓名数
_MIN_HEADERLESS_HITS = 2
_MAX_SCAN_COLS = 30
_MAX_NAME_LEN = 20
_MAX_HEADER_ROWS = 5
# AI 识别 sheet 数上限：多 sheet 文件避免逐 sheet 串行调 LLM 拖垮请求
_MAX_AI_SHEETS = 2
_AI_SAMPLE_ROWS = 8
_AI_SAMPLE_COLS = 10


@dataclass
class RosterName:
    """单个识别出的姓名及其来源信息."""

    name: str
    row: int  # Excel 数据行号（1 起）
    source: str = "rule"  # rule / ai
    suggested_department: str | None = None
    match_status: str = "none"  # file / unique / ambiguous / none


@dataclass
class SheetContext:
    """规则未识别出姓名的工作表上下文，供 AI 兜底分析."""

    title: str
    headers: tuple[str, ...]
    rows: list[tuple[Any, ...]] = field(default_factory=list)
    sample_rows: list[list[str]] = field(default_factory=list)
    column_count: int = 0


@dataclass
class RosterParseResult:
    items: list[RosterName] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ai_used: bool = False


async def parse_roster(file: UploadFile) -> RosterParseResult:
    """解析参训名单 Excel：规则优先，规则全空时 AI 兜底（前 _MAX_AI_SHEETS 个表）."""
    _, content = await read_upload_secure(
        file,
        max_bytes=get_settings().MAX_UPLOAD_SIZE_MB * 1024 * 1024,
        allowed_extensions={".xlsx"},
        what="参训名单表格",
    )
    rule = await run_in_threadpool(_rule_pass, content)
    result = RosterParseResult(items=rule["items"], warnings=list(rule["warnings"]))

    if not result.items:
        for ctx in rule["pending"][:_MAX_AI_SHEETS]:
            ai = await analyze_roster_sheet_by_llm(ctx)
            judgment = ai.get("judgment") or ""
            if ai["name_column"] is None:
                suffix = f"：{judgment}" if judgment else ""
                result.warnings.append(f"工作表「{ctx.title}」未能识别姓名列{suffix}")
                continue
            result.ai_used = True
            result.items.extend(_collect_by_ai(ctx, ai))
        if not result.items and rule["pending"]:
            result.warnings.append(
                "未能自动识别表格中的姓名，请确认表格包含姓名列，或改用手工录入"
            )

    _dedup_names(result)
    return result


# ── 规则层 ────────────────────────────────────────────────


def _rule_pass(content: bytes) -> dict[str, Any]:
    wb = _load_workbook(content)
    try:
        items: list[RosterName] = []
        pending: list[SheetContext] = []
        content_sheet_count = 0
        for ws in wb.worksheets:
            rows = list(ws.iter_rows(values_only=True))
            non_empty = [
                row for row in rows if any(_cell_text(row, i) for i in range(len(row)))
            ]
            if len(non_empty) < 2:
                continue
            content_sheet_count += 1
            got = _rule_parse_sheet(rows)
            if got:
                items.extend(got)
            else:
                pending.append(_sheet_context(ws.title, rows))
        warnings: list[str] = []
        all_unresolved = len(pending) == content_sheet_count
        if content_sheet_count > 1 and not items and all_unresolved:
            warnings.append(
                "表格包含多个工作表且均未按表头规则定位到姓名列，将尝试 AI 识别前"
                f"{_MAX_AI_SHEETS}个工作表"
            )
        return {"items": items, "pending": pending, "warnings": warnings}
    finally:
        wb.close()


def _load_workbook(content: bytes) -> Any:
    """加载工作簿；损坏文件统一转 ValueError 供端点转业务错误."""
    try:
        return openpyxl.load_workbook(
            io.BytesIO(content), read_only=True, data_only=True
        )
    except Exception as e:  # noqa: BLE001 - openpyxl 抛错类型多样，统一按损坏文件处理
        logger.info("参训名单表格无法解析：%s", e)
        raise ValueError("表格文件无法解析，请确认为有效的 .xlsx 文件") from e


def _rule_parse_sheet(rows: list[tuple[Any, ...]]) -> list[RosterName] | None:
    """单表规则识别：① 前 5 行找姓名表头列 ② 无表头时扫严格中文姓名最多的列."""
    found = _find_header_row(rows)
    if found is not None:
        header_idx, header = found
        name_col = _find_column(header, _NAME_HINTS)
        dept_col = _find_column(header, _DEPT_HINTS)
        if name_col is not None:
            return _collect_from_column(
                rows, header_idx + 1, name_col, dept_col, header, source="rule"
            )
    col = _scan_headerless(rows)
    if col is not None:
        return _collect_strict_column(rows, col, source="rule")
    return None


def _find_header_row(
    rows: list[tuple[Any, ...]],
) -> tuple[int, tuple[Any, ...]] | None:
    """在前 5 行中找含姓名关键词的表头行，返回 (0 基行号, 行内容)."""
    for idx in range(min(_MAX_HEADER_ROWS, len(rows))):
        if _find_column(rows[idx], _NAME_HINTS) is not None:
            return idx, rows[idx]
    return None


def _find_column(header: tuple[Any, ...], hints: tuple[str, ...]) -> int | None:
    for idx, cell in enumerate(header):
        if cell is None:
            continue
        text = str(cell).strip()
        for hint in hints:
            if hint in text:
                return idx
    return None


def _collect_from_column(
    rows: list[tuple[Any, ...]],
    start_idx: int,
    name_col: int,
    dept_col: int | None,
    header: tuple[Any, ...],
    *,
    source: str,
) -> list[RosterName]:
    """按姓名列收集数据行；部门列原文作为部门建议."""
    items: list[RosterName] = []
    header_texts = {str(c).strip() for c in header if c is not None}
    for offset, row in enumerate(rows[start_idx:]):
        row_no = start_idx + offset + 1
        raw = _cell_text(row, name_col)
        name = _clean_name_cell(raw, header_texts)
        if name is None:
            continue
        dept: str | None = None
        if dept_col is not None:
            dept = _cell_text(row, dept_col)
            if dept and len(dept) > 50:
                dept = None
        items.append(
            RosterName(name=name, row=row_no, source=source, suggested_department=dept)
        )
    return items


def _scan_headerless(rows: list[tuple[Any, ...]]) -> int | None:
    """无姓名表头时，返回严格中文姓名命中数最多（并列取最左）的列号."""
    best_col: int | None = None
    best_hits = 0
    for col in range(_MAX_SCAN_COLS):
        hits = 0
        for row in rows:
            text = _cell_text(row, col)
            if text and _is_strict_chinese_name(text):
                hits += 1
        if hits > best_hits:
            best_col, best_hits = col, hits
    return best_col if best_hits >= _MIN_HEADERLESS_HITS else None


def _collect_strict_column(
    rows: list[tuple[Any, ...]], col: int, *, source: str
) -> list[RosterName]:
    items: list[RosterName] = []
    for row_no, row in enumerate(rows, start=1):
        text = _cell_text(row, col)
        if text and _is_strict_chinese_name(text):
            items.append(RosterName(name=text, row=row_no, source=source))
    return items


# ── AI 兜底层 ─────────────────────────────────────────────


def _sheet_context(title: str, rows: list[tuple[Any, ...]]) -> SheetContext:
    """构建供 AI 分析的工作表上下文：表头取首个非空行，样例截前几行."""
    headers: tuple[str, ...] = ()
    sample_rows: list[list[str]] = []
    column_count = 0
    for row in rows:
        cells = [_cell_text(row, i) for i in range(min(len(row), _MAX_SCAN_COLS))]
        column_count = max(column_count, len(row))
        if not any(cells):
            continue
        if not headers:
            headers = tuple(c for c in cells if c)
        if len(sample_rows) < _AI_SAMPLE_ROWS:
            sample_rows.append([c for c in cells if c][:_AI_SAMPLE_COLS])
    return SheetContext(
        title=title,
        headers=headers,
        rows=rows,
        sample_rows=sample_rows,
        column_count=column_count,
    )


async def analyze_roster_sheet_by_llm(
    sheet: SheetContext,
    *,
    timeout: int = 30,
) -> dict[str, Any]:
    """调 LLM 定位姓名/部门列，返回 {"name_column", "dept_column", "judgment"}.

    只输出列号，绝不输出姓名内容；无法确定时列为 None，由人工在弹窗中处理。
    """
    headers_text = "\n".join(
        f"{i}: {h}" for i, h in enumerate(sheet.headers) if h and h.strip()
    )
    sample_text = "\n".join(" | ".join(row) for row in sheet.sample_rows)
    messages = [
        {
            "role": "system",
            "content": (
                "你是药企参训名单 Excel 的列定位助手。根据表头与样例行，找出包含人员"
                "姓名的列和包含部门/车间/班组的列。只输出列号，绝不输出姓名内容；"
                "无法确定时对应字段输出 null。严格输出 JSON。"
            ),
        },
        {
            "role": "user",
            "content": (
                f"工作表「{sheet.title}」表头（列号: 文本）：\n"
                f"{headers_text or '（无表头）'}\n\n"
                f"前几行数据样例（| 分隔各列）：\n{sample_text}\n\n"
                '请输出 JSON：{"name_column": 姓名列号或null, '
                '"dept_column": 部门列号或null, '
                '"judgment": "对该表内容的一句话判断"}'
            ),
        },
    ]

    try:
        result = await llm_client.chat_json(
            messages=messages,
            expected_keys=["name_column", "dept_column", "judgment"],
            temperature=0.0,
            timeout=timeout,
        )
    except LLMConfigError:
        # 注意：extra 不能覆盖 LogRecord 保留属性（如 module），否则 logging 抛 KeyError
        logger.warning("参训名单AI识别未配置", extra={"sheet": sheet.title})
        return {"name_column": None, "dept_column": None, "judgment": "AI 识别未配置"}
    except LLMOutputError:
        logger.error("参训名单AI输出格式错误", extra={"sheet": sheet.title})
        return {"name_column": None, "dept_column": None, "judgment": ""}
    except (LLMProviderError, LLMRateLimitError):
        logger.warning("参训名单AI服务暂不可用", extra={"sheet": sheet.title})
        return {"name_column": None, "dept_column": None, "judgment": ""}

    return {
        "name_column": _valid_column(result.get("name_column"), sheet.column_count),
        "dept_column": _valid_column(result.get("dept_column"), sheet.column_count),
        "judgment": result.get("judgment")
        if isinstance(result.get("judgment"), str)
        else "",
    }


def _valid_column(value: Any, column_count: int) -> int | None:
    """校验 AI 返回的列号：非负整数且在列数范围内，否则视为无效."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    try:
        col = int(value)
    except (TypeError, ValueError):
        return None
    if 0 <= col < column_count:
        return col
    return None


def _collect_by_ai(ctx: SheetContext, ai: dict[str, Any]) -> list[RosterName]:
    """按 AI 指定的列号收集姓名（值取单元格原文，仅做形态过滤）."""
    return _collect_from_column(
        ctx.rows,
        0,
        int(ai["name_column"]),
        ai.get("dept_column"),
        tuple(ctx.headers),
        source="ai",
    )


# ── 工具函数 ──────────────────────────────────────────────


def _cell_text(row: tuple[Any, ...], idx: int) -> str | None:
    """安全获取行中某列的非空文本."""
    if idx >= len(row):
        return None
    val = row[idx]
    if val is None:
        return None
    text = str(val).strip()
    return text if text else None


def _clean_name_cell(raw: str | None, header_texts: set[str]) -> str | None:
    """清洗姓名单元格：过滤表头文本、小计行、数字、纯符号等非人员内容."""
    if not raw:
        return None
    text = raw.strip()
    if not text or len(text) > _MAX_NAME_LEN:
        return None
    if text in header_texts:
        return None
    if any(word in text for word in _NAME_EXCLUDE_WORDS):
        return None
    if any(ch.isdigit() for ch in text):
        return None
    if not _has_cjk(text):
        return None
    return text


def _has_cjk(text: str) -> bool:
    """至少包含一个中日韩字符（允许 '·' 等间隔符出现在少数民族姓名中）."""
    return any(
        "\u4e00" <= ch <= "\u9fa5" or ch == "·" for ch in text
    ) and any("\u4e00" <= ch <= "\u9fa5" for ch in text)


def _is_strict_chinese_name(text: str) -> bool:
    """判断是否像中文姓名（2-4 个汉字），供无表头扫描使用."""
    if not (2 <= len(text) <= 4):
        return False
    return all("\u4e00" <= ch <= "\u9fa5" for ch in text)


def _dedup_names(result: RosterParseResult) -> None:
    """表内同名去重（名单文件中重复姓名多为误填；重名多人由人工在弹窗处理）."""
    seen: set[str] = set()
    deduped: list[RosterName] = []
    dup = 0
    for item in result.items:
        if item.name in seen:
            dup += 1
            continue
        seen.add(item.name)
        deduped.append(item)
    if dup:
        result.warnings.append(f"表格内发现 {dup} 个重复姓名，已自动去重")
    result.items = deduped
