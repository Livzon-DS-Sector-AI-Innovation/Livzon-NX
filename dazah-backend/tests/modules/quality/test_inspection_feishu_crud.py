from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.core.exceptions import AppException, NotFoundException
from app.modules.quality.service import feishu_record_writing
from app.modules.quality.service import inspection_feishu_crud as service
from app.platform.integrations.feishu.client import FeishuApiError


class _FakeEntity:
    app_token = "app_token_1"
    table_id = "tbl_insp"
    enable_push_to_feishu = True
    enable_pull_from_feishu = True
    field_mappings = {}


class _FakeRuntime:
    app_id = "cli_1"
    app_secret = "secret_1"


class _FakeBitableClientWithRecord:
    def __init__(self, record: dict) -> None:
        self._record = record

    async def get_record(self, table_id: str, record_id: str) -> dict | None:
        return self._record


class _FakeHttpxResponse:
    content = b"PDFBYTES"
    headers = {"content-type": "application/pdf"}
    status_code = 200

    def raise_for_status(self) -> None:
        return None


class _FakeHttpxJsonError:
    content = b'{"code":99991661,"msg":"Missing access token"}'
    headers = {"content-type": "application/json"}
    status_code = 200

    def raise_for_status(self) -> None:
        return None


class _FakeHttpxForbidden:
    content = b""
    headers = {}
    status_code = 403

    def raise_for_status(self) -> None:
        return None


class _FakeHttpxClient:
    def __init__(self, *args, **kwargs) -> None:
        self.called_url = ""
        self.called_headers = {}

    async def __aenter__(self) -> _FakeHttpxClient:
        return self

    async def __aexit__(self, *args) -> bool:
        return False

    async def get(self, url, headers=None, **kwargs):
        self.called_url = url
        self.called_headers = headers or {}
        return _FakeHttpxResponse()


class _FakeHttpxClientSequence:
    def __init__(self, responses: list) -> None:
        self._responses = list(responses)
        self.calls: list[dict] = []

    async def __aenter__(self) -> _FakeHttpxClientSequence:
        return self

    async def __aexit__(self, *args) -> bool:
        return False

    async def get(self, url, headers=None, **kwargs):
        self.calls.append(headers or {})
        resp = self._responses.pop(0)
        return resp


def _field_map() -> dict[str, dict]:
    return {
        "物料名称": {"field_name": "物料名称", "ui_type": "Text"},
        "检测日期": {
            "field_name": "检测日期",
            "ui_type": "DateTime",
            "property": {"date_formatter": "yyyy-MM-dd"},
        },
        "合格": {"field_name": "合格", "ui_type": "Checkbox"},
        "数量": {"field_name": "数量", "ui_type": "Number"},
        "报告链接": {"field_name": "报告链接", "ui_type": "Url"},
        "检验人": {"field_name": "检验人", "ui_type": "User"},
        "附件": {"field_name": "附件", "ui_type": "Attachment"},
        "物料": {"field_name": "物料", "ui_type": "DuplexLink"},
    }


def test_validate_inspection_entity_allows_inspection_and_rejects_others() -> None:
    service.validate_inspection_entity("qc_items_inventory")
    service.validate_inspection_entity("qc_finished_fcc14")
    with pytest.raises(AppException):
        service.validate_inspection_entity("capa_ledger")


def test_coerce_write_fields_coerces_by_ui_type_and_skips_readonly() -> None:
    coerced = service._coerce_write_fields(
        _field_map(),
        {
            "物料名称": "葡萄糖",
            "检测日期": "2026-08-01",
            "合格": "是",
            "数量": "3.5",
            "报告链接": "https://example.com/report",
            "检验人": "ou_user_1",  # User 只读 → 跳过
            "附件": [
                {"name": "a.pdf", "url": "https://x/a.pdf"}
            ],  # Attachment 只读 → 跳过
            "物料": "xxx",  # DuplexLink 只读 → 跳过
        },
    )
    assert coerced["物料名称"] == "葡萄糖"
    assert isinstance(coerced["检测日期"], int)
    assert coerced["合格"] is True
    assert coerced["数量"] == 3.5
    assert coerced["报告链接"] == {
        "link": "https://example.com/report",
        "text": "https://example.com/report",
        "type": "url",
    }
    assert "检验人" not in coerced
    assert "附件" not in coerced
    assert "物料" not in coerced


