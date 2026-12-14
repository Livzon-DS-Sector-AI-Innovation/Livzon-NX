"""采购合同台账的探测、保存、同步、列表和手工补录。"""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from app.modules.procurement import contract_ledger
from app.modules.procurement.contract_ledger import (
    ContractLedgerNotConfiguredError,
    claim_contract_ledger_sync,
    create_contract_ledger_entry,
    list_contract_ledger,
    probe_contract_ledger,
    run_contract_ledger_sync,
    save_contract_ledger_config,
)
from app.modules.procurement.models import ContractLedgerConfig

GRID = [
    [
        "序号",
        "签订日期",
        "合同名称",
        "合同对象",
        "合同号",
        "合同总价",
        "合同列不含税金额",
        "合同对象纳税人识别号",
        "签订人",
        "备注",
        "税率",
    ],
    [
        "4",
        "2024/03/01",
        "黄豆饼粉",
        "供应商甲",
        "HT-1",
        "1000",
        "900",
        "",
        "张三",
        "",
        "0.13",
    ],
]
SHEETS = [
    {
        "sheet_id": "4FgFFt",
        "title": "2024年至今",
        "sheet_name": "2024年至今",
        "column_count": 14,
        "row_count": 2,
        "recognized": True,
    }
]


class _Rows:
    def __init__(self, values: list[object]) -> None:
        self._values = values

    def all(self) -> list[object]:
        return self._values


class _Result:
    def __init__(self, config: ContractLedgerConfig | None) -> None:
        self._config = config

    def scalar_one_or_none(self) -> ContractLedgerConfig | None:
        return self._config


class _Session:
    def __init__(self, config: ContractLedgerConfig | None) -> None:
        self.config = config
        self.added: list[object] = []
        self.scalars_queue: list[list[object]] = []
        self.scalar_queue: list[object] = []

    async def execute(self, *_args: object, **_kwargs: object) -> _Result:
        return _Result(self.config)

    async def scalar(self, *_args: object, **_kwargs: object) -> object:
        return self.scalar_queue.pop(0) if self.scalar_queue else 1

    async def scalars(self, *_args: object, **_kwargs: object) -> _Rows:
        values = self.scalars_queue.pop(0) if self.scalars_queue else []
        return _Rows(values)

    async def get(self, _model: object, _ident: object) -> ContractLedgerConfig | None:
        return self.config

    def add(self, row: object) -> None:
        self.added.append(row)

    def add_all(self, rows: list[object]) -> None:
        self.added.extend(rows)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        return None


def _config(**overrides: object) -> ContractLedgerConfig:
    user_id = uuid4()
    values: dict[str, object] = {
        "id": uuid4(),
        "config_key": "contract-ledger",
        "source_url": "https://example.feishu.cn/sheets/OldToken",
        "spreadsheet_token": "OldToken",
        "spreadsheet_title": "旧表",
        "sheets": SHEETS,
        "sync_status": "idle",
        "sync_error": "",
        "sync_started_at": None,
        "last_synced_at": datetime(2026, 12, 13, tzinfo=UTC),
        "synced_row_count": 1,
        "last_test_status": "",
        "last_test_error": "",
        "is_deleted": False,
        "created_by": user_id,
        "updated_by": user_id,
    }
    values.update(overrides)
    return ContractLedgerConfig(**values)


