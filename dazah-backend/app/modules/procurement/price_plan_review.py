"""申购单预审：按五金采购标准逐行审核申报明细。

审核顺序（阀门/法兰不受"编码在库直接通过"豁免——会议纪要 2026-10-13：
后续阀门法兰申报必须严格按新指定标准执行）：
1. 分类判定（阀门 / 法兰本体 / 仪表专用件 / 普通五金）
2. 阀门：类型/型号/DN/PN/密封面/材质/执行标准/单位 8 项必填
3. 法兰：类型/DN/压力/密封面/材质/执行标准 6 项必填；WN/SO 仅 20# 锻钢或 A105
4. 仪表：品牌+型号；普通五金：规格可询价 + 计量单位
5. 编码核对：在库直接通过（阀门/法兰除外）；不在库做疑似编码提示；无编码做重码预防

只依据申报文本做存在性检查，缺什么提示什么，不代编内容（文档原则：话要能照抄）。
"""

from __future__ import annotations

import io
import re
from copy import copy
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.worksheet import Worksheet
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.procurement.error_contract import (
    ProcurementErrorCode,
    ProcurementOperationError,
)
from app.modules.procurement.models import MaterialCatalogRecord

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_SHEET_ROWS = 5000
MAX_NAME_CANDIDATES = 400
NAME_MATCH_THRESHOLD = 0.62
CODE_EDIT_DISTANCE_LIMIT = 2

CONCLUSION_SKIP = "skip"  # 有编码且在库，直接下单
CONCLUSION_OK = "ok"  # 无编码但必填项齐全
CONCLUSION_WARN = "warn"  # 缺必填项 / 需核对
CONCLUSION_BAD = "bad"  # 整行无名称、编码无效且无法反查

CONCLUSION_LABELS = {
    CONCLUSION_SKIP: "通过（有编码在库）",
    CONCLUSION_OK: "通过（必填项齐全）",
    CONCLUSION_WARN: "需补项",
    CONCLUSION_BAD: "不通过",
}

REVIEW_RESULT_COLUMNS = ("预审结论", "缺项提示")

HEADER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("code", re.compile(r"(物料)?(编码|编号|代码|料号)")),
    ("name", re.compile(r"(物料)?(名称|说明|描述|品名|物品)")),
    ("spec", re.compile(r"(规格型号|规格|型号)")),
    ("unit", re.compile(r"(计量)?单位")),
    ("quantity", re.compile(r"(请购|申报|采购)?数量")),
)

# ---- 分类关键词 ----

VALVE_TYPE_PATTERN = re.compile(
    r"球阀|闸阀|截止阀|止回阀|蝶阀|隔膜阀|呼吸阀|疏水阀|调节阀|旋塞阀"
    r"|减压阀|安全阀|电磁阀|角阀|底阀|针阀|排污阀|柱塞阀"
)
# 含"阀"但不是阀门本体的配件词
VALVE_PART_PATTERN = re.compile(r"阀座|阀芯|阀杆|阀体|阀片|阀板|阀盖")

FLANGE_TYPE_PATTERN = re.compile(
    r"WN|SO|PL|BL|带颈对焊|带颈平焊|板式平焊|法兰盖|对焊法兰|平焊法兰",
    re.IGNORECASE,
)
FLANGE_WORD = re.compile(r"法兰")
FLANGE_INSTALL_PATTERN = re.compile(r"法兰(安装|连接|接口|面)")

INSTRUMENT_PATTERN = re.compile(
    r"变送器|液位计|流量计|压力表|压力变送|传感器|检测仪|控制器|探头|护套"
    r"|视镜|过滤网|过滤器|pH|PH|分析仪器|电极"
)

# ---- 必填项提取 ----

