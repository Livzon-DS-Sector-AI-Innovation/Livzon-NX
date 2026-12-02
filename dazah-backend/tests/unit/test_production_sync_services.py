"""生产模块飞书 sync 服务批量测试。

覆盖 27 个 *_sync.py 模块的主路径：空数据、有效记录创建、已有记录更新、缺关键字段跳过。
"""

from __future__ import annotations

import importlib
from datetime import date
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production import feishu_snapshot_sync

SYNC_MODULES = [
    "broth_receive_sync",
    "centrifuge1_sync",
    "centrifuge2_sync",
    "ceramic_clean_sync",
    "ceramic_equip_sync",
    "ceramic_feed_sync",
    "ceramic_ops_sync",
    "ceramic_sep_sync",
    "conc1_sync",
    "conc2_sync",
    "decolor1_sync",
    "dr_chromatography_sync",
    "dr_fourth_refinement_sync",
    "dr_refinement_sync",
    "dr_second_refinement_sync",
    "dr_third_refinement_sync",
    "dry_sync",
    "filter1_sync",
    "filter2_sync",
    "pack_sync",
    "pretreatment_sync",
    "recrystallize_sync",
    "seed_culture_sync",
]
SNAPSHOT_MODULES = [
    name
    for name in SYNC_MODULES
    if not name.startswith("dr_") and name != "seed_culture_sync"
]
RECONCILIATION_MODULES = [
    name
    for name in SNAPSHOT_MODULES
    if name not in {"broth_receive_sync", "pretreatment_sync"}
]

# seed_culture_sync 新链路会先 list_fields 解析候选列名，测试需一并 mock
# （list_fields 返回 [{"field_name": 飞书字段名}, ...]，取每列首个候选名）
FIELD_FIELD_ITEMS = [
    {"field_name": candidates[0]}
    for candidates in importlib.import_module(
        "app.modules.production.seed_culture_sync"
    ).FIELD_CANDIDATES.values()
]

FUNC_NAMES = {
    "broth_receive_sync": "sync_broth_receive",
    "centrifuge1_sync": "sync_centrifuge1",
    "centrifuge2_sync": "sync_centrifuge2",
    "ceramic_clean_sync": "sync_ceramic_clean",
    "ceramic_equip_sync": "sync_ceramic_equip",
    "ceramic_feed_sync": "sync_ceramic_feed",
    "ceramic_ops_sync": "sync_ceramic_ops",
    "ceramic_sep_sync": "sync_ceramic_sep",
    "conc1_sync": "sync_conc1",
    "conc2_sync": "sync_conc2",
    "decolor1_sync": "sync_decolor1",
    "dr_chromatography_sync": "sync_dr_chromatography",
    "dr_fourth_refinement_sync": "sync_dr_fourth_refinement",
    "dr_refinement_sync": "sync_dr_refinement",
    "dr_second_refinement_sync": "sync_dr_second_refinement",
    "dr_third_refinement_sync": "sync_dr_third_refinement",
    "dry_sync": "sync_dry",
    "filter1_sync": "sync_filter1",
    "filter2_sync": "sync_filter2",
    "pack_sync": "sync_pack",
    "pretreatment_sync": "sync_pretreatment",
    "recrystallize_sync": "sync_recrystallize",
    "seed_culture_sync": "sync_seed_culture_to_table",
}


def _session(existing: Any = None, record_id: str = "r1") -> AsyncMock:
    session = AsyncMock()
    result = MagicMock()
    result.fetchone = MagicMock(return_value=existing)
    if existing is not None:
        result.__iter__.return_value = [(existing[0], existing[1], record_id, None)]
    session.execute.return_value = result
    return session


def _config() -> SimpleNamespace:
    config = SimpleNamespace(
        app_id="app-id",
        encrypted_app_secret="encrypted-secret",
        bitable_app_token="token",
        table_id="tbl-1",
        sync_target="local",
        product_name="多拉菌素",
    )
    config.legacy_snapshot_source_key = feishu_snapshot_sync.snapshot_source_key(config)
    return config


def _batch_no_field(module: Any) -> str:
    """模块的业务键字段：优先 batch_no，否则按各模块跳过条件回退。"""
    mapping = getattr(module, "FIELD_MAPPING", None) or {}
    for key, value in mapping.items():
        if value == "batch_no":
            return str(key)
    for key, value in mapping.items():
        if value in ("received_batch", "membrane_no", "equipment_no"):
            return str(key)
    return next(iter(mapping)) if mapping else "批次号"


