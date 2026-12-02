"""合同管理 飞书多维表格同步 回归测试。

合同导入和本地流程分别拥有自己的数据：
- 完整快照按工号创建或刷新导入台账，归档飞书已移除的纯导入合同。
- 本地合同以及已进入审批或签署的导入记录保留数据和流程状态。
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import AsyncClient, ReadTimeout
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.main import app
from app.modules.hr.contract_sync_service import ContractSyncService
from app.modules.hr.models import ContractManagement, HrFeishuEntitySetting
from app.platform.integrations.feishu.bitable import BitableClient
from app.platform.integrations.feishu.client import FeishuApiError


async def _seed_entity_setting(session: AsyncSession) -> None:
    row = (
        await session.execute(
            select(HrFeishuEntitySetting).where(
                HrFeishuEntitySetting.entity_code == "contract_management"
            )
        )
    ).scalar_one_or_none()
    if row is None:
        session.add(
            HrFeishuEntitySetting(
                entity_code="contract_management",
                entity_name="合同管理",
                entity_group="人事台账",
                app_token="test_app_token",
                base_table_id="tbl_contract",
                is_enabled=True,
            )
        )
    else:
        row.app_token = "test_app_token"
        row.base_table_id = "tbl_contract"
        row.is_enabled = True
    await session.flush()


def _local_contract(employee_number: str, name: str, **kwargs) -> ContractManagement:
    return ContractManagement(employee_number=employee_number, name=name, **kwargs)


@pytest.fixture
def mock_feishu_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_search_records_page(self, table_id: str, **kwargs):
        return {"items": [], "has_more": False, "page_token": None, "total": 0}

    monkeypatch.setattr(BitableClient, "search_records_page", fake_search_records_page)
    monkeypatch.setattr(
        "app.modules.hr.contract_sync_service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )


@pytest.fixture
def mock_feishu_records(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_search_records_page(self, table_id: str, **kwargs):
        records = [
            {
                # 飞书有 -> 本地无：新建（姓名为飞书文本数组格式）
                "record_id": "rec_new",
                "fields": {
                    "工号": 9002,
                    "姓名": [{"text": "李四", "type": "text"}],
                    "首次签订合同日期": 1700000000000,
                },
            },
            {
                # 飞书有 -> 本地有：覆盖
                "record_id": "rec_upd",
                "fields": {
                    "工号": 9003,
                    "姓名": "王五",
                    "一级部门": "生产管理部",
                },
            },
        ]
        return {
            "items": records,
            "has_more": False,
            "page_token": None,
            "total": len(records),
        }

    monkeypatch.setattr(BitableClient, "search_records_page", fake_search_records_page)
    monkeypatch.setattr(
        "app.modules.hr.contract_sync_service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )


@pytest.fixture(autouse=True)
def _safe_commit(db_session, monkeypatch):
    """同步类 service 内部会 session.commit()；测试内降级为 flush 保持隔离。"""
    monkeypatch.setattr(db_session, "commit", db_session.flush, raising=False)


@pytest.mark.asyncio
async def test_pull_empty_feishu_only_soft_deletes_managed_contracts(
    db_session: AsyncSession,
    mock_feishu_empty,
) -> None:
    await _seed_entity_setting(db_session)
    imported = _local_contract("T9001", "张三", approval_status="synced")
    local = _local_contract("T9002", "李四")
    db_session.add_all([imported, local])
    await db_session.flush()

    result = await ContractSyncService(db_session).pull_from_feishu()

    assert result["created"] == 0
    assert result["updated"] == 0
    assert result["deleted"] >= 1
    await db_session.refresh(imported)
    await db_session.refresh(local)
    assert imported.is_deleted is True
    assert local.is_deleted is False


@pytest.mark.asyncio
async def test_pull_reconciles_create_update_delete(
    db_session: AsyncSession,
    mock_feishu_records,
) -> None:
    """镜像记录继续按完整快照新建、覆盖和软删除。"""
    await _seed_entity_setting(db_session)
    local = _local_contract("T9001", "张三", approval_status="synced")
    upd = _local_contract("9003", "王五-旧名", approval_status="synced")
    db_session.add_all([local, upd])
    await db_session.flush()

    result = await ContractSyncService(db_session).pull_from_feishu()

    assert result["created"] == 1
    assert result["updated"] == 1
    assert result["deleted"] >= 1

    # 新员工 9002：由飞书创建，日期毫秒时间戳正确转成 date
    created = (
        await db_session.execute(
            select(ContractManagement).where(
                ContractManagement.employee_number == "9002"
            )
        )
    ).scalar_one()
    assert created.name == "李四"
    # 1700000000000ms = 2023-11-14T22:13Z，转换按本地时区（东八区）取日期
    assert created.contract_start_1 == date(2023, 11, 15)
    assert created.feishu_record_id == "rec_new"
    assert created.approval_status == "synced"

    # 员工 9003：被飞书覆盖
    updated = (
        await db_session.execute(
            select(ContractManagement).where(
                ContractManagement.employee_number == "9003"
            )
        )
    ).scalar_one()
    assert updated.name == "王五"
    assert updated.dept_level1 == "生产管理部"
    assert updated.is_deleted is False

    # 员工 T9001：飞书没有 -> 已软删除
    deleted = (
        await db_session.execute(
            select(ContractManagement).where(
                ContractManagement.employee_number == "T9001"
            )
        )
    ).scalar_one()
    assert deleted.is_deleted is True


@pytest.mark.asyncio
async def test_pull_reconciles_records_on_the_second_feishu_page(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.platform.integrations.feishu.client import FeishuClient

    await _seed_entity_setting(db_session)
    local = _local_contract(
        "08102", "保留", feishu_record_id="rec-page-two", approval_status="synced"
    )
    db_session.add(local)
    await db_session.flush()
    request = AsyncMock(
        side_effect=[
            {
                "items": [
                    {
                        "record_id": "rec-page-one",
                        "fields": {"工号": 8101, "姓名": "第一页"},
                    }
                ],
                "page_token": "page-two",
                "has_more": True,
                "total": 2,
            },
            {
                "items": [
                    {
                        "record_id": "rec-page-two",
                        "fields": {"工号": 8102, "姓名": "第二页"},
                    }
                ],
                "has_more": False,
                "total": 2,
            },
        ]
    )
    monkeypatch.setattr(FeishuClient, "request", request)
    monkeypatch.setattr(
        "app.modules.hr.contract_sync_service.get_hr_feishu_app_credentials",
        AsyncMock(return_value=("app_id", "app_secret")),
    )

    result = await ContractSyncService(db_session).pull_from_feishu()

    assert result["total"] == 2
    assert local.name == "第二页"
    assert local.employee_number == "08102"
    assert local.is_deleted is False
    assert request.await_args_list[1].kwargs["params"]["page_token"] == "page-two"


@pytest.mark.asyncio
@pytest.mark.parametrize("remote_present", [True, False])
@pytest.mark.parametrize(
    ("status", "signature", "opinion"),
    [
        ("dept_pending", "待签署", None),
        ("supervisor_pending", "待签署", None),
        ("approved", "已签署", "同意续签"),
        ("rejected", "待签署", "不同意续签"),
        ("synced", "拒签", None),
        ("synced", "待签署", "不同意续签"),
    ],
)
async def test_pull_preserves_local_contract_workflow(
    db_session: AsyncSession,
    mock_feishu_empty,
    monkeypatch: pytest.MonkeyPatch,
    remote_present: bool,
    status: str,
    signature: str,
    opinion: str | None,
) -> None:
    await _seed_entity_setting(db_session)
    approved_at = (
        datetime(2026, 4, 1, tzinfo=UTC)
        if status in {"supervisor_pending", "approved"}
        else None
    )
    signed_at = datetime(2026, 4, 2, tzinfo=UTC) if signature == "已签署" else None
    row = _local_contract(
        "8701",
        "本地合同",
        approval_status=status,
        contract_opinion=opinion,
        dept_approved_at=approved_at,
        signed_status=signature,
        signed_at=signed_at,
        feishu_record_id="rec-original",
        contract_sequence="第三次",
        contract_start_3=date(2026, 5, 1),
    )
    db_session.add(row)
    await db_session.flush()
    if remote_present:
        items = [
            {"record_id": "rec-changed", "fields": {"工号": 8701, "姓名": "旧快照"}}
        ]
        monkeypatch.setattr(
            BitableClient,
            "search_records_page",
            AsyncMock(return_value={"items": items, "has_more": False, "total": 1}),
        )

    result = await ContractSyncService(db_session).pull_from_feishu()

    assert "error" not in result
    await db_session.refresh(row)
    assert row.approval_status == status
    assert row.contract_opinion == opinion
    assert row.dept_approved_at == approved_at
    assert row.signed_status == signature
    assert row.signed_at == signed_at
    assert row.is_deleted is False
    assert row.name == "本地合同"
    assert row.contract_sequence == "第三次"
    assert row.contract_start_3 == date(2026, 5, 1)
    assert row.feishu_record_id == "rec-original"
    assert row.feishu_synced_at is None


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["approval", "delete"])
async def test_reconciliation_respects_the_committed_contract_write(
    mirror_session_factory, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    from app.modules.hr.contract_api import _find_contract_for_approval
    from app.modules.hr.contract_service import ContractService

    record_id = uuid4()
    employee_number = f"T-{record_id.hex[:12]}"
    async with mirror_session_factory() as seed:
        seed.add(
            _local_contract(
                employee_number,
                "并发测试合同",
                id=record_id,
                approval_status="synced",
                feishu_record_id="rec-concurrent",
            )
        )
        await seed.commit()

    try:
        async with (
            mirror_session_factory() as writer,
            mirror_session_factory() as pull,
            mirror_session_factory() as observer,
        ):
            items = (
                [
                    {
                        "record_id": "rec-concurrent",
                        "fields": {"工号": employee_number, "姓名": "并发测试合同"},
                    }
                ]
                if operation == "delete"
                else []
            )
            remote = SimpleNamespace(
                app_token="test-app",
                delete_record=AsyncMock(
                    return_value={"record_id": "rec-concurrent", "deleted": True}
                ),
                search_records_page=AsyncMock(
                    return_value={
                        "items": items,
                        "has_more": False,
                        "total": len(items),
                    }
                ),
            )
            monkeypatch.setattr(
                ContractSyncService,
                "_get_bitable",
                AsyncMock(return_value=(remote, "tbl-contract")),
            )
            if operation == "delete":
                await ContractService(writer).delete(record_id)
            else:
                contract = await _find_contract_for_approval(writer, employee_number)
                assert contract is not None
                contract.approval_status = "supervisor_pending"
                contract.dept_approved_at = datetime.now(UTC)
                await writer.flush()

            pull_pid = await pull.scalar(text("SELECT pg_backend_pid()"))
            pending = asyncio.create_task(ContractSyncService(pull).pull_from_feishu())
            try:
                async with asyncio.timeout(5):
                    while not await observer.scalar(
                        text("SELECT cardinality(pg_blocking_pids(:pid))"),
                        {"pid": pull_pid},
                    ):
                        assert not pending.done()
                        await asyncio.sleep(0.01)
                await writer.commit()
                result = await asyncio.wait_for(pending, timeout=5)
                assert "error" not in result
                saved = await pull.get(ContractManagement, record_id)
                assert saved is not None
                if operation == "delete":
                    assert saved.is_deleted is True
                    assert saved.feishu_deleted_record_key
                    assert result["created"] == 0
                else:
                    assert saved.approval_status == "supervisor_pending"
                    assert saved.is_deleted is False
            finally:
                if not pending.done():
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
    finally:
        async with mirror_session_factory() as cleanup:
            await cleanup.execute(
                delete(ContractManagement).where(ContractManagement.id == record_id)
            )
            await cleanup.commit()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "receipt",
    [
        pytest.param(ReadTimeout("synthetic private diagnostic"), id="timeout"),
        pytest.param({}, id="missing-receipt"),
        pytest.param({"record_id": "rec-other", "deleted": True}, id="wrong-id"),
        pytest.param({"record_id": "rec-active", "deleted": False}, id="not-deleted"),
    ],
)
async def test_unconfirmed_contract_delete_keeps_local_contract(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    mock_feishu_empty,
    receipt,
) -> None:
    await _seed_entity_setting(db_session)
    contract = _local_contract(
        "8801", "待核对合同", approval_status="synced", feishu_record_id="rec-active"
    )
    db_session.add(contract)
    await db_session.flush()
    delete_remote = (
        AsyncMock(side_effect=receipt)
        if isinstance(receipt, Exception)
        else AsyncMock(return_value=receipt)
    )
    monkeypatch.setattr(BitableClient, "delete_record", delete_remote)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)

    response = await client.delete(f"/api/v1/hr/contracts/{contract.id}")

    assert response.status_code == response.json()["code"] == 502
    assert response.json()["detail"]["error_code"] == "contract_delete_unconfirmed"
    assert "synthetic private diagnostic" not in response.text
    await db_session.refresh(contract)
    assert contract.is_deleted is False
    assert contract.feishu_record_id == "rec-active"
    assert contract.feishu_deleted_record_key is None
    delete_remote.assert_awaited_once_with("tbl_contract", "rec-active", retry=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("already_missing", [True, False])
async def test_confirmed_contract_delete_blocks_stale_import_but_allows_a_new_source(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    mock_feishu_empty,
    already_missing: bool,
) -> None:
    await _seed_entity_setting(db_session)
    contract = _local_contract(
        "8802", "待删除合同", approval_status="synced", feishu_record_id="rec-deleting"
    )
    db_session.add(contract)
    await db_session.flush()
    delete_remote = AsyncMock(
        return_value={"record_id": "rec-deleting", "deleted": True},
        side_effect=FeishuApiError(1254043, "synthetic missing")
        if already_missing
        else None,
    )
    monkeypatch.setattr(BitableClient, "delete_record", delete_remote)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    response = await client.delete(f"/api/v1/hr/contracts/{contract.id}")

    assert response.status_code == response.json()["code"] == 200
    assert response.json()["message"] == "合同已删除"
    assert contract.is_deleted is True
    assert contract.feishu_deleted_record_key
    delete_remote.assert_awaited_once_with("tbl_contract", "rec-deleting", retry=False)

    items = [
        {"record_id": "rec-deleting", "fields": {"工号": 8802, "姓名": "快照合同"}}
    ]
    monkeypatch.setattr(
        BitableClient,
        "search_records_page",
        AsyncMock(return_value={"items": items, "has_more": False, "total": 1}),
    )
    service = ContractSyncService(db_session)
    result = await service.pull_from_feishu()
    assert result["created"] == 0
    current_contracts = select(ContractManagement).where(
        ContractManagement.employee_number == "8802",
        ContractManagement.is_deleted.is_(False),
    )
    assert (await db_session.scalars(current_contracts)).all() == []

    setting = await db_session.scalar(
        select(HrFeishuEntitySetting).where(
            HrFeishuEntitySetting.entity_code == "contract_management"
        )
    )
    assert setting is not None
    setting.base_table_id = "tbl_different_source"
    result = await service.pull_from_feishu()
    assert result["created"] == 1
    recreated = (await db_session.scalars(current_contracts)).one()
    assert recreated.id != contract.id
    assert recreated.feishu_deleted_record_key is None
