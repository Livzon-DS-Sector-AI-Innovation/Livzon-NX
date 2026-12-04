"""设备台账导入（Excel 或 Word）。

按工厂标准台账列（设备编号/设备名称/规格型号/技术参数/生产厂家/
出厂日期/出厂编号/入厂日期/安装地点/备注）解析上传文件并按设备编号
增量导入：已存在则更新台账字段，否则新建（可暂不挂分类）。

文件按类型自动识别：.xlsx 读取活动工作表；Word（.docx，.doc/.wps 先转
.docx）读取文档内含「设备编号」表头的表格。两种来源解析成同一种二维网格后
走同一套列映射与导入流程。

兼容真实台账的常见形态：
- 合并单元格：合并区域的锚点值填充到区域内所有行；
- 同一设备编号占多行：按编号分组合并取值（一般列取首个非空，
  技术参数/备注按行拼接去重）；
- 日期支持 Excel 日期单元格、日期序列号（如 46023）、年.月数值
  （2017.11）与 2024-05-01 / 2024/5/1 / 2024.5.1 / 2024年5月1日 /
  2024年5月 等写法，「-」「无」等占位符视为无日期；
- 技术参数按「名：值」拆成键值，没写冒号的「名+值」（如「额定电压220V」）
  也能拆；粘贴带入的断行（把一个词从中间劈开，如「振⏎荡频率范围」）
  先接回再拆，「—」等占位符视为没有技术参数；
- 单行文本列的格内换行折叠掉，占位符（- — / 等）视为未填；
- 安装地点按名称匹配位置树，匹配不上自动新建位置。

数据质量容错：字段缺失（编号/名称为空）或日期无法解析的行不再
拒收，照常导入并把问题原文记入 data_issue_note，页面标红提示
人工修正（在编辑抽屉保存后清除）。
"""
from __future__ import annotations

import hashlib
import io
import re
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.equipment import repository as repo
from app.modules.equipment.models.equipment import Location
from app.modules.equipment.service.equipment_ledger_word import (
    WORD_SUFFIXES,
    normalize_header,
    parse_word_ledger,
)
from app.modules.equipment.service.ledger_excel import LedgerSheet, ledger_excel

# 台账模板列（序号仅占位，导入时忽略）
LEDGER_COLUMNS = [
    "设备编号",
    "设备名称",
    "规格型号",
    "技术参数",
    "生产厂家",
    "出厂日期",
    "出厂编号",
    "入厂日期",
    "安装地点",
    "备注",
]

# 识别台账表头的依据列（Excel 与 Word 通用）
LEDGER_HEADER_KEY = LEDGER_COLUMNS[0]

LedgerFormat = Literal["xlsx", "word"]

_TEMPLATE_EXAMPLE_ROW = [
    "SB-0001",
    "发酵罐",
    "PJ-500L 不锈钢",
    "功率：3kW；容积：500L",
    "温州设备厂",
    "2024-05-01",
    "CC-2024-118",
    "2024-06-15",
    "201二车间",
    "示例行，导入前请删除",
]

MAX_IMPORT_ROWS = 1000

# 字段长度上限与 EquipmentCreate 保持一致
_LEN_LIMITS = {
    "equipment_no": 50,
    "name": 200,
    "model": 100,
    "manufacturer": 200,
    "factory_no": 100,
}

_DATE_PATTERNS = ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d")
# Excel 日期序列号区间：1954-01-01 ~ 2064-01-24，覆盖台账合理年份
_EXCEL_SERIAL_MIN = 20000
_EXCEL_SERIAL_MAX = 60000
_EXCEL_EPOCH = date(1899, 12, 30)
# 台账常见的「无日期」占位符
_DATE_PLACEHOLDERS = {"-", "—", "–", "―", "/", "无", "不详", "不祥", "未知"}
_YEAR_MONTH_PATTERN = re.compile(r"^(\d{4})\s*[.\-/年]\s*(\d{1,2})月?$")
_YEAR_MONTH_DAY_PATTERN = re.compile(r"^(\d{4})年(\d{1,2})月(\d{1,2})日?$")

# 同编号多行合并时按行拼接的列（技术参数/备注）
_CONCAT_FIELD_NAMES = {"技术参数", "备注"}

