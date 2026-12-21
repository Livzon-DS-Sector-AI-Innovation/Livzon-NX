from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.exceptions import AppException
from app.main import app
from app.modules.environment.hazard_ledger import (
    attachment_at,
    build_record_fields,
    describe_fields,
    display_cell,
    hazard_error,
    join_capped,
    normalize_tabs,
    parse_ledger_url,
    prepare_attachment,
    present_cell,
    public_upstream_message,
    publish_cell,
)
from app.platform.identity.deps import get_current_user


def test_base_link_keeps_the_token_and_table() -> None:
    token, table_id, is_wiki = parse_ledger_url(
        "https://example.feishu.cn/base/MNeKbD7ElaeqgxsjhsucMkHpnhJ?table=tbl9ZJmkQXl8dJtN"
    )
    assert token == "MNeKbD7ElaeqgxsjhsucMkHpnhJ"
    assert table_id == "tbl9ZJmkQXl8dJtN"
    assert is_wiki is False


def test_blank_or_unknown_link_is_rejected() -> None:
    with pytest.raises(AppException) as blank:
        parse_ledger_url("  ")
    assert blank.value.detail_msg["error_code"] == "ENVIRONMENT_HAZARD_LINK"
    with pytest.raises(AppException) as unknown:
        parse_ledger_url("https://example.com/sheets/abc")
    assert unknown.value.status_code == 422


def test_duplicate_or_empty_tabs_cannot_be_saved() -> None:
    with pytest.raises(AppException) as empty:
        normalize_tabs("app", [])
    assert empty.value.detail_msg["error_code"] == "ENVIRONMENT_HAZARD_TABS"
    with pytest.raises(AppException) as duplicate:
        normalize_tabs(
            "app",
            [
                {"table_id": "tblA", "tab_name": "每日"},
                {"table_id": "tblA", "tab_name": "每日重复"},
            ],
        )
    assert duplicate.value.status_code == 422
    token, tables = normalize_tabs(
        " app ",
        [
            {"table_id": " tblA ", "tab_name": " 每日 "},
            {"table_id": "tblB", "tab_name": "周例会"},
        ],
    )
    assert token == "app"
    assert tables == [
        {"table_id": "tblA", "tab_name": "每日"},
        {"table_id": "tblB", "tab_name": "周例会"},
    ]


def test_cells_become_display_text_without_file_tokens() -> None:
    moment = datetime(2026, 7, 7, tzinfo=UTC)
    assert display_cell([{"id": "ou_1", "name": "施阳"}]) == "施阳"
    assert display_cell(int(moment.timestamp() * 1000)) == "2026-07-07"
    photo = [{"name": "整改前.jpg", "file_token": "boxcnSecret"}]
    assert display_cell(photo) == "整改前.jpg"
    assert "boxcnSecret" not in display_cell(photo)
    assert display_cell(None) == ""
    assert display_cell([{"text": "孔洞未封堵", "type": "text"}]) == "孔洞未封堵"


def test_photos_and_people_keep_structure_without_download_urls() -> None:
    photos = present_cell(
        [
            {
                "name": "整改前.jpg",
                "file_token": "boxcnPhoto",
                "url": "https://secret.example/file",
            },
        ]
    )
    assert photos == [{"name": "整改前.jpg", "index": "0"}]
    assert "boxcnPhoto" not in str(photos)
    assert "secret.example" not in str(photos)
    people = present_cell(
        [
            {"id": "ou_1", "name": "施阳", "avatar_url": "https://cdn.example/a"},
        ]
    )
    assert people == [{"name": "施阳", "avatar_url": "https://cdn.example/a"}]
    published = publish_cell("rec1", "tblDaily", "整改前照片", photos)
    assert published == [
        {
            "name": "整改前.jpg",
            "content_url": (
                "/api/v1/environment/hazards/records/rec1/attachments/content"
                "?table_id=tblDaily&field=%E6%95%B4%E6%94%B9%E5%89%8D%E7%85%A7%E7%89%87&index=0"
            ),
        }
    ]
    assert "boxcnPhoto" not in str(published)
    published_people = publish_cell("rec1", "tblDaily", "责任人", people)
    assert published_people == [{"name": "施阳", "avatar_url": "https://cdn.example/a"}]
    assert "ou_1" not in str(published_people)
    raw = [
        {"file_token": "boxcnPhoto", "name": "a.jpg", "url": "https://files.example/a"}
    ]
    assert attachment_at(raw, 1) is None
    found = attachment_at(raw, 0)
    assert found is not None
    assert found["file_token"] == "boxcnPhoto"


def test_attachment_responses_do_not_serve_html_inline() -> None:
    body, media_type, headers = prepare_attachment(
        b"<html>x</html>", "页面.html", thumbnail=False
    )
    assert body == b"<html>x</html>"
    assert media_type == "application/octet-stream"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Content-Disposition"].startswith("attachment;")
    image, image_type, image_headers = prepare_attachment(
        b"\xff\xd8\xff\x00", "整改前.jpg", thumbnail=False
    )
    assert image.startswith(b"\xff\xd8\xff")
    assert image_type == "image/jpeg"
    assert image_headers["Content-Disposition"] == "inline"
    thumb, thumb_type, thumb_headers = prepare_attachment(
        b"jpeg", "x.jpg", thumbnail=True
    )
    assert thumb == b"jpeg"
    assert thumb_type == "image/jpeg"
    assert thumb_headers["Cache-Control"] == "private, max-age=300"


