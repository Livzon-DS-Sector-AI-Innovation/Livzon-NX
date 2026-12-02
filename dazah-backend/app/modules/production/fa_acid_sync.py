"""FA 酸化过滤 — 飞书同步脚本（独立运行）"""

import asyncio
import logging
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.sql_safety import quote_literal
from app.modules.production.feishu_sheet_source import read_text_sheet
from app.modules.production.feishu_sheet_transaction import sheet_sync_transaction

logger = logging.getLogger(__name__)

COLS = [
    ("日期", 0),
    ("批号", 1),
    ("发酵液体积（kl)", 2),
    ("发酵液含量（g/L）", 3),
    ("发酵液罐产（kg）", 4),
    ("用酸量（95-98%浓硫酸）", 5),
    ("PH（酸化后）", 6),
    ("酸化液体积（kl)", 7),
    ("理论酸化液含量（g/L）", 8),
    ("PH", 9),
    ("膜滤液体积（KL）", 10),
    ("膜滤液含量（g/L）", 11),
    ("膜滤液产品量（kg）", 12),
    ("膜滤液产品总量（kg）", 13),
    ("本批低单位含量（g/L）", 14),
    ("本批低单位体积（KL）", 15),
    ("本批低单位苯产品（kg）", 16),
    ("本批低单位量（kg）", 17),
    ("上批套用低单位量（kg）", 18),
    ("批收率", 19),
    ("顶洗前体积（kl）", 20),
    ("尾液含量（g/L）", 21),
    ("渣含量（g/L）", 22),
    ("体积（罐渣+膜渣（kl）", 23),
    ("渣产品量（kg）", 24),
    ("渣损失率（渣苯丙量/罐产）", 25),
    ("渣体积/发酵液体积", 26),
    ("酸化液/发酵液体积", 27),
    ("滤液体积/发酵液体积", 28),
    ("平衡率", 29),
    ("消泡剂使用量（L）", 30),
]
PCT_COLS = {
    "批收率",
    "渣损失率（渣苯丙量/罐产）",
    "渣体积/发酵液体积",
    "酸化液/发酵液体积",
    "滤液体积/发酵液体积",
    "平衡率",
}


def _g(row: Any, i: Any) -> Any:
    return str(row[i]).strip() if i < len(row) else ""


def _pd(raw: str) -> str | None:
    m = re.match(r"(\d+)月(\d+)日", raw.strip())
    if not m:
        return None
    return f"{2025 if int(m.group(1)) == 12 else 2026}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"  # noqa: E501


def _n(v: str) -> str:
    v = v.strip().rstrip("%")
    if not v or v in ("-", "#DIV/0!"):
        return "NULL"
    try:
        return str(float(v))
    except Exception:
        return "NULL"


def _p(v: str) -> str:
    v = v.strip()
    if not v or v == "-":
        return "NULL"
    try:
        n = float(v)
        if 0 < n < 1:
            return quote_literal(f"{round(n * 100)}%")
        if n > 1:
            return quote_literal(f"{round(n)}%")
        return quote_literal(v)
    except Exception:
        return quote_literal(v)


async def run(session: AsyncSession) -> Any:
    from app.modules.production.fa_feishu_scheduler import (
        FA_ACIDIFICATION_SHEET,
        _get_fa_spreadsheet_config,
    )

    cfg = await _get_fa_spreadsheet_config(session)
    rows = await read_text_sheet(
        app_id=cfg["app_id"],
        app_secret=cfg["app_secret"],
        spreadsheet_token=cfg["spreadsheet_token"],
        sheet_id=FA_ACIDIFICATION_SHEET,
    )
    logger.info(f"Read {len(rows)} rows from feishu")

    records: list[dict[str, Any]] = []
    cur_date: str | None = None
    cur_batch: str | None = None
    in_data = False
    for row in rows:
        c0, c1 = _g(row, 0), _g(row, 1)
        if not in_data:
            if re.match(r"\d+月\d+日", c0) and re.match(r"FA-EX\d+", c1):
                in_data = True
            else:
                continue
        if re.match(r"\d+月$|26年\d+月$", c0):
            continue
        if re.search(r"年.*月平均值|年年平均值", " ".join(row)):
            continue
        if not c0 and not c1 and not _g(row, 2):
            continue

        if c0 and re.match(r"\d+月\d+日", c0):
            cur_date = c0
        if c1 and re.match(r"FA-EX\d+$", c1):
            cur_batch = c1

        rec: dict[str, Any] = {}
        for name, idx in COLS:
            v = _g(row, idx)
            if name in PCT_COLS:
                rec[name] = _p(v) if v else "NULL"
            elif name == "日期":
                date_value = _pd(cur_date) if cur_date else None
                rec[name] = quote_literal(date_value) if date_value else "NULL"
            elif name == "批号":
                rec[name] = quote_literal(cur_batch) if cur_batch else "NULL"
            else:
                rec[name] = _n(v) if v else "NULL"
        records.append(rec)

    if not records:
        return {"total_rows": 0, "batches": 0}

    # Mark _is_first
    lb = ""
    for r in records:
        bv = r["批号"].strip("'")
        r["_is_first"] = bv != lb
        lb = bv

    # DELETE + INSERT
    await session.execute(text("DELETE FROM production.fa_acidification_records"))
    await session.flush()
    col_names = [c[0] for c in COLS]
    for r in records:
        vals = ", ".join(r[c] for c in col_names)
        await session.execute(
            text(
                f'INSERT INTO production.fa_acidification_records ("{'", "'.join(col_names)}") VALUES ({vals})'  # noqa: E501
            )
        )
    logger.info("待提交行数：%d", len(records))

    # Count batches
    batches = sum(1 for r in records if r["_is_first"])
    return {"total_rows": len(records), "batches": batches}


async def main() -> None:
    from app.core.database import async_session_factory, engine
    from app.core.schema_guard import assert_database_schema_current

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    try:
        async with async_session_factory() as session:
            await assert_database_schema_current(session)
            async with sheet_sync_transaction(session, "fa:acidification"):
                result = await run(session)
            print(f"\n[DONE] {result}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