def _load_module(module_name: str) -> Any:
    module = importlib.import_module(f"app.modules.production.{module_name}")
    func = getattr(module, FUNC_NAMES[module_name], None)
    client = getattr(_transport_owner(module), "ProductionFeishuClient", None)
    if func is None or client is None:
        pytest.skip(f"{module_name} 结构不同，跳过")
    return module, func


def _transport_owner(module: Any) -> Any:
    return feishu_snapshot_sync if hasattr(module, "sync_owned_snapshot") else module


def _assert_no_snapshot_writes(session: AsyncMock, module_name: str) -> None:
    if module_name in RECONCILIATION_MODULES:
        session.execute.assert_awaited_once()
        assert "pg_advisory_xact_lock" in str(session.execute.await_args.args[0])
    else:
        session.execute.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("module_name", SNAPSHOT_MODULES)
async def test_sync_reads_all_snapshot_pages_before_writing(module_name: str) -> None:
    module, sync = _load_module(module_name)
    owner = _transport_owner(module)
    session = _session()
    key = _batch_no_field(module)

    async def fetch(*args: Any, **kwargs: Any) -> dict[str, Any]:
        _assert_no_snapshot_writes(session, module_name)
        cursor = kwargs.get("page_token")
        if cursor is None:
            return {
                "items": [{"record_id": "first", "fields": {key: "DEMO-A"}}],
                "has_more": True,
                "page_token": "next",
                "total": 2,
            }
        assert cursor == "next"
        return {
            "items": [{"record_id": "last", "fields": {key: "DEMO-B"}}],
            "has_more": False,
            "total": 2,
        }

    fetch_page = AsyncMock(side_effect=fetch)
    with (
        patch.object(owner, "decrypt_secret", return_value="demo-secret"),
        patch.object(owner.ProductionFeishuClient, "list_records", new=fetch_page),
    ):
        await sync(_config(), session)

    assert [call.kwargs.get("page_token") for call in fetch_page.await_args_list] == [
        None, "next"
    ]
    writes = [
        call.args[1]
        for call in session.execute.await_args_list
        if str(call.args[0]).lstrip().startswith("INSERT")
    ]
    column = module.FIELD_MAPPING[key]
    written_batches = {
        value
        for params in writes
        for bind, value in params.items()
        if bind == column or bind.startswith(f"{column}_")
    }
    assert written_batches == {"DEMO-A", "DEMO-B"}
    reconciliations = [
        call.args[1]["ids"]
        for call in session.execute.await_args_list
        if "SET is_deleted" in str(call.args[0])
    ]
    if module_name in RECONCILIATION_MODULES:
        assert len(reconciliations) == 1
        assert set(reconciliations[0]) == {"first", "last"}


@pytest.mark.anyio
@pytest.mark.parametrize("module_name", SNAPSHOT_MODULES)
async def test_snapshot_stays_untouched_after_later_page_failure(
    module_name: str,
) -> None:
    module, sync = _load_module(module_name)
    owner = _transport_owner(module)
    session = _session()
    key = _batch_no_field(module)
    fetch_page = AsyncMock(side_effect=[
        {
            "items": [{"record_id": "first", "fields": {key: "DEMO"}}],
            "has_more": True, "page_token": "next", "total": 2,
        },
        RuntimeError("模拟第二页失败"),
    ])
    with (
        patch.object(owner, "decrypt_secret", return_value="demo-secret"),
        patch.object(owner.ProductionFeishuClient, "list_records", new=fetch_page),
        pytest.raises(RuntimeError, match="第二页失败"),
    ):
        await sync(_config(), session)

    assert fetch_page.await_count == 2
    _assert_no_snapshot_writes(session, module_name)
    session.commit.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("module_name", RECONCILIATION_MODULES)
