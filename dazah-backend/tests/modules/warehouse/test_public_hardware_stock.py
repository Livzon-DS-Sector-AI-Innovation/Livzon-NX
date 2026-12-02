"""仓储公开接口：五金各库存地点的批次台账（供采购五金计划核对消费）。"""

import datetime
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.warehouse import public_api
from app.modules.warehouse.models import MaterialPageRow, MaterialPageSnapshot

SYNCED_AT = datetime.datetime(2026, 12, 1, 0, 18, tzinfo=datetime.UTC)
STOCK_COLUMNS = [
    {"key": "物料编号"},
    {"key": "结存量"},
    {"key": "物料说明"},
    {"key": "单位"},
    {"key": "日期"},
]


@pytest.fixture(autouse=True)
def _small_stock_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    """只保留三个库存地点，未同步地点的断言才写得短。"""
    monkeypatch.setattr(
        public_api,
        "HARDWARE_STOCK_PAGE_KEYS",
        ("hardware-summary", "hardware-101-1-workshop", "hardware-warehouse"),
    )


async def _add_snapshot(
    db_session: AsyncSession,
    page_key: str,
    title: str,
    *,
    synced_at: datetime.datetime = SYNCED_AT,
    is_deleted: bool = False,
    columns: list[dict[str, str]] | None = None,
) -> MaterialPageSnapshot:
    snapshot = MaterialPageSnapshot(
        page_key=page_key,
        page_title=title,
        table_name=title,
        table_id=f"tbl-{page_key}",
        columns=STOCK_COLUMNS if columns is None else columns,
        total_rows=0,
        last_synced_at=synced_at,
        is_deleted=is_deleted,
    )
    db_session.add(snapshot)
    await db_session.flush()
    return snapshot


def _lot(
    code: str,
    balance: object,
    *,
    name: str = "",
    unit: str = "",
    inbound: object = None,
) -> dict[str, object]:
    """一个批次行的单元格；日期字段写成「日期」，模拟车间子表。"""
    return {
        "物料编号": code,
        "结存量": balance,
        "物料说明": name,
        "单位": unit,
        "日期": inbound,
    }


async def _add_lots(
    db_session: AsyncSession,
    snapshot: MaterialPageSnapshot,
    lots: list[dict[str, object]],
    *,
    is_deleted: bool = False,
    start: int = 1,
) -> None:
    db_session.add_all(
        [
            MaterialPageRow(
                page_snapshot_id=snapshot.id,
                source_record_id=f"{snapshot.page_key}-{index}",
                row_order=index,
                cells=cells,
                search_text=" ".join(str(value) for value in cells.values()),
                is_deleted=is_deleted,
            )
            for index, cells in enumerate(lots, start=start)
        ]
    )
    await db_session.flush()


async def test_returns_lots_with_inbound_dates_per_location(
    db_session: AsyncSession,
) -> None:
    summary = await _add_snapshot(db_session, "hardware-summary", "五金")
    await _add_lots(
        db_session,
        summary,
        [
            _lot(
                "51019228",
                3,
                name="机封,109-18",
                unit="套",
                inbound=1_700_000_000_000,
            ),
            _lot("51019228", -1, name="机封,109-18", unit="套"),  # 无日期批次
            _lot("51018210", "abc"),  # 结存量不是数字 → quantity None
            _lot("51120044", "2.5", unit="千克", inbound=1_700_000_000_000),
        ],
    )
    workshop = await _add_snapshot(
        db_session, "hardware-101-1-workshop", "101-1车间"
    )
    await _add_lots(
        db_session,
        workshop,
        [
            # 用「入库日期」字段（中央汇总表的字段名）也能取到日期
            {
                "物料编号": "51019228",
                "结存量": 4,
                "物料说明": "机封，109-18",
                "单位": "套",
                "入库日期": 1_700_000_000_000,
            }
        ],
    )

    lookup = await public_api.get_hardware_stock_lots_by_material_codes(
        db_session,
        material_codes=["51019228", "51015801", "51018210", "51120044"],
    )

    by_key: dict[tuple[str, str], list] = {}
    for lot in lookup.lots:
        by_key.setdefault((lot.page_key, lot.material_code), []).append(lot)
    summary_lots = by_key[("hardware-summary", "51019228")]
    assert sorted(lot.quantity for lot in summary_lots) == [
        Decimal(-1),
        Decimal(3),
    ]
    assert all(
        lot.inbound_ms is None
        for lot in summary_lots
        if lot.quantity == Decimal(-1)
    )
    workshop_lots = by_key[("hardware-101-1-workshop", "51019228")]
    # 车间子表用「日期」字段：入库日期同样能取到
    assert workshop_lots[0].inbound_ms == 1_700_000_000_000
    assert workshop_lots[0].quantity == Decimal(4)
    # 结存量非法的批次仍返回，quantity 为 None（由调用方决定取舍）
    assert by_key[("hardware-summary", "51018210")][0].quantity is None
    assert lookup.synced_at == SYNCED_AT
    assert lookup.unsynced_pages == ("hardware-warehouse",)
    assert lookup.unsynced_locations == ("仓库",)