DN_PATTERN = re.compile(r"DN\s*[0-9]{1,3}", re.IGNORECASE)
PN_PATTERN = re.compile(r"PN\s*[0-9]{1,3}", re.IGNORECASE)
MPA_PATTERN = re.compile(r"[0-9]+(\.[0-9]+)?\s*(MPa|兆帕|公斤)", re.IGNORECASE)
SEALING_PATTERN = re.compile(r"\b(RF|FF|MFM|RJ)\b", re.IGNORECASE)
STANDARD_PATTERN = re.compile(r"\b(HG|GB)(/T)?\b", re.IGNORECASE)
JB_PATTERN = re.compile(r"\bJB\b", re.IGNORECASE)
MODEL_TOKEN_PATTERN = re.compile(r"\b[A-Z]{1,4}[0-9][0-9A-Z]*(?:-[0-9]{1,4}[A-Z]*)?\b")
MATERIAL_PATTERN = re.compile(
    r"20#|A105|Q235B|WCB|碳钢|304|316|316L|球墨铸铁|衬氟|衬四氟|铬13|Cr13"
    r"|双相钢|合金钢|铜|铝|钛",
    re.IGNORECASE,
)
DRIVE_PATTERN = re.compile(r"气动|电动|液动")
FULLWIDTH_PATTERN = re.compile(r"[－—　（）｛｝［］：；“”‘’、，]")
BRAND_PATTERN = re.compile(
    r"E\+H|恩德斯豪斯|罗斯蒙特|艾默生|西门子|川仪|重庆川仪|横河|ABB|丹纳赫|哈希"
    r"|梅特勒|托利多|天康|上仪|麦克|维萨拉|德威尔|科氏|图尔克|倍加福| ifm",
    re.IGNORECASE,
)
# 无任何尺寸/型号/材质的裸词，判规格不足
NUDE_SPEC_WORDS = re.compile(
    r"^(螺丝|螺栓|螺母|阀门|法兰|弯头|接头|轴承|皮带|垫片|法兰盖)$"
)

# 型号后缀到 PN 的推断（GB/T 32808：-25 即 PN25）
PRESSURE_INFER_PATTERN = re.compile(r"-(10|16|25|40|63|100)(?=[A-Z]{0,2}$)")


def _unrecognized(message: str) -> ProcurementOperationError:
    return ProcurementOperationError(
        422, message, ProcurementErrorCode.INVALID_TABLE
    )


@dataclass(frozen=True)
class CatalogEntry:
    """编码库比对条目（已过滤删除行）。"""

    code: str
    description: str
    rule_model: str
    unit: str

    @property
    def searchable(self) -> str:
        return f"{self.description}{self.rule_model}"


@dataclass
class ReviewRowResult:
    row_number: int
    material_code: str
    material_name: str
    spec: str
    unit: str
    category: str
    conclusion: str
    issues: list[str] = field(default_factory=list)
    suggestion: str = ""
    suspected_code: str = ""
    notes: list[str] = field(default_factory=list)


@dataclass
class PlanReviewResult:
    file_name: str
    sheet_name: str
    header_row: int
    rows: list[ReviewRowResult]
    skipped_rows: int
    mapping_issue: str | None = None

    @property
    def counts(self) -> dict[str, int]:
        counts = {key: 0 for key in CONCLUSION_LABELS}
        for row in self.rows:
            counts[row.conclusion] += 1
        return counts


class _CatalogIndex:
    """编码库内存索引：精确编码、模糊名称检索。"""

    def __init__(self, entries: list[CatalogEntry]) -> None:
        self.by_code = {entry.code: entry for entry in entries}
        self.entries = entries

    def nearest_by_name(
        self, name: str, spec: str
    ) -> tuple[CatalogEntry, float] | None:
        text = f"{name}{spec}".strip()
        if not text:
            return None
        best: tuple[float, CatalogEntry] | None = None
        for entry in self.entries:
            score = SequenceMatcher(
                None, text.casefold(), entry.searchable.casefold()
            ).ratio()
            if best is None or score > best[0]:
                best = (score, entry)
        if best is None or best[0] < NAME_MATCH_THRESHOLD:
            return None
        return best[1], best[0]

    def nearest_by_code(self, code: str) -> CatalogEntry | None:
        best: tuple[int, CatalogEntry] | None = None
        for entry in self.entries:
            distance = _levenshtein(code, entry.code)
            if best is None or distance < best[0]:
                best = (distance, entry)
        if best is None or best[0] > CODE_EDIT_DISTANCE_LIMIT:
            return None
        return best[1]