async def test_sync_preserves_existing_soft_deletions(module_name: str) -> None:
    module, sync = _load_module(module_name)
    owner = _transport_owner(module)
    session = _session(existing=(1, True), record_id="archived-row")
    key = _batch_no_field(module)
    with (
        patch.object(owner, "decrypt_secret", return_value="demo-secret"),
        patch.object(
            owner.ProductionFeishuClient, "list_records", new=AsyncMock(return_value={
                "items": [{"record_id": "archived-row", "fields": {key: "DEMO"}}],
                "has_more": False,
            }),
        ),
    ):
        result = await sync(_config(), session)

    assert result["created"] == result["updated"] == 0
    sql = [str(call.args[0]).strip() for call in session.execute.await_args_list]
    assert len(sql) == 3
    assert [line for line in sql if line.startswith(("INSERT", "UPDATE"))] == [sql[-1]]
    assert "SET is_deleted" in sql[-1]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "module_name", ["broth_receive_sync", "pretreatment_sync", "seed_culture_sync"]
)
async def test_full_import_limits_bulk_insert_size(module_name: str) -> None:
    module, sync = _load_module(module_name)
    owner = _transport_owner(module)
    session = _session()
    key = (
        module.FIELD_CANDIDATES["batch_no"][0]
        if module_name == "seed_culture_sync"
        else _batch_no_field(module)
    )
    pages = [
        {"record_id": f"rec-{n}", "fields": {key: f"DEMO-{n}"}}
        for n in range(201)
    ]
    fetch_page = AsyncMock(side_effect=[
        {"items": pages[:151], "has_more": True, "page_token": "next", "total": 201},
        {"items": pages[151:], "has_more": False, "total": 201},
    ])
    with (
        patch.object(owner, "decrypt_secret", return_value="demo-secret"),
        patch.object(owner.ProductionFeishuClient, "list_records", new=fetch_page),
        patch.object(
            owner.ProductionFeishuClient,
            "list_fields",
            new=AsyncMock(return_value=list(FIELD_FIELD_ITEMS)),
        ),
    ):
        result = await sync(_config(), session)

    assert result["created"] == 201
    rows_per_insert = [
        str(call.args[0]).count("gen_random_uuid()")
        for call in session.execute.await_args_list
    ]
    assert rows_per_insert == [100, 100, 1]


@pytest.mark.anyio
@pytest.mark.parametrize("module_name", SYNC_MODULES)
async def test_sync_empty_records(module_name: str) -> None:
    module, func = _load_module(module_name)
    owner = _transport_owner(module)
    session = _session()
    with patch.object(owner, "decrypt_secret", return_value="secret"):
        with (
            patch.object(
                owner.ProductionFeishuClient,
                "list_records",
                new=AsyncMock(return_value={"items": []}),
            ),
            patch.object(
                owner.ProductionFeishuClient,
                "list_fields",
                new=AsyncMock(return_value=list(FIELD_FIELD_ITEMS)),
            ),
        ):
            result = await func(_config(), session)
    assert isinstance(result, dict)


@pytest.mark.anyio
@pytest.mark.parametrize("module_name", SYNC_MODULES)
async def test_sync_creates_records(module_name: str) -> None:
    module, func = _load_module(module_name)
    owner = _transport_owner(module)
    # 查询不存在 → 走 INSERT 路径
    session = _session(existing=None)
    batch_key = _batch_no_field(module)
    with patch.object(owner, "decrypt_secret", return_value="secret"):
        with (
            patch.object(
                owner.ProductionFeishuClient,
                "list_records",
                new=AsyncMock(
                    return_value={
                        "items": [{"record_id": "r1", "fields": {batch_key: "B001"}}]
                    }
                ),  # noqa: E501
            ),
            patch.object(
                owner.ProductionFeishuClient,
                "list_fields",
                new=AsyncMock(return_value=list(FIELD_FIELD_ITEMS)),
            ),
        ):
            result = await func(_config(), session)
    assert isinstance(result, dict)
    assert session.execute.await_count >= 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    "module_name",
    [
        name
        for name in SYNC_MODULES
        if not name.startswith("dr_") and name != "seed_culture_sync"
    ],
)
async def test_sync_projects_feishu_values_before_persisting(module_name: str) -> None:
    module, sync = _load_module(module_name)
    owner = _transport_owner(module)
    session = _session()
    mapping = module.FIELD_MAPPING
    key = _batch_no_field(module)
    number_field = next(
        (source for source, dest in mapping.items() if dest in module.NUMBER_FIELDS),
        None,
    )
    fields = {key: [{"name": " demo-record ", "text": "unused"}]}
    expected: dict[str, str | float | date] = {key: "demo-record"}
    if number_field is not None:
        fields[number_field] = [{"text": " 1.25 "}, {"text": "9.99"}]
        expected[number_field] = 1.25
    for source, dest in mapping.items():
        if dest in module.DATE_FIELDS:
            fields[source] = [{"text": "2026-03-05"}, {"text": "2026-03-06"}]
            expected[source] = date(2026, 3, 5)
    item = {"record_id": "record-1", "fields": fields}
    with (
        patch.object(owner, "decrypt_secret", return_value="test-secret"),
        patch.object(
            owner.ProductionFeishuClient,
            "list_records",
            new=AsyncMock(return_value={"items": [item]}),
        ),
    ):
        await sync(_config(), session)

    params = next(
        call.args[1]
        for call in session.execute.await_args_list
        if str(call.args[0]).lstrip().startswith("INSERT")
    )
    for field, expected_value in expected.items():
        column = mapping[field]
        assert params.get(column, params.get(f"{column}_0")) == expected_value


