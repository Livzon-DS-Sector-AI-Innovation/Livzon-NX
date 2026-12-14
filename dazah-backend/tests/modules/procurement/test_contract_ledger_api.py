"""采购合同台账 HTTP 处理：配置、同步、补录和列表。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import BackgroundTasks, HTTPException
from fastapi.responses import JSONResponse

from app.modules.procurement import api as procurement_api
from app.modules.procurement.contract_ledger import ContractLedgerValidationError
from app.modules.procurement.models import ContractLedgerConfig, ContractLedgerRow
from app.modules.procurement.schemas import (
    ContractLedgerConfigUpsert,
    ContractLedgerCreate,
)


def _config() -> ContractLedgerConfig:
    return ContractLedgerConfig(
        id=uuid4(),
        config_key="contract-ledger",
        source_url="https://example.feishu.cn/sheets/Token",
        spreadsheet_token="Token",
        spreadsheet_title="采购合同登记表",
        sheets=[
            {
                "sheet_id": "s1",
                "sheet_name": "2024年至今",
                "recognized": True,
                "row_count": 2,
            }
        ],
        last_test_status="success",
        last_test_error="",
        sync_status="syncing",
        sync_error="",
        synced_row_count=2,
        last_synced_at=datetime(2026, 12, 14, tzinfo=UTC),
    )


def _row(config_id: object) -> ContractLedgerRow:
    return ContractLedgerRow(
        id=uuid4(),
        config_id=config_id,
        sheet_id="s1",
        sheet_name="2024年至今",
        source_row=2,
        serial_no="1",
        signed_on_text="2024/03/01",
        contract_name="黄豆饼粉",
        counterparty="",
        contract_number="HT-1",
        total_amount="",
        amount_excluding_tax="",
        taxpayer_id="",
        signer="",
        remark="",
        tax_rate="",
    )


def _body(response: JSONResponse) -> dict[str, object]:
    return json.loads(response.body)


class _Session:
    def __init__(self) -> None:
        self.committed = 0
        self.rolled_back = 0
        self.stored: ContractLedgerConfig | None = None

    async def commit(self) -> None:
        self.committed += 1

    async def rollback(self) -> None:
        self.rolled_back += 1

    async def get(self, _model: object, _ident: object) -> ContractLedgerConfig | None:
        return self.stored


@pytest.mark.asyncio
async def test_contract_ledger_routes_cover_success_and_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config()
    admin = SimpleNamespace(id=uuid4())
    session = _Session()

    async def get_config(_db: object) -> ContractLedgerConfig:
        return config

    async def probe(_db: object, _url: str) -> SimpleNamespace:
        return SimpleNamespace(
            as_dict=lambda: {
                "spreadsheet_title": "采购合同登记表",
                "sheets": config.sheets,
            }
        )

    async def save(_db: object, _url: str, *, user_id: object) -> ContractLedgerConfig:
        assert user_id == admin.id
        return config

    async def claim(_db: object, *, user_id: object) -> ContractLedgerConfig:
        assert user_id == admin.id
        return config

    async def create(_db: object, **_kwargs: object) -> ContractLedgerRow:
        return _row(config.id)

    async def listing(_db: object, **_kwargs: object) -> tuple[list[object], int, dict]:
        return [_row(config.id)], 1, {"configured": True, "years": [2024]}

    async def audit(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(procurement_api, "get_contract_ledger_config", get_config)
    monkeypatch.setattr(procurement_api, "probe_contract_ledger", probe)
    monkeypatch.setattr(procurement_api, "save_contract_ledger_config", save)
    monkeypatch.setattr(procurement_api, "claim_contract_ledger_sync", claim)
    monkeypatch.setattr(procurement_api, "create_contract_ledger_entry", create)
    monkeypatch.setattr(procurement_api, "list_contract_ledger", listing)
    monkeypatch.setattr(procurement_api, "record_audit_log", audit)

    loaded = await procurement_api.get_contract_ledger_config_record(admin, session)  # type: ignore[arg-type]
    assert _body(loaded)["data"]["spreadsheet_title"] == "采购合同登记表"  # type: ignore[index]

    tested = await procurement_api.test_contract_ledger_config_record(
        ContractLedgerConfigUpsert(source_url="https://example.feishu.cn/sheets/Token"),
        admin,
        session,  # type: ignore[arg-type]
    )
    assert _body(tested)["data"]["spreadsheet_title"] == "采购合同登记表"  # type: ignore[index]

    saved = await procurement_api.save_contract_ledger_config_record(
        ContractLedgerConfigUpsert(source_url="https://example.feishu.cn/sheets/Token"),
        admin,  # type: ignore[arg-type]
        session,  # type: ignore[arg-type]
    )
    assert _body(saved)["message"] == "采购合同台账配置已保存"

    tasks = BackgroundTasks()
    started = await procurement_api.sync_contract_ledger_record(
        admin,  # type: ignore[arg-type]
        tasks,
        session,  # type: ignore[arg-type]
    )
    assert _body(started)["message"] == "采购合同台账同步已启动"
    assert session.committed == 1
    assert len(tasks.tasks) == 1

    created = await procurement_api.create_contract_ledger_record(
        ContractLedgerCreate(
            signed_on="2024-03-01",
            contract_name="黄豆饼粉",
            contract_number="HT-1",
        ),
        admin,  # type: ignore[arg-type]
        session,  # type: ignore[arg-type]
    )
    assert _body(created)["data"]["contract_name"] == "黄豆饼粉"  # type: ignore[index]

    listed = await procurement_api.list_contract_ledger_records(
        year=None,
        month=None,
        signer=None,
        contract_name=None,
        counterparty=None,
        all_years=False,
        page=1,
        page_size=20,
        db=session,  # type: ignore[arg-type]
    )
    assert _body(listed)["meta"]["total"] == 1  # type: ignore[index]

    async def broken(*_args: object, **_kwargs: object) -> None:
        raise ContractLedgerValidationError("没有识别到合同台账表头")

    monkeypatch.setattr(procurement_api, "probe_contract_ledger", broken)
    with pytest.raises(HTTPException) as caught:
        await procurement_api.test_contract_ledger_config_record(
            ContractLedgerConfigUpsert(
                source_url="https://example.feishu.cn/sheets/Token"
            ),
            admin,
            session,  # type: ignore[arg-type]
        )
    assert caught.value.status_code == 422

    monkeypatch.setattr(procurement_api, "save_contract_ledger_config", broken)
    monkeypatch.setattr(procurement_api, "claim_contract_ledger_sync", broken)
    monkeypatch.setattr(procurement_api, "create_contract_ledger_entry", broken)
    with pytest.raises(HTTPException) as save_failed:
        await procurement_api.save_contract_ledger_config_record(
            ContractLedgerConfigUpsert(
                source_url="https://example.feishu.cn/sheets/Token"
            ),
            admin,  # type: ignore[arg-type]
            session,  # type: ignore[arg-type]
        )
    assert save_failed.value.status_code == 422
    with pytest.raises(HTTPException) as claim_failed:
        await procurement_api.sync_contract_ledger_record(
            admin,  # type: ignore[arg-type]
            BackgroundTasks(),
            session,  # type: ignore[arg-type]
        )
    assert claim_failed.value.status_code == 422
    with pytest.raises(HTTPException) as create_failed:
        await procurement_api.create_contract_ledger_record(
            ContractLedgerCreate(
                signed_on="2024-03-01",
                contract_name="黄豆饼粉",
                contract_number="HT-1",
            ),
            admin,  # type: ignore[arg-type]
            session,  # type: ignore[arg-type]
        )
    assert create_failed.value.status_code == 422

    async def missing(_db: object) -> None:
        return None

    monkeypatch.setattr(procurement_api, "get_contract_ledger_config", missing)
    empty = await procurement_api.get_contract_ledger_config_record(admin, session)  # type: ignore[arg-type]
    assert _body(empty)["data"] is None

    async def save_then_missing(
        _db: object, _url: str, *, user_id: object
    ) -> ContractLedgerConfig:
        assert user_id == admin.id
        return config

    monkeypatch.setattr(
        procurement_api, "save_contract_ledger_config", save_then_missing
    )
    with pytest.raises(HTTPException) as vanished:
        await procurement_api.save_contract_ledger_config_record(
            ContractLedgerConfigUpsert(
                source_url="https://example.feishu.cn/sheets/Token"
            ),
            admin,  # type: ignore[arg-type]
            session,  # type: ignore[arg-type]
        )
    assert vanished.value.status_code == 404

    with pytest.raises(HTTPException) as anonymous:
        await procurement_api.create_contract_ledger_record(
            ContractLedgerCreate(
                signed_on="2024-03-01",
                contract_name="黄豆饼粉",
                contract_number="HT-1",
            ),
            None,  # type: ignore[arg-type]
            session,  # type: ignore[arg-type]
        )
    assert anonymous.value.status_code == 401


@pytest.mark.asyncio
async def test_background_contract_ledger_sync_commits_and_rolls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config()
    session = _Session()
    session.stored = config

    class _Factory:
        async def __aenter__(self) -> _Session:
            return session

        async def __aexit__(self, *_args: object) -> bool:
            return False

    monkeypatch.setattr(procurement_api, "async_session_factory", lambda: _Factory())

    async def audit(*_args: object, **_kwargs: object) -> None:
        return None

    async def synced(*_args: object, **_kwargs: object) -> ContractLedgerConfig:
        return config

    monkeypatch.setattr(procurement_api, "record_audit_log", audit)
    monkeypatch.setattr(procurement_api, "run_contract_ledger_sync", synced)
    await procurement_api._run_contract_ledger_sync(config.id, uuid4())
    assert session.committed == 1

    async def stopped(*_args: object, **_kwargs: object) -> None:
        raise ContractLedgerValidationError("读取失败")

    monkeypatch.setattr(procurement_api, "run_contract_ledger_sync", stopped)
    await procurement_api._run_contract_ledger_sync(config.id, uuid4())
    assert session.committed == 2

    async def crashed(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("db")

    monkeypatch.setattr(procurement_api, "run_contract_ledger_sync", crashed)
    await procurement_api._run_contract_ledger_sync(config.id, uuid4())
    assert session.rolled_back == 1
    assert config.sync_status == "error"