# 台账常见的「未填」占位符：文本列与技术参数视为空（日期列另见上）
_TEXT_PLACEHOLDERS = {"-", "—", "–", "―", "/", "／"}

# 参数名的汉字部分（可用 / 、连接）与不含数字的单位括注，如「外形尺寸（mm）」
_CJK_LABEL = r"[\u4e00-\u9fff]+(?:[/、][\u4e00-\u9fff]+)*"
_UNIT_NOTE = r"(?:（[^（）()0-9]*）|\([^()0-9]*\))*"
# 没有值的孤立参数名，含断行留下的单个字（「振」「净」）
_BARE_LABEL_PATTERN = re.compile(rf"^{_CJK_LABEL}{_UNIT_NOTE}$")
# 无冒号的「名+值」：至少两个字的汉字名后直接跟数字/字母/符号，如
# 「额定电压220V/50Hz」「日光灯，15W*1」；单个字不算名（「或1000ml×15」）
_NAME_VALUE_PATTERN = re.compile(
    rf"^(?P<name>[\u4e00-\u9fff]{{2,}}(?:[/、][\u4e00-\u9fff]+)*{_UNIT_NOTE})"
    r"[，,]?(?P<value>[^\u4e00-\u9fff）)，,\s].+)$"
)
# 空格或逗号后面紧跟另一个「名：值」时视为分段，如
# 「振荡频率：10~300rpm 振荡频率精度：±1rpm」「有效容积333L，冷却性能：…」
_ITEM_BOUNDARY_PATTERN = re.compile(
    r"[\s，,]+(?=[\u4e00-\u9fff（(][^：:=，,]{0,20}[：:=])"
)
# 汉字之间的换行是断行，接回时不补空格（「三⏎楼」→「三楼」）；其余换行按空格处理
_CJK_LINE_BREAK_PATTERN = re.compile(r"(?<=[\u4e00-\u9fff])\s*\n\s*(?=[\u4e00-\u9fff])")
# 换行前只剩不超过这个字数的孤立参数名（「振」「摇板」）时视为断行
_BROKEN_LABEL_MAX_CHARS = 4


def _from_year_month_number(value: float) -> date | None:
    """数值型「年.月」（如 2017.11）→ 当月 1 日。

    Excel 把 2017.11 存为数值 2017.11；尾零月份（2012.10）会被存成
    2012.1，按小数位×100 还原为 10 月——与两位月份书写习惯一致。
    纯整数年份视为当年 1 月。
    """
    if not 1900 <= value <= 2100:
        return None
    year = int(value)
    month = round((value - year) * 100)
    if month == 0:
        return date(year, 1, 1)
    if 1 <= month <= 12:
        return date(year, month, 1)
    return None