def _levenshtein(left: str, right: str) -> int:
    if left == right:
        return 0
    if not left:
        return len(right)
    if not right:
        return len(left)
    previous = list(range(len(right) + 1))
    for i, lchar in enumerate(left, start=1):
        current = [i]
        for j, rchar in enumerate(right, start=1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (lchar != rchar),
                )
            )
        previous = current
    return previous[-1]


def _cell_text(worksheet: Worksheet, row: int, column: int | None) -> str:
    if column is None or row > worksheet.max_row:
        return ""
    value = worksheet.cell(row=row, column=column).value
    if value is None:
        return ""
    return str(value).strip()


def _row_is_empty(worksheet: Worksheet, row: int, max_column: int) -> bool:
    return all(
        worksheet.cell(row=row, column=column).value in (None, "")
        for column in range(1, max_column + 1)
    )


def _open_workbook(content: bytes) -> Worksheet:
    """打开上传工作簿的可用工作表（与表格补价同口径的规模防护）。"""
    try:
        workbook = load_workbook(io.BytesIO(content), data_only=True)
    except Exception as exc:  # noqa: BLE001 - openpyxl 抛裸 Exception
        raise _unrecognized("文件不是有效的 Excel 表格") from exc
    visible = [s for s in workbook.worksheets if s.sheet_state == "visible"]
    if not visible:
        raise _unrecognized("工作簿没有可见的可用工作表")
    worksheet = visible[0]
    if worksheet.max_row > MAX_SHEET_ROWS:
        raise _unrecognized(f"工作表超过 {MAX_SHEET_ROWS} 行，请拆分后再预审")
    return worksheet


def _find_header(worksheet: Worksheet) -> tuple[int, dict[str, int]]:
    """扫描表头：编码与名称列必须同时识别到。"""
    max_column = min(worksheet.max_column or 1, 40)
    best_row = 1
    best_key = (-1, -1)
    for row in range(1, min(30, worksheet.max_row) + 1):
        values = [
            str(worksheet.cell(row=row, column=column).value or "")
            for column in range(1, max_column + 1)
        ]
        non_empty = sum(1 for value in values if value)
        score = 0
        found: dict[str, int] = {}
        for role, pattern in HEADER_PATTERNS:
            for column, value in enumerate(values, start=1):
                if column in found.values():
                    continue
                if pattern.search(value):
                    found[role] = column
                    break
        score = len(found) * 2 + (3 if "code" in found else 0)
        if ("code" in found and "name" in found) and (score, non_empty) > best_key:
            best_key = (score, non_empty)
            best_row = row
    headers: dict[str, int] = {}
    values = [
        str(worksheet.cell(row=best_row, column=column).value or "")
        for column in range(1, max_column + 1)
    ]
    for role, pattern in HEADER_PATTERNS:
        for column, value in enumerate(values, start=1):
            if column in headers.values():
                continue
            if pattern.search(value):
                headers[role] = column
                break
    if "code" not in headers or "name" not in headers:
        raise _unrecognized("未能识别物料编码列和物料名称列，请检查表头")
    return best_row, headers


def _classify(name: str, spec: str) -> str:
    text = f"{name} {spec}"
    if VALVE_TYPE_PATTERN.search(text) and not VALVE_PART_PATTERN.search(text):
        return "valve"
    if FLANGE_WORD.search(text) and FLANGE_TYPE_PATTERN.search(text):
        return "flange"
    if FLANGE_WORD.search(text) and not FLANGE_INSTALL_PATTERN.search(text):
        return "flange"
    if INSTRUMENT_PATTERN.search(text):
        return "instrument"
    return "plain"


