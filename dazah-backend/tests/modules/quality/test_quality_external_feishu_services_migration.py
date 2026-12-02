from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import AsyncClient, ReadTimeout

from app.core.exceptions import AppException
from app.modules.quality.service import feishu_record_writing, quality_feishu_sync
from app.modules.quality.service import (
    quality_feishu_pages_complaint_return as complaint,
)
from app.modules.quality.service import quality_feishu_pages_supplier as supplier
from app.modules.quality.service.quality_feishu_sync import (
    QualityFeishuEntityRuntimeConfig,
)
from app.platform.integrations.feishu.client import FeishuApiError


def _entity() -> QualityFeishuEntityRuntimeConfig:
    return QualityFeishuEntityRuntimeConfig(
        app_token="app-token",
        table_id="table-id",
        is_enabled=True,
        enable_push_to_feishu=True,
        enable_pull_from_feishu=True,
        field_mappings={},
    )


def _runtime() -> SimpleNamespace:
    return SimpleNamespace(app_id="app-id", app_secret="app-secret")


def _record(fields: dict[str, object], record_id: str = "rec-1") -> dict[str, object]:
    return {
        "record_id": record_id,
        "created_time": "2026-08-20T08:00:00Z",
        "last_modified_time": "2026-08-21T08:00:00Z",
        "fields": fields,
    }