@pytest.mark.anyio
@pytest.mark.parametrize("module_name", SYNC_MODULES)
async def test_sync_updates_existing_records(module_name: str) -> None:
    module, func = _load_module(module_name)
    owner = _transport_owner(module)
    # 查询已存在 → 走 UPDATE 路径
    session = _session(existing=(1, False))
    batch_key = _batch_no_field(module)
    with patch.object(owner, "decrypt_secret", return_value="secret"):
        with (
            patch.object(
                owner.ProductionFeishuClient,
                "list_records",
                new=AsyncMock(
                    return_value={
                        "items": [{"record_id": "r1", "fields": {batch_key: "B001"}}]
                    }
                ),  # noqa: E501
            ),
            patch.object(
                owner.ProductionFeishuClient,
                "list_fields",
                new=AsyncMock(return_value=list(FIELD_FIELD_ITEMS)),
            ),
        ):
            result = await func(_config(), session)
    assert isinstance(result, dict)


@pytest.mark.anyio
@pytest.mark.parametrize("module_name", SYNC_MODULES)
async def test_sync_skips_records_without_batch_no(module_name: str) -> None:
    module, func = _load_module(module_name)
    owner = _transport_owner(module)
    session = _session()
    with patch.object(owner, "decrypt_secret", return_value="secret"):
        with (
            patch.object(
                owner.ProductionFeishuClient,
                "list_records",
                new=AsyncMock(
                    return_value={
                        "items": [{"record_id": "r1", "fields": {"备注": "x"}}]
                    }
                ),  # noqa: E501
            ),
            patch.object(
                owner.ProductionFeishuClient,
                "list_fields",
                new=AsyncMock(return_value=list(FIELD_FIELD_ITEMS)),
            ),
        ):
            result = await func(_config(), session)
    assert isinstance(result, dict)


DR_SYNC_MODULES = [
    "dr_chromatography_sync",
    "dr_fourth_refinement_sync",
    "dr_refinement_sync",
    "dr_second_refinement_sync",
    "dr_third_refinement_sync",
]

DR_FUNCS = {
    "dr_chromatography_sync": "sync_dr_chromatography",
    "dr_fourth_refinement_sync": "sync_dr_fourth_refinement",
    "dr_refinement_sync": "sync_dr_refinement",
    "dr_second_refinement_sync": "sync_dr_second_refinement",
    "dr_third_refinement_sync": "sync_dr_third_refinement",
}


@pytest.mark.anyio
@pytest.mark.parametrize("module_name", [*DR_SYNC_MODULES, "dr_feishu_sync"])
async def test_dr_sync_empty_sheet(module_name: str) -> None:
    module = importlib.import_module(f"app.modules.production.{module_name}")
    config = _config()
    func = getattr(module, DR_FUNCS.get(module_name, "sync_dr_extraction"))
    session = _session()
    read = AsyncMock(return_value=[])
    with patch.object(module, "decrypt_secret", return_value="secret"):
        with patch.object(module, "read_text_sheet", read):
            result = await func(config, session)
    assert isinstance(result, dict)
    sheet_id = getattr(
        module,
        "REFINEMENT_SHEET",
        getattr(module, "CHROMATOGRAPHY_SHEET", config.table_id),
    )
    read.assert_awaited_once_with(
        app_id=config.app_id,
        app_secret="secret",
        spreadsheet_token=config.bitable_app_token,
        sheet_id=sheet_id,
        cell_range=module.SHEET_RANGE,
    )
    session.execute.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("module_name", DR_SYNC_MODULES)
async def test_dr_sync_empty_rows_skipped(module_name: str) -> None:
    module = importlib.import_module(f"app.modules.production.{module_name}")
    func = getattr(module, DR_FUNCS[module_name])
    session = _session()
    with patch.object(module, "decrypt_secret", return_value="secret"):
        with patch.object(
            module, "read_text_sheet", new=AsyncMock(return_value=[["", ""]])
        ):  # noqa: E501
            result = await func(_config(), session)
    assert isinstance(result, dict)