def test_oversized_attachment_is_rejected_before_it_is_joined() -> None:
    with pytest.raises(AppException) as caught:
        join_capped([b"a" * 8, b"b"], limit=8)
    assert caught.value.status_code == 413
    assert caught.value.detail_msg["error_code"] == "ENVIRONMENT_HAZARD_ATTACHMENT"


def test_create_leaves_the_auto_number_to_feishu() -> None:
    schema = describe_fields(
        [
            {"field_name": "编号", "type": 1005, "ui_type": "AutoNumber"},
            {"field_name": "日期", "type": 5},
            {
                "field_name": "整改进度",
                "type": 3,
                "property": {"options": [{"name": "未整改"}, {"name": "已整改"}]},
            },
            {"field_name": "隐患内容", "type": 1},
            {"field_name": "责任人", "type": 11},
            {"field_name": "父记录", "type": 18},
            {"field_name": "整改前照片", "type": 17},
        ]
    )
    assert [item["kind"] for item in schema] == [
        "auto",
        "date",
        "select",
        "text",
        "person",
        "attachment",
    ]
    payload = build_record_fields(
        schema,
        {
            "编号": "HZ-2026120001",
            "日期": "2026-12-18",
            "整改进度": "未整改",
            "隐患内容": "孔洞未封堵",
        },
        {"责任人": ["ou_person_1"]},
        {"整改前照片": ["boxcnPhoto"]},
    )
    assert "编号" not in payload
    assert payload["隐患内容"] == "孔洞未封堵"
    assert payload["整改进度"] == "未整改"
    assert payload["责任人"] == [{"id": "ou_person_1"}]
    assert payload["整改前照片"] == [{"file_token": "boxcnPhoto"}]
    assert isinstance(payload["日期"], int)
    with pytest.raises(AppException):
        build_record_fields(schema, {"整改进度": "不存在"}, {}, {})


def test_upstream_failure_does_not_echo_the_secret() -> None:
    secret = "environment-feishu-secret"
    message = public_upstream_message(RuntimeError(f"rejected {secret}"))
    assert secret not in message
    assert message == "飞书多维表格读取失败"


@pytest.mark.asyncio
async def test_records_reject_a_table_that_was_not_saved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.environment import hazard_ledger

    async def binding(_session: object) -> tuple[object, list[dict[str, str]]]:
        return SimpleNamespace(app_token="app"), [
            {"table_id": "tblDaily", "tab_name": "每日"}
        ]

    monkeypatch.setattr(hazard_ledger, "_require_binding", binding)
    with pytest.raises(AppException) as caught:
        await hazard_ledger.fetch_records(None, "tblOther")  # type: ignore[arg-type]
    assert caught.value.status_code == 422
    assert caught.value.detail_msg["error_code"] == "ENVIRONMENT_HAZARD_TABLE"


@pytest.mark.asyncio
async def test_page_reads_the_local_snapshot_without_calling_feishu(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.environment import hazard_ledger

    async def binding(_session: object) -> tuple[object, list[dict[str, str]]]:
        return SimpleNamespace(app_token="app"), [
            {"table_id": "tblDaily", "tab_name": "每日"}
        ]

    class _Result:
        def __init__(self, row: object) -> None:
            self._row = row

        def scalars(self) -> _Result:
            return self

        def first(self) -> object:
            return self._row

    class _Session:
        def __init__(self, row: object) -> None:
            self._row = row

        async def execute(self, *_args: object, **_kwargs: object) -> _Result:
            return _Result(self._row)

    async def explode(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise AssertionError("page read must not call Feishu")

    monkeypatch.setattr(hazard_ledger, "_require_binding", binding)
    monkeypatch.setattr(hazard_ledger, "fetch_records", explode)
    moment = datetime(2026, 12, 13, tzinfo=UTC)
    stored = SimpleNamespace(
        columns=["隐患内容"],
        rows=[{"record_id": "rec1", "values": {"隐患内容": "孔洞"}}],
        synced_at=moment,
    )
    data = await hazard_ledger.list_records(
        _Session(stored),  # type: ignore[arg-type]
        "tblDaily",
    )
    assert data["synced_at"] == moment.isoformat()
    assert data["rows"][0]["record_id"] == "rec1"
    empty = await hazard_ledger.list_records(
        _Session(None),  # type: ignore[arg-type]
        "tblDaily",
    )
    assert empty == {"columns": [], "rows": [], "synced_at": None}
    cleaned = hazard_ledger._without_secrets(
        [
            {
                "values": {
                    "照片": [
                        {
                            "name": "a.jpg",
                            "file_token": "tok",
                            "content_url": "/api/photo",
                        }
                    ]
                }
            }
        ]
    )
    assert "tok" not in str(cleaned)
    assert cleaned[0]["values"]["照片"][0]["content_url"] == "/api/photo"


@pytest.fixture(autouse=True)
def isolate_maintenance(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import maintenance_middleware

    @asynccontextmanager
    async def admitted(*args: Any, **kwargs: Any) -> AsyncIterator[None]:
        yield

    monkeypatch.setattr(maintenance_middleware, "business_activity", admitted)


@pytest.mark.asyncio
async def test_hazard_tabs_route_returns_the_saved_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def tabs(_db: object) -> list[dict[str, str]]:
        return [
            {"table_id": "tblDaily", "tab_name": "每日"},
            {"table_id": "tblWeekly", "tab_name": "周例会"},
        ]

    monkeypatch.setattr("app.modules.environment.hazard_api.list_tabs", tabs)

    async def database() -> AsyncIterator[None]:
        yield None

    from app.core.database import get_db

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=uuid4(), role="admin", name="管理员"
    )

    app.dependency_overrides[get_db] = database
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Dazah-Page-Key": "environment:hazards"},
        ) as client:
            response = await client.get("/api/v1/environment/hazards/tabs")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 200, response.text
    assert response.json()["code"] == 200
    assert [item["tab_name"] for item in response.json()["data"]] == ["每日", "周例会"]


@pytest.mark.asyncio
async def test_unbound_hazard_tabs_return_422(monkeypatch: pytest.MonkeyPatch) -> None:
    async def tabs(_db: object) -> list[dict[str, str]]:
        raise hazard_error(422, "尚未绑定环保隐患台账", "ENVIRONMENT_HAZARD_UNBOUND")

    monkeypatch.setattr("app.modules.environment.hazard_api.list_tabs", tabs)

    async def database() -> AsyncIterator[None]:
        yield None

    from app.core.database import get_db

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=uuid4(), role="admin", name="管理员"
    )
    app.dependency_overrides[get_db] = database
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Dazah-Page-Key": "environment:hazards"},
        ) as client:
            response = await client.get("/api/v1/environment/hazards/tabs")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == 422
    assert body["detail"]["error_code"] == "ENVIRONMENT_HAZARD_UNBOUND"
    assert "secret" not in response.text


