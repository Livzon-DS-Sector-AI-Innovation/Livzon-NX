"""Warehouse module public API.

跨模块调用的唯一入口（见 dazah-backend/AGENTS.md 跨模块边界）：
其他模块不得直接 import 本模块内部 service/repository。
"""

from __future__ import annotations

import datetime
import unicodedata
from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from sqlalchemy import Numeric, and_, cast, func, select
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement

from app.core.secrets import decrypt_secret
from app.modules.warehouse.feishu_material_pages import FEISHU_WAREHOUSE_MATERIAL_PAGES
from app.modules.warehouse.models import MaterialPageRow, MaterialPageSnapshot
from app.modules.warehouse.service import HARDWARE_DEPT_PAGE_KEYS, WarehouseService
from app.platform.identity.public_api import FeishuAppCredentials

__all__ = [
    "HARDWARE_STOCK_PAGE_KEYS",
    "HardwareStockLot",
    "HardwareStockLotLookup",
    "get_active_feishu_credentials",
    "get_finished_inbound_batches",
    "FinishedPosting",
    "finished_postings",
    "get_finished_inbound_kg_total",
    "get_finished_inbound_summary",
    "get_hardware_stock_lots_by_material_codes",
    "get_material_page_rows",
    "update_inbound_inspection_result",
]

# 五金库存地点：按批次记账、同时有「物料编号」「结存量」两列的镜像页，即各车间/库房表、
# 中央「五金」和「电仪」。入库记录/出库记录是流水，库存五金金额只有金额，都不是库存。
HARDWARE_STOCK_PAGE_KEYS: tuple[str, ...] = (
    "hardware-summary",
    "hardware-electrical",
    *sorted(HARDWARE_DEPT_PAGE_KEYS),
)
HARDWARE_STOCK_CODE_FIELD = "物料编号"
HARDWARE_STOCK_NAME_FIELD = "物料说明"
HARDWARE_STOCK_QTY_FIELD = "结存量"
HARDWARE_STOCK_UNIT_FIELD = "单位"
# 批次入库日期字段：车间子表叫「日期」，中央「五金」汇总表叫「入库日期」。
HARDWARE_STOCK_INBOUND_FIELDS = ("入库日期", "日期")
# 数据库驱动的单条语句参数上限是 32767 个，留出地点快照等参数的余量。
MAX_LOOKUP_CODES = 30000


@dataclass(frozen=True)
class HardwareStockLot:
    """五金库存的一条批次台账行：入库日期用于按新旧分桶抵扣。"""

    page_key: str
    location: str
    material_code: str
    quantity: Decimal | None
    unit: str
    material_name: str
    inbound_ms: int | None


@dataclass(frozen=True)
class HardwareStockLotLookup:
    """五金库存批次查询结果，供采购等模块做跨模块核对。"""

    lots: tuple[HardwareStockLot, ...]
    # 调用方传入的物料说明原文 → 库存里有正数结存批次的物料编号（候选）。
    # 说明归一化后完全相同才算命中；实际结存量以 lots 为准。
    codes_by_name: dict[str, tuple[str, ...]]
    # 已同步地点中最早的同步时间；没有任何地点有快照时为 None。
    synced_at: datetime.datetime | None
    # 未建立快照、或快照缺少库存字段的库存地点（页面键及其标题），
    # 调用方不得把它们当作无库存。
    unsynced_pages: tuple[str, ...]
    unsynced_locations: tuple[str, ...]


async def get_active_feishu_credentials(
    session: AsyncSession,
) -> FeishuAppCredentials | None:
    """激活仓储飞书应用的解密凭证（跨模块消费，如采购物料编码库同步）。

    凭证只在当前调用内解密使用，不落日志；未配置或字段不完整时返回 None，
    由调用方决定业务提示。
    """
    config = await WarehouseService(session).get_active_feishu_config()
    if config is None or not config.app_id or not config.encrypted_app_secret:
        return None
    return FeishuAppCredentials(
        app_id=config.app_id,
        app_secret=decrypt_secret(config.encrypted_app_secret),
    )


