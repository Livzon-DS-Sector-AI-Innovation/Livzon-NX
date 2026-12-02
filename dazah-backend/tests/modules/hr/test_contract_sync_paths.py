from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from httpx import ReadTimeout

from app.core.exceptions import AppException
from app.modules.hr import contract_sync_service
from app.modules.hr.contract_sync_service import ContractSyncService
from app.platform.integrations.feishu.client import FeishuApiError


def _contract(**overrides: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "employee_number": "1001",
        "name": "张三",
        "gender": "男",
        "dept_level1": "质量部",
        "dept_level2": "QA",
        "position": "质量员",
        "job_level": "P3",
        "domain_account": "zhangsan",
        "id_card": "440000000000000000",
        "id_card_expiry": "2030-01-01",
        "archive_number": "A-1",
        "contract_sequence": "第二次",
        "contract_start_1": date(2020, 1, 1),
        "contract_end_1": date(2023, 1, 1),
        "contract_start_2": date(2023, 1, 2),
        "contract_end_2": "2026-01-01",
        "contract_start_3": date(2026, 1, 2),
        "contract_end_3": "2029-01-01",
        "contract_start_4": date(2029, 1, 2),
        "contract_end_4": "2032-01-01",
        "contract_start_5": date(2032, 1, 2),
        "contract_end_5": "2035-01-01",
        "contract_start_6": "2035-01-02",
        "contract_end_6": "2038-01-01",
        "feishu_record_id": None,
        "feishu_synced_at": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_contract_field_mapping_converts_numbers_dates_and_text() -> None:
    fields = contract_sync_service._build_contract_fields(_contract())
    assert fields["工号"] == 1001
    assert fields["姓名"] == "张三"
    assert isinstance(fields["首次签订合同日期"], int)
    assert fields["合同截止日期（2）"] == "2026-01-01"
    assert fields["第六次续签合同日期"] == "2035-01-02"
    assert (
        contract_sync_service._build_contract_fields(
            _contract(employee_number="not-a-number")
        )["工号"]
        == "not-a-number"
    )


def _page(*records: dict, total: int | None = None, cursor: str | None = None) -> dict:
    return {
        "items": list(records),
        "total": len(records) if total is None else total,
        "has_more": cursor is not None,
        "page_token": cursor,
    }


@pytest.fixture
def contract_sync():
    session = SimpleNamespace(scalars=AsyncMock(), flush=AsyncMock())
    client = SimpleNamespace(
        app_token="test-app",
        create_record=AsyncMock(return_value={"record_id": "rec-created"}),
        update_record=AsyncMock(return_value={"record_id": "rec-linked"}),
        delete_record=AsyncMock(),
        search_records_page=AsyncMock(return_value=_page()),
    )
    service = ContractSyncService(session)
    service._get_bitable = AsyncMock(return_value=(client, "tbl-contract"))
    return service, session, client


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "flag", ["is_enabled", "enable_push_to_feishu", "enable_pull_from_feishu"]
)
async def test_contract_sync_respects_entity_direction(monkeypatch, flag) -> None:
    entity = SimpleNamespace(
        is_enabled=True,
        enable_push_to_feishu=True,
        enable_pull_from_feishu=True,
        app_token="test-app",
        base_table_id="tbl-contract",
    )
    setattr(entity, flag, False)
    settings = SimpleNamespace(scalar_one_or_none=lambda: entity)
    session = SimpleNamespace(execute=AsyncMock(return_value=settings))
    service = ContractSyncService(session)
    credentials = AsyncMock()
    monkeypatch.setattr(
        contract_sync_service, "get_hr_feishu_app_credentials", credentials
    )

    if flag == "enable_pull_from_feishu":
        result = await service.pull_from_feishu()
        assert result["error"] == "飞书合同拉取未配置或未启用"
    else:
        await service.push(_contract())
        with pytest.raises(AppException) as blocked:
            await service.push_delete(_contract(feishu_record_id="rec-linked"))
        assert blocked.value.status_code == 409

    credentials.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", ["timeout", "wrong_id", "rejected"])
async def test_contract_update_failure_keeps_the_linked_record(
    contract_sync, reply
) -> None:
    service, session, client = contract_sync
    if reply == "timeout":
        client.update_record.side_effect = ReadTimeout("synthetic private diagnostic")
    elif reply == "wrong_id":
        client.update_record.return_value = {"record_id": "rec-other"}
    else:
        client.update_record.side_effect = FeishuApiError(
            1254066, "synthetic diagnostic"
        )
    record = _contract(feishu_record_id="rec-linked")

    await service.push(record)

    assert record.feishu_record_id == "rec-linked"
    assert record.feishu_synced_at is None
    assert client.update_record.call_args.kwargs == {"retry": False}
    client.search_records_page.assert_not_awaited()
    client.create_record.assert_not_awaited()
    session.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_contract_update_rebinds_only_after_verified_missing_record(
    contract_sync,
) -> None:
    service, session, client = contract_sync
    client.update_record.side_effect = [
        FeishuApiError(1254043, "record missing"),
        {"record_id": "rec-found"},
    ]
    client.search_records_page.return_value = _page(
        {"record_id": "rec-found", "fields": {"工号": 1001}}
    )
    record = _contract(feishu_record_id="rec-linked", employee_number="01001")

    await service.push(record)

    assert record.feishu_record_id == "rec-found"
    assert record.feishu_synced_at is not None
    assert [call.args[1] for call in client.update_record.await_args_list] == [
        "rec-linked",
        "rec-found",
    ]
    conditions = client.search_records_page.call_args.kwargs["filter_info"][
        "conditions"
    ]
    assert conditions == [{"field_name": "工号", "operator": "is", "value": ["1001"]}]
    session.flush.assert_awaited_once()
    client.create_record.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("linked_id", [None, "rec-deleted"])