@pytest.mark.anyio
async def test_fa_acid_sync_run_empty() -> None:
    module = importlib.import_module("app.modules.production.fa_acid_sync")
    session = _session()
    with (
        patch.object(module, "read_text_sheet", new=AsyncMock(return_value=[])),
        patch(
            "app.modules.production.fa_feishu_scheduler._get_fa_spreadsheet_config",
            new=AsyncMock(
                return_value={
                    "spreadsheet_token": "configured-workbook",
                    "app_id": "app-id",
                    "app_secret": "app-secret",
                }
            ),
        ),
    ):
        result = await module.run(session)
    assert result == {"total_rows": 0, "batches": 0}
    session.execute.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.anyio
@pytest.mark.parametrize("module_name", [*SNAPSHOT_MODULES, "seed_culture_sync"])
async def test_sync_rejects_malformed_provider_records_before_writing(
    module_name: str,
) -> None:
    from app.platform.integrations.feishu.bitable_sync_client import BitableSyncClient

    module, func = _load_module(module_name)
    owner = _transport_owner(module)
    session = _session()
    with (
        patch.object(owner, "decrypt_secret", return_value="demo-secret"),
        patch.object(
            BitableSyncClient,
            "request",
            new=AsyncMock(return_value={"items": [None, "text", 42]}),
        ),
        pytest.raises(RuntimeError, match="飞书响应格式无效"),
    ):
        await func(_config(), session)

    _assert_no_snapshot_writes(session, module_name)


# ═══════════ mc_feishu_sheets_sync 服务主路径（db+network 走 mock） ═══════════


class _FakeResult:
    """模拟 sqlalchemy Result：scalars().first() 与 fetchone() 同步。"""

    def __init__(self, session: Any) -> None:
        self._session = session

    def scalars(self) -> Any:
        return self

    def first(self) -> Any:
        return self._session.existing

    def fetchone(self) -> Any:
        return self._session.fetchone_val

    def all(self) -> Any:
        # run_dr_sync 用 result.all()
        return self._session.existing or []


class _FakeSession:
    """模拟 AsyncSession：execute 返回可 scalars().first() / fetchone() 的 Result。"""

    def __init__(
        self, config: Any = None, existing: Any = None, fetchone_val: Any = None
    ) -> None:
        self.config = config
        self.existing = existing
        self.fetchone_val = fetchone_val
        self.executed: list[Any] = []

    async def execute(self, stmt: Any, *args: Any, **kwargs: Any) -> Any:
        self.executed.append(stmt)
        return _FakeResult(self)

    async def commit(self) -> Any:
        pass

    async def rollback(self) -> Any:
        pass


@pytest.mark.anyio
async def test_mc_sync_unknown_module_reports_error() -> Any:
    """未知模块返回错误而不抛异常。"""
    from app.modules.production import mc_feishu_sheets_sync as sync

    # 提供有效配置对象，使 run_mc_sync 能拿到 cfg
    cfg_obj = SimpleNamespace(
        bitable_app_token="sptoken",
        app_id="app-id",
        encrypted_app_secret="enc-secret",
    )
    session = _FakeSession(existing=cfg_obj)
    with patch.object(sync, "decrypt_secret", return_value="secret"):
        # run_mc_sync 内部 import mc_yield_anomaly_detector.run_anomaly_detection
        with patch(
            "app.modules.production.mc_yield_anomaly_detector.run_anomaly_detection",
            new=AsyncMock(return_value={}),
        ):
            with patch.object(sync, "_sync_lineage", new=AsyncMock(return_value=0)):
                result = await sync.run_mc_sync(
                    ["not_a_module"], cast(AsyncSession, session)
                )
    assert result["not_a_module"]["error"]


@pytest.mark.anyio
async def test_mc_sync_config_missing_secret_ok() -> Any:
    from app.modules.production import mc_feishu_sheets_sync as sync

    session = _FakeSession(existing=None)
    with patch.object(sync, "decrypt_secret", return_value="secret"):
        with patch.object(
            sync,
            "_get_mc_spreadsheet_config",
            new=AsyncMock(
                return_value={
                    "spreadsheet_token": "t",
                    "app_id": "a",
                    "app_secret": "s",
                }
            ),
        ):
            with patch(
                "app.modules.production.mc_yield_anomaly_detector.run_anomaly_detection",
                new=AsyncMock(return_value={}),
            ):
                with patch.object(sync, "_sync_lineage", new=AsyncMock(return_value=0)):
                    result = await sync.run_mc_sync([], cast(AsyncSession, session))
    assert isinstance(result, dict)


@pytest.mark.anyio
async def test_dr_run_sync_no_config_returns_error() -> Any:
    """DR 同步无配置时返回 error 而非异常。"""
    from app.modules.production import dr_feishu_sync as drsync

    session = _FakeSession(existing=[])
    result = await drsync.run_dr_sync(cast(AsyncSession, session))
    assert "error" in result