def _bind_feishu(
    monkeypatch: pytest.MonkeyPatch,
    entity_code: str,
    entity: QualityFeishuEntityRuntimeConfig,
    remote: SimpleNamespace,
) -> AsyncMock:
    runtime = quality_feishu_sync.QualityFeishuRuntimeConfig(
        app_id="app-id",
        app_secret="app-secret",
        is_app_enabled=True,
        legacy_app_token=None,
        entities={entity_code: entity},
    )
    monkeypatch.setattr(
        quality_feishu_sync.feishu_sync,
        "_resolve_runtime",
        AsyncMock(return_value=runtime),
    )
    for module in (complaint, quality_feishu_sync):
        monkeypatch.setattr(module, "BitableClient", lambda **_: remote)
    audit = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    monkeypatch.setattr(feishu_record_writing, "record_audit_log", audit)
    return audit


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("entity_code", "path", "payload", "field"),
    [
        (
            "complaint_ledger",
            "complaint-ledger",
            {"complaint_content": "新投诉"},
            "投诉内容",
        ),
        (
            "return_application",
            "return-application",
            {"product_name": "产品乙"},
            "品名",
        ),
        ("return_ledger", "return-ledger", {"product_name": "产品乙"}, "品名"),
    ],
)
@pytest.mark.parametrize("operation", ["create", "update"])
async def test_external_feishu_write_returns_confirmed_record_without_list_readback(
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    entity_code: str,
    path: str,
    payload: dict[str, str],
    field: str,
    operation: str,
) -> None:
    entity = _entity()
    remote_field = f"同步{field}"
    entity.field_mappings[field] = remote_field
    entity.enable_pull_from_feishu = operation == "update"
    current = _record({remote_field: "原内容", "序号": "S-1"})
    receipt = {"record_id": "rec-1", "fields": {"序号": "自动编号"}}
    remote = SimpleNamespace(
        list_fields=AsyncMock(
            return_value=[{"field_name": remote_field, "ui_type": "Text"}]
        ),
        search_records=AsyncMock(
            side_effect=ReadTimeout("synthetic private diagnostic")
        ),
        get_record=AsyncMock(return_value=current),
        create_record=AsyncMock(return_value=receipt),
        update_record=AsyncMock(return_value={"record_id": "rec-1"}),
    )
    audit = _bind_feishu(monkeypatch, entity_code, entity, remote)

    url = f"/api/v1/quality/{path}"
    if operation == "update":
        response = await client.put(f"{url}/rec-1", json=payload)
        write = remote.update_record
    else:
        response = await client.post(url, json=payload)
        write = remote.create_record

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["record_id"] == "rec-1"
    assert all(data[key] == value for key, value in payload.items())
    if operation == "update":
        assert data["serial_number"] == "S-1"
        remote.get_record.assert_awaited_once_with(
            "table-id", "rec-1", automatic_fields=True, retry=False
        )
    else:
        assert data["serial_number"] == "自动编号"
        remote.get_record.assert_not_awaited()
    remote.search_records.assert_not_awaited()
    write.assert_awaited_once()
    assert write.call_args.args[-1] == {remote_field: next(iter(payload.values()))}
    assert write.call_args.kwargs["retry"] is False
    assert [call.kwargs["action"] for call in audit.await_args_list] == [
        "feishu_record_write_requested",
        "feishu_record_created" if operation == "create" else "feishu_record_updated",
    ]
    assert audit.call_args.kwargs["user_id"] is not None


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("scenario", "status"),
    [
        ("missing", 404),
        ("wrong_target", 502),
        ("read_timeout", 502),
        ("pull_disabled", 400),
        ("no_op", 200),
        ("wrong_receipt", 502),
        ("invalid_receipt_fields", 200),
    ],
)
async def test_complaint_update_requires_target_and_preserves_a_confirmed_write(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, scenario: str, status: int
) -> None:
    entity = _entity()
    entity.enable_pull_from_feishu = scenario != "pull_disabled"
    get_record = AsyncMock(
        return_value=_record(
            {"投诉内容": "原投诉"},
            "rec-other" if scenario == "wrong_target" else "rec-1",
        )
    )
    if scenario == "missing":
        get_record.side_effect = FeishuApiError(1254043, "synthetic private diagnostic")
    elif scenario == "read_timeout":
        get_record.side_effect = ReadTimeout("synthetic private diagnostic")
    receipt: dict[str, object] = {"record_id": "rec-1"}
    if scenario == "wrong_receipt":
        receipt["record_id"] = "rec-other"
    elif scenario == "invalid_receipt_fields":
        receipt["fields"] = {"回复日期": "invalid remote timestamp"}
    remote = SimpleNamespace(
        get_record=get_record,
        list_fields=AsyncMock(
            return_value=[{"field_name": "投诉内容", "ui_type": "Text"}]
        ),
        update_record=AsyncMock(return_value=receipt),
    )
    audit = _bind_feishu(monkeypatch, complaint.ENTITY_COMPLAINT_LEDGER, entity, remote)

    response = await client.put(
        "/api/v1/quality/complaint-ledger/rec-1",
        json={} if scenario == "no_op" else {"complaint_content": "新投诉"},
    )

    assert response.status_code == status
    assert "synthetic private diagnostic" not in response.text
    if scenario == "pull_disabled":
        get_record.assert_not_awaited()
    if scenario in ("wrong_receipt", "invalid_receipt_fields"):
        remote.update_record.assert_awaited_once()
        outcome = audit.call_args.kwargs["extra"]
        assert outcome["feishu_record_id"] == "rec-1"
        assert outcome["status"] == ("unknown" if status == 502 else "succeeded")
    else:
        remote.update_record.assert_not_awaited()
        audit.assert_not_awaited()
    if scenario == "no_op":
        assert response.json()["data"]["complaint_content"] == "原投诉"
    if scenario == "invalid_receipt_fields":
        assert response.json()["data"] == {"record_id": "rec-1"}


