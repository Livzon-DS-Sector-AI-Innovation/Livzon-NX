"""仓储公开接口：五金各库存地点按物料编号汇总结存量（供采购五金计划核对消费）。"""

import datetime
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.warehouse import public_api
from app.modules.warehouse.models import MaterialPageRow, MaterialPageSnapshot
from app.modules.warehouse.public_api import HardwareStockLocation

SYNCED_AT = datetime.datetime(2026, 11, 30, 0, 18, tzinfo=datetime.UTC)
LATER = SYNCED_AT + datetime.timedelta(hours=1)
# 同步时写入的列结构；汇总要求快照里同时有这两个字段。
STOCK_COLUMNS = [{"key": "物料编号"}, {"key": "结存量"}]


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
    code: str, balance: object, *, name: str = "", unit: str = ""
) -> dict[str, object]:
    """一个批次行的单元格；不写的字段留空。"""
    return {"物料编号": code, "结存量": balance, "物料说明": name, "单位": unit}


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


async def test_sums_balance_per_location_and_reports_unsynced_pages(
    db_session: AsyncSession,
) -> None:
    summary = await _add_snapshot(db_session, "hardware-summary", "五金")
    await _add_lots(
        db_session,
        summary,
        [
            _lot("51019228", 3, name="机封,109-18", unit="套"),
            _lot("51019228", -1, name="机封,109-18", unit="套"),
            _lot("51015801", 1),  # 与下一行相抵为 0
            _lot("51015801", -1),
            _lot("51018211", "abc"),  # 结存量不是数字
            _lot("51018212", None),  # 结存量为空
            _lot("51018213", "   "),  # 结存量是空白
            _lot("51120044", "2.5", unit="千克"),
        ],
    )
    # 已软删除的批次行不参与汇总
    await _add_lots(
        db_session, summary, [_lot("51018210", 5)], is_deleted=True, start=100
    )
    workshop = await _add_snapshot(
        db_session, "hardware-101-1-workshop", "101-1车间", synced_at=LATER
    )
    await _add_lots(
        db_session,
        workshop,
        [_lot("51019228", 4, name="机封，109-18", unit="套")],
    )

    lookup = await public_api.get_hardware_stock_by_material_codes(
        db_session,
        material_codes=[
            "51019228",
            "51015801",
            "51018210",
            "51018211",
            "51018212",
            "51018213",
            "51120044",
        ],
    )

    assert lookup.locations == (
        HardwareStockLocation(
            page_key="hardware-summary",
            location="五金",
            material_code="51019228",
            quantity=Decimal("2"),
            unit="套",
        ),
        HardwareStockLocation(
            page_key="hardware-summary",
            location="五金",
            material_code="51120044",
            quantity=Decimal("2.5"),
            unit="千克",
        ),
        HardwareStockLocation(
            page_key="hardware-101-1-workshop",
            location="101-1车间",
            material_code="51019228",
            quantity=Decimal("4"),
            unit="套",
        ),
    )
    # 取各地点中最早的同步时间
    assert lookup.synced_at == SYNCED_AT
    assert lookup.unsynced_pages == ("hardware-warehouse",)
    assert lookup.unsynced_locations == ("仓库",)
    assert lookup.codes_by_name == {}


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

    lookup = await public_api.get_hardware_stock_by_material_codes(
        db_session, material_codes=["51000001"]
    )

    assert lookup.locations == ()
    # 快照已删除的地点视同未同步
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
            _lot("51000001", 2, name="柔性石墨环"),  # 两行相抵为负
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

    lookup = await public_api.get_hardware_stock_by_material_codes(
        db_session,
        material_codes=[],
        # 大小写、空格不影响匹配；结果的键保留调用方传入的原文
        material_names=["隔膜垫,dn15卫生级", "压缩空气过滤器", "柔性石墨环"],
    )

    # 「柔性石墨环」有正数批次行，所以成为候选；它两行相抵为负，不在 locations 里
    assert lookup.codes_by_name == {
        "隔膜垫,dn15卫生级": ("51018211", "51154842"),
        "柔性石墨环": ("51000001",),
    }
    # 按说明命中的物料即使不在请求编码里，也补取全部批次行后给出准确合计
    assert [(entry.material_code, entry.quantity) for entry in lookup.locations] == [
        ("51018211", Decimal("6")),
        ("51154842", Decimal("2")),
    ]


async def test_returns_empty_lookup_when_no_page_has_snapshot(
    db_session: AsyncSession,
) -> None:
    lookup = await public_api.get_hardware_stock_by_material_codes(
        db_session, material_codes=["51019228"]
    )

    assert lookup.locations == ()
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

    lookup = await public_api.get_hardware_stock_by_material_codes(
        db_session, material_codes=["", "  "]
    )

    assert lookup.locations == ()
    assert lookup.synced_at == SYNCED_AT


async def test_treats_pages_missing_stock_fields_as_unsynced(
    db_session: AsyncSession,
) -> None:
    """缺「结存量」的地点若照常参与，它的物料会被算成无库存。"""
    broken = await _add_snapshot(
        db_session, "hardware-summary", "五金", columns=[{"key": "物料编号"}]
    )
    await _add_lots(db_session, broken, [_lot("51019228", 9)])
    usable = await _add_snapshot(db_session, "hardware-101-1-workshop", "101-1车间")
    await _add_lots(db_session, usable, [_lot("51019228", 4)])

    lookup = await public_api.get_hardware_stock_by_material_codes(
        db_session, material_codes=["51019228"]
    )

    assert [(entry.location, entry.quantity) for entry in lookup.locations] == [
        ("101-1车间", Decimal("4"))
    ]
    assert lookup.unsynced_pages == ("hardware-summary", "hardware-warehouse")
    assert lookup.unsynced_locations == ("五金", "仓库")


async def test_no_usable_page_means_not_synced(db_session: AsyncSession) -> None:
    empty_layout = await _add_snapshot(
        db_session, "hardware-summary", "五金", columns=[]
    )
    await _add_lots(db_session, empty_layout, [_lot("51019228", 9)])

    lookup = await public_api.get_hardware_stock_by_material_codes(
        db_session, material_codes=["51019228"]
    )

    assert lookup.synced_at is None
    assert lookup.locations == ()
    assert lookup.unsynced_pages == (
        "hardware-summary",
        "hardware-101-1-workshop",
        "hardware-warehouse",
    )


async def test_rejects_more_codes_than_the_database_can_bind(
    db_session: AsyncSession,
) -> None:
    codes = [str(51000000 + index) for index in range(30001)]

    with pytest.raises(ValueError, match="30000"):
        await public_api.get_hardware_stock_by_material_codes(
            db_session, material_codes=codes
        )
