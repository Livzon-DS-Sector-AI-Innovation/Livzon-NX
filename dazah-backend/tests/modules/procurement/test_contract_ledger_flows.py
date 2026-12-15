"""采购合同台账的探测、保存、同步、列表和手工补录。"""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from app.modules.procurement import contract_ledger
from app.modules.procurement.contract_ledger import (
    ContractLedgerNotConfiguredError,
    _find_sheet_rows,
    _last_content_row,
    claim_contract_ledger_sync,
    create_contract_ledger_entry,
    delete_contract_ledger_entry,
    list_contract_ledger,
    probe_contract_ledger,
    run_contract_ledger_sync,
    save_contract_ledger_config,
)
from app.modules.procurement.models import ContractLedgerConfig, ContractLedgerRow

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
    assert row.serial_no == ""
    assert config.synced_row_count == 2


def _ledger_row(config: ContractLedgerConfig, **overrides: object) -> ContractLedgerRow:
    values: dict[str, object] = {
        "id": uuid4(),
        "config_id": config.id,
        "sheet_id": "4FgFFt",
        "sheet_name": "2024年至今",
        "source_row": 2,
        "serial_no": "",
        "signed_on": date(2024, 3, 1),
        "signed_on_text": "2024/03/01",
        "year": 2024,
        "month": 3,
        "contract_name": "黄豆饼粉",
        "counterparty": "供应商甲",
        "contract_number": "HT-1",
        "total_amount": "1000",
        "amount_excluding_tax": "900",
        "taxpayer_id": "",
        "signer": "张三",
        "remark": "",
        "tax_rate": "0.13",
        "is_deleted": False,
    }
    values.update(overrides)
    return ContractLedgerRow(**values)


class _RowSession(_Session):
    def __init__(
        self, config: ContractLedgerConfig, row: ContractLedgerRow | None
    ) -> None:
        super().__init__(config)
        self.row = row

    async def get(
        self, model: object, _ident: object
    ) -> ContractLedgerConfig | ContractLedgerRow | None:
        if model is ContractLedgerRow:
            return self.row
        return self.config


@pytest.mark.asyncio
async def test_delete_removes_the_matching_sheet_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_feishu(monkeypatch)
    calls: list[str] = []

    async def sheet_range(
        _client: object,
        *,
        token: str,
        sheet_id: str,
        cell_range: str,
        **_kwargs: object,
    ) -> list[list[str]]:
        assert token and sheet_id
        if cell_range.startswith("A1:"):
            return GRID
        if cell_range.startswith("A2:"):
            return [GRID[1]]
        return [["9", "2024/01/01", "别的", "别人", "NO", "", "", ""]]

    class _Client:
        async def request(self, method: str, *_args: object, **_kwargs: object) -> dict:
            calls.append(method)
            if method == "POST":
                return {"find_result": {"matched_cells": ["E2"]}}
            return {"ok": "1"}

    monkeypatch.setattr(contract_ledger, "read_sheet_range", sheet_range)
    monkeypatch.setattr(contract_ledger, "_client", lambda *_a, **_k: _Client())
    config = _config(spreadsheet_token="NewToken")
    matched = _ledger_row(config)
    session = _RowSession(config, matched)
    deleted, message = await delete_contract_ledger_entry(
        session,  # type: ignore[arg-type]
        row_id=matched.id,
        user_id=uuid4(),
    )
    assert deleted.is_deleted is True
    assert message == "合同已从飞书台账删除"
    assert "DELETE" in calls

    missed = _ledger_row(config, source_row=9, id=uuid4())
    session.row = missed
    calls.clear()
    deleted, message = await delete_contract_ledger_entry(
        session,  # type: ignore[arg-type]
        row_id=missed.id,
        user_id=uuid4(),
    )
    assert message == "合同已从飞书台账删除"
    assert "POST" in calls and "DELETE" in calls


@pytest.mark.asyncio
async def test_sheet_scan_walks_forward_and_finds_in_chunks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ranges: list[str] = []

    async def sheet_range(
        _client: object,
        *,
        token: str,
        sheet_id: str,
        cell_range: str,
        **_kwargs: object,
    ) -> list[list[str]]:
        assert token and sheet_id
        ranges.append(cell_range)
        if cell_range.startswith("A2:"):
            return [["有"] * 8] * 150
        return []

    monkeypatch.setattr(contract_ledger, "read_sheet_range", sheet_range)
    last = await _last_content_row(
        object(),  # type: ignore[arg-type]
        token="token",
        sheet_id="4FgFFt",
        row_count=400,
        hint=2,
    )
    assert last == 151
    assert len(ranges) == 2

    class _Finder:
        def __init__(self) -> None:
            self.calls = 0

        async def request(self, *_args: object, **_kwargs: object) -> dict:
            self.calls += 1
            if self.calls == 1:
                return {"find_result": {"matched_cells": []}}
            return {
                "find_result": {
                    "matched_cells": [f"E{index}" for index in range(1, 17)]
                }
            }

    found = await _find_sheet_rows(
        _Finder(),  # type: ignore[arg-type]
        token="token",
        sheet_id="4FgFFt",
        needle="HT-1",
        row_count=130,
    )
    assert found == list(range(1, 17))


@pytest.mark.asyncio
async def test_delete_route_requires_a_user_and_maps_ledger_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException

    from app.modules.procurement import api as procurement_api

    with pytest.raises(HTTPException) as missing_user:
        await procurement_api.delete_contract_ledger_record(
            uuid4(),
            None,
            object(),  # type: ignore[arg-type]
        )
    assert missing_user.value.status_code == 401

    config = _config()
    row = _ledger_row(config)

    async def ok_delete(
        _db: object, *, row_id: object, user_id: object
    ) -> tuple[ContractLedgerRow, str]:
        assert row_id == row.id
        assert user_id
        return row, "合同已从飞书台账删除"

    monkeypatch.setattr(
        procurement_api, "delete_contract_ledger_entry", ok_delete
    )
    response = await procurement_api.delete_contract_ledger_record(
        row.id,
        type("User", (), {"id": uuid4()})(),
        object(),  # type: ignore[arg-type]
    )
    assert response.status_code == 200

    async def missing_row(
        _db: object, *, row_id: object, user_id: object
    ) -> tuple[ContractLedgerRow, str]:
        raise ContractLedgerNotConfiguredError("合同不存在或已删除")

    monkeypatch.setattr(
        procurement_api, "delete_contract_ledger_entry", missing_row
    )
    with pytest.raises(HTTPException) as missing:
        await procurement_api.delete_contract_ledger_record(
            row.id,
            type("User", (), {"id": uuid4()})(),
            object(),  # type: ignore[arg-type]
        )
    assert missing.value.status_code == 404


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