def test_coerce_write_fields_rejects_unknown_field() -> None:
    with pytest.raises(AppException, match="不存在的字段"):
        service._coerce_write_fields(_field_map(), {"不存在的字段": "x"})


@pytest.mark.anyio
async def test_resolve_user_field_open_ids_union_mode_translates_hr_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """union 模式（QC验证）：人事 open_id 换发 union_id；回显 id 保持原样。"""

    async def _fake_translate(db, open_ids, **kwargs):
        table = {"ou_li": "on_li"}
        return {oid: union for oid, union in table.items() if oid in open_ids}

    monkeypatch.setattr(
        "app.modules.quality.service.hr_identity.translate_hr_open_ids_to_union_ids",
        _fake_translate,
    )
    fields = {
        "检验人": [
            {"id": "on_record", "name": "王五", "resolved": True},
            {"id": "ou_li", "name": "李四"},
        ]
    }
    await service._resolve_user_field_open_ids(
        object(), _field_map(), fields, union_mode=True
    )
    assert [item["id"] for item in fields["检验人"]] == ["on_record", "on_li"]


@pytest.mark.anyio
async def test_resolve_user_field_open_ids_union_mode_raises_when_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_translate(db, open_ids, **kwargs):
        return {}

    monkeypatch.setattr(
        "app.modules.quality.service.hr_identity.translate_hr_open_ids_to_union_ids",
        _fake_translate,
    )
    fields = {"检验人": [{"id": "ou_unknown", "name": "赵六"}]}
    with pytest.raises(AppException, match="赵六"):
        await service._resolve_user_field_open_ids(
            object(), _field_map(), fields, union_mode=True
        )


