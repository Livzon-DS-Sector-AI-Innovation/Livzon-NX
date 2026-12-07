"""FA 苯丙氨酸 — 发酵液放罐 飞书表格同步

从飞书电子表格子表读取数据，解析主批/子批两层结构，upsert 到 fa_fermentation_batches +
        fa_fermentation_sub_batches。

spreadsheet_token / app_id / app_secret 由调用方从数据库 production_feishu_configs
        表读取后传入。
"""
import asyncio
import logging
import re
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.sql_safety import quote_literal
from app.modules.production.feishu_sheet_source import read_text_sheet
from app.modules.production.feishu_sheet_transaction import sheet_sync_transaction

logger = logging.getLogger(__name__)

# ========== 飞书配置 ==========
SHEET_ID = "0ZjmOv"



def _get(row: list[Any], idx: int) -> str:
    """安全取列值"""
    if idx < len(row):
        return str(row[idx]).strip()
    return ""


def _parse_date(raw: str) -> str | None:
    """中文日期 → ISO 格式：12月27日 → 2025-12-27（年份由上下文确定）"""
    raw = raw.strip()
    m = re.match(r"(\d+)月(\d+)日", raw)
    if not m:
        return None
    month = int(m.group(1))
    day = int(m.group(2))
    # 12 月 → 2025，其余 → 2026
    year = 2025 if month == 12 else 2026
    return f"{year}-{month:02d}-{day:02d}"


def _safe_num(val: str) -> str:
    """安全转数值 → SQL 字面量"""
    val = val.strip().rstrip("%")
    if not val or val == "-":
        return "NULL"
    try:
        return str(float(val))
    except ValueError:
        return "NULL"


def _safe_pct(val: str) -> str:
    """百分比列：飞书 API 返回 0.39 → 转为 39% 字符串"""
    val = val.strip()
    if not val or val == "-":
        return "NULL"
    try:
        n = float(val)
        if 0 < n < 1:
            return quote_literal(f"{round(n * 100)}%")
        return quote_literal(val)
    except ValueError:
        return quote_literal(val)