def parse_date_cell(value: Any) -> date | None:
    """解析出厂/入厂日期单元格；空返回 None，无法识别抛 ValueError。

    支持真日期单元格、Excel 日期序列号（数字）、8 位 YYYYMMDD、
    以及常见分隔符文本与「2024年5月1日 / 2024年5月」写法
    （月份粒度取当月 1 日）。
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, bool):
        raise ValueError(f"日期格式无法识别：{value}")
    if isinstance(value, (int, float)):
        if isinstance(value, int) and 19000101 <= value <= 29991231:
            try:
                return datetime.strptime(str(value), "%Y%m%d").date()
            except ValueError:
                pass
        year_month = _from_year_month_number(float(value))
        if year_month is not None:
            return year_month
        serial = int(value)
        if _EXCEL_SERIAL_MIN <= serial <= _EXCEL_SERIAL_MAX:
            return _EXCEL_EPOCH + timedelta(days=serial)
        raise ValueError(
            f"日期数值无法识别：{value}（应为 Excel 日期或 2024-05-01、2017.11 等写法）"
        )
    text = str(value).strip()
    if text in _DATE_PLACEHOLDERS:
        return None
    text = text.rstrip("。.、，,")
    for pattern in _DATE_PATTERNS:
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    year_month_day = _YEAR_MONTH_DAY_PATTERN.match(text)
    if year_month_day:
        return date(
            int(year_month_day.group(1)),
            int(year_month_day.group(2)),
            int(year_month_day.group(3)),
        )
    year_month_match = _YEAR_MONTH_PATTERN.match(text)
    if year_month_match:
        return date(int(year_month_match.group(1)), int(year_month_match.group(2)), 1)
    raise ValueError(
        f"日期格式无法识别：{text}（支持 2024-05-01 / 2024/5/1 / 2024.5.1 / "
        f"2024年5月1日 / 2024年5月 / 2017.11 及 Excel 日期单元格，"
        f"“-”视为无日期）"
    )


def _split_tech_param_item(item: str) -> tuple[str, str] | None:
    """一段参数 → (名, 值)：先按冒号/等号拆，没有冒号按「名+值」的分界拆。

    都拆不出（如「见铭牌」）返回 None，由调用方以「参数N」为名保留原文。
    """
    match = re.match(r"^([^:=：]+)[:：=](.*)$", item)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    name_value = _NAME_VALUE_PATTERN.match(item)
    if name_value:
        return name_value.group("name"), name_value.group("value").strip()
    return None


def _bare_label_length(text: str) -> int:
    """段落整体只是一个参数名（没有值）时返回其汉字数，否则返回一个大数。"""
    if _BARE_LABEL_PATTERN.match(text):
        return len(re.findall(r"[\u4e00-\u9fff]", text))
    return _BROKEN_LABEL_MAX_CHARS + 1


def _line_break_starts_item(left: str, right: str) -> bool:
    """换行两侧是否各自是完整的参数；否则是粘贴带入的断行，需要接回。"""
    if right[0] in "（(":
        # 单位括注接在参数名后面：「灭菌器外形尺寸⏎（L×W×H）：…」
        return False
    if _bare_label_length(left) <= _BROKEN_LABEL_MAX_CHARS:
        # 上一行只剩参数名：「振⏎荡频率范围（rpm）：…」「净⏎重：1.0Kg」
        return False
    return _split_tech_param_item(right) is not None


def _split_tech_param_items(text: str) -> list[str]:
    """技术参数文本 → 参数段落列表（保留原始文字，只去掉分隔符）。"""
    items: list[str] = []
    for block in re.split(r"[；;]", text):
        current = ""
        for piece in block.split("\n"):
            piece = piece.strip()
            if not piece:
                continue
            if current and _line_break_starts_item(current, piece):
                items.append(current)
                current = piece
            else:
                # 换行不是参数分隔符：断行两侧直接接回（去掉换行与空白）
                current += piece
        if current:
            items.append(current)
    return [
        part.strip()
        for item in items
        for part in _ITEM_BOUNDARY_PATTERN.split(item)
        if part.strip()
    ]


def parse_tech_params_cell(value: Any) -> dict[str, str] | None:
    """技术参数文本 → JSON 对象。

    每个参数按「名：值」（如「功率：3kW；容积：500L」）拆成键值；没写
    冒号的「名+值」（如「额定电压220V/50Hz」）按汉字名与随后的数字/
    字母分界拆。都拆不出的段落以「参数N」为名保留原文，避免导入时丢内容。
    参数以 ；/换行/空格分隔，但从 PDF 等处粘贴带入的断行（把一个词
    从中间劈开，如「振⏎荡频率范围」）先接回，不当作分隔符。
    「—」等占位符与空单元格一样视为没有技术参数。
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in _TEXT_PLACEHOLDERS:
        return None
    params: dict[str, str] = {}
    auto_index = 0
    for item in _split_tech_param_items(text):
        pair = _split_tech_param_item(item)
        if pair is None:
            auto_index += 1
            params[f"参数{auto_index}"] = item
            continue
        name, param_value = pair
        if name in params and params[name] != param_value:
            # 同名参数出现多次：值合并，避免后者覆盖前者丢内容
            param_value = f"{params[name]}；{param_value}"
        params[name] = param_value
    return params or None


def build_ledger_template() -> bytes:
    """生成含表头与示例行的导入模板。"""
    workbook = ledger_excel.Workbook()
    sheet = workbook.active
    if sheet is None:
        raise AppException(status_code=500, message="设备台账模板缺少工作表")
    sheet.title = "设备台账"
    sheet.append(["序号", *LEDGER_COLUMNS])
    sheet.append([1, *_TEMPLATE_EXAMPLE_ROW])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _single_line_text(value: Any) -> Any:
    """单元格文本折叠成单行：汉字间的换行直接接回，其余换行/连续空白算一个空格。

    Word/PDF 粘贴的单元格常带格内换行（出厂编号「BEQ6M⏎20030」、
    位置「101一车间三⏎楼」），单行列不能把换行符带进库里。
    """
    if not isinstance(value, str):
        return value
    return " ".join(_CJK_LINE_BREAK_PATTERN.sub("", value).split())