def _extract_model(text: str) -> str:
    """型号=含数字的字母数字代码；HG/GB/RF 等标准与密封面词不能顶替型号。"""
    exclude = {
        "HG", "GB", "JB", "RF", "FF", "MFM", "RJ", "DN", "PN",
        "SO", "PL", "WN", "BL",
    }
    for match in MODEL_TOKEN_PATTERN.finditer(text):
        token = match.group(0).upper()
        head = re.match(r"[A-Z]+", token)
        if head and head.group(0) in exclude:
            continue
        return match.group(0)
    return ""


def _infer_pressure(model: str) -> str:
    match = PRESSURE_INFER_PATTERN.search(model.upper())
    if match:
        return f"PN{match.group(1)}（按型号推断请确认）"
    return ""


def _review_valve(
    name: str, spec: str, unit: str, issues: list[str], notes: list[str]
) -> None:
    text = f"{name} {spec}"
    model = _extract_model(text)
    if not model:
        issues.append("阀门型号（必须含数字的型号代码，HG/GB/RF 不能顶替型号）")
    pressure = ""
    pn = PN_PATTERN.search(text)
    mpa = MPA_PATTERN.search(text)
    if pn:
        pressure = pn.group(0).upper()
    elif mpa:
        pressure = mpa.group(0)
        notes.append(f"压力按 {pressure} 折算 PN 记录")
    else:
        inferred = _infer_pressure(model)
        if inferred:
            pressure = inferred.split("（")[0]
            notes.append(f"压力 {inferred}")
        else:
            issues.append("公称压力 PN（也可写 MPa/公斤）")
    if not DN_PATTERN.search(text):
        issues.append("公称通径 DN（如 DN50）")
    if not SEALING_PATTERN.search(text):
        issues.append("密封面形式（RF/FF/MFM/RJ）")
    if not MATERIAL_PATTERN.search(text):
        issues.append("阀体材质（碳钢/304/316L/WCB/衬氟等）")
    if JB_PATTERN.search(text):
        issues.append("执行标准写了 JB：机械部标准已停采，请改 HG/GB")
    elif not STANDARD_PATTERN.search(text):
        issues.append("执行标准（HG/GB，非标须注明）")
    if not unit:
        issues.append("计量单位")


def _review_flange(
    name: str, spec: str, unit: str, issues: list[str], notes: list[str]
) -> None:
    text = f"{name} {spec}"
    flange_type = FLANGE_TYPE_PATTERN.search(text)
    if not flange_type:
        issues.append("法兰类型（WN/SO/PL/BL）")
    if not DN_PATTERN.search(text):
        issues.append("公称通径 DN（如 DN80）")
    if not PN_PATTERN.search(text) and not MPA_PATTERN.search(text):
        issues.append("压力等级 PN")
    if not SEALING_PATTERN.search(text):
        issues.append("密封面形式（RF/FF）")
    material = MATERIAL_PATTERN.search(text)
    if not material:
        issues.append("材质（20#/304/316L/Q235B）")
    if JB_PATTERN.search(text):
        issues.append("执行标准写了 JB：机械部标准已停采，请改 HG/GB")
    elif not STANDARD_PATTERN.search(text):
        issues.append("执行标准（HG/GB）")
    # 材质匹配硬规定：WN/SO 锻制法兰只收 20# 锻钢/A105，Q235B 仅用于 PL 板式平焊。
    if flange_type and material:
        kind = flange_type.group(0).upper()
        value = material.group(0).upper()
        forged = kind in {"WN", "SO"} or "带颈" in flange_type.group(0)
        if forged and value == "Q235B":
            issues.append(
                "带颈对焊/带颈平焊为锻制法兰，材质应为 20# 锻钢或 A105，"
                "Q235B 仅用于 PL 板式平焊法兰，请修改材质"
            )
    if not unit:
        issues.append("计量单位")


