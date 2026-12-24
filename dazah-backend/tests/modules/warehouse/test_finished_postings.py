from datetime import UTC, date, datetime
from decimal import Decimal

from app.modules.warehouse.models import MaterialPageRow, MaterialPageSnapshot
from app.modules.warehouse.public_api import finished_postings


async def test_finished_postings_filter_and_workshop_projection(db_session):
    async def read():
        return await finished_postings(db_session, product_name="美伐他汀", detail=True)

    assert await read() == ([], None)
    stamp = datetime(2026, 1, 2, 16, tzinfo=UTC)
    snap = MaterialPageSnapshot(
        page_key="product-inbound-detail",
        page_title="入库",
        table_name="入库",
        table_id="test-fixture",
        last_synced_at=stamp,
    )
    db_session.add(snap)
    await db_session.flush()
    valid = {
        "产品名称": " 美伐他汀 ",
        "车间": "提炼",
        "入库日期": int(stamp.timestamp() * 1000),
        "入库标签批号": "mv－26012",
        "入库量": "9.99",
        "入库确认": "true",
        "备注": "unrelated",
    }
    for i, delta in enumerate(
        [
            {},
            {"产品名称": "洛伐他汀"},
            {},
            {"入库量": "NaN", "入库日期": "无", "入库确认": "待核实"},
            {"入库量": 1, "单位": "吨", "入库确认": False},
            {"入库量": None, "入库日期": 1e22},
            {"入库量": "oops", "入库日期": None},
        ]
    ):
        db_session.add(
            MaterialPageRow(
                page_snapshot_id=snap.id,
                source_record_id=str(i),
                row_order=i,
                cells=valid | delta,
                is_deleted=i == 2,
            )
        )
    await db_session.flush()
    rows, synced = await read()
    assert synced == stamp and len(rows) == 5
    assert rows[0].sites == ("提炼",) and rows[0].day == date(2026, 1, 3)
    assert rows[0].quantity == Decimal("9.99") and rows[0].confirmed
    assert rows[0].batch == "MV-26012" and "unrelated" not in str(rows)
    assert rows[1].day is None and rows[1].confirmed is None
    assert rows[2].confirmed is False
    assert all(r.quantity is None for r in rows[1:])
    snap.is_deleted = True
    await db_session.flush()
    assert await read() == ([], None)
