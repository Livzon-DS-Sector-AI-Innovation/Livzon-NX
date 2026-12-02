"""DR 多拉菌素 飞书同步 coverage。

覆盖 dr_feishu_sync：
upsert 创建与更新路径 / 合并单元格继承 / 杂质更新 / 空行跳过 / 行异常回滚、
run_dr_sync 无配置与回滚、run_scheduled_dr_sync 成功与异常分支。
全部 mock，无真实网络/DB。
"""

from __future__ import annotations

import importlib
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.exc import IntegrityError


def _config() -> SimpleNamespace:
    return SimpleNamespace(
        app_id="app-id",
        encrypted_app_secret="enc-secret",
        bitable_app_token="bitable-token",
        table_id="tbl-1",
        sync_target="extraction",
        product_name="多拉菌素",
    )


def _empty_row() -> list[str]:
    return [""] * 34


def _row(values: dict[int, str]) -> list[str]:
    row = _empty_row()
    for idx, val in values.items():
        row[idx] = val
    return row


def _scalar_result(fetchone: Any = None, scalar: Any = None) -> Any:
    """模拟 sqlalchemy Result：fetchone 决定 update/insert，scalar_one 返回新 UUID。"""
    r = MagicMock()
    r.fetchone.return_value = fetchone
    if scalar is not None:
        r.scalar_one.return_value = scalar
    return r


class _DrSession:
    """按表判定 update/create：已有表 SELECT 返回已有行，否则返回 None 走 INSERT。"""

    def __init__(self, existing: Any = ()) -> None:
        self.existing = set(existing)
        self.commits = 0
        self.rollbacks = 0
        self.executed: list[Any] = []

    async def execute(self, stmt: Any, *args: Any, **kwargs: Any) -> Any:
        s = str(stmt)
        self.executed.append(s)
        if s.startswith("SELECT id FROM"):
            table = s.split(" FROM ")[1].split(" WHERE")[0].strip()
            if table in self.existing:
                return _scalar_result(fetchone=(f"existing-{table}",), scalar=None)
            return _scalar_result(fetchone=None, scalar=f"new-uuid-{table}")
        return MagicMock()

    async def commit(self) -> Any:
        self.commits += 1

    @asynccontextmanager
    async def begin_nested(self) -> Any:
        try:
            yield
        except IntegrityError:
            self.rollbacks += 1
            raise


CREATED_ROWS = [
    # 全空行 → 跳过（_is_empty）
    _empty_row(),
    # 有备注但无批次 → 没有 batch → 跳过（无 cur_batch）
    _row({3: "甲班", 4: "5"}),
    # 有批号无罐号 → 批次 upsert 后因为没有 cur_tank_id 而跳过
    _row({1: "DR-NO-TANK", 3: "甲班"}),
    # 有批次有罐号但无萃取 → batch/tank 创建后无 cur_extr_id 而跳过
    _row({1: "DR-B-26", 2: "DR-T1", 4: "5", 5: "500", 8: "10", 9: "08:00"}),
    # 完整行：批次/罐/萃取/滤液/杂质
    _row(
        {
            0: "5月1日",
            1: "DR-B-27",
            2: "DR-T2",
            4: "50",
            5: "500",
            6: "495",
            7: "495",
            8: "10",
            9: "08:00",
            10: "DR-EX-1",
            11: "5",
            12: "1200",
            13: "FT-1",
            14: "100",
            15: "88",
            16: "880",
            17: "10",
            18: "10.5",
            19: "900",
            23: "0.1",
            24: "0.2",
            25: "0.3",
            26: "0.4",
            27: "0.5",
            28: "0.6",
            29: "0.7",
            30: "0.05",
            31: "0.5",
            32: "5",
            33: "99.8",
        }
    ),
    # 无批号，但罐号/萃取号沿用上一个 batch/tank/extr → 创建新罐/萃取/滤液
    _row({2: "DR-T3", 10: "DR-EX-2", 13: "FT-R2"}),
]

_created_sheet_mock = AsyncMock(return_value=CREATED_ROWS)


# ═══════════ sync_dr_extraction 主路径 ═══════════


@pytest.mark.anyio
async def test_dr_sync_creates_all_tables() -> Any:
    mod = importlib.import_module("app.modules.production.dr_feishu_sync")
    session = _DrSession(existing=())
    with patch.object(mod, "decrypt_secret", return_value="secret"):
        with patch.object(mod, "read_text_sheet", _created_sheet_mock):
            stats = await mod.sync_dr_extraction(_config(), session)
    assert stats["created_batches"] >= 2  # DR-NO-TANK + DR-B-26
    assert stats["created_tanks"] >= 2
    assert stats["created_extractions"] >= 2
    assert stats["created_filtrates"] >= 2
    assert stats["skipped"] >= 1  # 全空行 + 无罐号行
    assert session.commits == 0


@pytest.mark.anyio
async def test_dr_dr_sync_updates_existing_tables() -> Any:
    mod = importlib.import_module("app.modules.production.dr_feishu_sync")
    tables = (
        "production.dr_fermentation_batches",
        "production.dr_fermentation_tanks",
        "production.dr_extractions",
        "production.dr_filtrates",
    )
    session = _DrSession(existing=tables)
    with patch.object(mod, "decrypt_secret", return_value="secret"):
        with patch.object(mod, "read_text_sheet", _created_sheet_mock):
            stats = await mod.sync_dr_extraction(_config(), session)
    assert stats["updated_batches"] >= 2
    assert stats["updated_tanks"] >= 2
    assert stats["updated_extractions"] >= 2
    assert stats["updated_filtrates"] >= 2
    assert stats["created_batches"] == 0