def _review_instrument(
    name: str, spec: str, issues: list[str], notes: list[str]
) -> None:
    text = f"{name} {spec}"
    if not _extract_model(text):
        issues.append("型号（必须写具体型号，规格描述替代不了型号）")
    if not BRAND_PATTERN.search(text):
        notes.append("请确认品牌是否已写明（仪表需品牌+型号才能确定采购对象）")


def _review_plain(
    name: str, spec: str, unit: str, issues: list[str]
) -> None:
    text = f"{name} {spec}".strip()
    bare = NUDE_SPEC_WORDS.sub("", text).strip()
    has_content = bool(
        bare
        and (
            DN_PATTERN.search(text)
            or MATERIAL_PATTERN.search(text)
            or _extract_model(text)
            or re.search(r"[0-9]", text)
        )
    )
    if not has_content:
        issues.append("规格型号（尺寸/型号/材质任一项，需能看出买什么）")
    if not unit:
        issues.append("计量单位")


def _review_row(
    row_number: int,
    code: str,
    name: str,
    spec: str,
    unit: str,
    quantity: str,
    catalog: _CatalogIndex,
) -> ReviewRowResult:
    category = _classify(name, spec)
    issues: list[str] = []
    notes: list[str] = []
    suspected = ""

    if not name:
        conclusion = CONCLUSION_BAD
        issues.append("整行无物料名称，请补名称+规格后再报")
        return ReviewRowResult(
            row_number=row_number,
            material_code=code,
            material_name=name,
            spec=spec,
            unit=unit,
            category=category,
            conclusion=conclusion,
            issues=issues,
            suggestion="；".join(issues),
            suspected_code=suspected,
            notes=notes,
        )

    code_in_catalog = bool(code) and code in catalog.by_code
    if not code_in_catalog and code:
        pass  # 编码不在库的提示在下方统一给出
    # 阀门/法兰不受"编码在库直接通过"豁免；其余物料编码在库即不再校验规格。
    needs_standard_review = category in {"valve", "flange"} or not code_in_catalog

    if code and not code_in_catalog:
        near = catalog.nearest_by_name(name, spec)
        if near is not None:
            entry, score = near
            suspected = entry.code
            issues.append(
                f"编码 {code} 不在编码库；按名称+规格反查疑似 {entry.code}"
                f"（{entry.description} {entry.rule_model}，"
                f"相似度 {score:.0%}），请核对"
            )
        else:
            near_code = catalog.nearest_by_code(code)
            if near_code is not None:
                suspected = near_code.code
                issues.append(
                    f"编码 {code} 不在编码库；与在库编码 {near_code.code}"
                    f"（{near_code.description}）仅差少数几位，请核对"
                )
            else:
                issues.append("编码不在编码库；允许改用名称+规格采购，或与仓储部确认新编码")
    elif not code:
        near = catalog.nearest_by_name(name, spec)
        if near is not None:
            entry, _score = near
            issues.append(
                f"库内疑似已有同款：{entry.code}（{entry.description} "
                f"{entry.rule_model}），建议直接复用该编号，避免重码"
            )
            suspected = entry.code

    if needs_standard_review:
        if category == "valve":
            _review_valve(name, spec, unit, issues, notes)
        elif category == "flange":
            _review_flange(name, spec, unit, issues, notes)
        elif category == "instrument":
            _review_instrument(name, spec, issues, notes)
        else:
            _review_plain(name, spec, unit, issues)

    if issues:
        conclusion = CONCLUSION_WARN
    elif code_in_catalog:
        conclusion = CONCLUSION_SKIP
    else:
        conclusion = CONCLUSION_OK

    return ReviewRowResult(
        row_number=row_number,
        material_code=code,
        material_name=name,
        spec=spec,
        unit=unit,
        category=category,
        conclusion=conclusion,
        issues=issues,
        suggestion="；".join(issues),
        suspected_code=suspected,
        notes=notes,
    )