@pytest.mark.anyio
async def test_dr_run_sync_with_configs_runs_rollback_on_error() -> Any:
    """DR 同步遍历配置，某个 target 失败时记录 error 并回滚。"""
    from app.modules.production import dr_feishu_sync as dr

    cfg1 = SimpleNamespace(id="c1", sync_target="production_plan")
    cfg2 = SimpleNamespace(id="c2", sync_target="dr_plan")
    result = MagicMock()
    result.all.return_value = [(cfg1.id, cfg1.sync_target), (cfg2.id, cfg2.sync_target)]
    session = AsyncMock()
    session.execute.return_value = result
    session.scalar.side_effect = [cfg1, cfg2]
    with patch(
        "app.modules.production.production_plan_service.sync_config_by_target",
        new=AsyncMock(return_value={"error": "simulated failure"}),
    ):
        result = await dr.run_dr_sync(session)
    assert result[cfg1.sync_target]["error"] == "simulated failure"
    assert result[cfg2.sync_target]["error"] == "simulated failure"
    assert session.rollback.await_count == 2
    session.commit.assert_not_awaited()


# ═══════════ dr_lineage_api 辅助查询（SQL mock） ═══════════

_MM_UNSET = object()


def _result_with(fetchone: Any = _MM_UNSET, fetchall: Any = _MM_UNSET) -> Any:
    r = MagicMock()
    if fetchone is not _MM_UNSET:
        r.fetchone.return_value = fetchone
    if fetchall is not _MM_UNSET:
        r.fetchall.return_value = fetchall
    return r


def _result_fetchone(v: Any) -> Any:
    r = MagicMock()
    r.fetchone.return_value = v
    return r


def _result_fetchall(v: Any) -> Any:
    r = MagicMock()
    if isinstance(v, list):
        r.fetchall.return_value = v
    else:
        r.fetchall.return_value = [v]
    return r


@pytest.mark.anyio
async def test_dr_lineage_resolve_prefers_explicit_stage() -> Any:
    drlineage = importlib.import_module("app.modules.production.dr_lineage_api")
    session = AsyncMock()

    async def _exec(sql: Any, params: Any = None) -> Any:
        s = str(sql)
        if "SELECT 1 FROM production.dr_extractions" in s:
            return _result_fetchone(True)
        return _result_fetchone(True)

    session.execute.side_effect = _exec
    stg, bn = await drlineage._resolve(session, "extraction", "DR-26026-1")
    assert stg == "extraction"
    assert bn == "DR-26026-1"


@pytest.mark.anyio
async def test_dr_lineage_resolve_falls_back_to_probe() -> Any:
    drlineage = importlib.import_module("app.modules.production.dr_lineage_api")
    session = AsyncMock()

    async def branch(sql: Any, *q: Any) -> Any:
        s = str(sql)
        if "SELECT 1 FROM production.dr_first_refinement" in s:
            return _result_fetchone(True)
        return _result_fetchone(None)

    session.execute.side_effect = branch
    stg, bn = await drlineage._resolve(session, "", "DR-F1-24019")
    assert stg == "first_refinement"


@pytest.mark.anyio
async def test_dr_lineage_upstream_downstream_branches() -> Any:
    drlineage = importlib.import_module("app.modules.production.dr_lineage_api")
    session = AsyncMock()

    async def branch(sql: Any, *q: Any, **k: Any) -> Any:
        s = str(sql)
        if "dr_extractions e" in s and "fermentation_batch_id" in s:
            return _result_fetchone(SimpleNamespace(fermentation_batch_id="fb1"))
        if "SELECT batch_no FROM production.dr_fermentation_batches" in s:
            return _result_fetchone(SimpleNamespace(batch_no="DR-26026"))
        if (
            "DISTINCT extraction_batch_no FROM production.dr_chromatography_crystal"
            in s
        ):  # noqa: E501
            return _result_fetchall(SimpleNamespace(extraction_batch_no="DR-E1"))
        if "DISTINCT chromatography_batch_no" in s and "wet_powder_batch_no" in s:  # noqa: E501
            return _result_fetchall(SimpleNamespace(chromatography_batch_no="DR-C1"))
        if "DISTINCT wet_powder_batch_no" in s:
            return _result_fetchall(SimpleNamespace(wet_powder_batch_no="DR-24019-1"))
        if "SELECT feed_batch_no, feed_pure_kg" in s:
            return _result_fetchall(
                [
                    SimpleNamespace(
                        feed_batch_no="DR-F1-1 + DR-F1-2", feed_pure_kg=0.0
                    ),
                    SimpleNamespace(feed_batch_no="DR-H1", feed_pure_kg=0.0),
                ]
            )  # noqa: E501
        if "SELECT DISTINCT extraction_batch_no FROM production.dr_extractions" in s:
            return _result_fetchall(SimpleNamespace(extraction_batch_no="DR-260-1"))
        if s.startswith("SELECT DISTINCT refinement_batch_no"):
            return _result_fetchall(SimpleNamespace(refinement_batch_no="DR-F2-1"))
        return _result_fetchall([])

    session.execute.side_effect = branch

    up = await drlineage._upstream(session, "extraction", "DR-26026-1")
    assert up[0][0] == "fermentation"
    up2 = await drlineage._upstream(session, "chromatography", "DR-C1")
    assert up2[0][0] == "extraction"
    up3 = await drlineage._upstream(session, "first_refinement", "DR-F1-24019-1")
    assert up3[0][0] == "chromatography"
    up4 = await drlineage._upstream(session, "second_refinement", "DR-F2-1")
    assert up4[0][0] in ("first_refinement", "recovery")
    dn = await drlineage._downstream(session, "fermentation", "DR-B-26")
    assert dn[0][0] == "extraction"
    dn2 = await drlineage._downstream(session, "first_refinement", "DR-F1-1")
    assert dn2[0][0] == "second_refinement"