def _ledger_text(value: Any) -> str | None:
    """文本列取值：未填或只填了占位符（「—」等）返回 None。"""
    text = _cell_text(value)
    return None if not text or text in _TEXT_PLACEHOLDERS else text


def _normalize_header(value: Any) -> str:
    return normalize_header(_cell_text(value))


def _collect_location_names(locations: list[Location]) -> dict[str, uuid.UUID]:
    """位置树名称 → id（同名时先遍历者优先，导入按名称精确匹配）。"""
    name_map: dict[str, uuid.UUID] = {}

    def walk(nodes: list[Location]) -> None:
        for node in nodes:
            if node.name not in name_map:
                name_map[node.name] = node.id
            children = getattr(node, "children", None) or []
            walk(children)

    walk(locations)
    return name_map


def _merged_value_map(sheet: LedgerSheet) -> dict[tuple[int, int], object]:
    """合并单元格锚点值 → 区域内所有 (行, 列) 的填充映射。"""
    fill: dict[tuple[int, int], object] = {}
    for cell_range in sheet.merged_cells.ranges:
        anchor = sheet.cell(cell_range.min_row, cell_range.min_col).value
        for row in range(cell_range.min_row, cell_range.max_row + 1):
            for col in range(cell_range.min_col, cell_range.max_col + 1):
                fill[(row, col)] = anchor
    return fill


def ledger_format(suffix: str) -> LedgerFormat:
    """文件后缀 → 台账解析格式（Word 各格式统一按 word 解析）。"""
    return "word" if suffix.lower() in WORD_SUFFIXES else "xlsx"


def load_ledger_grid(
    data: bytes, file_format: LedgerFormat
) -> tuple[list[tuple[Any, ...]], dict[tuple[int, int], Any]]:
    """读取台账为二维网格与合并单元格填充。

    Excel 取活动工作表，合并单元格由返回的填充映射补值；Word 取台账表格，
    合并区域在解析时已填充，无需再补。
    """
    if file_format == "word":
        ledger = parse_word_ledger(data, header_key=LEDGER_HEADER_KEY)
        return [tuple(row) for row in ledger.grid], {}
    try:
        # 非 read_only 才能读取 merged_cells；台账 ≤2MB/1000 行内存可承受
        workbook = ledger_excel.load_workbook(io.BytesIO(data), data_only=True)
    except Exception as error:  # openpyxl 对损坏文件抛多种异常
        raise AppException(
            status_code=400, message=f"无法读取 Excel 文件：{error}"
        ) from error
    sheet = workbook.active
    if sheet is None:
        raise AppException(status_code=400, message="Excel 中没有工作表")
    return list(sheet.iter_rows(values_only=True)), _merged_value_map(sheet)


class _RowError(Exception):
    """单行数据错误：记录行号与原因，不中断整体导入。"""