@pytest.mark.anyio
async def test_resolve_user_field_open_ids_legacy_mode_keeps_unknown_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非 union 模式（检验历史表单）：人员换发失败时保留原 id，不阻断。"""

    async def _fake_translate(_db, ids, **kwargs):
        return {}

    monkeypatch.setattr(
        "app.modules.quality.service.hr_identity.translate_hr_open_ids_to_union_ids",
        _fake_translate,
    )
    fields = {"检验人": [{"id": "ou_legacy", "name": "张三"}]}
    await service._resolve_user_field_open_ids(
        object(), _field_map(), fields, union_mode=False
    )
    assert fields["检验人"] == [{"id": "ou_legacy", "name": "张三"}]


@pytest.mark.anyio
async def test_inspection_feishu_crud_api_routes(
    client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.quality import api as quality_api

    monkeypatch.setattr(
        quality_api.inspection_feishu_crud,
        "get_inspection_entity_fields",
        AsyncMock(
            return_value={
                "fields": [
                    {"field_name": "物料名称", "ui_type": "Text", "editable": True}
                ],
                "can_push": True,
            }
        ),
    )
    create_mock = AsyncMock(return_value={"record_id": "rec_new"})
    monkeypatch.setattr(
        quality_api.inspection_feishu_crud,
        "create_inspection_feishu_record",
        create_mock,
    )
    update_mock = AsyncMock(return_value={"record_id": "rec_1"})
    monkeypatch.setattr(
        quality_api.inspection_feishu_crud,
        "update_inspection_feishu_record",
        update_mock,
    )
    delete_mock = AsyncMock(return_value={"record_id": "rec_1"})
    monkeypatch.setattr(
        quality_api.inspection_feishu_crud,
        "delete_inspection_feishu_record",
        delete_mock,
    )

    fields_resp = await client.get(
        "/api/v1/quality/inspection/feishu/qc_items_inventory/fields"
    )
    assert fields_resp.status_code == 200
    assert fields_resp.json()["data"]["can_push"] is True

    create_resp = await client.post(
        "/api/v1/quality/inspection/feishu/qc_items_inventory/records",
        json={"fields": {"物料名称": "葡萄糖"}},
    )
    assert create_resp.status_code == 200
    assert create_resp.json()["data"]["record_id"] == "rec_new"
    create_mock.assert_awaited_once()

    update_resp = await client.put(
        "/api/v1/quality/inspection/feishu/qc_items_inventory/records/rec_1",
        json={"fields": {"物料名称": "蔗糖"}},
    )
    assert update_resp.status_code == 200
    update_mock.assert_awaited_once()

    delete_resp = await client.delete(
        "/api/v1/quality/inspection/feishu/qc_items_inventory/records/rec_1"
    )
    assert delete_resp.status_code == 200
    delete_mock.assert_awaited_once()


# ── 附件代理下载 ──


def test_find_attachment_in_record_locates_by_file_token() -> None:
    record = {
        "record_id": "rec_1",
        "fields": {
            "报告单": [
                {
                    "file_token": "tok_report",
                    "name": "报告.pdf",
                    "url": "https://feishu.cn/x/report",
                },
                {
                    "file_token": "tok_img",
                    "name": "图谱.jpg",
                    "tmp_url": "https://feishu.cn/x/img",
                },
            ]
        },
    }
    found = service._find_attachment_in_record(record, "tok_img")
    assert found is not None
    assert found["name"] == "图谱.jpg"
    assert service._find_attachment_in_record(record, "tok_unknown") is None


@pytest.mark.anyio
async def test_get_attachment_content_downloads_with_token(
    db_session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = {
        "record_id": "rec_1",
        "fields": {
            "报告单": [
                {
                    "file_token": "tok_report",
                    "name": "报告.pdf",
                    "url": "https://feishu.cn/x/report",
                    "type": "pdf",
                    "size": 10,
                },
                {
                    "file_token": "tok_img",
                    "name": "图谱.jpg",
                    "tmp_url": "https://feishu.cn/x/img",
                },
            ]
        },
    }
    fake_client = _FakeBitableClientWithRecord(record)
    monkeypatch.setattr(service, "BitableClient", lambda **kw: fake_client)
    monkeypatch.setattr(
        service,
        "_resolve_runtime_entity",
        AsyncMock(return_value=(_FakeRuntime(), _FakeEntity())),
    )
    token_mock = AsyncMock(return_value="app_access_token")
    monkeypatch.setattr(service.FeishuAuth, "get_tenant_access_token", token_mock)
    fake_http = _FakeHttpxClient()
    monkeypatch.setattr(service.httpx, "AsyncClient", lambda **kw: fake_http)

    (
        content,
        content_type,
        filename,
    ) = await service.get_inspection_feishu_attachment_content(
        db_session, "qc_items_inventory", "rec_1", "tok_report"
    )

    assert content == b"PDFBYTES"
    assert content_type == "application/pdf"
    assert filename == "报告.pdf"
    assert fake_http.called_url == "https://feishu.cn/x/report"
    assert fake_http.called_headers == {"Authorization": "Bearer app_access_token"}
    token_mock.assert_awaited_once()


@pytest.mark.anyio
async def test_attachment_cache_empty_results_map_to_502(
    db_session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _EmptyCache:
        async def get_or_fetch(self, *_args, **_kwargs):
            return None

    monkeypatch.setattr(service, "get_attachment_cache", lambda: _EmptyCache())

    with pytest.raises(AppException) as content_exc:
        await service.get_inspection_feishu_attachment_content(
            db_session, "qc_items_inventory", "rec_1", "tok_report"
        )
    assert content_exc.value.status_code == 502

    with pytest.raises(AppException) as preview_exc:
        await service.get_inspection_feishu_attachment_preview(
            db_session, "qc_items_inventory", "rec_1", "tok_report"
        )
    assert preview_exc.value.status_code == 502


@pytest.mark.anyio
async def test_download_attachment_bytes_falls_back_to_no_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_http = _FakeHttpxClientSequence([_FakeHttpxJsonError(), _FakeHttpxResponse()])
    monkeypatch.setattr(service.httpx, "AsyncClient", lambda **kw: fake_http)
    result = await service._download_attachment_bytes(
        "https://feishu.cn/x/report", "app_access_token"
    )
    assert result == (b"PDFBYTES", "application/pdf", "")
    # 第一次带 Authorization 返回 JSON 错误 → 第二次无 Authorization 重试成功
    assert fake_http.calls[0] == {"Authorization": "Bearer app_access_token"}
    assert fake_http.calls[1] == {}


@pytest.mark.anyio
async def test_download_attachment_bytes_reports_forbidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_http = _FakeHttpxClientSequence([_FakeHttpxForbidden(), _FakeHttpxForbidden()])
    monkeypatch.setattr(service.httpx, "AsyncClient", lambda **kw: fake_http)
    result = await service._download_attachment_bytes(
        "https://feishu.cn/x/report", "app_access_token"
    )
    assert result == (None, "", "forbidden")


async def test_warmup_download_enforces_stream_limit_without_content_length() -> None:
    class Body(service.httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"a" * (64 * 1024)
            yield b"b" * (64 * 1024)
            pytest.fail("读取应在超过预热限制时终止")

    transport = service.httpx.MockTransport(
        lambda _request: service.httpx.Response(
            200,
            stream=Body(),
            headers={"content-type": "image/jpeg"},
        )
    )
    async with service.httpx.AsyncClient(transport=transport) as http:
        with pytest.raises(AppException) as exc:
            await service._get_attachment_response(
                http, "https://example.test/photo", {}, 64 * 1024
            )
    assert exc.value.status_code == 413


@pytest.mark.anyio
async def test_get_attachment_content_rejects_foreign_file_token(
    db_session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record = {
        "record_id": "rec_1",
        "fields": {
            "报告单": [
                {
                    "file_token": "tok_report",
                    "name": "报告.pdf",
                    "url": "https://feishu.cn/x/report",
                }
            ]
        },
    }
    fake_client = _FakeBitableClientWithRecord(record)
    monkeypatch.setattr(service, "BitableClient", lambda **kw: fake_client)
    monkeypatch.setattr(
        service,
        "_resolve_runtime_entity",
        AsyncMock(return_value=(_FakeRuntime(), _FakeEntity())),
    )
    with pytest.raises(NotFoundException):
        await service.get_inspection_feishu_attachment_content(
            db_session, "qc_items_inventory", "rec_1", "tok_NOT_IN_RECORD"
        )


@pytest.mark.anyio
async def test_inspection_feishu_attachment_content_api(
    client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.quality import api as quality_api

    monkeypatch.setattr(
        quality_api.inspection_feishu_crud,
        "get_inspection_feishu_attachment_content",
        AsyncMock(return_value=(b"PDFBYTES", "application/pdf", "报告.pdf")),
    )
    resp = await client.get(
        "/api/v1/quality/inspection/feishu/qc_items_inventory/records/rec_1/attachments/tok_report/content"
    )
    assert resp.status_code == 200
    assert resp.content == b"PDFBYTES"
    assert "attachment" in resp.headers["content-disposition"]


@pytest.mark.anyio
async def test_update_feishu_write_error_surfaces_as_app_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """飞书写入拒绝（如 1254066）转 502 业务错误，不再以 500 吞掉。"""

    class _FailingClient:
        async def update_record(self, *_args, **_kwargs):
            raise FeishuApiError(1254066, "synthetic private diagnostic")

    class _FakeRuntime:
        app_id = "app"
        app_secret = "secret"

    class _FakeEntity:
        table_id = "tbl"

    async def _fake_write_client(_db, _code):
        return _FailingClient(), _FakeEntity(), _FakeRuntime()

    async def _fake_field_map(_client, _table_id):
        return {"批号": {"ui_type": "Text"}}

    monkeypatch.setattr(service, "_resolve_write_client", _fake_write_client)
    monkeypatch.setattr(service, "_list_remote_field_map", _fake_field_map)
    audit = AsyncMock(return_value=SimpleNamespace(id=uuid4()))
    monkeypatch.setattr(feishu_record_writing, "record_audit_log", audit)
    db = SimpleNamespace(commit=AsyncMock())

    with pytest.raises(AppException, match="1254066") as exc_info:
        await service.update_inspection_feishu_record(
            db, "qc_instr_maintenance", "rec1", {"批号": "B-1"}
        )
    assert exc_info.value.status_code == 502
    assert "synthetic private diagnostic" not in exc_info.value.message
    assert audit.call_args.kwargs["extra"]["status"] == "failed"


@pytest.mark.anyio
async def test_resolve_user_field_open_ids_translates_resolved_prefill_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非 union 模式：记录回显的 resolved ou_ 也必须换发，否则与目录新选
    人员的 on_ 混写会被飞书 1254066 整单拒绝（换个人就保存失败的根因）。"""

    async def _fake_translate(_db, ids, **kwargs):
        table = {
            "ou_prefill": "on_prefill",  # 记录回显（写入应用命名空间）
            "ou_picked": "on_picked",  # 人事目录新选
        }
        return {oid: union for oid, union in table.items() if oid in ids}

    monkeypatch.setattr(
        "app.modules.quality.service.hr_identity.translate_hr_open_ids_to_union_ids",
        _fake_translate,
    )
    fields = {
        "通知人": [{"id": "ou_prefill", "name": "张起智", "resolved": True}],
        "维护人": [{"id": "ou_picked", "name": "李文昊"}],
    }
    user_map = {
        "通知人": {"field_name": "通知人", "ui_type": "User"},
        "维护人": {"field_name": "维护人", "ui_type": "User"},
    }
    await service._resolve_user_field_open_ids(
        object(), user_map, fields, union_mode=False
    )
    assert fields["通知人"][0]["id"] == "on_prefill"
    assert fields["维护人"][0]["id"] == "on_picked"


