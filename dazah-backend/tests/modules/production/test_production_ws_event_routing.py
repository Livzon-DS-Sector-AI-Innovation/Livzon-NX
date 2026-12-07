"""Verify production Feishu event matching and transactions on PostgreSQL."""

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import maintenance
from app.core.database import MaintenanceSession
from app.modules.production import feishu_sync_events as events
from app.modules.production import ws_client
from app.modules.production.production_feishu_models import (
    ProductionFeishuConfig,
    ProductionFeishuSyncEvent,
)
from app.platform.scheduler import SchedulerEngine, SchedulerRegistry, engine

pytest_plugins = ("tests.maintenance_fixtures",)


async def test_event_uses_app_and_table_scope_with_per_config_rollback(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = f"demo-{uuid4().hex}"

    def config(
        name: str,
        target: str = "production_plan",
        table: str = "changed",
        **overrides: Any,
    ) -> ProductionFeishuConfig:
        values = {
            "product_name": name,
            "app_id": "demo-app",
            "bitable_app_token": base,
            "table_id": table,
            "encrypted_app_secret": "demo-encrypted",
            "sync_target": target,
            "is_active": True,
        }
        return ProductionFeishuConfig(**(values | overrides))

    db_session.add_all(
        [
            config("failed"),
            config("plan"),
            config("sales", "sales_plan", ""),
            config("monthly", "fl_batch", "another-month"),
            config("foreign-app", app_id="different-app"),
            config("other-table", table="different-table"),
            config("disabled", is_active=False),
            config("deleted", is_deleted=True),
            config("spreadsheet", target="dr_ledger"),
            # FA / MC 车间计划表、DR 排产表是电子表格，不是多维表格事件源
            config("L-苯丙氨酸"),
            config("霉酚酸"),
            config("sheet-plan", "schedule_excel"),
            config("missing-secret", encrypted_app_secret=""),
        ]
    )
    await db_session.flush()
    await events.record_feishu_change(
        db_session, "demo-app", base, "changed", "notice-one"
    )
    await events.record_feishu_change(
        db_session, "demo-app", base, "changed", "notice-one"
    )
    await events.record_feishu_change(
        db_session, "demo-app", base, "changed", "notice-two"
    )
    await db_session.flush()
    model = ProductionFeishuConfig
    receipt = ProductionFeishuSyncEvent
    rows = (
        await db_session.execute(
            select(model.product_name, receipt.config_id)
            .join(receipt, receipt.config_id == model.id)
            .where(model.bitable_app_token == base)
        )
    ).all()
    assert len(rows) == 8
    assert {row.product_name for row in rows} == {"failed", "plan", "sales", "monthly"}
    due = {row.config_id for row in rows}
    assert due <= set(
        await events.ProductionFeishuEventSyncGenerator().find_due(db_session)
    )

    selected = []
    source_unavailable = True

    async def sync(
        current: ProductionFeishuConfig, session: AsyncSession
    ) -> dict[str, int]:
        selected.append(current.product_name)
        current.remark = "updated"
        await session.flush()
        if source_unavailable and current.product_name == "failed":
            raise RuntimeError("simulated failure")
        return {"updated": 1}

    monkeypatch.setattr(events, "sync_config_by_target", sync)
    for config_id in due:
        await events.sync_event_batch(db_session, config_id)
    await db_session.flush()
    assert sorted(selected) == ["failed", "monthly", "plan", "sales"]
    rows = await db_session.execute(
        select(model.product_name, model.remark).where(
            model.bitable_app_token == base, model.remark.is_not(None)
        )
    )
    assert dict(rows.tuples().all()) == dict.fromkeys(
        ("plan", "sales", "monthly"), "updated"
    )
    failed = list(
        (
            await db_session.scalars(
                select(receipt)
                .join(model, model.id == receipt.config_id)
                .where(model.bitable_app_token == base, receipt.completed_at.is_(None))
            )
        ).all()
    )
    assert len(failed) == 2
    assert all(
        item.attempts == 1 and item.last_error == "RuntimeError" for item in failed
    )
    assert all(item.next_attempt_at > datetime.now(UTC) for item in failed)
    failed_config = failed[0].config_id
    assert (
        failed_config
        not in await events.ProductionFeishuEventSyncGenerator().find_due(db_session)
    )
    for item in failed:
        item.next_attempt_at = datetime.now(UTC)
    source_unavailable = False
    await db_session.flush()
    await events.sync_event_batch(db_session, failed_config)
    assert all(
        item.completed_at is not None and item.last_error is None for item in failed
    )


async def test_event_for_previous_source_is_closed_without_refreshing_new_source(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = f"demo-{uuid4().hex}"
    config = ProductionFeishuConfig(
        product_name="source-change",
        app_id="demo-app",
        encrypted_app_secret="demo-encrypted",
        bitable_app_token=base,
        table_id="former",
        sync_target="production_plan",
    )
    db_session.add(config)
    await db_session.flush()
    await events.record_feishu_change(db_session, "demo-app", base, "former", "notice")
    config.table_id = "replacement"
    await db_session.flush()

    async def unexpected(*args: Any) -> None:
        pytest.fail("An event must not refresh a replacement source")

    monkeypatch.setattr(events, "sync_config_by_target", unexpected)
    await events.sync_event_batch(db_session, config.id)
    item = await db_session.scalar(
        select(ProductionFeishuSyncEvent).where(
            ProductionFeishuSyncEvent.config_id == config.id
        )
    )
    assert item is not None and item.completed_at is not None
    assert item.last_error == "source_no_longer_active"


async def test_listener_persists_during_release_pause_and_scheduler_recovers(
    isolated_redis: Any,
    mirror_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory = async_sessionmaker(
        mirror_session_factory.kw["bind"],
        class_=MaintenanceSession,
        expire_on_commit=False,
    )
    monkeypatch.setattr(ws_client, "async_session_factory", factory)
    monkeypatch.setattr(engine, "async_session_factory", factory)
    monkeypatch.setattr(events, "async_session_factory", factory)
    base = f"demo-{uuid4().hex}"
    async with factory() as session:
        config = ProductionFeishuConfig(
            product_name="paused-event-test",
            app_id="demo-app",
            encrypted_app_secret="demo-encrypted",
            bitable_app_token=base,
            table_id="table",
            sync_target="seed_culture",
        )
        session.add(config)
        await session.commit()
        config_id = config.id

    async def sync(
        current: ProductionFeishuConfig, session: AsyncSession
    ) -> dict[str, int]:
        current.remark = "snapshot-applied"
        return {"updated": 1}

    monkeypatch.setattr(events, "sync_config_by_target", sync)
    generator = events.ProductionFeishuEventSyncGenerator()
    scheduler = SchedulerEngine(SchedulerRegistry())
    listener = ws_client._AppListener("demo-app", {base})
    event = ProductionFeishuSyncEvent
    receipt = select(event).where(event.config_id == config_id)
    release_token = uuid4().hex

    try:
        assert await maintenance.pause_background_work(release_token, 60)
        await listener.dispatch(
            "drive.file.bitable_record_changed_v1",
            {
                "header": {"app_id": "demo-app", "event_id": "paused-notice"},
                "event": {"file_token": base, "table_id": "table"},
            },
        )
        await listener.close()
        await scheduler._maybe_run_generator(generator, object())

        async with factory() as session:
            pending = await session.scalar(receipt)
            assert pending is not None and pending.completed_at is None
        assert await maintenance.resume_background_work(release_token)
        await scheduler._maybe_run_generator(generator, object())

        async with factory() as session:
            completed = await session.scalar(receipt)
            current = await session.get(ProductionFeishuConfig, config_id)
            assert completed is not None and completed.completed_at is not None
            assert current is not None and current.remark == "snapshot-applied"
    finally:
        await maintenance.resume_background_work(release_token)
        async with factory() as session:
            await session.execute(
                delete(ProductionFeishuConfig).where(
                    ProductionFeishuConfig.id == config_id
                )
            )
            await session.commit()


async def test_receipt_is_durable_and_inflight_notice_is_not_consumed_by_older_batch(
    mirror_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = f"demo-{uuid4().hex}"
    async with mirror_session_factory() as session:
        config = ProductionFeishuConfig(
            product_name="durability-test",
            app_id="demo-app",
            encrypted_app_secret="demo-encrypted",
            bitable_app_token=base,
            table_id="table",
            sync_target="production_plan",
        )
        session.add(config)
        await session.flush()
        config_id = config.id
        await events.record_feishu_change(session, "demo-app", base, "table", "first")
        await session.commit()

    sync_started, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def sync(
        current: ProductionFeishuConfig, session: AsyncSession
    ) -> dict[str, int]:
        calls.append(current.id)
        sync_started.set()
        await release.wait()
        return {"updated": 1}

    async def consume() -> None:
        async with mirror_session_factory() as session:
            await events.sync_event_batch(session, config_id)
            await session.commit()

    async def stage_second() -> None:
        async with mirror_session_factory() as session:
            await events.record_feishu_change(
                session, "demo-app", base, "table", "second"
            )
            await session.commit()

    monkeypatch.setattr(events, "sync_config_by_target", sync)
    worker = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(sync_started.wait(), timeout=5)
        await asyncio.wait_for(consume(), timeout=3)
        assert calls == [config_id]
        await asyncio.wait_for(stage_second(), timeout=3)
        release.set()
        await asyncio.wait_for(worker, timeout=5)

        receipt = ProductionFeishuSyncEvent
        async with mirror_session_factory() as session:
            await events.record_feishu_change(
                session, "demo-app", base, "table", "first"
            )
            rows = list(
                (
                    await session.scalars(
                        select(receipt).where(receipt.config_id == config_id)
                    )
                ).all()
            )
            assert len(rows) == 2
            assert sum(row.completed_at is None for row in rows) == 1
            await session.commit()
        await consume()
        assert calls == [config_id, config_id]
    finally:
        release.set()
        await asyncio.gather(worker, return_exceptions=True)
        async with mirror_session_factory() as session:
            await session.execute(
                delete(ProductionFeishuConfig).where(
                    ProductionFeishuConfig.id == config_id
                )
            )
            await session.commit()