async def import_equipment_ledger(
    db: AsyncSession,
    data: bytes,
    *,
    default_category_id: uuid.UUID | None = None,
    default_location_id: uuid.UUID | None = None,
    workshop_code: str = "201-1",
    file_format: LedgerFormat = "xlsx",
) -> dict[str, Any]:
    """解析并增量导入设备台账。

    按设备编号 upsert：已存在则更新台账字段（分类等系统字段不动），
    不存在则新建（给了默认分类则挂载，暂不分类可不传）。
    导入设备统一归属 workshop_code 指定车间。
    同一编号占多行时先合并（一般列取首个非空，技术参数/备注拼接）。
    返回总数/新建/更新/失败行明细。
    """
    grid, merged_fill = load_ledger_grid(data, file_format)

    header_index = next(
        (
            i
            for i, row in enumerate(grid)
            if any(_normalize_header(cell) == LEDGER_HEADER_KEY for cell in row)
        ),
        None,
    )
    if header_index is None:
        raise AppException(
            status_code=400,
            message=(
                f"未找到台账表头（首列需含「{LEDGER_HEADER_KEY}」），"
                "请先下载模板核对格式"
            ),
        )
    header_map = {
        _normalize_header(cell): column
        for column, cell in enumerate(grid[header_index])
        if _normalize_header(cell)
    }
    for required in ("设备编号", "设备名称"):
        if required not in header_map:
            raise AppException(
                status_code=400, message=f"台账表头缺少必填列「{required}」"
            )

    if default_category_id is not None:
        await repo.get_equipment_category_by_id(db, default_category_id)
    if default_location_id is not None:
        await repo.get_location_by_id(db, default_location_id)
    location_names = _collect_location_names(await repo.get_location_tree(db))

    data_rows = grid[header_index + 1 :]
    if len(data_rows) > MAX_IMPORT_ROWS:
        raise AppException(
            status_code=400, message=f"单次导入不能超过 {MAX_IMPORT_ROWS} 行"
        )

    # ── 第一阶段：逐行提取原始值（含合并单元格填充），数据问题记入待修正说明 ──
    row_records: list[dict[str, Any]] = []

    for offset, row in enumerate(data_rows):
        excel_row = header_index + offset + 2  # Excel 实际行号（1 起，含表头）

        def cell(column_name: str) -> Any:
            column = header_map.get(column_name)
            if column is None or column >= len(row):
                return None
            value = row[column]
            if value is None or (isinstance(value, str) and not value.strip()):
                value = merged_fill.get((excel_row, column + 1))
            return value

        row_cells = {name: cell(name) for name in LEDGER_COLUMNS}
        # 单行列里的格内换行折叠掉（技术参数除外：换行要留给参数分段用）
        row_cells = {
            name: value if name == "技术参数" else _single_line_text(value)
            for name, value in row_cells.items()
        }
        if not any(_cell_text(v) for v in row_cells.values()):
            continue  # 整行为空（含合并填充后仍为空）跳过

        record: dict[str, Any] = {"excel_row": excel_row, "issues": [], **row_cells}
        for field in ("出厂日期", "入厂日期"):
            try:
                record[field] = parse_date_cell(row_cells[field])
            except ValueError:
                # 日期无法解析：置空待修正，保留原文便于人工核对；
                # 「【字段】」前缀供前端定位到具体单元格标红
                raw = _cell_text(row_cells[field])
                record[field] = None
                record["issues"].append(
                    f"【{field}】原文「{raw}」无法识别，已置空待修正"
                )
        row_records.append(record)

    # ── 第二阶段：同一设备编号占多行时合并取值；编号为空的行各自成组 ──
    grouped: dict[str, list[dict[str, Any]]] = {}
    empty_no_records: list[dict[str, Any]] = []
    for record in row_records:
        equipment_no = _cell_text(record["设备编号"])
        if equipment_no:
            grouped.setdefault(equipment_no, []).append(record)
        else:
            empty_no_records.append(record)

    # ── 第三阶段：逐组校验并 upsert（数据缺失尽量导入，问题记入待修正说明） ──
    existing_by_no: dict[str, Any] = {}
    created = 0
    updated = 0
    locations_created = 0
    failures: list[dict[str, Any]] = []

    async def _upsert_records(records: list[dict[str, Any]]) -> None:
        nonlocal created, updated, locations_created

        first_row = records[0]["excel_row"]
        merged_row: dict[str, Any] = {}
        for name in LEDGER_COLUMNS:
            if name in _CONCAT_FIELD_NAMES:
                fragments: list[str] = []
                for record in records:
                    text = _cell_text(record.get(name))
                    # 占位符（「—」）不算内容
                    if not text or text in _TEXT_PLACEHOLDERS:
                        continue
                    if text not in fragments:
                        fragments.append(text)
                merged_row[name] = "；".join(fragments) or None
            else:
                merged_row[name] = next(
                    (
                        record.get(name)
                        for record in records
                        if _cell_text(record.get(name))
                        or isinstance(record.get(name), (date, datetime))
                    ),
                    None,
                )
        issues: list[str] = []
        for record in records:
            for issue in record.get("issues", []):
                if issue not in issues:
                    issues.append(issue)

        try:
            equipment_no = _cell_text(merged_row["设备编号"])
            if not equipment_no:
                # 编号为空：按内容生成确定性临时编号（重导同文件不产生重复）
                basis = "|".join(
                    _cell_text(merged_row.get(key) or "")
                    for key in ("设备名称", "规格型号", "生产厂家", "安装地点")
                )
                equipment_no = (
                    f"WB-{hashlib.md5(basis.encode('utf-8')).hexdigest()[:8].upper()}"
                )
                issues.append("【设备编号】为空，已生成临时编号待修正")
            if len(equipment_no) > _LEN_LIMITS["equipment_no"]:
                raise _RowError(
                    "设备编号超过 "
                    f"{_LEN_LIMITS['equipment_no']} 字：{equipment_no[:20]}…"
                )

            name = _cell_text(merged_row["设备名称"])
            if not name:
                name = "未命名设备"
                issues.append("【设备名称】为空")

            payload: dict[str, Any] = {
                "equipment_no": equipment_no,
                "name": name,
                "model": _ledger_text(merged_row["规格型号"]),
                "manufacturer": _ledger_text(merged_row["生产厂家"]),
                "factory_no": _ledger_text(merged_row["出厂编号"]),
                "description": _ledger_text(merged_row["备注"]),
                "technical_params": parse_tech_params_cell(
                    merged_row["技术参数"]
                ),
                "production_date": merged_row["出厂日期"],
                "arrival_date": merged_row["入厂日期"],
                "data_issue_note": "；".join(issues) or None,
            }
            # 超长截断的问题说明用中文列名，便于页面定位标红
            _issue_column_names = {
                "name": "设备名称",
                "model": "规格型号",
                "manufacturer": "生产厂家",
                "factory_no": "出厂编号",
            }
            for field, limit in _LEN_LIMITS.items():
                if field == "equipment_no":
                    continue
                value = payload[field]
                if value and len(str(value)) > limit:
                    payload[field] = str(value)[:limit]
                    issues.append(
                        f"【{_issue_column_names.get(field, field)}】超长已截断"
                    )
                    payload["data_issue_note"] = "；".join(issues)

            location_text = _cell_text(merged_row["安装地点"])
            if location_text and location_text in location_names:
                payload["location_id"] = location_names[location_text]
            elif location_text:
                # 安装地点是台账自由文本（如「2#萃取滤液罐上安装」），
                # 匹配不上时自动新建为顶层位置，保留原始安装位置描述
                location = await repo.create_location(
                    db,
                    {
                        "name": location_text[:100],
                        "code": f"LOC-IMP-{uuid.uuid4().hex[:8].upper()}",
                    },
                )
                location_names[location_text] = location.id
                payload["location_id"] = location.id
                locations_created += 1
            elif default_location_id is not None:
                payload["location_id"] = default_location_id
            else:
                raise _RowError("安装地点为空，且未指定默认安装地点")

            if equipment_no in existing_by_no:
                equipment = existing_by_no[equipment_no]
                await repo.update_equipment(
                    db,
                    equipment.id,
                    {
                        key: value
                        for key, value in payload.items()
                        if key != "equipment_no"
                    },
                )
                updated += 1
            else:
                existing = await repo.get_equipment_by_no(db, equipment_no)
                if existing is not None:
                    await repo.update_equipment(
                        db,
                        existing.id,
                        {
                            key: value
                            for key, value in payload.items()
                            if key != "equipment_no"
                        },
                    )
                    existing_by_no[equipment_no] = existing
                    updated += 1
                else:
                    equipment = await repo.create_equipment(
                        db,
                        {**payload, "workshop_code": workshop_code},
                        category_ids=[default_category_id]
                        if default_category_id is not None
                        else [],
                    )
                    existing_by_no[equipment_no] = equipment
                    created += 1
        except _RowError as error:
            failures.append(
                {
                    "row": first_row,
                    "equipment_no": _cell_text(merged_row["设备编号"]) or None,
                    "reason": str(error),
                }
            )

    for equipment_no in grouped:
        await _upsert_records(grouped[equipment_no])
    for record in empty_no_records:
        await _upsert_records([record])

    return {
        "total_rows": len(data_rows),
        "created": created,
        "updated": updated,
        "failed": len(failures),
        "flagged": sum(
            1
            for equipment in existing_by_no.values()
            if getattr(equipment, "data_issue_note", None)
        ),
        "locations_created": locations_created,
        "failures": failures,
    }