async def sync_fermentation(
    session: AsyncSession, spreadsheet_token: str, app_id: str, app_secret: str
) -> Any:
    """主同步函数"""
    logger.info("FA 发酵液放罐同步开始...")

    # 1. 读取飞书数据
    rows = await read_text_sheet(
        app_id=app_id,
        app_secret=app_secret,
        spreadsheet_token=spreadsheet_token,
        sheet_id=SHEET_ID,
    )
    logger.info(f"飞书读取完成，共 {len(rows)} 行")

    # 2. 解析数据
    batches: list[dict[str, Any]] = []  # 主批
    sub_batches: list[dict[str, Any]] = []  # 子批

    current_date: str | None = None  # 继承合并单元格的日期（Row A）
    current_tank: str | None = None  # 继承合并单元格的罐号（Row B）

    for row in rows:
        col_a = _get(row, 0)  # 放罐日期
        col_b = _get(row, 1)  # 发酵罐号
        col_c = _get(row, 2)  # 发酵批号
        col_d = _get(row, 3)  # 放罐体积
        col_e = _get(row, 4)  # 放罐含量
        col_f = _get(row, 5)  # 放罐批总量(kg) — 子批自身重量
        col_g = _get(row, 6)  # 放罐批总量（kg）— 主批汇总
        col_h = _get(row, 7)  # 电导
        col_i = _get(row, 8)  # 调酸量
        col_j = _get(row, 9)  # 滤速
        col_k = _get(row, 10)  # 湿固
        col_l = _get(row, 11)  # 产量
        col_m = _get(row, 12)  # 收率

        # 继承合并单元格
        if col_a:
            current_date = col_a
        if col_b and re.match(r"FA-EX\d+$", col_b):
            current_tank = col_b

        # 跳过：标题行、表头行、月份分隔行、空行、月度汇总行
        if col_a in ("", None) and col_b in ("", None) and col_c in ("", None):
            continue
        if re.match(r"^\d+月$", col_a):
            continue
        if re.search(r"年.*月平均值|年年平均值|放罐统计|放罐日期", " ".join(row)):
            continue

        # 主批行：col_b 匹配 FA-EX 模式且 col_c 为空
        if col_b and re.match(r"FA-EX\d+$", col_b) and not col_c:
            # 检测格式：col_d 有数值 → Format B（有体积/含量）
            vol_d = _safe_num(col_d)
            has_parent_vol = vol_d != "NULL"

            batch = {
                "罐号": col_b,
                "日期": _parse_date(current_date) if current_date else None,
                "体积": _safe_num(col_d) if has_parent_vol else "NULL",
                "含量": _safe_num(col_e) if has_parent_vol else "NULL",
                "自身总量": _safe_num(col_f) if has_parent_vol else "NULL",
                # 汇总总量：Format A 用 col_g，Format B 也用 col_g
                "汇总总量": _safe_num(col_g) if col_g else "NULL",
                "电导": _safe_num(col_h),
                "调酸": _safe_num(col_i),
                "滤速": _safe_num(col_j),
                "湿固": _safe_pct(col_k),
                "产量": _safe_num(col_l),
                "收率": _safe_pct(col_m),
            }
            batches.append(batch)
            continue

        # 子批行：col_c 匹配 FA-EX + C/D 后缀
        if col_c and re.match(r"FA-EX\d+[CD]$", col_c):
            sub = {
                "批号": col_c,
                "父罐号": current_tank or col_c[:-1],
                "后缀": col_c[-1],
                "体积": _safe_num(col_d),
                "含量": _safe_num(col_e),
                "批总量": _safe_num(col_f),
            }
            sub_batches.append(sub)

    logger.info(f"解析完成：{len(batches)} 主批 + {len(sub_batches)} 子批")

    # 3. 写入数据库（UPSERT）
    created_b, updated_b = 0, 0
    for b in batches:
        date_val = quote_literal(b["日期"]) if b["日期"] else "NULL"
        tank_val = quote_literal(b["罐号"])
        sql = text(f"""
            INSERT INTO production.fa_fermentation_batches
                ("发酵罐号", "放罐日期", "放罐体积_kl", "放罐含量_gL",
                 "主批自身总量_kg", "汇总总量_kg", "电导_uscm", "调酸量_L",
                 "酸化液滤速_ml10min", "发酵液湿固", "产量", "收率")
            VALUES ({tank_val}, {date_val}, {b["体积"]}, {b["含量"]},
                    {b["自身总量"]}, {b["汇总总量"]}, {b["电导"]}, {b["调酸"]},
                    {b["滤速"]}, {b["湿固"]}, {b["产量"]}, {b["收率"]})
            ON CONFLICT ("发酵罐号") DO UPDATE SET
                "放罐日期" = EXCLUDED."放罐日期",
                "放罐体积_kl" = EXCLUDED."放罐体积_kl",
                "放罐含量_gL" = EXCLUDED."放罐含量_gL",
                "主批自身总量_kg" = EXCLUDED."主批自身总量_kg",
                "汇总总量_kg" = EXCLUDED."汇总总量_kg",
                "电导_uscm" = EXCLUDED."电导_uscm",
                "调酸量_L" = EXCLUDED."调酸量_L",
                "酸化液滤速_ml10min" = EXCLUDED."酸化液滤速_ml10min",
                "发酵液湿固" = EXCLUDED."发酵液湿固",
                "产量" = EXCLUDED."产量",
                "收率" = EXCLUDED."收率",
                updated_at = now()
        """)
        result = await session.execute(sql)
        rowcount = int(getattr(result, "rowcount", 0) or 0)
        if rowcount > 0:
            updated_b += 1
        else:
            created_b += 1

    created_s, updated_s = 0, 0
    for s in sub_batches:
        batch_val = quote_literal(s["批号"])
        parent_val = quote_literal(s["父罐号"])
        suffix_val = quote_literal(s["后缀"])
        # 主键没有数据库默认值（模型上的默认值只对 ORM 生效），原生 upsert 自带 id
        sub_id = quote_literal(uuid4().hex)
        sql = text(f"""
            INSERT INTO production.fa_fermentation_sub_batches
                (id, "发酵批号", "父发酵罐号", "子批后缀", "放罐体积_kl", "放罐含量_gL",
        "批总量_kg")
            VALUES ({sub_id}, {batch_val}, {parent_val}, {suffix_val},
                    {s["体积"]}, {s["含量"]}, {s["批总量"]})
            ON CONFLICT ("父发酵罐号", "子批后缀") DO UPDATE SET
                "发酵批号" = EXCLUDED."发酵批号",
                "放罐体积_kl" = EXCLUDED."放罐体积_kl",
                "放罐含量_gL" = EXCLUDED."放罐含量_gL",
                "批总量_kg" = EXCLUDED."批总量_kg",
                updated_at = now()
        """)
        result = await session.execute(sql)
        rowcount = int(getattr(result, "rowcount", 0) or 0)
        if rowcount > 0:
            updated_s += 1
        else:
            created_s += 1

    logger.info(
        f"写入统计 — 主批: 新增{created_b}, 更新{updated_b} | "
        f"子批: 新增{created_s}, 更新{updated_s}"
    )
    return {
        "batches": len(batches),
        "sub_batches": len(sub_batches),
        "created_batches": created_b,
        "updated_batches": updated_b,
        "created_subs": created_s,
        "updated_subs": updated_s,
    }


async def main() -> None:
    from app.core.database import async_session_factory, engine
    from app.core.schema_guard import assert_database_schema_current
    from app.modules.production.fa_feishu_scheduler import _get_fa_spreadsheet_config

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    try:
        async with async_session_factory() as session:
            await assert_database_schema_current(session)
            async with sheet_sync_transaction(session, "fa:fermentation"):
                cfg = await _get_fa_spreadsheet_config(session)
                result = await sync_fermentation(
                    session, cfg["spreadsheet_token"], cfg["app_id"], cfg["app_secret"]
                )
            print(f"\n[DONE] {result}")
            print(
                f"  Parent batches: {result['batches']} "
                f"(new={result['created_batches']}, "
                f"updated={result['updated_batches']})"
            )
            print(
                f"  Sub batches: {result['sub_batches']} "
                f"(new={result['created_subs']}, updated={result['updated_subs']})"
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
