"""排产异常记录服务：独立测试库上的读写、修改、作废与筛选。"""

from __future__ import annotations

import io
from datetime import date

import openpyxl
import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import schedule_anomaly_service as service
from app.modules.production.schedule_anomaly_models import ScheduleAnomalyRecord

PRODUCT = "FA"


async def _cleanup(db_session: AsyncSession) -> None:
    # 该表当前仅由本文件测试写入（独立测试库），整表清理保证互不残留
    await db_session.execute(delete(ScheduleAnomalyRecord))
    await db_session.commit()


@pytest.fixture
async def clean_table(db_session: AsyncSession):
    await _cleanup(db_session)
    yield
    await _cleanup(db_session)


async def _create(db_session: AsyncSession, **overrides) -> ScheduleAnomalyRecord:
    fields: dict = {
        "product_code": PRODUCT,
        "anomaly_type": "reduced",
        "event_date": date(2026, 11, 28),
        "reason": "罐体检查",
    }
    fields.update(overrides)
    record = await service.create_anomaly(db_session, **fields)
    await db_session.commit()
    return record


@pytest.mark.anyio
async def test_create_and_serialize_anomaly(
    db_session: AsyncSession, clean_table: None
) -> None:
    record = await service.create_anomaly(
        db_session,
        product_code=PRODUCT,
        batch_no="FA26314",
        anomaly_type="reseeded",
        event_date=date(2026, 11, 28),
        reason="移种延后，原接种作废",
        tank_no="202A",
        stage="seed",
        remark=" 种子超龄 ",
        created_by=None,
    )
    await db_session.commit()

    assert record.batch_no == "FA26314"
    assert record.tank_no == "202A"
    assert record.reason == "移种延后，原接种作废"
    assert record.stage == "seed"
    assert record.voided_at is None
    # 入参两侧空白被清理
    assert record.remark == "种子超龄"

    data = service.serialize_anomaly(record, created_by_name="标记人")
    assert data["anomaly_type_label"] == "补种"
    assert data["stage_label"] == "种子"
    assert data["event_date"] == "2026-11-28"
    assert data["created_by_name"] == "标记人"
    assert data["voided_at"] is None


@pytest.mark.anyio
async def test_create_trims_optional_fields_to_null(
    db_session: AsyncSession, clean_table: None
) -> None:
    record = await service.create_anomaly(
        db_session,
        product_code=PRODUCT,
        batch_no="FA26315",
        anomaly_type="delayed",
        event_date=date(2026, 11, 28),
        reason="等料",
        tank_no="   ",
        stage="  ",
        remark=None,
    )
    await db_session.commit()
    assert record.tank_no is None
    assert record.stage is None
    assert record.remark is None


@pytest.mark.anyio
async def test_create_date_only_without_batch(
    db_session: AsyncSession, clean_table: None
) -> None:
    """按日期登记：不填批号也能保存，阶段选填。"""
    record = await service.create_anomaly(
        db_session,
        product_code=PRODUCT,
        anomaly_type="contamination",
        event_date=date(2026, 12, 5),
        reason="202A 种子镜检染菌，弃种",
        tank_no="202A",
        stage="seed",
        batch_no=None,
    )
    await db_session.commit()
    assert record.batch_no is None
    assert record.stage == "seed"

    items, total = await service.list_anomalies(db_session, product_code=PRODUCT)
    assert total == 1
    assert items[0].record.reason == "202A 种子镜检染菌，弃种"