class _Stream:
    def __init__(self, status: int, body: bytes) -> None:
        self.status_code = status
        self._body = body
        self.headers: dict[str, str] = {}

    async def __aenter__(self) -> _Stream:
        return self

    async def __aexit__(self, *_args: object) -> bool:
        return False

    async def aiter_bytes(self):  # noqa: ANN201
        yield self._body


class _ScriptedClient:
    def __init__(self, responses: list[tuple[int, bytes]]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, object]] = []

    def stream(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None = None,
        follow_redirects: bool = False,
    ) -> _Stream:
        del method, follow_redirects
        self.calls.append({"url": url, "headers": dict(headers or {})})
        status, body = self._responses.pop(0)
        return _Stream(status, body)


@pytest.mark.asyncio
async def test_fallback_never_sends_the_token_off_feishu() -> None:
    from app.modules.environment.hazard_ledger import _download_fallback

    exchange = b'{"data":{"tmp_download_urls":[{"tmp_download_url":"https://cdn.example/file"}]}}'
    client = _ScriptedClient([(200, exchange), (200, b"\xff\xd8\xff")])
    body = await _download_fallback(
        client,  # type: ignore[arg-type]
        {"Authorization": "Bearer secret"},
        {
            "tmp_url": (
                "https://open.feishu.cn/open-apis/drive/v1/medias/"
                "batch_get_tmp_download_url?file_tokens=abc"
            ),
            "url": "https://evil.example/steal",
        },
    )
    assert body == b"\xff\xd8\xff"
    assert client.calls[0]["headers"] == {"Authorization": "Bearer secret"}
    assert client.calls[1]["headers"] == {}
    assert client.calls[1]["url"] == "https://cdn.example/file"
    assert all("evil.example" not in str(call["url"]) for call in client.calls)

    refused = _ScriptedClient([])
    with pytest.raises(AppException):
        await _download_fallback(
            refused,  # type: ignore[arg-type]
            {"Authorization": "Bearer secret"},
            {"tmp_url": "https://evil.example/a", "url": "https://evil.example/file"},
        )
    assert refused.calls == []