async def test_contract_create_after_complete_empty_lookup_reuses_token(
    contract_sync, linked_id
) -> None:
    service, session, client = contract_sync
    client.update_record.side_effect = FeishuApiError(1254043, "record missing")
    client.create_record.side_effect = [{}, {"record_id": "rec-created"}]
    record = _contract(feishu_record_id=linked_id)

    await service.push(record)

    assert record.feishu_record_id == linked_id
    assert record.feishu_synced_at is None
    session.flush.assert_not_awaited()

    await service.push(record)

    assert record.feishu_record_id == "rec-created"
    assert record.feishu_synced_at is not None
    session.flush.assert_awaited_once()
    first, second = client.create_record.await_args_list
    assert first.kwargs["client_token"] == second.kwargs["client_token"]
    assert UUID(first.kwargs["client_token"]).version == 4
    assert first.kwargs["retry"] is second.kwargs["retry"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario", ["wrong_key", "duplicate", "incomplete", "timeout"]
)
async def test_unlinked_contract_requires_unambiguous_lookup_before_write_or_delete(
    contract_sync, scenario
) -> None:
    service, session, client = contract_sync
    candidate = {"record_id": "rec-found", "fields": {"工号": 1001}}
    if scenario == "wrong_key":
        client.search_records_page.return_value = _page(
            {"record_id": "rec-found", "fields": {"工号": 9999}}
        )
    elif scenario == "duplicate":
        client.search_records_page.return_value = _page(
            candidate, {**candidate, "record_id": "rec-duplicate"}
        )
    elif scenario == "incomplete":
        client.search_records_page.return_value = _page(total=1)
    else:
        client.search_records_page.side_effect = ReadTimeout(
            "synthetic private diagnostic"
        )
    record = _contract()

    await service.push(record)
    with pytest.raises(AppException) as blocked:
        await service.push_delete(record)
    assert blocked.value.status_code == (502 if scenario == "timeout" else 409)

    assert record.feishu_record_id is None
    client.search_records_page.assert_awaited()
    client.create_record.assert_not_awaited()
    client.update_record.assert_not_awaited()
    client.delete_record.assert_not_awaited()
    session.flush.assert_not_awaited()


@pytest.mark.asyncio
async def test_delete_uses_verified_match_with_transport_replay_disabled(
    contract_sync,
) -> None:
    service, _, client = contract_sync
    client.search_records_page.return_value = _page(
        {"record_id": "rec-found", "fields": {"工号": 1001}}
    )

    client.delete_record.return_value = {"record_id": "rec-found", "deleted": True}

    confirmation = await service.push_delete(_contract())

    client.delete_record.assert_awaited_once_with(
        "tbl-contract", "rec-found", retry=False
    )
    assert confirmation is not None and len(confirmation) == 64


@pytest.mark.asyncio
@pytest.mark.parametrize("remote_exists", [True, False])
async def test_pull_only_configuration_checks_unlinked_contract_before_local_delete(
    contract_sync, remote_exists
) -> None:
    service, _, client = contract_sync
    service._get_bitable.side_effect = [None, (client, "tbl-contract")]
    if remote_exists:
        client.search_records_page.return_value = _page(
            {"record_id": "rec-found", "fields": {"工号": 1001}}
        )
        with pytest.raises(AppException) as blocked:
            await service.push_delete(_contract())
        assert blocked.value.status_code == 409
    else:
        assert await service.push_delete(_contract()) is None
    client.search_records_page.assert_awaited_once()
    client.delete_record.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    [
        "incomplete",
        "changed_total",
        "loop",
        "duplicates",
        "duplicate_employee",
        "timeout",
    ],
)
async def test_incomplete_contract_snapshot_never_mutates_local_state(
    contract_sync, scenario
) -> None:
    service, session, client = contract_sync
    record = {"record_id": "rec-first", "fields": {"工号": 1001, "姓名": "测试合同"}}
    second_page = {
        "incomplete": _page(total=2),
        "changed_total": _page(total=1),
        "loop": _page(total=2, cursor="next"),
        "duplicates": _page(record, total=2),
        "duplicate_employee": _page({**record, "record_id": "rec-second"}, total=2),
        "timeout": ReadTimeout("synthetic private diagnostic"),
    }[scenario]
    client.search_records_page.side_effect = [
        _page(record, total=2, cursor="next"),
        second_page,
    ]

    result = await service.pull_from_feishu()

    assert result == {
        "created": 0,
        "updated": 0,
        "deleted": 0,
        "total": 0,
        "error": "无法确认飞书合同快照完整性，未执行对账",
    }
    session.scalars.assert_not_awaited()
    session.flush.assert_not_awaited()