@pytest.mark.anyio
async def test_create_validation_errors(db_session: AsyncSession) -> None:
    base = dict(
        product_code=PRODUCT,
        event_date=date(2026, 11, 28),
    )
    with pytest.raises(service.AnomalyValidationError, match="不支持的异常类型"):
        await service.create_anomaly(
            db_session,
            batch_no="FA26316",
            anomaly_type="unknown",
            reason="等料",
            **base,
        )
    with pytest.raises(service.AnomalyValidationError, match="不支持的阶段"):
        await service.create_anomaly(
            db_session,
            batch_no="FA26316",
            anomaly_type="delayed",
            stage="brewing",
            reason="等料",
            **base,
        )
    with pytest.raises(service.AnomalyValidationError, match="原因不能为空"):
        await service.create_anomaly(
            db_session,
            batch_no="FA26316",
            anomaly_type="delayed",
            reason="  ",
            **base,
        )
    with pytest.raises(service.AnomalyValidationError, match="批号不能超过"):
        await service.create_anomaly(
            db_session,
            batch_no="F" * 65,
            anomaly_type="delayed",
            reason="等料",
            **base,
        )


@pytest.mark.anyio
async def test_list_filters_and_pagination(
    db_session: AsyncSession, clean_table: None
) -> None:
    for batch_no, anomaly_type, event_date in (
        ("FA26314", "reseeded", date(2026, 11, 28)),
        ("FA26315", "delayed", date(2026, 11, 29)),
        ("FA27001", "reduced", date(2026, 12, 24)),
    ):
        await service.create_anomaly(
            db_session,
            product_code=PRODUCT,
            batch_no=batch_no,
            anomaly_type=anomaly_type,
            event_date=event_date,
            reason=f"{batch_no} 测试",
        )
    await db_session.commit()

    items, total = await service.list_anomalies(
        db_session, product_code=PRODUCT
    )
    assert total == 3
    # 默认按发生日期倒序
    assert [row.record.batch_no for row in items] == [
        "FA27001",
        "FA26315",
        "FA26314",
    ]

    items, total = await service.list_anomalies(
        db_session, product_code=PRODUCT, batch_no="FA26315"
    )
    assert total == 1 and items[0].record.anomaly_type == "delayed"

    items, total = await service.list_anomalies(
        db_session, product_code=PRODUCT, anomaly_type="reseeded"
    )
    assert total == 1 and items[0].record.batch_no == "FA26314"

    items, total = await service.list_anomalies(
        db_session,
        product_code=PRODUCT,
        date_from=date(2026, 11, 28),
        date_to=date(2026, 11, 29),
    )
    assert total == 2

    items, total = await service.list_anomalies(
        db_session, product_code=PRODUCT, page=2, page_size=2
    )
    assert total == 3 and len(items) == 1

    # 其他产品互不可见
    _, other_total = await service.list_anomalies(
        db_session, product_code="MC"
    )
    assert other_total == 0


@pytest.mark.anyio
async def test_update_anomaly_rewrites_fields(
    db_session: AsyncSession, clean_table: None
) -> None:
    """登记错了可以改：批号、罐号、阶段、类型、日期、原因都可更新，产品不变。"""
    record = await _create(
        db_session,
        batch_no="FA26314",
        anomaly_type="reseeded",
        reason="移种延后",
    )
    updated = await service.update_anomaly(
        db_session,
        record,
        batch_no="  ",
        tank_no=" 303A ",
        stage="ferment",
        anomaly_type="delayed",
        event_date=date(2026, 11, 29),
        reason=" 等料延后 ",
        remark="补料后恢复",
        updated_by=None,
    )
    await db_session.commit()

    assert updated.product_code == PRODUCT
    assert updated.batch_no is None
    assert updated.tank_no == "303A"
    assert updated.stage == "ferment"
    assert updated.anomaly_type == "delayed"
    assert updated.event_date == date(2026, 11, 29)
    assert updated.reason == "等料延后"
    assert updated.remark == "补料后恢复"
    assert updated.voided_at is None

    with pytest.raises(service.AnomalyValidationError, match="不支持的阶段"):
        await service.update_anomaly(
            db_session,
            updated,
            batch_no=None,
            tank_no=None,
            stage="brewing",
            anomaly_type="delayed",
            event_date=date(2026, 11, 29),
            reason="等料延后",
            remark=None,
            updated_by=None,
        )