@dataclass(frozen=True)
class FinishedPosting:
    """Minimal inbound projection for product- and area-scoped reports."""

    sites: tuple[str, ...]
    stage: str
    day: datetime.date | None
    quantity: Decimal | None
    batch: str
    confirmed: bool | None


async def finished_postings(
    session: AsyncSession, *, product_name: str, detail: bool
) -> tuple[list[FinishedPosting], datetime.datetime | None]:
    """Keep the two snapshots independent, omitting remarks and operator fields."""
    from zoneinfo import ZoneInfo

    from app.modules.warehouse import feishu_material_pages as fields

    key = (
        fields.FINISHED_INBOUND_DETAIL_PAGE_KEY
        if detail
        else fields.FINISHED_INBOUND_LEDGER_PAGE_KEY
    )
    snapshot = (
        await session.execute(
            select(MaterialPageSnapshot.id, MaterialPageSnapshot.last_synced_at).where(
                MaterialPageSnapshot.page_key == key,
                MaterialPageSnapshot.is_deleted.is_(False),
            )
        )
    ).first()
    if snapshot is None:
        return [], None
    qty_key = (
        fields.FINISHED_INBOUND_DETAIL_QTY_FIELD
        if detail
        else fields.FINISHED_INBOUND_KG_FIELD
    )
    cells = MaterialPageRow.cells
    rows = await session.scalars(
        select(cells)
        .where(
            MaterialPageRow.page_snapshot_id == snapshot.id,
            MaterialPageRow.is_deleted.is_(False),
            func.btrim(cells[fields.FINISHED_INBOUND_PRODUCT_FIELD].as_string())
            == product_name,
        )
        .order_by(MaterialPageRow.row_order, MaterialPageRow.id)
    )
    result = []
    tz = ZoneInfo("Asia/Shanghai")
    for row in rows:
        stamp = row.get(fields.FINISHED_INBOUND_DATE_FIELD)
        try:
            day = datetime.datetime.fromtimestamp(float(str(stamp)) / 1000, tz).date()
        except (ValueError, TypeError, OverflowError, OSError):
            day = None
        unit = str(row.get("单位") or "").strip().lower()
        try:
            amount = Decimal(str(row.get(qty_key)))
            qty = (
                amount
                if amount.is_finite()
                and amount.copy_abs() <= 10**12
                and unit in {"", "kg", "公斤", "千克"}
                else None
            )
        except InvalidOperation:
            qty = None
        checked = (
            str(row.get(fields.FINISHED_INBOUND_DETAIL_CONFIRM_FIELD, ""))
            .strip()
            .lower()
        )
        result.append(
            FinishedPosting(
                sites=tuple(
                    str(row[k]).strip()
                    for k in ("车间", "生产车间", "入库车间", "来源车间", "提炼车间")
                    if str(row.get(k) or "").strip()
                ),
                stage=str(row.get("工段") or "").strip(),
                day=day,
                quantity=qty,
                batch=str(row.get(fields.FINISHED_INBOUND_DETAIL_BATCH_FIELD) or "")
                .strip()
                .upper()
                .replace("－", "-")
                if detail
                else "",
                confirmed={"true": True, "false": False, "": False, "none": False}.get(
                    checked
                )
                if detail
                else None,
            )
        )
    return result, snapshot.last_synced_at


async def get_finished_inbound_kg_total(
    session: AsyncSession,
    *,
    product_name: str,
    start_date: datetime.date,
    end_date: datetime.date,
) -> float | None:
    """成品入库总账中指定产品在闭区间日期内的入库合计（KG）。

    数据源为本地飞书快照（分钟级同步延迟），不实时访问飞书；
    返回 None 表示快照尚未建立，调用方应按无数据处理。
    """
    return await WarehouseService(session).get_finished_inbound_kg_total(
        product_name=product_name,
        start_date=start_date,
        end_date=end_date,
    )