@pytest.mark.anyio
async def test_external_feishu_mappers_and_field_builders_cover_business_fields() -> (
    None
):  # noqa: E501
    entity = _entity()
    complaint_row = complaint._map_complaint_ledger(
        _record(
            {
                "序号": 1,
                "投诉编号": "CMP-001",
                "投诉内容": "包装破损",
                "原因分析": "运输",
                "回复日期": "2026-08-22",
                "关闭时限": "30天",
                "投诉级别": "一般",
                "投诉单位（个人）": "客户A",
                "品名": "产品A",
                "数量": 2,
                "处理结果": "更换",
                "CAPA实施情况及结果": "完成",
                "批号": "B001",
            }
        ),
        entity,
    )
    assert complaint_row["complaint_number"] == "CMP-001"
    assert complaint_row["reply_date"] is not None
    complaint_fields = complaint._build_complaint_ledger_fields(
        {**complaint_row, "reply_date": "2026-08-23"}
    )
    assert complaint_fields["投诉编号"] == "CMP-001"
    assert complaint_fields["回复日期"]

    return_row = complaint._map_return_application(
        _record(
            {
                "序号": 1,
                "品名": "产品A",
                "退货总量": "10",
                "规格": "25kg",
                "批号": "B001",
                "数量": "2",
                "生产日期": "2026-01-01",
                "有效期/复验期": "2027-01-01",
                "批号1": "B002",
                "数量1": "3",
                "申请人": [{"name": "张三"}],
                "申请日期": "2026-08-20",
                "QA负责人意见": "同意",
                "QA负责人": [{"name": "李四"}],
                "QA负责人日期": "2026-08-21",
                "质量管理负责人建议": "批准",
                "质量管理负责人": [{"name": "王五"}],
                "质量管理负责人日期": "2026-08-22",
            },
            "return-1",
        ),
        entity,
    )
    assert return_row["product_name"] == "产品A"
    assert return_row["applicant"] == "张三"
    return_fields = complaint._build_return_application_fields(
        {
            "product_name": "产品A",
            "return_total": "10",
            "application_date": "2026-08-20",
            "applicant": {"id": "ou-applicant"},
            "qa_head": "ou_qa",
            "quality_manager": "invalid-name",
        }
    )
    assert return_fields["品名"] == "产品A"
    assert return_fields["申请人"] == [{"id": "ou-applicant"}]
    assert return_fields["QA负责人"] == [{"id": "ou_qa"}]

    ledger_row = complaint._map_return_ledger(
        _record(
            {
                "序号": 2,
                "品名": "产品B",
                "规格": "1kg",
                "产品批号": "PB-1",
                "数量": 4,
                "退货单位及地址": "客户B",
                "退回日期": "2026-08-24",
                "经办人": [{"name": "赵六"}],
                "退回产品处理结果": "销毁",
            },
            "ledger-1",
        ),
        entity,
    )
    assert ledger_row["product_batch_number"] == "PB-1"
    assert ledger_row["operator"] == "赵六"
    ledger_fields = complaint._build_return_ledger_fields(
        {
            "product_name": "产品B",
            "quantity": "4.5",
            "return_date": "2026-08-24",
            "operator": {"id": "ou-operator"},
        }
    )
    assert ledger_fields["数量"] == 4.5
    assert ledger_fields["经办人"] == [{"id": "ou-operator"}]
    with pytest.raises(AppException, match="数量必须为数字"):
        complaint._build_return_ledger_fields({"quantity": "not-a-number"})

    supplier_row = supplier._map_supplier_qualification(
        _record(
            {
                "供应商名称": "供应商A",
                "物料名称": "原料A",
                "物料类型": "原料",
                "资质名称": "营业执照",
                "资质文件": "license.pdf",
                "是否完成": "是",
                "截止日期": "2026-09-01",
                "负责人": [{"name": "张三"}, {"name": "李四"}],
                "备注": "重点供应商",
                "到期状态": "正常",
            },
            "supplier-1",
        ),
        entity,
    )
    assert supplier_row["supplier_name"] == "供应商A"
    assert supplier_row["responsible_person"] == "张三、李四"
    supplier_fields = await supplier._build_supplier_qualification_fields(
        None,
        {
            "supplier_name": "供应商A",
            "qualification_name": "营业执照",
            "is_completed": True,
            "deadline": "2026-09-01",
            "responsible_person": "ou_owner",
        },
    )
    assert supplier_fields["是否完成"] is True
    # 兼容旧调用：ou_ 开头的单值 open_id 原样写入（open_id 命名空间）


