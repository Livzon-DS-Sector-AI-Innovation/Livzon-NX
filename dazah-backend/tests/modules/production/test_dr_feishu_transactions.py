"""Exercise DR import transaction boundaries on the dedicated PostgreSQL database."""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.production import dr_feishu_sync as dr
from app.modules.production.production_feishu_models import ProductionFeishuConfig
from app.modules.production.production_plan_service import sync_config_by_target


async def test_extraction_keeps_successful_rows_and_does_not_inherit_failed_parent(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = await db_session.connection()
    await connection.execute(
        text("""
        CREATE TEMP TABLE dr_test_rows (
            id text PRIMARY KEY, parent_id text REFERENCES dr_test_rows (id)
        ) ON COMMIT DROP
    """)
    )
    async with AsyncSession(
        bind=connection, join_transaction_mode="create_savepoint"
    ) as session:
        parents = [f"good-{uuid4().hex}", f"bad-{uuid4().hex}"]

        def row(**values: str) -> list[str]:
            cells = [""] * (max(dr.COL.values()) + 1)
            for field, value in values.items():
                cells[dr.COL[field]] = value
            return cells

        monkeypatch.setattr(dr, "decrypt_secret", lambda _: "demo-secret")
        monkeypatch.setattr(
            dr,
            "read_text_sheet",
            AsyncMock(
                return_value=[
                    row(
                        batch_no=parents[0],
                        tank_no="tank-one",
                        extraction_batch_no="entry-one",
                    ),
                    row(batch_no=parents[0], filtrate_tank="same-parent-entry"),
                    row(batch_no="parent-only", filtrate_tank="mislinked-entry"),
                    row(batch_no=parents[1], tank_no="broken-tank"),
                    row(tank_no="orphan-tank", extraction_batch_no="orphan-entry"),
                    row(
                        batch_no="last-parent",
                        tank_no="last-tank",
                        extraction_batch_no="last-entry",
                    ),
                ]
            ),
        )

        async def upsert(
            db: AsyncSession,
            table: str,
            data: dict[str, str],
            unique_keys: list[str],
            stats: dict[str, int],
            stat_key: str,
        ) -> str:
            record_id = data[
                unique_keys[-1] if table.endswith("dr_filtrates") else unique_keys[0]
            ]
            parent = next(
                (value for key, value in data.items() if key.endswith("_id")), None
            )
            if record_id == "broken-tank":
                parent = "missing-parent"
            created = await db.scalar(
                text("""
                    INSERT INTO dr_test_rows VALUES (:id, :parent)
                    ON CONFLICT (id) DO NOTHING RETURNING id
                """),
                {"id": record_id, "parent": parent},
            )
            stats[f"{'created' if created else 'updated'}_{stat_key}"] += 1
            return record_id

        monkeypatch.setattr(dr, "_upsert", upsert)
        config = ProductionFeishuConfig(
            app_id="demo-app",
            encrypted_app_secret="demo-encrypted",
            bitable_app_token="demo-workbook",
            table_id="demo-sheet",
        )
        stats = await dr.sync_dr_extraction(config, session)
        expected = {
            parents[0]: None,
            "tank-one": parents[0],
            "entry-one": "tank-one",
            "same-parent-entry": "entry-one",
            "parent-only": None,
            "last-parent": None,
            "last-tank": "last-parent",
            "last-entry": "last-tank",
        }
        saved = (
            await session.execute(text("SELECT id, parent_id FROM dr_test_rows"))
        ).all()
        assert dict(saved) == expected
        assert stats["errors"] == 1 and stats["skipped"] == 2
        assert stats["created_batches"] == 3 and stats["updated_batches"] == 1
        assert stats["created_tanks"] == stats["created_extractions"] == 2
        assert stats["created_filtrates"] == 1


async def test_ledger_rolls_back_failed_sheet_and_retains_successful_sheets(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await db_session.execute(
        text("CREATE TEMP TABLE dr_test_stages (stage text PRIMARY KEY)")
    )

    async def fail_after_write(
        config: ProductionFeishuConfig, session: AsyncSession
    ) -> dict[str, int]:
        await session.execute(text("INSERT INTO dr_test_stages VALUES ('failed')"))
        await session.execute(text("INSERT INTO dr_test_stages VALUES ('failed')"))
        return {"created": 1}

    async def succeed(
        config: ProductionFeishuConfig, session: AsyncSession
    ) -> dict[str, int]:
        await session.execute(text("INSERT INTO dr_test_stages VALUES ('succeeded')"))
        return {"created": 1}

    monkeypatch.setattr(
        dr,
        "DR_LEDGER_STEPS",
        {
            "dr_extraction": ("extraction", fail_after_write),
            "dr_refinement": ("first_refinement", succeed),
        },
    )
    result = await sync_config_by_target(
        ProductionFeishuConfig(sync_target="dr_ledger"), db_session
    )

    assert "IntegrityError" in result["extraction"]["error"]
    assert result["first_refinement"] == {"created": 1}
    assert (
        await db_session.scalars(text("SELECT stage FROM dr_test_stages"))
    ).all() == ["succeeded"]


async def test_scheduled_sync_commits_successful_config_after_previous_failure(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    product = f"governance-test-{uuid4().hex}"
    monkeypatch.setattr(dr, "DR_PRODUCT", product)
    for target in ("dr_extraction", "dr_refinement"):
        db_session.add(
            ProductionFeishuConfig(
                product_name=product,
                app_id="demo-app",
                encrypted_app_secret="demo-encrypted",
                bitable_app_token="demo-workbook",
                table_id="demo-sheet",
                sync_target=target,
            )
        )
    await db_session.flush()

    async def write(
        config: ProductionFeishuConfig, session: AsyncSession
    ) -> dict[str, int]:
        config.remark = "saved"
        await session.flush()
        if config.sync_target == "dr_extraction":
            raise RuntimeError("simulated stage failure")
        return {"created": 1}

    monkeypatch.setattr(
        dr,
        "DR_LEDGER_STEPS",
        {
            "dr_extraction": ("extraction", write),
            "dr_refinement": ("first_refinement", write),
        },
    )
    connection = await db_session.connection()
    async with AsyncSession(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    ) as worker:
        results = await dr.run_dr_sync(worker)

    assert "RuntimeError" in results["dr_extraction"]["error"]
    assert results["dr_refinement"] == {"created": 1}
    rows = await db_session.execute(
        text("""
            SELECT sync_target, remark FROM production.production_feishu_configs
            WHERE product_name = :product
        """),
        {"product": product},
    )
    assert dict(rows.tuples().all()) == {
        "dr_extraction": None,
        "dr_refinement": "saved",
    }


async def test_sheet_lock_covers_remote_read_until_caller_commits(
    db_session: AsyncSession,
    mirror_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lock_probe = text("""
        SELECT pg_try_advisory_xact_lock(hashtextextended(:stage, 0))
    """)
    stage = {"stage": "production.dr_sheet:dr_extraction"}

    async def check_lock(
        config: ProductionFeishuConfig, session: AsyncSession
    ) -> dict[str, int]:
        async with mirror_session_factory() as observer:
            assert await observer.scalar(lock_probe, stage) is False
        return {"created": 1}

    monkeypatch.setitem(dr.DR_LEDGER_STEPS, "dr_extraction", ("extraction", check_lock))
    config = ProductionFeishuConfig(sync_target="dr_extraction")
    assert await sync_config_by_target(config, db_session) == {"created": 1}
    async with mirror_session_factory() as observer:
        assert await observer.scalar(lock_probe, stage) is False
        await db_session.commit()
        assert await observer.scalar(lock_probe, stage) is True