async def get_finished_inbound_summary(
    session: AsyncSession,
    *,
    product_name: str,
    start_date: datetime.date,
    end_date: datetime.date,
) -> tuple[int, float] | None:
    """成品入库总账中指定产品在闭区间日期内的 (入库批次数, KG 合计)。

    一行即一次入库（预混剂等一批一行），行数即入库批次；KG 与
    get_finished_inbound_kg_total 同口径。返回 None 表示快照尚未建立。
    """
    return await WarehouseService(session).get_finished_inbound_summary(
        product_name=product_name,
        start_date=start_date,
        end_date=end_date,
    )


async def get_finished_inbound_batches(
    session: AsyncSession,
    *,
    product_name: str,
) -> list[dict[str, Any]] | None:
    """成品入库明细（飞书「入库台账（明细）」）中该产品的批次级行。

    每行含 batch_no（入库标签批号）、inbound_date、qty、confirmed；
    「入库确认」未勾的行不算实际入库，由调用方按业务过滤。
    返回 None 表示快照尚未建立。
    """
    return await WarehouseService(session).get_finished_inbound_batches(
        product_name=product_name,
    )


def _parse_stock_quantity(value: str | None) -> Decimal | None:
    """结存量单元格文本转 Decimal；空白、非数字或非有限值返回 None。"""
    if value is None:
        return None
    text = value.strip().replace(",", "")
    if not text:
        return None
    try:
        quantity = Decimal(text)
    except InvalidOperation:
        return None
    return quantity if quantity.is_finite() else None


def _normalize_material_name(value: str) -> str:
    """物料说明归一化：全半角统一、去空白、忽略大小写。"""
    text = unicodedata.normalize("NFKC", value)
    return "".join(text.split()).casefold()


def _has_stock_fields(snapshot: MaterialPageSnapshot) -> bool:
    """快照的列结构里同时有「物料编号」和「结存量」才能参与汇总。"""
    keys = {
        column.get("key")
        for column in snapshot.columns
        if isinstance(column, dict)
    }
    return {HARDWARE_STOCK_CODE_FIELD, HARDWARE_STOCK_QTY_FIELD} <= keys


def _code_filter(codes: Collection[str]) -> ColumnElement[bool]:
    condition: ColumnElement[bool] = MaterialPageRow.cells[
        HARDWARE_STOCK_CODE_FIELD
    ].astext.in_(list(codes))
    return condition


def _positive_balance_filter() -> ColumnElement[bool]:
    """「结存量」为正数的批次行：先按数字形态收窄，再转数值比较。"""
    balance = MaterialPageRow.cells[HARDWARE_STOCK_QTY_FIELD].astext
    numeric: ColumnElement[bool] = balance.op("~")(r"^-?[0-9]+(\.[0-9]+)?$")
    return and_(numeric, cast(balance, Numeric) > 0)


async def _load_stock_rows(
    session: AsyncSession,
    snapshot_ids: Collection[UUID],
    condition: ColumnElement[bool],
) -> Iterable[RowMapping]:
    """按条件读取已同步库存地点的批次行，只取汇总需要的几个字段。

    先按 page_snapshot_id 走索引圈定库存地点的行，再算 JSON 字段：否则数据库
    会对整张镜像表逐行求值「结存量」。
    """
    inbound = func.coalesce(
        *(
            MaterialPageRow.cells[field].astext
            for field in HARDWARE_STOCK_INBOUND_FIELDS
        )
    ).label("inbound")
    statement = select(
        MaterialPageRow.page_snapshot_id.label("snapshot_id"),
        MaterialPageRow.cells[HARDWARE_STOCK_CODE_FIELD].astext.label("code"),
        MaterialPageRow.cells[HARDWARE_STOCK_NAME_FIELD].astext.label("name"),
        MaterialPageRow.cells[HARDWARE_STOCK_QTY_FIELD].astext.label("qty"),
        MaterialPageRow.cells[HARDWARE_STOCK_UNIT_FIELD].astext.label("unit"),
        inbound,
    ).where(
        MaterialPageRow.page_snapshot_id.in_(list(snapshot_ids)),
        MaterialPageRow.is_deleted.is_(False),
        condition,
    )
    return (await session.execute(statement)).mappings()