@pytest.mark.anyio
async def test_resolve_user_field_open_ids_mixed_unresolved_raises_clearly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """换发失败且与 on_ 混写时：报出人名的明确错误，而非飞书 1254066。"""

    async def _fake_translate(_db, ids, **kwargs):
        return {"ou_picked": "on_picked"}

    monkeypatch.setattr(
        "app.modules.quality.service.hr_identity.translate_hr_open_ids_to_union_ids",
        _fake_translate,
    )
    fields = {
        "通知人": [{"id": "ou_prefill", "name": "张起智", "resolved": True}],
        "维护人": [{"id": "ou_picked", "name": "李文昊"}],
    }
    user_map = {
        "通知人": {"field_name": "通知人", "ui_type": "User"},
        "维护人": {"field_name": "维护人", "ui_type": "User"},
    }
    with pytest.raises(AppException, match="张起智"):
        await service._resolve_user_field_open_ids(
            object(), user_map, fields, union_mode=False
        )


@pytest.mark.anyio
async def test_get_inspection_entity_fields_extracts_formula_result_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """公式结果为单选时（内校计划「状态」），选项在公式结果的 ui_property 里。"""
    from unittest.mock import AsyncMock

    from app.modules.quality.service import inspection_feishu_crud as crud

    class _Runtime:
        app_id = "cli_1"
        app_secret = "s"

    class _Entity:
        app_token = "app_x"
        table_id = "tbl_x"
        enable_push_to_feishu = False
        enable_pull_from_feishu = True

    async def _resolve(db, entity_code, *, direction):
        return _Runtime(), _Entity()

    class _Client:
        async def list_fields(self, _table_id):
            return [
                {
                    "field_name": "状态",
                    "ui_type": "Formula",
                    "property": {
                        "formatter": "",
                        "formula_expression": "IFS(...)",
                        "type": {
                            "ui_type": "SingleSelect",
                            "ui_property": {
                                "options": [
                                    {"name": "已完成"},
                                    {"name": "提醒中"},
                                    {"name": "未提醒"},
                                ]
                            },
                        },
                    },
                },
                {
                    "field_name": "是否知晓",
                    "ui_type": "SingleSelect",
                    "property": {"options": [{"name": "已知晓"}]},
                },
            ]

    monkeypatch.setattr(crud, "_resolve_runtime_entity", _resolve)
    monkeypatch.setattr(crud, "BitableClient", lambda **_kw: _Client())
    monkeypatch.setattr(crud, "_get_entity_form_url", AsyncMock(return_value=None))

    result = await crud.get_inspection_entity_fields(None, "qc_instr_cal_plan")
    by_name = {f["field_name"]: f for f in result["fields"]}
    assert by_name["状态"]["result_ui_type"] == "SingleSelect"
    assert by_name["状态"]["options"] == [
        {"name": "已完成"},
        {"name": "提醒中"},
        {"name": "未提醒"},
    ]
    # 公式列只读
    assert by_name["状态"]["editable"] is False
    # 普通单选不受影响
    assert by_name["是否知晓"]["options"] == [{"name": "已知晓"}]