async def _load_catalog(db: AsyncSession) -> _CatalogIndex:
    from sqlalchemy import select

    result = await db.execute(
        select(MaterialCatalogRecord).where(MaterialCatalogRecord.is_deleted.is_(False))
    )
    entries = [
        CatalogEntry(
            code=record.material_code,
            description=record.material_description,
            rule_model=record.rule_model,
            unit=record.material_unit,
        )
        for record in result.scalars().all()
        if record.material_code
    ]
    return _CatalogIndex(entries)


async def preview_plan_review(
    db: AsyncSession,
    *,
    content: bytes,
    file_name: str,
) -> PlanReviewResult:
    """Excel 预审：解析 + 逐行规则审核，只读不写库。"""
    worksheet = _open_workbook(content)
    header_row, headers = _find_header(worksheet)
    max_column = min(worksheet.max_column or 1, 40)
    catalog = await _load_catalog(db)

    name_column = headers.get("name")
    code_column = headers.get("code")
    spec_column = headers.get("spec")
    unit_column = headers.get("unit")
    quantity_column = headers.get("quantity")

    rows: list[ReviewRowResult] = []
    skipped = 0
    for row in range(header_row + 1, worksheet.max_row + 1):
        if _row_is_empty(worksheet, row, max_column):
            continue
        code = _cell_text(worksheet, row, code_column)
        name = _cell_text(worksheet, row, name_column)
        spec = _cell_text(worksheet, row, spec_column)
        unit = _cell_text(worksheet, row, unit_column)
        quantity = _cell_text(worksheet, row, quantity_column)
        if not code and not name:
            skipped += 1
            continue
        rows.append(
            _review_row(row, code, name, spec, unit, quantity, catalog)
        )
    return PlanReviewResult(
        file_name=file_name,
        sheet_name=worksheet.title,
        header_row=header_row,
        rows=rows,
        skipped_rows=skipped,
    )


def fill_plan_review_workbook(
    content: bytes,
    *,
    result: PlanReviewResult,
) -> bytes:
    """在原表副本上追加「预审结论」「缺项提示」两列并返回字节流。"""
    workbook = load_workbook(io.BytesIO(content))
    worksheet = workbook[result.sheet_name]
    anchor_column = (worksheet.max_column or 1) + 1
    for offset, title in enumerate(REVIEW_RESULT_COLUMNS):
        cell = worksheet.cell(row=result.header_row, column=anchor_column + offset)
        cell.value = title
        neighbor = worksheet.cell(row=result.header_row, column=anchor_column - 1)
        setattr(cell, "_style", copy(getattr(neighbor, "_style")))
    by_row = {row.row_number: row for row in result.rows}
    for row_number, row_result in by_row.items():
        label = CONCLUSION_LABELS[row_result.conclusion]
        detail = row_result.suggestion or "；".join(row_result.notes)
        conclusion_cell = worksheet.cell(
            row=row_number, column=anchor_column
        )
        conclusion_cell.value = label
        hint_cell = worksheet.cell(row=row_number, column=anchor_column + 1)
        hint_cell.value = detail or (
            "；".join(row_result.notes) if row_result.notes else ""
        )
        neighbor = worksheet.cell(row=row_number, column=anchor_column - 1)
        for target in (conclusion_cell, hint_cell):
            setattr(target, "_style", copy(getattr(neighbor, "_style")))
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def output_file_name(file_name: str) -> str:
    stem, _, ext = file_name.rpartition(".")
    stem = stem or file_name
    return f"{stem}-预审回填.{ext or 'xlsx'}"