def _codes_by_name(
    raw_names: Collection[str], names_by_code: dict[str, set[str]]
) -> dict[str, tuple[str, ...]]:
    """调用方传入的物料说明原文 → 说明完全相同、且有正数结存批次的物料编号。"""
    matched: dict[str, tuple[str, ...]] = {}
    for raw_name in sorted(set(raw_names)):
        normalized = _normalize_material_name(raw_name)
        codes = tuple(
            code for code in sorted(names_by_code) if normalized in names_by_code[code]
        )
        if codes:
            matched[raw_name] = codes
    return matched


async def get_hardware_stock_lots_by_material_codes(
    session: AsyncSession,
    *,
    material_codes: Collection[str],
    material_names: Collection[str] = (),
) -> HardwareStockLotLookup:
    """五金各库存地点的批次台账（供采购五金计划核对等跨模块消费）。

    只读 ``HARDWARE_STOCK_PAGE_KEYS`` 对应的镜像页，过滤已删除行，按批次行原样
    返回（含入库日期），由调用方按业务口径分桶抵扣。``material_names`` 非空时
    额外返回"物料说明 → 有正数结存批次的物料编号"，供没有物料编码的计划行按
    说明兜底。未建立快照、或快照缺少「物料编号」「结存量」字段的地点通过
    ``unsynced_pages`` 上报，调用方不得把它们当作无库存。
    """
    codes = {code.strip() for code in material_codes if code and code.strip()}
    if len(codes) > MAX_LOOKUP_CODES:
        raise ValueError(f"物料编码一次最多查询 {MAX_LOOKUP_CODES} 个，请分批查询")
    raw_names = {name.strip() for name in material_names if name and name.strip()}
    # 快照里缺「物料编号」或「结存量」的地点不能参与核对，按未同步上报。
    snapshots: dict[str, MaterialPageSnapshot] = {
        snapshot.page_key: snapshot
        for snapshot in (
            await session.execute(
                select(MaterialPageSnapshot).where(
                    MaterialPageSnapshot.page_key.in_(
                        list(HARDWARE_STOCK_PAGE_KEYS)
                    ),
                    MaterialPageSnapshot.is_deleted.is_(False),
                )
            )
        ).scalars()
        if _has_stock_fields(snapshot)
    }
    unsynced = tuple(key for key in HARDWARE_STOCK_PAGE_KEYS if key not in snapshots)

    snapshot_ids = [snapshot.id for snapshot in snapshots.values()]
    page_key_by_snapshot = {
        snapshot.id: snapshot.page_key for snapshot in snapshots.values()
    }
    lots: list[HardwareStockLot] = []
    codes_by_name: dict[str, tuple[str, ...]] = {}
    if snapshot_ids and codes:
        rows = await _load_stock_rows(session, snapshot_ids, _code_filter(codes))
        lots.extend(_lot_from_row(row, snapshots, page_key_by_snapshot) for row in rows)
    if snapshot_ids and raw_names:
        # 名称兜底只关心有正数结存的物料；按说明命中且不在请求编码里的物料，
        # 再补取它的全部批次行，保证批次口径与按编码查询一致。
        positive_rows = await _load_stock_rows(
            session, snapshot_ids, _positive_balance_filter()
        )
        lot_names: defaultdict[str, set[str]] = defaultdict(set)
        for row in positive_rows:
            code = str(row["code"] or "").strip()
            quantity = _parse_stock_quantity(row["qty"])
            name = str(row["name"] or "").strip()
            if code and quantity is not None and quantity > 0 and name:
                lot_names[code].add(_normalize_material_name(name))
        codes_by_name = _codes_by_name(raw_names, lot_names)
        missing = {
            code for matched in codes_by_name.values() for code in matched
        } - codes
        if missing:
            rows = await _load_stock_rows(session, snapshot_ids, _code_filter(missing))
            lots.extend(
                _lot_from_row(row, snapshots, page_key_by_snapshot) for row in rows
            )

    synced_at = (
        min(snapshot.last_synced_at for snapshot in snapshots.values())
        if snapshots
        else None
    )
    return HardwareStockLotLookup(
        lots=tuple(sorted(lots, key=lambda lot: (lot.page_key, lot.material_code))),
        codes_by_name=codes_by_name,
        synced_at=synced_at,
        unsynced_pages=unsynced,
        unsynced_locations=tuple(
            FEISHU_WAREHOUSE_MATERIAL_PAGES[key].title
            if key in FEISHU_WAREHOUSE_MATERIAL_PAGES
            else key
            for key in unsynced
        ),
    )