@pytest.mark.asyncio
async def test_missing_attachment_index_does_not_download(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.environment import hazard_ledger

    async def binding(_session: object) -> tuple[object, list[dict[str, str]]]:
        return SimpleNamespace(app_token="app"), [
            {"table_id": "tblDaily", "tab_name": "每日"}
        ]

    async def credentials(_session: object) -> tuple[str, str]:
        return "cli_app", "secret"

    class Client:
        async def get_record(self, table_id: str, record_id: str) -> dict[str, object]:
            assert table_id == "tblDaily"
            assert record_id == "rec1"
            return {"fields": {"整改前照片": [{"file_token": "tok", "name": "a.jpg"}]}}

    async def explode(*_args: object, **_kwargs: object) -> bytes:
        raise AssertionError("should not download")

    monkeypatch.setattr(hazard_ledger, "_require_binding", binding)
    monkeypatch.setattr(hazard_ledger, "_credentials", credentials)
    monkeypatch.setattr(hazard_ledger, "_client", lambda *_args, **_kwargs: Client())
    monkeypatch.setattr(hazard_ledger, "_download_file", explode)
    with pytest.raises(AppException) as caught:
        await hazard_ledger.read_attachment(
            None,  # type: ignore[arg-type]
            table_id="tblDaily",
            record_id="rec1",
            field="整改前照片",
            index=1,
            thumbnail=False,
        )
    assert caught.value.status_code == 404
    assert caught.value.detail_msg["error_code"] == "ENVIRONMENT_HAZARD_ATTACHMENT"


@pytest.mark.asyncio
async def test_thumbnail_of_a_non_image_is_not_the_original(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.environment import hazard_ledger

    async def binding(_session: object) -> tuple[object, list[dict[str, str]]]:
        return SimpleNamespace(app_token="app"), [
            {"table_id": "tblDaily", "tab_name": "每日"}
        ]

    async def credentials(_session: object) -> tuple[str, str]:
        return "cli_app", "secret"

    class Client:
        async def get_record(self, table_id: str, record_id: str) -> dict[str, object]:
            del table_id, record_id
            return {
                "fields": {
                    "整改前照片": [{"file_token": "tok", "name": "页面.html"}],
                },
            }

    async def html_file(*_args: object, **_kwargs: object) -> bytes:
        return b"<html><script>alert(1)</script></html>"

    monkeypatch.setattr(hazard_ledger, "_require_binding", binding)
    monkeypatch.setattr(hazard_ledger, "_credentials", credentials)
    monkeypatch.setattr(hazard_ledger, "_client", lambda *_args, **_kwargs: Client())
    monkeypatch.setattr(hazard_ledger, "_download_file", html_file)
    monkeypatch.setattr(hazard_ledger, "shrink_image", lambda _content: None)
    with pytest.raises(AppException) as caught:
        await hazard_ledger.read_attachment(
            None,  # type: ignore[arg-type]
            table_id="tblDaily",
            record_id="rec1",
            field="整改前照片",
            index=0,
            thumbnail=True,
        )
    assert caught.value.status_code == 404


@pytest.mark.asyncio
async def test_sync_writes_updates_and_keeps_a_failed_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.environment import hazard_ledger

    async def binding(_session: object) -> tuple[object, list[dict[str, str]]]:
        return SimpleNamespace(app_token="app"), [
            {"table_id": "tblA", "tab_name": "每日"},
            {"table_id": "tblB", "tab_name": "周例会"},
            {"table_id": "tblC", "tab_name": "月报"},
        ]

    async def fetch(_session: object, table_id: str) -> dict[str, object]:
        if table_id == "tblC":
            raise hazard_error(
                502, "飞书多维表格读取失败", "ENVIRONMENT_HAZARD_UPSTREAM"
            )
        if table_id == "tblA":
            return {"columns": "bad", "rows": "bad"}
        return {
            "columns": ["隐患内容"],
            "rows": [{"values": {"隐患内容": "孔洞", "file_token": "tok"}}],
        }

    existing = SimpleNamespace(
        table_id="tblB",
        tab_name="旧",
        columns=[],
        rows=[],
        synced_at=datetime(2026, 12, 1, tzinfo=UTC),
        is_deleted=False,
    )
    stale = SimpleNamespace(table_id="tblGone", is_deleted=False)

    class _Scalars:
        def __init__(self, row: object) -> None:
            self._row = row

        def first(self) -> object:
            return self._row

        def all(self) -> object:
            return self._row

    class _Result:
        def __init__(self, row: object) -> None:
            self._row = row

        def scalars(self) -> _Scalars:
            return _Scalars(self._row)

    class _Session:
        def __init__(self) -> None:
            self.calls = 0
            self.added: list[object] = []
            self.committed = False

        async def execute(self, *_args: object, **_kwargs: object) -> _Result:
            self.calls += 1
            if self.calls == 1:
                return _Result(None)
            if self.calls == 2:
                return _Result(existing)
            return _Result([stale, existing])

        def add(self, row: object) -> None:
            self.added.append(row)

        async def commit(self) -> None:
            self.committed = True

    monkeypatch.setattr(hazard_ledger, "_require_binding", binding)
    monkeypatch.setattr(hazard_ledger, "fetch_records", fetch)
    session = _Session()
    result = await hazard_ledger.sync_ledger(session)  # type: ignore[arg-type]
    assert session.committed is True
    assert result["synced_tables"] == 2
    assert result["failed"] == ["月报"]
    assert "未更新：月报" in str(result["message"])
    created = session.added[0]
    assert created.columns == []
    assert created.rows == []
    assert existing.tab_name == "周例会"
    assert existing.columns == ["隐患内容"]
    assert "tok" not in str(existing.rows)
    assert stale.is_deleted is True

    with pytest.raises(AppException) as caught:
        await hazard_ledger.list_records(session, "tblMissing")  # type: ignore[arg-type]
    assert caught.value.status_code == 422


@pytest.mark.asyncio
async def test_scheduled_snapshot_swallows_binding_and_rolls_back_other_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core import database
    from app.modules.environment import hazard_ledger

    class _Session:
        def __init__(self) -> None:
            self.rolled_back = False

        async def rollback(self) -> None:
            self.rolled_back = True

    session = _Session()

    class _Factory:
        async def __aenter__(self) -> _Session:
            return session

        async def __aexit__(self, *_args: object) -> bool:
            return False

    monkeypatch.setattr(database, "async_session_factory", lambda: _Factory())

    async def ok(_session: object) -> dict[str, object]:
        return {"synced_tables": 1}

    async def unbound(_session: object) -> dict[str, object]:
        raise hazard_error(422, "尚未绑定", "ENVIRONMENT_HAZARD_UNBOUND")

    async def broken(_session: object) -> dict[str, object]:
        raise RuntimeError("db")

    monkeypatch.setattr(hazard_ledger, "sync_ledger", ok)
    await hazard_ledger.run_hazard_snapshot_sync()
    monkeypatch.setattr(hazard_ledger, "sync_ledger", unbound)
    await hazard_ledger.run_hazard_snapshot_sync()
    monkeypatch.setattr(hazard_ledger, "sync_ledger", broken)
    await hazard_ledger.run_hazard_snapshot_sync()
    assert session.rolled_back is True


def test_describe_fields_skips_blank_unknown_and_non_numeric_types() -> None:
    described = describe_fields(
        [
            "skip",
            {"type": True, "field_name": "开关"},
            {"type": None, "field_name": "空"},
            {"type": "nope", "field_name": "坏类型"},
            {"type": 999, "field_name": "未知"},
            {"type": 1},
            {
                "type": "3",
                "field_name": "整改进度",
                "property": {"options": ["bad", {"name": ""}, {"name": "未整改"}]},
            },
        ]
    )
    assert described == [
        {"name": "整改进度", "kind": "select", "options": ["未整改"]},
    ]
    assert (
        describe_fields([{"type": 3, "field_name": "车间", "property": "x"}])[0][
            "options"
        ]
        == []
    )


def test_record_payload_checks_numbers_dates_choices_and_people() -> None:
    schema: list[object] = [
        "skip",
        {"name": "", "kind": "text"},
        {"name": "编号", "kind": "auto"},
        {"name": "数量", "kind": "number"},
        {"name": "确认", "kind": "check"},
        {"name": "标签", "kind": "multi", "options": ["甲", "乙"]},
        {"name": "日期", "kind": "date"},
        {"name": "备注", "kind": "text"},
        {"name": "责任人", "kind": "person"},
        {"name": "照片", "kind": "attachment"},
    ]
    payload = build_record_fields(
        schema,
        {
            "数量": "2",
            "确认": "是",
            "标签": "甲,乙",
            "日期": "2026-12-18",
            "备注": "已看过",
        },
        {"责任人": ["", "not-an-id", "ou_person_1", "on_union_1"]},
        {"照片": ["", "boxcnPhoto"]},
    )
    assert payload["数量"] == 2
    assert payload["确认"] is True
    assert payload["标签"] == ["甲", "乙"]
    assert payload["责任人"] == [{"id": "ou_person_1"}, {"id": "on_union_1"}]
    assert payload["照片"] == [{"file_token": "boxcnPhoto"}]
    unchecked = build_record_fields(schema, {"确认": "否"}, {}, {})
    assert unchecked == {"确认": False}
    with pytest.raises(AppException) as bad_date:
        build_record_fields(schema, {"日期": "昨天"}, {}, {})
    assert bad_date.value.status_code == 422
    with pytest.raises(AppException) as bad_number:
        build_record_fields(schema, {"数量": "两"}, {}, {})
    assert bad_number.value.status_code == 422
    with pytest.raises(AppException) as bad_multi:
        build_record_fields(schema, {"标签": "丙"}, {}, {})
    assert bad_multi.value.status_code == 422
    with pytest.raises(AppException) as empty:
        build_record_fields(schema, {"标签": " , "}, {"责任人": ["x"]}, {"照片": [""]})
    assert empty.value.detail_msg["error_code"] == "ENVIRONMENT_HAZARD_RECORD"


def test_people_payload_keeps_named_open_ids() -> None:
    from app.modules.environment.hazard_ledger import _people_from_payload

    assert _people_from_payload({"code": 1}) == []
    assert _people_from_payload("nope") == []
    assert _people_from_payload({"code": 0, "data": {"users": "x"}}) == []
    people = _people_from_payload(
        {
            "code": 0,
            "data": {
                "items": [
                    "skip",
                    {"open_id": "", "name": "无名"},
                    {"open_id": "ou_person_1", "name": "施阳"},
                ]
            },
        }
    )
    assert people == [{"feishu_open_id": "ou_person_1", "display_name": "施阳"}]


class _JsonResponse:
    def __init__(self, payload: object, *, broken: bool = False) -> None:
        self._payload = payload
        self._broken = broken

    def json(self) -> object:
        if self._broken:
            raise ValueError("not json")
        return self._payload


class _Http:
    def __init__(self, response: _JsonResponse) -> None:
        self.response = response
        self.calls: list[str] = []

    async def get(
        self, url: str, params: object = None, headers: object = None
    ) -> _JsonResponse:
        del params, headers
        self.calls.append(url)
        return self.response

    async def post(
        self,
        url: str,
        headers: object = None,
        data: object = None,
        files: object = None,
    ) -> _JsonResponse:
        del headers, data, files
        self.calls.append(url)
        return self.response


class _HttpContext:
    def __init__(self, http: _Http) -> None:
        self._http = http

    async def __aenter__(self) -> _Http:
        return self._http

    async def __aexit__(self, *_args: object) -> bool:
        return False


def _patch_feishu_http(monkeypatch: pytest.MonkeyPatch, http: _Http) -> None:
    monkeypatch.setattr(
        "app.platform.integrations.feishu.auth.open_feishu_client",
        lambda timeout=20: _HttpContext(http),
    )

    async def token(*_args: object, **_kwargs: object) -> str:
        return "tenant-token"

    monkeypatch.setattr(
        "app.platform.integrations.feishu.auth.FeishuAuth.get_tenant_access_token",
        token,
    )


@pytest.mark.asyncio
async def test_search_people_falls_back_to_names_already_on_the_ledger(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.environment import hazard_ledger

    hazard_ledger._people_cache.clear()

    async def credentials(_session: object) -> tuple[str, str]:
        return "cli_app", "secret"

    async def on_ledger(_session: object) -> list[dict[str, str]]:
        return [
            {"feishu_open_id": "ou_person_1", "display_name": "施阳"},
            {"feishu_open_id": "ou_person_2", "display_name": "李杪澄"},
        ]

    monkeypatch.setattr(hazard_ledger, "_credentials", credentials)
    monkeypatch.setattr(hazard_ledger, "_people_on_ledger", on_ledger)
    denied = _Http(_JsonResponse({"code": 99991672}))
    _patch_feishu_http(monkeypatch, denied)
    matched = await hazard_ledger.search_people(None, "施")  # type: ignore[arg-type]
    assert matched == [{"feishu_open_id": "ou_person_1", "display_name": "施阳"}]
    assert "search/v1/user" in denied.calls[0]

    found = _Http(
        _JsonResponse(
            {"code": 0, "data": {"users": [{"open_id": "ou_live", "name": "张翔"}]}}
        )
    )
    _patch_feishu_http(monkeypatch, found)
    hazard_ledger._people_cache.clear()
    live = await hazard_ledger.search_people(None, "")  # type: ignore[arg-type]
    assert live[0]["display_name"] == "张翔"
    assert "find_by_department" in found.calls[0]

    broken = _Http(_JsonResponse(None, broken=True))
    _patch_feishu_http(monkeypatch, broken)
    with pytest.raises(AppException) as caught:
        await hazard_ledger.search_people(None, "施")  # type: ignore[arg-type]
    assert caught.value.status_code == 502

    class _Users:
        async def execute(self, *_args: object, **_kwargs: object) -> object:
            return SimpleNamespace(all=lambda: [("李楠", "ou_li")])

    kept = await hazard_ledger.search_people(_Users(), "李")  # type: ignore[arg-type]
    assert kept == [{"feishu_open_id": "ou_li", "display_name": "李楠"}]


@pytest.mark.asyncio
async def test_people_on_the_ledger_are_read_from_saved_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.environment import hazard_ledger

    async def binding(_session: object) -> tuple[object, list[dict[str, str]]]:
        return SimpleNamespace(app_token="app"), [
            {"table_id": "tblDaily", "tab_name": "每日"}
        ]

    async def credentials(_session: object) -> tuple[str, str]:
        return "cli_app", "secret"

    class Client:
        def __init__(self) -> None:
            self._pages = [
                {
                    "items": [
                        "skip",
                        {"fields": "nope"},
                        {
                            "fields": {
                                "备注": "文字",
                                "责任人": [
                                    "skip",
                                    {"name": "缺标识"},
                                    {"id": "ou_b", "name": "李杪澄"},
                                    {"id": "ou_a", "name": "施阳"},
                                ],
                            }
                        },
                    ],
                    "has_more": True,
                    "page_token": "next",
                },
                {"items": [], "has_more": False, "page_token": None},
            ]

        async def search_records_page(
            self, *_args: object, **_kwargs: object
        ) -> dict[str, object]:
            return self._pages.pop(0)

    monkeypatch.setattr(hazard_ledger, "_require_binding", binding)
    monkeypatch.setattr(hazard_ledger, "_credentials", credentials)
    monkeypatch.setattr(hazard_ledger, "_client", lambda *_args, **_kwargs: Client())
    people = await hazard_ledger._people_on_ledger(None)  # type: ignore[arg-type]
    assert [item["display_name"] for item in people] == ["施阳", "李杪澄"]


@pytest.mark.asyncio
async def test_form_fields_reads_only_a_saved_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.environment import hazard_ledger

    async def binding(_session: object) -> tuple[object, list[dict[str, str]]]:
        return SimpleNamespace(app_token="app"), [
            {"table_id": "tblDaily", "tab_name": "每日"}
        ]

    async def credentials(_session: object) -> tuple[str, str]:
        return "cli_app", "secret"

    class Client:
        async def list_fields(self, table_id: str) -> object:
            assert table_id == "tblDaily"
            return None

    monkeypatch.setattr(hazard_ledger, "_require_binding", binding)
    monkeypatch.setattr(hazard_ledger, "_credentials", credentials)
    monkeypatch.setattr(hazard_ledger, "_client", lambda *_args, **_kwargs: Client())
    empty = await hazard_ledger.form_fields(None, "tblDaily")  # type: ignore[arg-type]
    assert empty == {"fields": []}
    with pytest.raises(AppException) as caught:
        await hazard_ledger.form_fields(None, "tblMissing")  # type: ignore[arg-type]
    assert caught.value.detail_msg["error_code"] == "ENVIRONMENT_HAZARD_TABLE"


def test_photo_bytes_must_be_a_small_image(monkeypatch: pytest.MonkeyPatch) -> None:
    import base64

    from app.modules.environment import hazard_ledger

    jpeg = base64.b64encode(b"\xff\xd8\xff\x00").decode()
    name, content = hazard_ledger._decode_upload("a/b\\c.jpg", jpeg)
    assert "/" not in name and "\\" not in name
    assert content.startswith(b"\xff\xd8\xff")
    with pytest.raises(AppException):
        hazard_ledger._decode_upload("a.jpg", "!!!!")
    with pytest.raises(AppException):
        hazard_ledger._decode_upload("a.jpg", base64.b64encode(b"").decode())
    monkeypatch.setattr(hazard_ledger, "_MAX_UPLOAD_BYTES", 3)
    with pytest.raises(AppException):
        hazard_ledger._decode_upload("a.jpg", jpeg)
    monkeypatch.setattr(hazard_ledger, "_MAX_UPLOAD_BYTES", 2 * 1024 * 1024)
    with pytest.raises(AppException):
        hazard_ledger._decode_upload(
            "a.jpg", base64.b64encode(b"not-an-image").decode()
        )


@pytest.mark.asyncio
async def test_photo_upload_returns_the_file_token_or_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.environment import hazard_ledger

    ok = _Http(_JsonResponse({"code": 0, "data": {"file_token": "boxcnPhoto"}}))
    _patch_feishu_http(monkeypatch, ok)
    token = await hazard_ledger._upload_photo(
        "cli_app", "secret", "app", "a.jpg", b"\xff\xd8\xff\x00"
    )
    assert token == "boxcnPhoto"
    assert ok.calls[0].endswith("/upload_all")

    for response in (
        _JsonResponse(None, broken=True),
        _JsonResponse({"code": 1}),
        _JsonResponse({"code": 0, "data": {}}),
        _JsonResponse({"code": 0, "data": "nope"}),
    ):
        _patch_feishu_http(monkeypatch, _Http(response))
        with pytest.raises(AppException) as caught:
            await hazard_ledger._upload_photo(
                "cli_app", "secret", "app", "a.jpg", b"\xff\xd8\xff\x00"
            )
        assert caught.value.status_code == 502


class _SnapshotResult:
    def __init__(self, row: object) -> None:
        self._row = row

    def scalars(self) -> _SnapshotResult:
        return self

    def first(self) -> object:
        return self._row


class _SnapshotSession:
    def __init__(self, row: object) -> None:
        self.row = row
        self.added: list[object] = []
        self.committed = False

    async def execute(self, *_args: object, **_kwargs: object) -> _SnapshotResult:
        return _SnapshotResult(self.row)

    def add(self, item: object) -> None:
        self.added.append(item)

    async def commit(self) -> None:
        self.committed = True


@pytest.mark.asyncio
async def test_snapshot_inserts_a_missing_copy_then_updates_it() -> None:
    from app.modules.environment import hazard_ledger

    fresh = _SnapshotSession(None)
    await hazard_ledger._save_snapshot(
        fresh,  # type: ignore[arg-type]
        table_id="tblDaily",
        tab_name="每日",
        payload={"columns": ["隐患内容"], "rows": [{"record_id": "rec1"}]},
    )
    assert fresh.committed is True
    assert len(fresh.added) == 1
    stored = SimpleNamespace(tab_name="", columns=[], rows=[], synced_at=None)
    updated = _SnapshotSession(stored)
    await hazard_ledger._save_snapshot(
        updated,  # type: ignore[arg-type]
        table_id="tblDaily",
        tab_name="每日",
        payload={"columns": "bad", "rows": "bad"},
    )
    assert stored.tab_name == "每日"
    assert stored.columns == []
    assert stored.rows == []
    assert updated.committed is True


@pytest.mark.asyncio
async def test_create_record_writes_the_table_and_refreshes_the_copy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import base64

    from app.modules.environment import hazard_ledger

    async def binding(_session: object) -> tuple[object, list[dict[str, str]]]:
        return SimpleNamespace(app_token="app"), [
            {"table_id": "tblDaily", "tab_name": "每日"}
        ]

    async def credentials(_session: object) -> tuple[str, str]:
        return "cli_app", "secret"

    class Client:
        def __init__(self) -> None:
            self.fields: object = [
                {"field_name": "隐患内容", "type": 1},
                {"field_name": "责任人", "type": 11},
                {"field_name": "整改前照片", "type": 17},
            ]
            self.fail: Exception | None = None
            self.created: dict[str, object] | str = {
                "record_id": "rec1",
                "fields": {"编号": "HZ-1"},
            }
            self.user_id_type = ""

        async def list_fields(self, _table_id: str) -> object:
            return self.fields

        async def create_record(
            self, _table_id: str, _payload: object, user_id_type: str = "open_id"
        ) -> object:
            self.user_id_type = user_id_type
            if self.fail is not None:
                raise self.fail
            return self.created

    client = Client()
    saved: list[str] = []

    async def upload(*_args: object, **_kwargs: object) -> str:
        return "boxcnPhoto"

    async def refreshed(_session: object, _table_id: str) -> dict[str, object]:
        return {"columns": ["编号"], "rows": []}

    async def save(_session: object, **kwargs: object) -> None:
        saved.append(str(kwargs["table_id"]))

    monkeypatch.setattr(hazard_ledger, "_require_binding", binding)
    monkeypatch.setattr(hazard_ledger, "_credentials", credentials)
    monkeypatch.setattr(hazard_ledger, "_client", lambda *_args, **_kwargs: client)
    monkeypatch.setattr(hazard_ledger, "_upload_photo", upload)
    monkeypatch.setattr(hazard_ledger, "fetch_records", refreshed)
    monkeypatch.setattr(hazard_ledger, "_save_snapshot", save)
    jpeg = base64.b64encode(b"\xff\xd8\xff\x00").decode()
    created = await hazard_ledger.create_record(
        None,  # type: ignore[arg-type]
        table_id="tblDaily",
        values={"隐患内容": "孔洞未封堵"},
        people={"责任人": ["ou_person_1"]},
        files={"整改前照片": [{"name": "a.jpg", "content_base64": jpeg}]},
    )
    assert created == {"record_id": "rec1", "number": "HZ-1"}
    assert saved == ["tblDaily"]
    assert client.user_id_type == "open_id"

    client.created = {"record_id": "rec2", "fields": {"编号": ""}}
    union = await hazard_ledger.create_record(
        None,  # type: ignore[arg-type]
        table_id=" tblDaily ",
        values={"隐患内容": "再记一条"},
        people={"责任人": ["on_union_1"]},
        files={},
    )
    assert union["number"] == ""
    assert client.user_id_type == "union_id"

    client.fields = None
    with pytest.raises(AppException):
        await hazard_ledger.create_record(
            None,  # type: ignore[arg-type]
            table_id="tblDaily",
            values={},
            people={},
            files={},
        )
    client.fields = [{"field_name": "隐患内容", "type": 1}]
    client.fail = RuntimeError("upstream")
    with pytest.raises(AppException) as upstream:
        await hazard_ledger.create_record(
            None,  # type: ignore[arg-type]
            table_id="tblDaily",
            values={"隐患内容": "孔洞"},
            people={},
            files={},
        )
    assert upstream.value.status_code == 502
    client.fail = hazard_error(422, "表不存在", "ENVIRONMENT_HAZARD_TABLE")
    with pytest.raises(AppException) as rejected:
        await hazard_ledger.create_record(
            None,  # type: ignore[arg-type]
            table_id="tblDaily",
            values={"隐患内容": "孔洞"},
            people={},
            files={},
        )
    assert rejected.value.detail_msg["error_code"] == "ENVIRONMENT_HAZARD_TABLE"

    async def refresh_fails(_session: object, _table_id: str) -> dict[str, object]:
        raise hazard_error(502, "飞书多维表格读取失败", "ENVIRONMENT_HAZARD_UPSTREAM")

    client.fail = None
    client.created = "not-a-record"
    monkeypatch.setattr(hazard_ledger, "fetch_records", refresh_fails)
    bare = await hazard_ledger.create_record(
        None,  # type: ignore[arg-type]
        table_id="tblDaily",
        values={"隐患内容": "孔洞"},
        people={},
        files={},
    )
    assert bare == {"record_id": "", "number": ""}
    with pytest.raises(AppException) as missing:
        await hazard_ledger.create_record(
            None,  # type: ignore[arg-type]
            table_id="tblOther",
            values={"隐患内容": "孔洞"},
            people={},
            files={},
        )
    assert missing.value.detail_msg["error_code"] == "ENVIRONMENT_HAZARD_TABLE"


@pytest.mark.asyncio
async def test_create_routes_return_fields_people_and_the_new_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fields(_db: object, table_id: str) -> dict[str, object]:
        assert table_id == "tblDaily"
        return {"fields": [{"name": "隐患内容", "kind": "text", "options": []}]}

    async def people(_db: object, keyword: str) -> list[dict[str, str]]:
        assert keyword == "施"
        return [{"feishu_open_id": "ou_person_1", "display_name": "施阳"}]

    async def created(_db: object, **kwargs: object) -> dict[str, str]:
        files = kwargs["files"]
        assert isinstance(files, dict)
        assert files["整改前照片"][0]["name"] == "a.jpg"
        return {"record_id": "rec1", "number": "HZ-1"}

    monkeypatch.setattr("app.modules.environment.hazard_api.form_fields", fields)
    monkeypatch.setattr("app.modules.environment.hazard_api.search_people", people)
    monkeypatch.setattr("app.modules.environment.hazard_api.create_record", created)

    async def database() -> AsyncIterator[None]:
        yield None

    from app.core.database import get_db

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=uuid4(), role="admin", name="管理员"
    )
    app.dependency_overrides[get_db] = database
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Dazah-Page-Key": "environment:hazards"},
        ) as client:
            field_response = await client.get(
                "/api/v1/environment/hazards/fields", params={"table_id": "tblDaily"}
            )
            people_response = await client.get(
                "/api/v1/environment/hazards/people", params={"keyword": "施"}
            )
            create_response = await client.post(
                "/api/v1/environment/hazards/records",
                json={
                    "table_id": "tblDaily",
                    "values": {"隐患内容": "孔洞未封堵"},
                    "people": {"责任人": ["ou_person_1"]},
                    "files": {
                        "整改前照片": [{"name": "a.jpg", "content_base64": "abc"}]
                    },
                },
            )
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)

    assert field_response.status_code == 200, field_response.text
    assert people_response.json()["data"][0]["display_name"] == "施阳"
    assert create_response.json()["data"]["number"] == "HZ-1"