@pytest.mark.anyio
async def test_fa_feishu_sync_fermentation_parse_and_upsert() -> Any:
    fafsync = importlib.import_module("app.modules.production.fa_feishu_sync")
    rows = [
        [
            "2026-03-05",
            "FA-EX1",
            "",
            "10",
            "100",
            "500",
            "600",
            "80",
            "1.2",
            "20",
            "0.39",
            "5",
            "0.5",
        ],  # noqa: E501
        [
            "2026-03-05",
            "FA-EX1",
            "FA-EX1C",
            "5",
            "90",
            "300",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ],  # noqa: E501
        ["2026.03.06", "FA-EX2", "", "8", "", "", "400", "", "", "", "", "", "", ""],
        ["03月份", "", "", "", "", "", "", "", "", "", "", "", ""],
        ["", "FA-EX3", "", "", "", "", "", "", "", "", "", "", ""],
        ["", "", "", "", "", "", "", "", "", "", "", "", ""],
    ]
    session = AsyncMock()
    result = MagicMock()
    result.rowcount = 2
    session.execute.return_value = result
    from unittest.mock import patch as _patch

    with _patch.object(fafsync, "read_text_sheet", new=AsyncMock(return_value=rows)):
        out = await fafsync.sync_fermentation(session, "token", "app", "sec")
    assert out["batches"] >= 1
    assert out["sub_batches"] >= 1


# ═══════════ mc_feishu_sheets_sync._sync_extraction 主路径（models mock） ═══════════


@pytest.mark.anyio
async def test_mc_sync_extraction_full_path() -> Any:
    """覆盖 _sync_extraction 的创建/更新主表与投入明细、跳过行。"""
    from app.modules.production import mc_feishu_sheets_sync as sync

    rows = [
        [
            "2026-03-01",
            "MC-101",
            "MC-C1",
            "5",
            "90",
            "100",
            "80",
            "90",
            "85",
            "800",
            "2.0",
            "86",
            "10",
            "5",
            "90",
            "2",
            "50",
            "0.9",
            "1.0",
            "500",
            "2",
            "0.88",
        ],  # noqa: E501
        [
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ],  # noqa: E501
        [
            "03月份",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ],  # noqa: E501
        [
            "2026-03-02",
            "MC-0102",
            "MC-B",
            "10",
            "88",
            "90",
            "7",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ],  # noqa: E501
    ]
    session = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    session.execute.return_value = result
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    with patch.object(sync, "read_text_sheet", new=AsyncMock(return_value=rows)):
        stats = await sync._sync_extraction(session, "tok", "app", "sec")
    assert stats["created_records"] >= 1
    assert stats["created_inputs"] >= 1
    assert stats["skipped"] >= 1


