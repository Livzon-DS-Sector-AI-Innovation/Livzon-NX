"""菌种排产锚点解析器：从发酵排产归档提取种子罐接种日期。

发酵排产模板（月历式，行 = 日期/时间/种子罐/接种时间/发酵罐/移种/倒罐/
放罐…，列 = 每月各日）中，菌种只关心「种子罐」行：某批次某日进种子罐
接种。菌种的「配培养基」「传斜面/上摇床」日期由此锚点按品种培养天数倒推。
"""

import re
from datetime import date
from typing import Any

# 标题：2026年11月01日～2026年11月30日103发酵美伐计划
# 兼容两种标题：美伐型（带起止日期）与 MC 型（单月无结束日期）
TITLE_RE = re.compile(
    r"(\d{4})年(\d{1,2})月(?:\d{1,2}日～\s*\d{4}年\d{1,2}月\d{1,2}日)?\s*(.+?)计划"
)

# 品种关键词 → 产品名（新品种接入时补充）
PRODUCT_KEYWORDS = {
    "美伐": "美伐他汀",
    "洛伐": "洛伐他汀",
    "MC": "霉酚酸",
}

# 品种参数：传的形式 + 传到接种的间隔天数（culture_days）+ 配培养基频率
# （media_every = 每 N 个传日配一次，一次配的供 N 天用——MC 现场为两天一配；
# 1 = 每批配一次，配日 = 传日前 1 天）
PRODUCT_TASK_PARAMS: dict[str, dict[str, Any]] = {
    "美伐他汀": {"transfer_label": "传斜面", "culture_days": 13, "media_every": 1},
    "洛伐他汀": {"transfer_label": "传斜面", "culture_days": 13, "media_every": 1},
    "霉酚酸": {"transfer_label": "上摇床", "culture_days": 2, "media_every": 2},
    "多拉菌素": {"transfer_label": "上摇床", "culture_days": 4, "media_every": 1},
    "盐酸林可霉素": {"transfer_label": "上摇床", "culture_days": 4, "media_every": 1},
    "苯丙氨酸": {"transfer_label": "上摇床", "culture_days": 4, "media_every": 1},
}

# 产品 → 排产归档 product_code
PRODUCT_CODES: dict[str, str] = {
    "美伐他汀": "MV",
    "洛伐他汀": "LV",
    "霉酚酸": "MC",
}

TASK_MEDIA = "media"  # 配培养基
TASK_TRANSFER = "transfer"  # 传斜面 / 上摇床
TASK_INOCULATION = "inoculation"  # 种子罐接种（锚点参考行）
LABEL_MEDIA = "配培养基"
LABEL_INOCULATION = "种子罐接种"

# 种子罐批号：'MV-26098/099'（双批号保持整体）
SEED_BATCH_RE = re.compile(r"^(?:MV|LV|FA|DR|MC)-\d{3,6}(?:/\d{1,6})?$")


class SeedScheduleParseError(ValueError):
    """排产模板解析失败（未知品种 / 无种子罐行等）。"""


def _resolve_product(title_tail: str) -> str:
    for keyword, product in PRODUCT_KEYWORDS.items():
        if keyword in title_tail:
            return product
    raise SeedScheduleParseError(f"排产模板品种暂未接入：{title_tail.strip()}")


def _cell_seed_batch(cell: Any) -> str | None:
    """种子罐单元格 → 批次号（双批号保持整体，如 MV-26105/106）。"""
    text = re.sub(r"\s+", "", str(cell or ""))
    if not SEED_BATCH_RE.match(text):
        return None
    return text


def _day_by_col(row: list[Any]) -> dict[int, int]:
    """日期表头行（前几列内含'日期'标签，单元格为 float 数字）→ 列 → 日。

    真实模板里首列可能是空合并格，'日期'标签在第 1~3 列内。
    """
    label_col: int | None = None
    for index in range(min(3, len(row))):
        cell = str(row[index]).strip() if row[index] is not None else ""
        if "日期" in cell or "序号" in cell:
            label_col = index
            break
    if label_col is None:
        return {}
    mapping: dict[int, int] = {}
    for col_index, cell in enumerate(row[label_col + 1 :], start=label_col + 1):
        try:
            value = int(float(str(cell)))
        except (TypeError, ValueError):
            continue
        if 1 <= value <= 31:
            mapping[col_index] = value
    return mapping


def parse_seed_culture_schedule(
    rows: list[list[Any]],
) -> dict[str, Any]:
    """解析发酵排产归档行 → 种子罐接种锚点。

    返回 {product_name, products, blocks: [{year, month, product_name, anchors}]}；
    他汀文件美伐/洛伐转产时每块各带品种，generate 按品种过滤。
    锚点 date = 种子罐接种日，batches = 当日进种子罐的批次列表。
    """
    titles: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        if not row:
            continue
        match = TITLE_RE.search(str(row[0]).strip())
        if match is None:
            continue
        year, month = int(match.group(1)), int(match.group(2))
        product = _resolve_product(match.group(3))
        titles.append(
            {
                "row_index": index,
                "year": year,
                "month": month,
                "product_name": product,
            }
        )

    if not titles:
        raise SeedScheduleParseError(
            "未找到发酵排产标题行（如：2026年11月01日～…计划）"
        )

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
        seed_row: list[Any] | None = None
        qty_row: list[Any] | None = None
        for row in segment:
            if not row:
                continue
            first = str(row[0]).strip() if row[0] is not None else ""
            if not day_by_col:
                day_by_col = _day_by_col(row)
                if day_by_col:
                    continue
            if (
                first in ("种子罐", "一级种子罐")
                and seed_row is None
            ):
                seed_row = row
            if first == "接种量" and qty_row is None:
                qty_row = row

        anchors: list[dict[str, Any]] = []
        if seed_row is not None and day_by_col:
            by_date: dict[date, dict[str, Any]] = {}
            for col_index, cell in enumerate(seed_row):
                day = day_by_col.get(col_index)
                if day is None:
                    continue
                batch = _cell_seed_batch(cell)
                if batch is None:
                    continue
                anchor_date = date(title["year"], title["month"], day)
                slot = by_date.setdefault(anchor_date, {"batches": []})
                slot["batches"].append(batch)
                if qty_row is not None and col_index < len(qty_row):
                    q = str(qty_row[col_index] or "").strip()
                    if q:
                        try:
                            slot["quantity"] = float(q)
                        except (TypeError, ValueError):
                            pass
            anchors = [
                {
                    "date": anchor_day,
                    "batches": slot["batches"],
                    "quantity": slot.get("quantity"),
                }
                for anchor_day, slot in sorted(by_date.items())
            ]

        if anchors:
            blocks.append(
                {
                    "year": title["year"],
                    "month": title["month"],
                    "product_name": title["product_name"],
                    "anchors": anchors,
                }
            )

    products = sorted({t["product_name"] for t in titles})
    return {
        "product_name": products[0] if products else None,
        "products": products,
        "blocks": blocks,
    }