@pytest.mark.anyio
async def test_external_feishu_services_cover_list_delete_pull_and_statistics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _runtime()
    entity = _entity()
    db = SimpleNamespace()
    monkeypatch.setattr(
        complaint,
        "_resolve_runtime_entity",
        AsyncMock(return_value=(runtime, entity)),
    )
    complaint_rows = [
        _record(
            {"投诉编号": "CMP-001", "投诉内容": "包装破损", "品名": "产品A"},
            "complaint-1",
        ),
        _record({"投诉编号": "CMP-002", "投诉内容": "标签错误"}, "complaint-2"),
    ]
    return_rows = [
        _record({"品名": "产品A", "批号": "B001", "退货原因": "破损"}, "return-1")
    ]
    ledger_rows = [
        _record({"品名": "产品A", "产品批号": "B001", "经办人": "张三"}, "ledger-1")
    ]

    async def search(_db: object, entity_code: str) -> list[dict[str, object]]:
        return {
            complaint.ENTITY_COMPLAINT_LEDGER: complaint_rows,
            complaint.ENTITY_RETURN_APPLICATION: return_rows,
            complaint.ENTITY_RETURN_LEDGER: ledger_rows,
        }[entity_code]

    monkeypatch.setattr(complaint, "_search_entity_records", search)
    # 供应商资质的列表/写路径/回拉已改为本地镜像表（无 db 即无法运行），
    # 由 tests/modules/quality/test_supplier_qualification_mirror.py 覆盖。

    complaints = await complaint.list_complaint_ledger_records(
        db, keyword="包装", page=1, page_size=1
    )
    returns = await complaint.list_return_application_records(db, keyword="破损")
    ledgers = await complaint.list_return_ledger_records(db, keyword="产品A")
    assert complaints["total"] == returns["total"] == ledgers["total"] == 1

    for service, entity_code, record_id in (
        (complaint, complaint.ENTITY_COMPLAINT_LEDGER, "complaint-1"),
        (complaint, complaint.ENTITY_RETURN_APPLICATION, "return-1"),
        (complaint, complaint.ENTITY_RETURN_LEDGER, "ledger-1"),
    ):
        deleted = AsyncMock()
        monkeypatch.setattr(service, "_delete_entity_record", deleted)
        if entity_code == complaint.ENTITY_COMPLAINT_LEDGER:
            await complaint.delete_complaint_ledger_record(db, record_id)
        elif entity_code == complaint.ENTITY_RETURN_APPLICATION:
            await complaint.delete_return_application_record(db, record_id)
        else:
            await complaint.delete_return_ledger_record(db, record_id)
        deleted.assert_awaited_once_with(db, entity_code, record_id)

    monkeypatch.setattr(
        complaint,
        "list_complaint_ledger_records",
        AsyncMock(return_value={"items": complaint_rows}),
    )
    monkeypatch.setattr(
        complaint,
        "list_return_application_records",
        AsyncMock(return_value={"items": return_rows}),
    )
    monkeypatch.setattr(
        complaint,
        "list_return_ledger_records",
        AsyncMock(return_value={"items": ledger_rows}),
    )
    assert await complaint.pull_complaint_ledger_records(db) == {
        "synced": 2,
        "failed": 0,
    }
    assert await complaint.pull_return_application_records(db) == {
        "synced": 1,
        "failed": 0,
    }
    assert await complaint.pull_return_ledger_records(db) == {"synced": 1, "failed": 0}

    db.execute = AsyncMock(side_effect=AppException(message="disabled"))
    assert (await supplier.get_supplier_statistics(db))["total"] == 0

    with pytest.raises(AppException, match="投诉内容不能为空"):
        await complaint.create_complaint_ledger_record(db, {})
    with pytest.raises(AppException, match="供应商名称不能为空"):
        await supplier.create_supplier_qualification_record(db, {})