@pytest.mark.anyio
async def test_void_anomaly_hides_record_and_keeps_audit(
    db_session: AsyncSession, clean_table: None
) -> None:
    """作废不是删除：记录保留并带作废时间和原因，默认列表与导出不再出现。"""
    record = await _create(db_session)
    await service.void_anomaly(
        db_session, record, void_reason=" 登记重复 ", updated_by=None
    )
    await db_session.commit()

    assert record.voided_at is not None
    assert record.void_reason == "登记重复"

    _, total = await service.list_anomalies(db_session, product_code=PRODUCT)
    assert total == 0
    items, total = await service.list_anomalies(
        db_session, product_code=PRODUCT, include_voided=True
    )
    assert total == 1
    assert items[0].record.void_reason == "登记重复"
    assert await service.list_anomalies_for_export(
        db_session, product_code=PRODUCT
    ) == []

    data = service.serialize_anomaly(record)
    assert data["voided_at"] == record.voided_at.isoformat()
    assert data["void_reason"] == "登记重复"

    # 已作废的记录不能再改，也不能重复作废
    with pytest.raises(service.AnomalyStateError, match="已作废"):
        await service.update_anomaly(
            db_session,
            record,
            batch_no=None,
            tank_no=None,
            stage=None,
            anomaly_type="reduced",
            event_date=date(2026, 11, 28),
            reason="罐体检查",
            remark=None,
            updated_by=None,
        )
    with pytest.raises(service.AnomalyStateError, match="已作废"):
        await service.void_anomaly(
            db_session, record, void_reason="再次作废", updated_by=None
        )


@pytest.mark.anyio
async def test_void_requires_reason(db_session: AsyncSession) -> None:
    record = await _create(db_session)
    with pytest.raises(service.AnomalyValidationError, match="作废原因不能为空"):
        await service.void_anomaly(
            db_session, record, void_reason="   ", updated_by=None
        )
    assert record.voided_at is None


@pytest.mark.anyio
async def test_export_lists_all_matching_rows_without_pagination(
    db_session: AsyncSession, clean_table: None
) -> None:
    for index, (batch_no, anomaly_type) in enumerate(
        (
            ("FA26314", "reseeded"),
            ("FA26315", "delayed"),
            ("FA27001", "reduced"),
        )
    ):
        await service.create_anomaly(
            db_session,
            product_code=PRODUCT,
            batch_no=batch_no,
            anomaly_type=anomaly_type,
            event_date=date(2026, 11, 28),
            reason=f"{batch_no} 导出测试",
            stage="seed" if index == 0 else None,
        )
    await db_session.commit()

    rows = await service.list_anomalies_for_export(
        db_session, product_code=PRODUCT
    )
    assert len(rows) == 3

    # 导出与列表同筛选口径
    filtered = await service.list_anomalies_for_export(
        db_session, product_code=PRODUCT, anomaly_type="reduced"
    )
    assert [row.record.batch_no for row in filtered] == ["FA27001"]

    # 组装为 xlsx 字节流（xlsx 为 ZIP 容器，魔数 PK）；阶段单独成列
    content = service.build_anomalies_workbook(rows)
    assert content[:2] == b"PK"
    sheet = openpyxl.load_workbook(io.BytesIO(content)).active
    assert sheet is not None
    header = [cell.value for cell in next(sheet.iter_rows(min_row=1, max_row=1))]
    assert header == [
        "类型",
        "阶段",
        "批号",
        "罐号",
        "发生日期",
        "原因",
        "备注",
        "标记人",
        "标记时间",
    ]
    # 发生日期、登记时间都相同的记录之间不约定先后（与列表同口径）：
    # 按批号找到那一行，再看阶段是否单独成列
    by_batch = {
        row[2]: row for row in sheet.iter_rows(min_row=2, values_only=True)
    }
    assert set(by_batch) == {"FA26314", "FA26315", "FA27001"}
    assert by_batch["FA26314"][1] == "种子"
    assert by_batch["FA26315"][1] is None