async def test_ignores_ledgers_and_deleted_snapshots(
    db_session: AsyncSession,
) -> None:
    await _add_snapshot(db_session, "hardware-summary", "五金")
    ledger = await _add_snapshot(db_session, "hardware-inbound-ledger", "入库记录")
    await _add_lots(db_session, ledger, [_lot("51000001", 9)])
    removed = await _add_snapshot(
        db_session, "hardware-101-1-workshop", "101-1车间", is_deleted=True
    )
    await _add_lots(db_session, removed, [_lot("51000001", 7)])

    lookup = await public_api.get_hardware_stock_lots_by_material_codes(
        db_session, material_codes=["51000001"]
    )

    assert lookup.lots == ()
    # 快照已删除的地点视同未同步；入库流水不在库存地点清单里
    assert lookup.unsynced_pages == ("hardware-101-1-workshop", "hardware-warehouse")


async def test_indexes_in_stock_codes_by_material_name(
    db_session: AsyncSession,
) -> None:
    summary = await _add_snapshot(db_session, "hardware-summary", "五金")
    await _add_lots(
        db_session,
        summary,
        [
            _lot("51018211", 6, name="隔膜垫,DN15卫生级", unit="片"),
            # 无结存，不进索引
            _lot("51069308", 0, name="隔膜垫,DN15卫生级", unit="片"),
            _lot("51000001", 2, name="柔性石墨环"),
            _lot("51000001", -3, name="柔性石墨环"),
        ],
    )
    workshop = await _add_snapshot(db_session, "hardware-101-1-workshop", "101-1车间")
    await _add_lots(
        db_session,
        workshop,
        [
            _lot("51154842", 3, name="隔膜垫,DN15 卫生级", unit="片"),
            _lot("51154842", -1, name="隔膜垫,DN15 卫生级", unit="片"),
        ],
    )

    lookup = await public_api.get_hardware_stock_lots_by_material_codes(
        db_session,
        material_codes=[],
        material_names=["隔膜垫,dn15卫生级", "压缩空气过滤器", "柔性石墨环"],
    )

    # 大小写、空格不影响匹配；结果的键保留调用方传入的原文
    assert lookup.codes_by_name == {
        "隔膜垫,dn15卫生级": ("51018211", "51154842"),
        "柔性石墨环": ("51000001",),
    }
    quantities = sorted(
        lot.quantity
        for lot in lookup.lots
        if lot.material_code in {"51018211", "51154842", "51000001"}
    )
    assert [str(quantity) for quantity in quantities] == ["-3", "-1", "2", "3", "6"]


async def test_returns_empty_lookup_when_no_page_has_snapshot(
    db_session: AsyncSession,
) -> None:
    lookup = await public_api.get_hardware_stock_lots_by_material_codes(
        db_session, material_codes=["51019228"]
    )

    assert lookup.lots == ()
    assert lookup.codes_by_name == {}
    assert lookup.synced_at is None
    assert lookup.unsynced_pages == (
        "hardware-summary",
        "hardware-101-1-workshop",
        "hardware-warehouse",
    )
    assert lookup.unsynced_locations == ("五金", "101-1车间", "仓库")


async def test_blank_inputs_do_not_query_rows(db_session: AsyncSession) -> None:
    await _add_snapshot(db_session, "hardware-summary", "五金")

    lookup = await public_api.get_hardware_stock_lots_by_material_codes(
        db_session, material_codes=["", "  "]
    )

    pass
    assert lookup.synced_at == SYNCED_AT


async def test_treats_pages_missing_stock_fields_as_unsynced(
    db_session: AsyncSession,
) -> None:
    """缺「结存量」字段的地点不能参与核对，按未同步上报。"""
    broken = await _add_snapshot(
        db_session, "hardware-summary", "五金", columns=[{"key": "物料编号"}]
    )
    await _add_lots(db_session, broken, [_lot("51019228", 9)])
    usable = await _add_snapshot(db_session, "hardware-101-1-workshop", "101-1车间")
    await _add_lots(db_session, usable, [_lot("51019228", 4)])

    lookup = await public_api.get_hardware_stock_lots_by_material_codes(
        db_session, material_codes=["51019228"]
    )

    assert [(lot.location, lot.quantity) for lot in lookup.lots] == [
        ("101-1车间", Decimal(4))
    ]
    assert lookup.unsynced_pages == ("hardware-summary", "hardware-warehouse")
    assert lookup.unsynced_locations == ("五金", "仓库")


async def test_rejects_more_codes_than_the_database_can_bind(
    db_session: AsyncSession,
) -> None:
    codes = [str(51000000 + index) for index in range(30001)]

    with pytest.raises(ValueError, match="30000"):
        await public_api.get_hardware_stock_lots_by_material_codes(
            db_session, material_codes=codes
        )


def test_parse_inbound_ms_value_variants() -> None:
    """入库日期单元格解析：空/非数/溢出 → None；数字与浮点文本可解析。"""
    assert public_api._parse_inbound_ms(None) is None
    assert public_api._parse_inbound_ms("") is None
    assert public_api._parse_inbound_ms("   ") is None
    assert public_api._parse_inbound_ms("1782230400000") == 1782230400000
    assert public_api._parse_inbound_ms(" 1782230400000 ") == 1782230400000
    assert public_api._parse_inbound_ms("1.7822304e12") == 1782230400000
    assert public_api._parse_inbound_ms("abc") is None
    assert public_api._parse_inbound_ms("1e999") is None  # OverflowError
