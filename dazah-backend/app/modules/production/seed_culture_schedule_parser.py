"""菌种排产解析器：从排产 Excel 归档行解析「配」「传」任务清单。

排产模板为月历式（行 = 任务类型，列 = 每月各日，单元格 = 批次编号）：

    2026年11月01日～2026年11月30日103发酵美伐计划
                1	2	3	...	30
    配	配105/106		配107	...
    传	传006	传105/106	传107	...
    种子罐	...（发酵侧信息，不进菌种清单）
    接种量	...

只解析「配」「传」两行；每个单元格可含复合编号（'配105/106' → 105、106
两批），换行拆分的编号（'配108\\n/109'）先去空白再拆。
"""

import re
from datetime import date
from typing import Any

# 标题：2026年11月01日～2026年11月30日103发酵美伐计划
TITLE_RE = re.compile(
    r"(\d{4})年(\d{1,2})月\d{1,2}日～\s*\d{4}年\d{1,2}月\d{1,2}日\s*(.+?)计划"
)

# 品种关键词 → 产品名（新品种接入时补充）
PRODUCT_KEYWORDS = {
    "美伐": "美伐他汀",
    "洛伐": "洛伐他汀",
}

# 产品 → 「传」行的展示名（斜面品种传斜面 / 摇瓶品种上摇床）
TRANSFER_LABELS: dict[str, str] = {
    "美伐他汀": "传斜面",
    "洛伐他汀": "传斜面",
    "多拉菌素": "上摇床",
    "盐酸林可霉素": "上摇床",
    "苯丙氨酸": "上摇床",
}

# 产品 → 排产归档 product_code
PRODUCT_CODES: dict[str, str] = {
    "美伐他汀": "MV",
    "洛伐他汀": "LV",
}

TASK_MEDIA = "media"  # 配培养基
TASK_TRANSFER = "transfer"  # 传斜面 / 上摇床
LABEL_MEDIA = "配培养基"


class SeedScheduleParseError(ValueError):
    """排产模板解析失败（未知品种 / 无配传行等）。"""


def _cell_batch_nos(cell: Any, prefix: str) -> list[str]:
    """单元格 → 编号列表：'配105/106' → ['105','106']；'配108\\n/109' 先去空白。"""
    text = re.sub(r"\s+", "", str(cell or ""))
    if not text.startswith(prefix):
        return []
    body = text[len(prefix) :]
    return [part for part in body.split("/") if part]


def _is_day_header_row(row: list[Any]) -> bool:
    """日期表头行：除首列外全为 1..31 的整数，且至少 3 个。"""
    if not row:
        return False
    days: list[int] = []
    for cell in row[1:]:
        text = str(cell).strip() if cell is not None else ""
        if not text:
            continue
        if not text.isdigit():
            return False
        value = int(text)
        if not 1 <= value <= 31:
            return False
        days.append(value)
    return len(days) >= 3


def _resolve_product(title_tail: str) -> str:
    for keyword, product in PRODUCT_KEYWORDS.items():
        if keyword in title_tail:
            return product
    raise SeedScheduleParseError(f"排产模板品种暂未接入：{title_tail.strip()}")


def parse_seed_culture_schedule(
    rows: list[list[Any]],
) -> dict[str, Any]:
    """解析排产归档行 → {product_name, blocks: [{year, month, tasks}]}。

    支持一份文件竖排多个月块；「种子罐」「接种量」等发酵侧行不解析。
    """
    # 1. 全表扫描标题行，确定月块边界
    titles: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        if not row:
            continue
        match = TITLE_RE.search(str(row[0]).strip())
        if match is None:
            continue
        year, month = int(match.group(1)), int(match.group(2))
        product = _resolve_product(match.group(3))
        if titles and titles[-1]["product_name"] != product:
            raise SeedScheduleParseError("一份文件内出现多个品种的排产块，暂不支持")
        titles.append(
            {"row_index": index, "year": year, "month": month, "product_name": product}
        )
    if not titles:
        raise SeedScheduleParseError(
            "未找到菌种排产标题行（如：2026年11月01日～…计划）"
        )

    product_name = titles[0]["product_name"]
    transfer_label = TRANSFER_LABELS.get(product_name)
    if transfer_label is None:
        raise SeedScheduleParseError(f"品种传代形式未配置：{product_name}")

    # 2. 按标题切块，块内找日期表头行 + 「配」「传」行
    blocks: list[dict[str, Any]] = []
    for block_index, title in enumerate(titles):
        seg_start = title["row_index"] + 1
        seg_end = (
            titles[block_index + 1]["row_index"]
            if block_index + 1 < len(titles)
            else len(rows)
        )
        segment = rows[seg_start:seg_end]

        day_by_col: dict[int, int] = {}
        media_row: list[Any] | None = None
        transfer_row: list[Any] | None = None
        for row in segment:
            if not row:
                continue
            first = str(row[0]).strip() if row[0] is not None else ""
            if not day_by_col and _is_day_header_row(row):
                for col_index, cell in enumerate(row[1:], start=1):
                    text = str(cell).strip() if cell is not None else ""
                    if text.isdigit():
                        day_by_col[col_index] = int(text)
                continue
            if first == "配" and media_row is None:
                media_row = row
            elif first == "传" and transfer_row is None:
                transfer_row = row
        if not day_by_col:
            continue  # 块内无日期表头（如旧版发酵侧模板），跳过

        tasks: list[dict[str, Any]] = []
        for task_type, prefix, label, source_row in (
            (TASK_MEDIA, "配", LABEL_MEDIA, media_row),
            (TASK_TRANSFER, "传", transfer_label, transfer_row),
        ):
            if source_row is None:
                continue
            for col_index, cell in enumerate(source_row):
                if col_index not in day_by_col:
                    continue
                for batch_no in _cell_batch_nos(cell, prefix):
                    tasks.append(
                        {
                            "task_date": date(
                                title["year"], title["month"], day_by_col[col_index]
                            ),
                            "task_type": task_type,
                            "label": label,
                            "batch_no": batch_no,
                        }
                    )
        tasks.sort(key=lambda t: (t["task_date"], t["task_type"], t["batch_no"]))
        blocks.append({"year": title["year"], "month": title["month"], "tasks": tasks})

    return {
        "product_name": product_name,
        "transfer_label": transfer_label,
        "blocks": blocks,
    }