def _patch_feishu(monkeypatch: pytest.MonkeyPatch) -> None:
    async def credentials(_db: object) -> tuple[str, str]:
        return "cli_app", "secret"

    async def sheets(
        _client: object, *, token: str
    ) -> tuple[str, list[dict[str, object]]]:
        assert token
        return "采购合同登记表", SHEETS

    async def sheet_range(
        _client: object,
        *,
        token: str,
        sheet_id: str,
        cell_range: str,
        **_kwargs: object,
    ) -> list[list[str]]:
        assert token and sheet_id and cell_range
        return GRID

    async def sheet_rows(
        _client: object,
        *,
        token: str,
        sheet_id: str,
        row_count: int,
        column_count: int,
    ) -> list[list[str]]:
        assert token and sheet_id and row_count and column_count
        return GRID

    class _Client:
        async def request(self, *_args: object, **_kwargs: object) -> dict[str, str]:
            return {"ok": "1"}

    monkeypatch.setattr(contract_ledger, "_credentials", credentials)
    monkeypatch.setattr(contract_ledger, "list_workbook_sheets", sheets)
    monkeypatch.setattr(contract_ledger, "read_sheet_range", sheet_range)
    monkeypatch.setattr(contract_ledger, "read_sheet_rows", sheet_rows)
    monkeypatch.setattr(contract_ledger, "_client", lambda *_args, **_kwargs: _Client())


@pytest.mark.asyncio
async def test_probe_and_save_replace_an_existing_workbook(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_feishu(monkeypatch)
    session = _Session(_config())
    probe = await probe_contract_ledger(
        session,  # type: ignore[arg-type]
        "https://example.feishu.cn/sheets/NewToken",
    )
    assert probe.spreadsheet_token == "NewToken"
    assert probe.sheets[0]["recognized"] is True
    saved = await save_contract_ledger_config(
        session,  # type: ignore[arg-type]
        "https://example.feishu.cn/sheets/NewToken",
        user_id=uuid4(),
    )
    assert saved.spreadsheet_token == "NewToken"
    assert saved.sync_status == "not_synced"
    assert saved.synced_row_count == 0


@pytest.mark.asyncio
async def test_sync_reads_rows_and_lists_the_selected_year(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_feishu(monkeypatch)
    config = _config()
    session = _Session(config)
    claimed = await claim_contract_ledger_sync(
        session,  # type: ignore[arg-type]
        user_id=uuid4(),
    )
    assert claimed.sync_status == "syncing"
    synced = await run_contract_ledger_sync(
        session,  # type: ignore[arg-type]
        config_id=config.id,
        user_id=uuid4(),
    )
    assert synced.sync_status == "success"
    assert synced.synced_row_count == 1
    assert session.added

    session.scalars_queue = [[2024], [3], ["张三"], []]
    session.scalar_queue = [1]
    rows, total, meta = await list_contract_ledger(
        session,  # type: ignore[arg-type]
        year=None,
        month=3,
        signer="张三",
        contract_name="黄豆",
        counterparty="供应商",
        all_years=False,
        page=1,
        page_size=20,
    )
    assert total == 1
    assert rows == []
    assert meta["selected_year"] == 2024
    assert meta["configured"] is True


@pytest.mark.asyncio
async def test_manual_entry_appends_a_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_feishu(monkeypatch)
    config = _config(spreadsheet_token="NewToken")
    session = _Session(config)
    session.scalars_queue = [["1"]]
    row = await create_contract_ledger_entry(
        session,  # type: ignore[arg-type]
        signed_on=date(2024, 3, 2),
        contract_name="活性炭",
        counterparty="供应商乙",
        contract_number="HT-2",
        total_amount="￥1,000.00",
        amount_excluding_tax="900",
        signer="李四",
        remark="补录",
        user_id=uuid4(),
    )
    assert row.contract_name == "活性炭"
    assert row.serial_no == "2"
    assert config.synced_row_count == 2


@pytest.mark.asyncio
async def test_unconfigured_ledger_rejects_sync_and_listing_is_empty() -> None:
    session = _Session(None)
    with pytest.raises(ContractLedgerNotConfiguredError):
        await claim_contract_ledger_sync(session, user_id=uuid4())  # type: ignore[arg-type]
    rows, total, meta = await list_contract_ledger(
        session,  # type: ignore[arg-type]
        year=None,
        month=None,
        signer=None,
        contract_name=None,
        counterparty=None,
        all_years=True,
        page=1,
        page_size=20,
    )
    assert rows == []
    assert total == 0
    assert meta["configured"] is False