def _find_grid_header(grid: list[list[str]]) -> tuple[int, dict[str, int]]:
    """飞书网格的表头定位：口径与 Excel 表头扫描一致。"""
    best_row = 0
    best_found: dict[str, int] = {}
    best_key = (-1, -1)
    for index, row in enumerate(grid[:30]):
        values = [str(value) for value in row]
        non_empty = sum(1 for value in values if value)
        found: dict[str, int] = {}
        for role, pattern in HEADER_PATTERNS:
            for column, value in enumerate(values, start=1):
                if column in found.values():
                    continue
                if pattern.search(value):
                    found[role] = column
                    break
        score = len(found) * 2 + (3 if "code" in found else 0)
        if ("code" in found and "name" in found) and (score, non_empty) > best_key:
            best_key = (score, non_empty)
            best_row = index
            best_found = found
    if "code" not in best_found or "name" not in best_found:
        raise _unrecognized("未能识别物料编码列和物料名称列，请检查表头")
    return best_row, best_found


async def preview_plan_review_grid(
    db: AsyncSession,
    *,
    grid: list[list[str]],
    file_name: str,
    sheet_name: str,
) -> PlanReviewResult:
    """飞书表格来源的预审：与 Excel 同一条审核管线。"""
    header_index, headers = _find_grid_header(grid)
    catalog = await _load_catalog(db)
    rows: list[ReviewRowResult] = []
    skipped = 0
    for index in range(header_index + 1, len(grid)):
        row = grid[index]
        if not any(str(value) for value in row):

            skipped += 1
            continue

        def cell(role: str) -> str:
            column = headers.get(role)
            if column is None or column > len(row):
                return ""
            return str(row[column - 1]).strip()

        code = cell("code")
        name = cell("name")
        if not code and not name:
            skipped += 1
            continue
        rows.append(
            _review_row(
                index + 1,
                code,
                name,
                cell("spec"),
                cell("unit"),
                cell("quantity"),
                catalog,
            )
        )
    result = PlanReviewResult(
        file_name=file_name,
        sheet_name=sheet_name,
        header_row=header_index + 1,
        rows=rows,
        skipped_rows=skipped,
    )
    return result


def build_grid_review_workbook(
    grid: list[list[str]],
    *,
    result: PlanReviewResult,
) -> bytes:
    """飞书来源的回填表：原数据网格 + 预审结论两列，生成新 xlsx。"""
    from openpyxl.styles import Font

    workbook = Workbook()
    worksheet = workbook.active
    if worksheet is None:
        raise _unrecognized("工作簿没有可用工作表")
    worksheet.title = result.sheet_name or "预审结果"
    for row in grid:
        worksheet.append([str(value) for value in row])
    anchor_column = (worksheet.max_column or 1) + 1
    for offset, title in enumerate(REVIEW_RESULT_COLUMNS):
        cell = worksheet.cell(row=result.header_row, column=anchor_column + offset)
        cell.value = title
        cell.font = Font(bold=True)
    by_row = {row.row_number: row for row in result.rows}
    for row_number, row_result in by_row.items():
        worksheet.cell(row=row_number, column=anchor_column).value = (
            CONCLUSION_LABELS[row_result.conclusion]
        )
        worksheet.cell(row=row_number, column=anchor_column + 1).value = (
            row_result.suggestion or "；".join(row_result.notes)
        )
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def to_preview_schema(result: PlanReviewResult):
    """把内部 dataclass 结果转成响应 Schema。"""
    from app.modules.procurement.schemas import (
        PlanReviewPreview as PreviewSchema,
    )
    from app.modules.procurement.schemas import (
        PlanReviewRow as RowSchema,
    )

    rows = [
        RowSchema(
            row_number=row.row_number,
            material_code=row.material_code,
            material_name=row.material_name,
            spec=row.spec,
            unit=row.unit,
            category=row.category,
            conclusion=row.conclusion,
            issues=list(row.issues),
            suggestion=row.suggestion,
            suspected_code=row.suspected_code,
            notes=list(row.notes),
        )
        for row in result.rows
    ]
    return PreviewSchema(
        file_name=result.file_name,
        sheet_name=result.sheet_name,
        header_row=result.header_row,
        rows=rows,
        skipped_rows=result.skipped_rows,
        counts=result.counts,
    )