@pytest.mark.anyio
async def test_mc_sync_refinement_and_ba() -> Any:
    """覆盖 _sync_refinement 创建/更新 + _sync_ba 交叉表解析。"""
    from app.modules.production import mc_feishu_sheets_sync as sync

    # refinement: 有批次行 + 投入行 + 跳过行
    ref_rows = [
        [
            "2026-03-01",
            "MC-F2-101",
            "MC-F1-501",
            "30",
            "30",
            "5",
            "90",
            "25",
            "20",
            "180",
            "T1",
            "1.2",
            "C1",
            "10",
            "8",
            "120",
            "0.9",
            "0.88",
            "300",
            "2.0",
            "1.5",
        ],  # noqa: E501
        [
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ],  # noqa: E501
        [
            "2026-03-02",
            "MC-F2-0102",
            "",
            "5",
            "5",
            "1",
            "85",
            "4",
            "3",
            "90",
            "T2",
            "0.8",
            "C2",
            "2",
            "1.5",
            "60",
            "0.95",
            "0.9",
            "150",
            "1.0",
            "0.8",
        ],  # noqa: E501
    ]
    session = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    session.execute.return_value = result
    session.flush = AsyncMock()
    session.commit = AsyncMock()
    with patch.object(sync, "read_text_sheet", new=AsyncMock(return_value=ref_rows)):
        stats = await sync._sync_refinement(session, "tok", "app", "sec")
    assert stats["created_records"] >= 1
    assert stats["created_inputs"] >= 1

    # ba: 交叉表（表头含日期，数据行含 入库/合计/空/跳过）
    ba_rows = [
        ["消耗记录", "日期", "2026.03.01", "2026.03.02"],
        ["", "1#萃取罐", "21.1", ""],
        ["", "入库A", "5.5", ""],
        ["", "合计(吨)", "50", ""],
        ["", "成品入库累计", "90", ""],
        ["", "2#罐", "", "3.3"],
    ]
    session2 = AsyncMock()
    result2 = MagicMock()
    result2.scalar_one_or_none.return_value = None
    session2.execute.return_value = result2
    with patch.object(sync, "read_text_sheet", new=AsyncMock(return_value=ba_rows)):
        stats2 = await sync._sync_ba(session2, "tok", "app", "sec")
    assert stats2["created_records"] >= 1
    assert stats2["skipped"] == 0


# ═══════════ dr_feishu_sync.run_dr_sync / 调度器 ═══════════


@pytest.mark.anyio
async def test_run_dr_sync_no_config() -> Any:
    """run_dr_sync: 无配置 → 返回 error。"""
    from unittest.mock import AsyncMock, MagicMock

    from app.modules.production import dr_feishu_sync as drsync

    session = AsyncMock()
    result = MagicMock()
    result.all.return_value = []
    session.execute.return_value = result
    res = await drsync.run_dr_sync(session)
    assert "error" in res


@pytest.mark.anyio
async def test_run_dr_sync_with_config() -> Any:
    """run_dr_sync: 有配置 → 调用 sync_config_by_target（注入）。"""
    from unittest.mock import AsyncMock, MagicMock, patch

    from app.modules.production import dr_feishu_sync as drsync

    session = AsyncMock()
    result = MagicMock()
    cfg = SimpleNamespace(id="config-id", sync_target="extraction")
    result.all.return_value = [(cfg.id, cfg.sync_target)]
    session.execute.return_value = result
    session.scalar.return_value = cfg

    with patch(
        "app.modules.production.production_plan_service.sync_config_by_target",
        new=AsyncMock(return_value={"created": 5}),
    ):
        res = await drsync.run_dr_sync(session)
    assert res["extraction"] == {"created": 5}
    session.commit.assert_awaited_once()


# ═══════════ dr_*_refinement_sync ═══════════


@pytest.mark.anyio
@pytest.mark.parametrize("module_name", DR_SYNC_MODULES)
async def test_dr_refinement_sync_with_data(module_name: str) -> Any:
    """带数据同步：命中 DELETE + INSERT 主路径。"""
    module = importlib.import_module(f"app.modules.production.{module_name}")
    func = getattr(module, DR_FUNCS[module_name])
    col = getattr(module, "COL", {})
    merge_keys = getattr(module, "MERGE_KEYS", [])
    batch_key = next((k for k in merge_keys if "batch_no" in k), None)
    col_idx = col.get(batch_key)
    if col_idx is None:
        pytest.skip(f"{module_name} 无批号字段")
    ncols = max(col.values()) + 1
    row = [""] * ncols
    row[col_idx] = "DR-BATCH-001"
    feed_key = next((k for k in col if "feed" in k and "batch" in k), None)
    if feed_key:
        row[col[feed_key]] = "DR-FB-001"
    session = _session()
    with patch.object(module, "decrypt_secret", return_value="secret"):
        with patch.object(module, "read_text_sheet", new=AsyncMock(return_value=[row])):
            result = await func(_config(), session)
    assert isinstance(result, dict)
    session.commit.assert_not_awaited()