@pytest.mark.anyio
async def test_dr_dr_sync_row_exception_rolls_back() -> Any:
    """单行写入失败时仅回滚保存点，并且统计只计成功行。"""
    mod = importlib.import_module("app.modules.production.dr_feishu_sync")
    session = _DrSession(existing=())
    rows = [
        _row({1: "DR-ERR", 2: "DR-T-ERR", 10: "DR-EX-ERR"}),
        _row({1: "DR-OK", 2: "DR-T-OK", 10: "DR-EX-OK"}),
    ]
    orig = mod._upsert

    async def flaky_upsert(
        session_: Any,
        table: Any,
        data: Any,
        unique_keys: Any,
        stats: Any,
        stat_key: Any,
    ) -> Any:
        if table == "production.dr_extractions":
            raise IntegrityError(None, None, ValueError("simulated row conflict"))
        return await orig(session_, table, data, unique_keys, stats, stat_key)

    with patch.object(mod, "decrypt_secret", return_value="secret"):
        with patch.object(mod, "read_text_sheet", new=AsyncMock(return_value=rows)):
            with patch.object(mod, "_upsert", new=flaky_upsert):
                stats = await mod.sync_dr_extraction(_config(), session)
    assert stats["errors"] == 2
    assert session.rollbacks == 2
    assert stats["created_batches"] == 0


# ═══════════ run_dr_sync / run_scheduled_dr_sync ═══════════


class _Ctx:
    def __init__(self, session: Any) -> None:
        self.session = session

    async def __aenter__(self) -> Any:
        return self.session

    async def __aexit__(self, *args: Any) -> Any:
        return False


@pytest.mark.anyio
async def test_run_dr_sync_no_config_returns_error() -> Any:
    mod = importlib.import_module("app.modules.production.dr_feishu_sync")
    session = AsyncMock()
    result = MagicMock()
    result.all.return_value = []
    session.execute.return_value = result
    res = await mod.run_dr_sync(session)
    assert "error" in res


@pytest.mark.anyio
async def test_run_dr_sync_partial_fail_rollback() -> Any:
    """某一 target 失败 → 该 target error，session.rollback 被调用。"""
    mod = importlib.import_module("app.modules.production.dr_feishu_sync")
    cfg1 = SimpleNamespace(id="c1", sync_target="extraction")
    cfg2 = SimpleNamespace(id="c2", sync_target="dr_plan")
    session = AsyncMock()
    result = MagicMock()
    result.all.return_value = [(cfg1.id, cfg1.sync_target), (cfg2.id, cfg2.sync_target)]
    session.execute.return_value = result
    session.scalar.side_effect = [cfg1, cfg2]
    with patch(
        "app.modules.production.production_plan_service.sync_config_by_target",
        new=AsyncMock(side_effect=[RuntimeError("simulated failure"), {"created": 2}]),
    ):
        res = await mod.run_dr_sync(session)
    assert "RuntimeError" in res[cfg1.sync_target]["error"]
    assert res[cfg2.sync_target] == {"created": 2}
    session.rollback.assert_awaited_once()
    session.commit.assert_awaited_once()


@pytest.mark.anyio
async def test_dr_background_sync_reports_failure_and_propagates_execution_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mod = importlib.import_module("app.modules.production.dr_feishu_sync")
    session = AsyncMock()

    with patch("app.core.database.async_session_factory", new=lambda: _Ctx(session)):
        with patch.object(
            mod,
            "run_dr_sync",
            new=AsyncMock(
                return_value={
                    "extraction": {"created": 1},
                    "dr_ledger": {"extraction": {"error": "demo failure"}},
                }
            ),
        ) as sync:
            await mod.run_scheduled_dr_sync()
    sync.assert_awaited_once_with(session)
    assert "1 个同步目标失败" in caplog.text
    assert "dr_ledger" in caplog.text

    with patch("app.core.database.async_session_factory", new=lambda: _Ctx(session)):
        with patch.object(
            mod, "run_dr_sync", new=AsyncMock(side_effect=RuntimeError("db down"))
        ):
            with pytest.raises(RuntimeError, match="db down"):
                await mod.run_scheduled_dr_sync()


# ═══════════ sync_dr_ledger 聚合同步 ═══════════


def test_sync_dr_ledger_runs_all_steps_and_isolates_failures() -> Any:
    """dr_ledger 顺序执行全部工段同步，单表失败不影响其它工段。"""
    import asyncio

    import app.modules.production.dr_feishu_sync as sync_mod

    steps = sync_mod.DR_LEDGER_STEPS
    assert list(steps) == [
        "dr_extraction",
        "dr_refinement",
        "dr_second_refinement",
        "dr_third_refinement",
        "dr_fourth_refinement",
        "dr_chromatography",
    ]
    assert steps["dr_refinement"][0] == "first_refinement"
    ok_stats = {"created": 1, "updated": 0, "skipped": 0, "errors": 0}
    dispatch = AsyncMock(
        side_effect=[
            ok_stats,
            RuntimeError("simulated failure"),
            ok_stats,
            ok_stats,
            ok_stats,
            ok_stats,
        ]
    )
    session = MagicMock()
    session.commit = AsyncMock()
    with patch.object(sync_mod, "sync_dr_sheet", dispatch):
        result = asyncio.run(sync_mod.sync_dr_ledger(_config(), session))

    assert [call.args[0] for call in dispatch.await_args_list] == list(steps)
    assert result["extraction"]["created"] == 1
    assert "RuntimeError" in result["first_refinement"]["error"]
    assert result["second_refinement"]["created"] == 1
    assert result["chromatography"]["created"] == 1
    session.commit.assert_not_awaited()