def _lot_from_row(
    row: RowMapping,
    snapshots: dict[str, MaterialPageSnapshot],
    page_key_by_snapshot: dict[UUID, str],
) -> HardwareStockLot:
    code = str(row["code"] or "").strip()
    snapshot_id: UUID = row["snapshot_id"]
    page_key = page_key_by_snapshot.get(snapshot_id) or ""
    snapshot = snapshots.get(page_key)
    return HardwareStockLot(
        page_key=page_key,
        location=snapshot.page_title if snapshot else page_key,
        material_code=code,
        quantity=_parse_stock_quantity(row["qty"]),
        unit=str(row["unit"] or "").strip(),
        material_name=str(row["name"] or "").strip(),
        inbound_ms=_parse_inbound_ms(row["inbound"]),
    )


def _parse_inbound_ms(value: Any) -> int | None:
    """入库日期单元格转毫秒时间戳；JSONB 数字经 astext 是纯数字字符串。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(float(text))
    except (ValueError, OverflowError):
        return None


async def get_material_page_rows(
    session: AsyncSession,
    *,
    page_key: str,
    search_text: str | None = None,
    field_values: dict[str, list[str]] | None = None,
    limit: int | None = None,
) -> tuple[list[dict[str, Any]], datetime.datetime | None]:
    """物料页（飞书镜像）的原始行内容与最近同步时间。

    行按快照 row_order 升序返回，cells 原样透传（值为飞书原始类型：
    文本/数字/毫秒时间戳）。页面未绑定或尚未同步时返回 ([], None)。
    供跨模块消费本地镜像（如设备备件管理读五金各车间表）。

    ``search_text``、``field_values``（cells 内字段的精确取值集合）与 ``limit``
    是可选的收窄条件，供只关心部分行的调用方避免全量拉取；调用方仍应在内存中
    复核具体字段。
    """
    from sqlalchemy import select

    from app.modules.warehouse.models import MaterialPageRow, MaterialPageSnapshot

    snapshot = (
        await session.execute(
            select(MaterialPageSnapshot).where(
                MaterialPageSnapshot.page_key == page_key
            )
        )
    ).scalars().first()
    if snapshot is None:
        return [], None
    statement = (
        select(MaterialPageRow.cells)
        .where(MaterialPageRow.page_snapshot_id == snapshot.id)
        .order_by(MaterialPageRow.row_order.asc())
    )
    if search_text:
        escaped = (
            search_text.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        statement = statement.where(
            MaterialPageRow.search_text.ilike(f"%{escaped}%", escape="\\")
        )
    for field_name, values in (field_values or {}).items():
        if not values:
            continue
        statement = statement.where(
            MaterialPageRow.cells[field_name].astext.in_(values)
        )
    if limit is not None:
        statement = statement.limit(limit)
    rows = (await session.execute(statement)).all()
    return [dict(cells) for (cells,) in rows], snapshot.last_synced_at


async def update_inbound_inspection_result(
    db: AsyncSession,
    *,
    material_module: str,
    material_code: str,
    batch_no: str,
    result: str,
    unqualified_items: str | None = None,
) -> dict[str, Any]:
    """质量物料检验结果 → 仓储入库台账联动。

    固体按 厂内代码+厂内批号（入库总账）匹配；液体先按 入库批号（质量批号
    整串作为 batch_no，液体原辅料入库/槽车类）匹配，未命中再拆 代码+批号
    到 入库总账（桶装液体）。定位后更新 检测结果/不合格项目。详见
    WarehouseService.update_inbound_inspection_result。
    """
    service = WarehouseService(db)
    return await service.update_inbound_inspection_result(
        material_module=material_module,
        material_code=material_code,
        batch_no=batch_no,
        result=result,
        unqualified_items=unqualified_items,
    )
