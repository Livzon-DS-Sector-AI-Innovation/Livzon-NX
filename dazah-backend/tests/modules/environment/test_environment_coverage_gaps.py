"""Cover the environment paths the branch coverage gate still misses."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.core.exceptions import AppException
from app.modules.environment.hazard_ledger import (
    _call,
    _credentials,
    _download_fallback,
    _download_file,
    config_payload,
    display_cell,
    normalize_tabs,
    parse_ledger_url,
    present_cell,
)
from app.modules.environment.monitoring_analysis import (
    ChartSample,
    RuleHit,
    explain_chart_findings,
    explain_hit,
    notify_hits,
    scan_chart_findings,
)
from app.modules.environment.monitoring_schemas import (
    FactorColumnOut,
    MonitoringReadingsOut,
    MonitoringStationOut,
    ReadingRowOut,
    ReadingValueOut,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")


class _Result:
    def __init__(
        self, rows: list[object] | None = None, one: object | None = None
    ) -> None:
        self._rows = list(rows or [])
        self._one = one

    def scalars(self) -> _Result:
        return self

    def first(self) -> object | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[object]:
        return list(self._rows)

    def __iter__(self) -> Any:
        return iter(self._rows)

    def scalar_one_or_none(self) -> object | None:
        return self._one


class _Queue:
    def __init__(self, results: list[_Result]) -> None:
        self._results = list(results)
        self.added: list[object] = []

    async def execute(self, *_args: object, **_kwargs: object) -> _Result:
        if not self._results:
            raise AssertionError("unexpected query")
        return self._results.pop(0)

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def commit(self) -> None:
        return None

    async def flush(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


class _Mem:
    """One settings row, created on the first insert."""

    def __init__(self, row: object | None = None) -> None:
        self.row = row

    async def execute(self, *_args: object, **_kwargs: object) -> _Result:
        rows = [] if self.row is None else [self.row]
        return _Result(rows=rows, one=self.row)

    def add(self, obj: object) -> None:
        self.row = obj

    async def commit(self) -> None:
        return None

    async def flush(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


class _Stream:
    def __init__(self, status: int, body: bytes) -> None:
        self.status_code = status
        self._body = body

    async def __aenter__(self) -> _Stream:
        return self

    async def __aexit__(self, *_args: object) -> bool:
        return False

    async def aiter_bytes(self) -> AsyncIterator[bytes]:
        yield self._body


class _Http:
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


def _station() -> MonitoringStationOut:
    return MonitoringStationOut(
        mn="MN1",
        name="锅炉",
        pollute_type="2",
        pollute_type_name="废气",
        oper_state=1,
        oper_state_name="正常",
        is_online=True,
    )


def _readings(
    granularity: str, stamps: list[tuple[str, float]]
) -> MonitoringReadingsOut:
    return MonitoringReadingsOut(
        mn="MN1",
        station_name="锅炉",
        is_online=True,
        granularity=granularity,  # type: ignore[arg-type]
        columns=[FactorColumnOut(code="a21002", name="氮氧化物", unit="mg/m3")],
        rows=[
            ReadingRowOut(
                data_time=stamp,
                values={
                    "a21002": ReadingValueOut(value=value, flag="N", flag_label="正常")
                },
            )
            for stamp, value in stamps
        ],
    )


class _Service:
    def __init__(
        self,
        stations: list[MonitoringStationOut] | None = None,
        fail_list: Exception | None = None,
        fail_read: Exception | None = None,
    ) -> None:
        self._stations = list(stations or [])
        self._fail_list = fail_list
        self._fail_read = fail_read

    async def list_stations(self) -> list[MonitoringStationOut]:
        if self._fail_list is not None:
            raise self._fail_list
        return self._stations

    async def readings(self, **kwargs: object) -> MonitoringReadingsOut:
        if self._fail_read is not None:
            raise self._fail_read
        granularity = str(kwargs["granularity"])
        return _readings(granularity, [("2026-07-08 00:00:00", 1.0)])


def test_hazard_cells_cover_the_remaining_shapes() -> None:
    token, table_id, is_wiki = parse_ledger_url(
        "https://example.feishu.cn/wiki/wikcnNode?table=tblW"
    )
    assert is_wiki is True and token == "wikcnNode" and table_id == "tblW"
    with pytest.raises(AppException):
        normalize_tabs("  ", [{"table_id": "tbl", "tab_name": "每日"}])
    with pytest.raises(AppException):
        normalize_tabs("app", [{"table_id": "tbl", "tab_name": ""}])
    photos = present_cell(
        [
            {"file_token": "", "name": "空"},
            {"file_token": "tok", "name": "a.jpg"},
        ]
    )
    assert photos == [{"name": "a.jpg", "index": "0"}]
    people = present_cell(
        [
            {"id": "ou_1", "name": "", "en_name": "x"},
            {"id": "ou_2", "name": "施阳", "en_name": "shi"},
        ]
    )
    assert people == [{"name": "施阳", "avatar_url": ""}]
    assert display_cell(True) == "是"
    assert display_cell(False) == "否"
    assert display_cell(3.0) == "3"
    assert display_cell(1.5) == "1.5"
    assert display_cell("2026-07-08T00:00:00+08:00") == "2026-07-08"
    assert display_cell("plain") == "plain"
    assert display_cell([{"name": "车间"}]) == "车间"
    assert display_cell({"ignored": 1}) == ""
    payload = config_payload(
        SimpleNamespace(
            app_token="app",
            tables=[
                "bad",
                {"table_id": "tbl", "tab_name": ""},
                {"table_id": "tblDaily", "tab_name": "每日"},
            ],
            last_tested_at=datetime(2026, 7, 8, tzinfo=UTC),
            last_test_status="success",
            last_test_error="",
        )
    )
    assert payload["tables"] == [{"table_id": "tblDaily", "tab_name": "每日"}]
    assert config_payload(None)["last_tested_at"] is None


@pytest.mark.asyncio
async def test_hazard_call_and_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    async def ok() -> str:
        return "ok"

    assert await _call(ok()) == "ok"

    async def client_error() -> None:
        raise AppException(status_code=422, message="链接不对")

    with pytest.raises(AppException) as rejected:
        await _call(client_error())
    assert rejected.value.status_code == 422

    async def upstream() -> None:
        raise AppException(status_code=500, message="secret-body")

    with pytest.raises(AppException) as wrapped:
        await _call(upstream())
    assert wrapped.value.status_code == 502
    assert "secret-body" not in wrapped.value.message

    async def boom() -> None:
        raise RuntimeError("secret-body")

    with pytest.raises(AppException) as generic:
        await _call(boom())
    assert generic.value.status_code == 502

    async def missing(_session: object) -> None:
        return None

    monkeypatch.setattr(
        "app.modules.safety.public_api.shared_feishu_credentials", missing
    )
    with pytest.raises(AppException) as unbound:
        await _credentials(None)  # type: ignore[arg-type]
    assert unbound.value.status_code == 422

    async def present(_session: object) -> tuple[str, str]:
        return "cli", "secret"

    monkeypatch.setattr(
        "app.modules.safety.public_api.shared_feishu_credentials", present
    )
    assert await _credentials(None) == ("cli", "secret")  # type: ignore[arg-type]


def _binding() -> SimpleNamespace:
    return SimpleNamespace(
        app_token="app",
        tables=[{"table_id": "tblDaily", "tab_name": "每日"}],
        last_tested_at=None,
        last_test_status="",
        last_test_error="",
    )


@pytest.mark.asyncio
async def test_hazard_save_resolve_and_records(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.environment import hazard_ledger
    from app.modules.environment.models import HazardLedgerConfig

    async def credentials(_session: object) -> tuple[str, str]:
        return "cli", "secret"

    class _Tables:
        async def list_tables(self) -> list[object]:
            return [
                {"table_id": "tblDaily", "name": "每日"},
                {"name": "缺编号"},
                "bad",
            ]

        async def list_fields(self, table_id: str) -> list[object]:
            assert table_id == "tblDaily"
            return [
                {"field_name": "隐患内容"},
                {"name": "车间"},
                {"field_name": "隐患内容"},
                {"field_name": ""},
                "bad",
            ]

        def search_records_page(self, *_args: object, **_kwargs: object) -> object:
            raise AssertionError("resolve does not search")

    monkeypatch.setattr(hazard_ledger, "_credentials", credentials)
    monkeypatch.setattr(hazard_ledger, "_client", lambda *_a, **_k: _Tables())
    resolved = await hazard_ledger.resolve_ledger_url(
        None,  # type: ignore[arg-type]
        "https://example.feishu.cn/base/appToken?table=tblDaily",
    )
    assert resolved["app_token"] == "appToken"
    assert resolved["tables"] == [{"table_id": "tblDaily", "table_name": "每日"}]

    async def wiki(**_kwargs: object) -> str:
        return "fromWiki"

    monkeypatch.setattr(hazard_ledger, "resolve_wiki_bitable_app_token", wiki)
    wiki_resolved = await hazard_ledger.resolve_ledger_url(
        None,  # type: ignore[arg-type]
        "https://example.feishu.cn/wiki/wikcnNode",
    )
    assert wiki_resolved["app_token"] == "fromWiki"

    created = _Queue([_Result(rows=[])])
    saved = await hazard_ledger.save_config(
        created,  # type: ignore[arg-type]
        app_token=" app ",
        tables=[{"table_id": "tblDaily", "tab_name": "每日"}],
    )
    assert isinstance(created.added[0], HazardLedgerConfig)
    assert saved["app_token"] == "app"
    existing = _binding()
    updated = await hazard_ledger.save_config(
        _Queue([_Result(rows=[existing])]),  # type: ignore[arg-type]
        app_token="app2",
        tables=[{"table_id": "tblWeekly", "tab_name": "周例会"}],
    )
    assert updated["app_token"] == "app2"
    assert existing.tables[0]["tab_name"] == "周例会"

    empty = _Queue([_Result(rows=[])])
    with pytest.raises(AppException) as unbound:
        await hazard_ledger.test_config(empty)  # type: ignore[arg-type]
    assert unbound.value.detail_msg["error_code"] == "ENVIRONMENT_HAZARD_UNBOUND"

    class _Fields:
        def __init__(self, broken: bool) -> None:
            self._broken = broken

        async def list_fields(self, _table_id: str) -> object:
            if self._broken:
                raise RuntimeError("upstream")
            return [{"field_name": "隐患内容"}]

    model = _binding()
    monkeypatch.setattr(hazard_ledger, "_client", lambda *_a, **_k: _Fields(False))
    ok = await hazard_ledger.test_config(
        _Queue([_Result(rows=[model])])  # type: ignore[arg-type]
    )
    assert ok["success"] is True
    monkeypatch.setattr(hazard_ledger, "_client", lambda *_a, **_k: _Fields(True))
    failed = await hazard_ledger.test_config(
        _Queue([_Result(rows=[model])])  # type: ignore[arg-type]
    )
    assert failed["success"] is False
    assert "secret" not in str(failed["message"])

    class _Pages:
        async def list_fields(self, _table_id: str) -> list[object]:
            return [
                {"field_name": "隐患内容"},
                {"name": "责任人"},
                {"name": "整改前照片"},
            ]

        async def search_records_page(self, *_args: object, **kwargs: object) -> dict:
            if kwargs.get("page_token") == "next":
                return {
                    "items": [{"record_id": "rec2"}],
                    "has_more": False,
                    "page_token": "",
                }
            return {
                "items": [
                    {
                        "record_id": "rec1",
                        "fields": {
                            "隐患内容": "孔洞",
                            "责任人": [
                                {"id": "ou_1", "name": "施阳", "en_name": "shi"}
                            ],
                            "整改前照片": [
                                {"file_token": "", "name": "空"},
                                {
                                    "file_token": "tok",
                                    "name": "a.jpg",
                                    "url": "https://secret.example/a",
                                },
                            ],
                        },
                    }
                ],
                "has_more": True,
                "page_token": "next",
            }

    async def avatars(_session: object, names: set[str]) -> dict[str, str]:
        assert "施阳" in names
        return {"施阳": "https://cdn.example/a.png"}

    monkeypatch.setattr(hazard_ledger, "_client", lambda *_a, **_k: _Pages())
    monkeypatch.setattr(
        "app.modules.hr.public_api.get_cached_feishu_avatars_by_name", avatars
    )
    listed = await hazard_ledger.fetch_records(
        _Queue([_Result(rows=[model])]),  # type: ignore[arg-type]
        "tblDaily",
    )
    assert listed["columns"] == ["隐患内容", "责任人", "整改前照片"]
    first = listed["rows"][0]["values"]
    assert first["责任人"][0]["avatar_url"] == "https://cdn.example/a.png"
    assert "content_url" in first["整改前照片"][0]
    assert "tok" not in str(listed)
    tabs = await hazard_ledger.list_tabs(
        _Queue([_Result(rows=[model])])  # type: ignore[arg-type]
    )
    assert tabs[0]["tab_name"] == "每日"

    async def avatar_down(_session: object, _names: set[str]) -> dict[str, str]:
        raise RuntimeError("directory down")

    monkeypatch.setattr(
        "app.modules.hr.public_api.get_cached_feishu_avatars_by_name", avatar_down
    )
    still = await hazard_ledger.fetch_records(
        _Queue([_Result(rows=[model])]),  # type: ignore[arg-type]
        " tblDaily ",
    )
    assert still["rows"][0]["values"]["责任人"][0]["avatar_url"] == ""


@pytest.mark.asyncio
async def test_hazard_attachment_download(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.environment import hazard_ledger

    model = _binding()

    async def credentials(_session: object) -> tuple[str, str]:
        return "cli", "secret"

    class _Record:
        async def get_record(self, table_id: str, record_id: str) -> dict[str, object]:
            assert table_id == "tblDaily" and record_id == "rec1"
            return {
                "fields": {
                    "整改前照片": [{"file_token": "tok", "name": "a.jpg"}],
                }
            }

    async def body(*_args: object, **_kwargs: object) -> bytes:
        return b"\xff\xd8\xffbody"

    monkeypatch.setattr(hazard_ledger, "_credentials", credentials)
    monkeypatch.setattr(hazard_ledger, "_client", lambda *_a, **_k: _Record())
    monkeypatch.setattr(hazard_ledger, "_download_file", body)
    content, media, headers = await hazard_ledger.read_attachment(
        _Queue([_Result(rows=[model])]),  # type: ignore[arg-type]
        table_id="tblDaily",
        record_id="rec1",
        field="整改前照片",
        index=0,
        thumbnail=False,
    )
    assert content.startswith(b"\xff\xd8\xff")
    assert media == "image/jpeg"
    assert headers["Content-Disposition"] == "inline"

    monkeypatch.setattr(hazard_ledger, "shrink_image", lambda _content: b"\xff\xd8\xff")
    thumb, thumb_type, thumb_headers = await hazard_ledger.read_attachment(
        _Queue([_Result(rows=[model])]),  # type: ignore[arg-type]
        table_id="tblDaily",
        record_id="rec1",
        field="整改前照片",
        index=0,
        thumbnail=True,
    )
    assert thumb == b"\xff\xd8\xff"
    assert thumb_type == "image/jpeg"
    assert thumb_headers["Cache-Control"] == "private, max-age=300"

    async def token(_app_id: str, _secret: str) -> str:
        return "tenant"

    @asynccontextmanager
    async def opener(**_kwargs: object) -> AsyncIterator[_Http]:
        yield http

    monkeypatch.setattr(
        "app.platform.integrations.feishu.auth.FeishuAuth.get_tenant_access_token",
        token,
    )
    monkeypatch.setattr(
        "app.platform.integrations.feishu.auth.open_feishu_client", opener
    )
    http = _Http([(200, b"\xff\xd8\xffok")])
    assert await _download_file("cli", "secret", "tok", {}) == b"\xff\xd8\xffok"

    exchange = (
        "https://open.feishu.cn/open-apis/drive/v1/medias/"
        "batch_get_tmp_download_url?file_tokens=tok"
    )
    payload = (
        b'{"data":{"tmp_download_urls":[1,{"tmp_download_url":1},'
        b'{"tmp_download_url":"https://cdn.example/a"}]}}'
    )
    http = _Http([(403, b""), (200, payload), (200, b"\xff\xd8\xff")])
    fetched = await _download_file(
        "cli", "secret", "tok", {"tmp_url": exchange, "url": "https://evil.example"}
    )
    assert fetched == b"\xff\xd8\xff"
    assert "evil.example" not in str(http.calls)

    http = _Http([(500, b"no")])
    with pytest.raises(AppException):
        await _download_file("cli", "secret", "tok", {})
    monkeypatch.setattr(hazard_ledger, "_MAX_ATTACHMENT_BYTES", 3)
    http = _Http([(200, b"12345")])
    with pytest.raises(AppException) as huge:
        await _download_file("cli", "secret", "tok", {})
    assert huge.value.status_code == 413

    with pytest.raises(AppException):
        await _download_fallback(
            _Http([(404, b"")]),  # type: ignore[arg-type]
            {},
            {"tmp_url": exchange},
        )
    with pytest.raises(AppException):
        await _download_fallback(
            _Http([(200, b"not-json")]),  # type: ignore[arg-type]
            {},
            {"tmp_url": exchange},
        )
    with pytest.raises(AppException):
        await _download_fallback(
            _Http(
                [
                    (
                        200,
                        b'{"data":{"tmp_download_urls":[{"tmp_download_url":"http://x"}]}}',
                    )
                ]
            ),  # type: ignore[arg-type]
            {},
            {"tmp_url": exchange},
        )
    with pytest.raises(AppException):
        await _download_fallback(
            _Http(
                [
                    (
                        200,
                        b'{"data":{"tmp_download_urls":[{"tmp_download_url":"https://cdn.example/a"}]}}',
                    ),
                    (200, b""),
                ]
            ),  # type: ignore[arg-type]
            {},
            {"tmp_url": exchange},
        )


@pytest.mark.asyncio
async def test_history_pull_and_scheduled_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.environment import monitoring_sync

    original_upstream = monitoring_sync.upstream_service
    saved: list[object] = []
    marked: list[str] = []

    async def save(*_args: object, **_kwargs: object) -> None:
        saved.append(True)

    async def mark(_session: object, message: str) -> None:
        marked.append(message)

    async def service(_session: object | None = None) -> _Service:
        return _Service([_station()])

    monkeypatch.setattr(monitoring_sync, "save_readings", save)
    monkeypatch.setattr(monitoring_sync, "mark_sync_failure", mark)
    monkeypatch.setattr(monitoring_sync, "upstream_service", service)
    summary = await monitoring_sync.pull_configured_history(_Mem())  # type: ignore[arg-type]
    assert "1 个站点" in summary
    assert len(saved) == 3

    async def no_stations(_session: object | None = None) -> _Service:
        return _Service([])

    monkeypatch.setattr(monitoring_sync, "upstream_service", no_stations)
    quiet = await monitoring_sync.pull_configured_history(_Mem())  # type: ignore[arg-type]
    assert "0 个站点" in quiet

    stale = SimpleNamespace(
        pull_status="running",
        pull_heartbeat_at=datetime.now(UTC) - timedelta(hours=1),
        pull_done=1,
        pull_total=3,
        pull_message="旧进度",
        pull_error="",
    )
    viewed = await monitoring_sync.read_history_pull(_Mem(stale))  # type: ignore[arg-type]
    assert viewed["status"] == "error"
    idle = await monitoring_sync.read_history_pull(_Mem())  # type: ignore[arg-type]
    assert idle["status"] == "idle"
    fresh = SimpleNamespace(
        pull_status="running",
        pull_heartbeat_at=datetime.now(UTC),
        pull_done=0,
        pull_total=0,
        pull_message="",
        pull_error="",
    )
    with pytest.raises(AppException) as busy:
        await monitoring_sync.begin_history_pull(_Mem(fresh))  # type: ignore[arg-type]
    assert busy.value.status_code == 409
    started = await monitoring_sync.begin_history_pull(_Mem())  # type: ignore[arg-type]
    assert started["status"] == "running"

    @asynccontextmanager
    async def factory() -> AsyncIterator[_Mem]:
        yield _Mem()

    async def done(_session: object) -> str:
        return "done"

    async def refused(_session: object) -> str:
        raise AppException(status_code=502, message="平台拒绝")

    async def crashed(_session: object) -> str:
        raise RuntimeError("boom")

    monkeypatch.setattr(monitoring_sync, "async_session_factory", factory)
    monkeypatch.setattr(monitoring_sync, "pull_configured_history", done)
    await monitoring_sync.run_history_pull()
    monkeypatch.setattr(monitoring_sync, "pull_configured_history", refused)
    await monitoring_sync.run_history_pull()
    monkeypatch.setattr(monitoring_sync, "pull_configured_history", crashed)
    await monitoring_sync.run_history_pull()

    monkeypatch.setattr(monitoring_sync, "save_readings", save)
    monkeypatch.setattr(monitoring_sync, "mark_sync_failure", mark)
    await monitoring_sync.sync_realtime(None, _Service([_station()]))  # type: ignore[arg-type]
    await monitoring_sync.sync_previous_hour(None, _Service([_station()]))  # type: ignore[arg-type]
    await monitoring_sync.sync_yesterday(None, _Service([_station()]))  # type: ignore[arg-type]
    await monitoring_sync.sync_realtime(
        None,  # type: ignore[arg-type]
        _Service(fail_list=AppException(status_code=502, message="列表失败")),
    )
    await monitoring_sync.sync_realtime(
        None,  # type: ignore[arg-type]
        _Service(fail_list=RuntimeError("down")),
    )
    await monitoring_sync.sync_realtime(
        None,  # type: ignore[arg-type]
        _Service(
            [_station()],
            fail_read=AppException(status_code=502, message="该站失败"),
        ),
    )
    assert "列表失败" in marked
    assert "污染源监控同步失败" in marked
    assert "该站失败" in marked
    counted = await monitoring_sync.backfill_minute_day(
        None,  # type: ignore[arg-type]
        _Service([_station()]),
        mn="MN1",
        day="2026-07-08",
    )
    assert counted == 1

    async def noop(_session: object, _service: object) -> None:
        return None

    monkeypatch.setattr(monitoring_sync, "sync_realtime", noop)
    monkeypatch.setattr(monitoring_sync, "sync_previous_hour", noop)
    monkeypatch.setattr(monitoring_sync, "sync_yesterday", noop)
    monkeypatch.setattr(monitoring_sync, "upstream_service", service)
    await monitoring_sync.run_realtime_sync()
    await monitoring_sync.run_hourly_sync()
    await monitoring_sync.run_daily_sync()

    async def saved_connection(_session: object) -> tuple[str, str, str]:
        return "https://mon.example", "user", "ab"

    async def no_connection(_session: object) -> None:
        return None

    monkeypatch.setattr(monitoring_sync, "upstream_service", original_upstream)
    monkeypatch.setattr(
        "app.modules.environment.settings_service.monitoring_connection",
        saved_connection,
    )
    connected = await monitoring_sync.upstream_service(object())  # type: ignore[arg-type]
    assert connected is not None
    monkeypatch.setattr(
        "app.modules.environment.settings_service.monitoring_connection",
        no_connection,
    )
    fallback = await monitoring_sync.upstream_service(object())  # type: ignore[arg-type]
    assert fallback is not None
    assert await monitoring_sync.upstream_service(None) is not None


@pytest.mark.asyncio
async def test_notification_pass_sends_and_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.modules.environment import monitoring_notify

    settings = SimpleNamespace(anomaly_ratio=1.8, trend_points=3)
    station = SimpleNamespace(id="station-1", mn="MN1", name="锅炉")
    recipients = [
        SimpleNamespace(station_mn="MN1", feishu_open_id="ou_1"),
        SimpleNamespace(station_mn="MN1", feishu_open_id="ou_2"),
    ]
    now = datetime.now(UTC)
    readings = [
        SimpleNamespace(value=None, factor_code="a21002", data_time=now, flag="N"),
        SimpleNamespace(value=1.0, factor_code="a21002", data_time=now, flag="D"),
    ]
    existing = SimpleNamespace(
        station_mn="OTHER",
        factor_code="a21002",
        condition="anomaly",
        notify_day=datetime.now(SHANGHAI).date(),
    )
    session = _Queue(
        [
            _Result(rows=[settings]),
            _Result(rows=[station]),
            _Result(rows=recipients),
            _Result(rows=readings),
            _Result(rows=[existing]),
        ]
    )

    @asynccontextmanager
    async def factory() -> AsyncIterator[_Queue]:
        yield session

    async def credentials(_session: object) -> tuple[str, str]:
        return "cli", "secret"

    async def token(_app_id: str, _secret: str) -> str:
        return "tenant"

    sent: list[str] = []

    async def send(**kwargs: object) -> None:
        sent.append(str(kwargs["receive_id"]))
        if len(sent) > 1:
            raise RuntimeError("down")

    async def no_llm(self: object, *_args: object, **_kwargs: object) -> dict:
        del self
        raise RuntimeError("offline")

    monkeypatch.setattr(monitoring_notify, "async_session_factory", factory)
    monkeypatch.setattr(
        "app.modules.environment.settings_service.feishu_app_credentials", credentials
    )
    monkeypatch.setattr(
        "app.modules.environment.monitoring_notify.FeishuAuth.get_tenant_access_token",
        token,
    )
    monkeypatch.setattr(monitoring_notify, "send_feishu_message", send)
    monkeypatch.setattr("app.core.llm.client.LLMClient.chat_json", no_llm)
    await monitoring_notify.run_monitoring_notifications()
    assert sent == ["ou_1", "ou_2"]
    assert session.added[0].success is False

    async def token_down(_app_id: str, _secret: str) -> str:
        raise RuntimeError("auth")

    monkeypatch.setattr(
        "app.modules.environment.monitoring_notify.FeishuAuth.get_tenant_access_token",
        token_down,
    )

    @asynccontextmanager
    async def empty_factory() -> AsyncIterator[_Queue]:
        yield _Queue([_Result(rows=[])])

    monkeypatch.setattr(monitoring_notify, "async_session_factory", empty_factory)
    await monitoring_notify.run_monitoring_notifications()


@pytest.mark.asyncio
async def test_analysis_explanations_and_chart_breaches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    findings = scan_chart_findings(
        {
            "w21003": [
                ChartSample("2026-07-08 08:00:00", 30, "N"),
                ChartSample("2026-07-08 09:00:00", 40, "N"),
            ],
            "a21002": [ChartSample("2026-07-08 08:00:00", 1, "D")],
        },
        names={"w21003": "氨氮", "a21002": "氮氧化物"},
        ratio=1.5,
        trend_points=3,
        station_name="锅炉",
    )
    assert any(item["label"] == "超标" for item in findings)
    assert any("标记" in item["text"] or item["code"] == "a21002" for item in findings)

    async def no_llm(self: object, *_args: object, **_kwargs: object) -> dict:
        del self
        raise RuntimeError("offline")

    monkeypatch.setattr("app.core.llm.client.LLMClient.chat_json", no_llm)
    assert await explain_chart_findings([], "MN1") == []
    kept = await explain_chart_findings(findings, "MN1")
    assert kept == findings

    async def mismatched(self: object, *_args: object, **_kwargs: object) -> dict:
        del self
        return {"items": ["bad", {"time": "nope", "code": "w21003", "summary": ""}]}

    monkeypatch.setattr("app.core.llm.client.LLMClient.chat_json", mismatched)
    still = await explain_chart_findings(findings, "MN1")
    assert still[0]["text"] == findings[0]["text"]

    async def matched(self: object, *_args: object, **_kwargs: object) -> dict:
        del self
        return {
            "items": [
                {
                    "time": findings[-1]["time"],
                    "code": findings[-1]["code"],
                    "summary": "说明一句",
                }
            ]
        }

    monkeypatch.setattr("app.core.llm.client.LLMClient.chat_json", matched)
    rewritten = await explain_chart_findings(findings, "MN1")
    assert rewritten[-1]["text"] == "说明一句"

    hit = RuleHit(
        station_mn="MN1",
        station_name="锅炉",
        factor_code="a21002",
        factor_name="氮氧化物",
        condition="anomaly",
        at=datetime.now(UTC),
        rule_text="规则结论",
    )
    day = datetime.now(SHANGHAI).date()
    skipped = await notify_hits(
        [hit],
        {},
        {(hit.station_mn, hit.factor_code, hit.condition, day)},
        day,
        _unused_sender,
        explain_hit,
    )
    assert skipped == []
    no_people = await notify_hits([hit], {}, set(), day, _unused_sender, explain_hit)
    assert no_people == []

    async def fail_send(_open_id: str, _text: str) -> None:
        raise RuntimeError("down")

    monkeypatch.setattr("app.core.llm.client.LLMClient.chat_json", no_llm)
    failed = await notify_hits(
        [hit], {"MN1": ["ou_1"]}, set(), day, fail_send, explain_hit
    )
    assert failed[0]["success"] is False
    assert await explain_hit(hit) == "规则结论"

    async def wrong(self: object, *_args: object, **_kwargs: object) -> dict:
        del self
        return {"station_mn": "OTHER", "factor_code": "a21002", "summary": "不对"}

    monkeypatch.setattr("app.core.llm.client.LLMClient.chat_json", wrong)
    assert await explain_hit(hit) == "规则结论"

    async def blank(self: object, *_args: object, **_kwargs: object) -> dict:
        del self
        return {"station_mn": "MN1", "factor_code": "a21002", "summary": "  "}

    monkeypatch.setattr("app.core.llm.client.LLMClient.chat_json", blank)
    assert await explain_hit(hit) == "规则结论"

    async def good(self: object, *_args: object, **_kwargs: object) -> dict:
        del self
        return {"station_mn": "MN1", "factor_code": "a21002", "summary": "模型说明"}

    monkeypatch.setattr("app.core.llm.client.LLMClient.chat_json", good)
    assert await explain_hit(hit) == "模型说明"


async def _unused_sender(_open_id: str, _text: str) -> None:
    raise AssertionError("should not send")


@pytest.mark.asyncio
async def test_trend_anchor_cover_and_load(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.environment import monitoring_trend

    now = datetime.now(SHANGHAI)
    missing = await monitoring_trend._anchor(
        _Queue([_Result(one=None)]),  # type: ignore[arg-type]
        "MN1",
    )
    assert missing.tzinfo is not None
    old = await monitoring_trend._anchor(
        _Queue(
            [
                _Result(
                    one=SimpleNamespace(
                        latest_data_time=(now - timedelta(days=2)).replace(tzinfo=None),
                        name="锅炉",
                    )
                )
            ]
        ),  # type: ignore[arg-type]
        "MN1",
    )
    assert old < now - timedelta(hours=6)
    recent = await monitoring_trend._anchor(
        _Queue(
            [
                _Result(
                    one=SimpleNamespace(latest_data_time=datetime.now(UTC), name="锅炉")
                )
            ]
        ),  # type: ignore[arg-type]
        "MN1",
    )
    assert recent > now - timedelta(hours=1)

    begin = datetime(2026, 7, 1, tzinfo=SHANGHAI)
    assert monitoring_trend._covers([], begin, "hour") is False
    assert (
        monitoring_trend._covers(
            [ReadingRowOut(data_time="not-a-time", values={})], begin, "hour"
        )
        is False
    )
    covered = monitoring_trend._covers(
        [
            ReadingRowOut(data_time="2026-07-01 01:00:00", values={}),
            ReadingRowOut(data_time="2026-07-02 01:00:00", values={}),
        ],
        begin,
        "day",
    )
    assert covered is True

    state = {"n": 0}
    thin = _readings("hour", [("2026-07-08 00:00:00", 1.0)])
    thick = _readings(
        "hour", [("2026-07-01 00:00:00", 1.0), ("2026-07-02 00:00:00", 2.0)]
    )

    async def local(*_args: object, **_kwargs: object) -> MonitoringReadingsOut:
        state["n"] += 1
        return thin if state["n"] == 1 else thick

    async def upstream(_session: object) -> _Service:
        return _Service([_station()])

    async def save(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(monitoring_trend, "local_readings", local)
    monkeypatch.setattr(monitoring_trend, "upstream_service", upstream)
    monkeypatch.setattr(monitoring_trend, "save_readings", save)
    ensured = await monitoring_trend._ensure(
        _Mem(),  # type: ignore[arg-type]
        "MN1",
        "hour",
        begin,
        begin + timedelta(days=7),
    )
    assert len(ensured.rows) == 2

    async def broken(_session: object) -> _Service:
        class _Down:
            async def readings(self, **_kwargs: object) -> MonitoringReadingsOut:
                raise RuntimeError("down")

        return _Down()  # type: ignore[return-value]

    monkeypatch.setattr(monitoring_trend, "upstream_service", broken)
    state["n"] = 0
    fallback = await monitoring_trend._ensure(
        _Mem(),  # type: ignore[arg-type]
        "MN1",
        "hour",
        begin,
        begin + timedelta(days=1),
    )
    assert len(fallback.rows) == 1

    async def anchor(_session: object, _mn: str) -> datetime:
        return datetime(2026, 7, 8, 12, tzinfo=SHANGHAI)

    calls = {"n": 0}

    async def ensure(*_args: object, **_kwargs: object) -> MonitoringReadingsOut:
        calls["n"] += 1
        if calls["n"] == 1:
            return _readings("hour", [("2026-07-08 08:00:00", 1.0)])
        return _readings(
            "realtime",
            [("2026-07-08 08:00:00", 1.0), ("2026-07-08 09:00:00", 4.0)],
        )

    monkeypatch.setattr(monitoring_trend, "_anchor", anchor)
    monkeypatch.setattr(monitoring_trend, "_ensure", ensure)
    loaded = await monitoring_trend.load_trend(
        _Queue(
            [
                _Result(rows=[SimpleNamespace(anomaly_ratio=1.5, trend_points=3)]),
                _Result(one=SimpleNamespace(name="锅炉")),
            ]
        ),  # type: ignore[arg-type]
        mn="MN1",
        period="day",
        explain=False,
    )
    assert loaded["period"] == "day"
    assert calls["n"] == 2
    assert loaded["points"]

    async def explain_down(
        items: list[dict[str, str]], _mn: str
    ) -> list[dict[str, str]]:
        return items

    monkeypatch.setattr(monitoring_trend, "explain_chart_findings", explain_down)
    calls["n"] = 0

    async def week_rows(*_args: object, **_kwargs: object) -> MonitoringReadingsOut:
        calls["n"] += 1
        return _readings(
            "day",
            [("2026-07-01 00:00:00", 1.0), ("2026-07-08 00:00:00", 3.0)],
        )

    monkeypatch.setattr(monitoring_trend, "_ensure", week_rows)
    explained = await monitoring_trend.load_trend(
        _Queue(
            [
                _Result(rows=[]),
                _Result(one=None),
            ]
        ),  # type: ignore[arg-type]
        mn="MN1",
        period="week",
        explain=True,
    )
    assert explained["period"] == "week"
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_settings_search_test_and_create(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.environment import settings_service
    from app.modules.environment.models import EnvironmentFeishuSettings

    monkeypatch.setattr(settings_service, "encrypt_api_key", lambda value: value)
    monkeypatch.setattr(settings_service, "decrypt_api_key", lambda value: value)
    monkeypatch.setattr(settings_service, "mask_api_key", lambda _value: "****")

    class _Create:
        def __init__(self) -> None:
            self.model: EnvironmentFeishuSettings | None = None
            self.n = 0

        async def execute(self, *_args: object, **_kwargs: object) -> _Result:
            self.n += 1
            if self.n == 1:
                return _Result(rows=[])
            if self.n == 2:
                return _Result(rows=[SimpleNamespace(is_deleted=False)])
            if self.n == 3:
                return _Result(rows=[])
            if self.n == 4:
                return _Result(rows=[self.model])
            if self.n == 5:
                return _Result(rows=[])
            return _Result(rows=[SimpleNamespace(mn="MN1", name="污水")])

        def add(self, obj: object) -> None:
            if isinstance(obj, EnvironmentFeishuSettings):
                self.model = obj

        async def commit(self) -> None:
            return None

    with pytest.raises(AppException):
        await settings_service.save_settings(
            _Create(),  # type: ignore[arg-type]
            app_id="cli",
            app_secret="",
            monitoring_base_url="",
            monitoring_login="",
            monitoring_password="",
            anomaly_ratio=1,
            trend_points=3,
            recipients=[],
        )
    created = await settings_service.save_settings(
        _Create(),  # type: ignore[arg-type]
        app_id="cli",
        app_secret="secret",
        monitoring_base_url="https://mon.example",
        monitoring_login="operator",
        monitoring_password="password",
        anomaly_ratio=1.8,
        trend_points=3,
        recipients=[
            {"station_mn": "MN1", "feishu_open_id": "ou_1", "display_name": "施阳"}
        ],
    )
    assert created["app_id"] == "cli"

    model = SimpleNamespace(
        app_id="cli",
        app_secret="bad",
        last_tested_at=None,
        last_test_status="",
        last_test_error="",
        monitoring_password_md5="bad",
    )

    def decrypt(value: str) -> str:
        if value == "bad":
            raise ValueError(value)
        return "plain"

    monkeypatch.setattr(settings_service, "decrypt_api_key", decrypt)
    assert settings_service._plain_secret(model) == ""
    assert settings_service._plain_monitor_password(model) == ""
    model.app_secret = "cipher"
    model.monitoring_password_md5 = "cipher"

    async def connected(_app_id: str, _secret: str) -> str:
        return "tok"

    monkeypatch.setattr(
        settings_service.FeishuAuth, "get_tenant_access_token", connected
    )
    tested = await settings_service.test_settings(
        _Queue([_Result(rows=[model])])  # type: ignore[arg-type]
    )
    assert tested["success"] is True

    async def refused(_app_id: str, _secret: str) -> str:
        raise RuntimeError("secret")

    monkeypatch.setattr(settings_service.FeishuAuth, "get_tenant_access_token", refused)
    failed = await settings_service.test_settings(
        _Queue([_Result(rows=[model])])  # type: ignore[arg-type]
    )
    assert failed["success"] is False
    assert "secret" not in str(failed["message"])
    with pytest.raises(AppException):
        await settings_service.test_settings(
            _Queue([_Result(rows=[])])  # type: ignore[arg-type]
        )

    async def credentials(_session: object) -> None:
        return None

    async def no_bound(_session: object, _keyword: str) -> list[dict[str, str]]:
        return []

    monkeypatch.setattr(settings_service, "feishu_app_credentials", credentials)
    monkeypatch.setattr(settings_service, "_bound_system_users", no_bound)
    assert await settings_service.search_users(None, "施") == []  # type: ignore[arg-type]

    async def present(_session: object) -> tuple[str, str]:
        return "cli", "secret"

    async def people(**_kwargs: object) -> list[dict[str, str]]:
        return [
            {"open_id": "ou_1", "name": "施阳"},
            {"open_id": "", "name": "空"},
            {"open_id": "ou_2", "name": "李四"},
        ]

    monkeypatch.setattr(settings_service, "feishu_app_credentials", present)
    monkeypatch.setattr(
        "app.platform.integrations.feishu.contact.get_all_users", people
    )
    listed = await settings_service.search_users(
        _Mem(),  # type: ignore[arg-type]
        "施",
    )
    assert listed == [{"feishu_open_id": "ou_1", "display_name": "施阳"}]

    async def down(**_kwargs: object) -> list[dict[str, str]]:
        raise RuntimeError("directory")

    async def bound(_session: object, _keyword: str) -> list[dict[str, str]]:
        return [{"feishu_open_id": "ou_local", "display_name": "李楠"}]

    monkeypatch.setattr("app.platform.integrations.feishu.contact.get_all_users", down)
    monkeypatch.setattr(settings_service, "_bound_system_users", bound)
    cached = await settings_service.search_users(
        _Queue([_Result(rows=[("ou_9", "施阳"), ("", "空")])]),  # type: ignore[arg-type]
        "",
    )
    assert cached == [
        {"feishu_open_id": "ou_9", "display_name": "施阳"},
        {"feishu_open_id": "ou_local", "display_name": "李楠"},
    ]


@pytest.mark.asyncio
async def test_bound_system_users_skip_blank_names() -> None:
    from app.modules.environment import settings_service

    session = _Queue(
        [
            _Result(rows=[("李楠", "ou_li"), ("", "ou_blank"), ("无名", "  ")]),
            _Result(rows=[("施阳", "ou_shi")]),
        ]
    )
    matched = await settings_service._bound_system_users(session, "李")  # type: ignore[arg-type]
    assert matched == [{"feishu_open_id": "ou_li", "display_name": "李楠"}]
    everyone = await settings_service._bound_system_users(session, "")  # type: ignore[arg-type]
    assert everyone == [{"feishu_open_id": "ou_shi", "display_name": "施阳"}]


@pytest.mark.asyncio
async def test_monitoring_client_error_branches() -> None:
    from app.modules.environment.monitoring_client import MonitoringClient

    class _Boom(httpx.AsyncBaseTransport):
        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        async def handle_async_request(self, _request: httpx.Request) -> httpx.Response:
            raise self._exc

    timeout = MonitoringClient(
        base_url="https://mon.example",
        login_name="user",
        password_md5="ab",
        transport=_Boom(httpx.TimeoutException("slow")),
    )
    with pytest.raises(AppException) as timed:
        await timeout.login()
    assert timed.value.status_code == 504
    offline = MonitoringClient(
        base_url="https://mon.example",
        login_name="user",
        password_md5="ab",
        transport=_Boom(httpx.ConnectError("no")),
    )
    with pytest.raises(AppException) as connected:
        await offline.login()
    assert connected.value.status_code == 502

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("getToken"):
            return httpx.Response(200, json={"data": {}})
        if "queryStationList" in request.url.path:
            return httpx.Response(200, json={"data": {}})
        if "nested" in request.url.path:
            return httpx.Response(200, json={"data": {"data": {"dataList": "bad"}}})
        return httpx.Response(200, content=b"not-json")

    client = MonitoringClient(
        base_url="https://mon.example",
        login_name="user",
        password_md5="ab",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(AppException):
        await client.login()
    client._login_name = ""
    with pytest.raises(AppException) as unconfigured:
        await client.login()
    assert unconfigured.value.status_code == 503
    client._login_name = "user"

    async def token() -> str:
        return "tok"

    client.login = token  # type: ignore[method-assign]
    with pytest.raises(AppException):
        await client.list_stations("tok")

    def history(request: httpx.Request) -> httpx.Response:
        if "queryHistoryData" in request.url.path:
            return httpx.Response(200, json={"data": {"data": {"dataList": "bad"}}})
        return httpx.Response(502, json={"data": {}})

    client = MonitoringClient(
        base_url="https://mon.example",
        login_name="user",
        password_md5="ab",
        transport=httpx.MockTransport(history),
    )
    with pytest.raises(AppException):
        await client.history_page(
            "tok",
            mn="MN1",
            data_type=1,
            page=1,
            size=10,
            begin="2026-07-01 00:00:00",
            end="2026-07-02 00:00:00",
        )
    with pytest.raises(AppException):
        await client.list_stations("tok")

    def invalid(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(200, content=b"not-json")

    client = MonitoringClient(
        base_url="https://mon.example",
        login_name="user",
        password_md5="ab",
        transport=httpx.MockTransport(invalid),
    )
    with pytest.raises(AppException):
        await client.list_stations("tok")
    listed = MonitoringClient(
        base_url="https://mon.example",
        login_name="user",
        password_md5="ab",
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json=[1])),
    )
    with pytest.raises(AppException):
        await listed.list_stations("tok")


@pytest.fixture(autouse=True)
def isolate_maintenance(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import maintenance_middleware

    @asynccontextmanager
    async def admitted(*_args: object, **_kwargs: object) -> AsyncIterator[None]:
        yield

    monkeypatch.setattr(maintenance_middleware, "business_activity", admitted)


@pytest.mark.asyncio
async def test_environment_routes_cover_their_handlers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from httpx import ASGITransport, AsyncClient

    from app.core.database import get_db
    from app.main import app
    from app.platform.identity.deps import get_current_user

    async def database() -> AsyncIterator[_Mem]:
        yield _Mem()

    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=uuid4(), role="admin", name="管理员"
    )
    app.dependency_overrides[get_db] = database

    async def read_settings(_db: object) -> dict[str, str]:
        return {"app_id": "cli"}

    async def save_settings(_db: object, **_kwargs: object) -> dict[str, str]:
        return {"app_id": "cli"}

    async def read_pull(_db: object) -> dict[str, str]:
        return {"status": "idle"}

    async def begin_pull(_db: object) -> dict[str, str]:
        return {"status": "running"}

    async def run_pull() -> None:
        return None

    async def test_settings(_db: object) -> dict[str, object]:
        return {"success": True, "message": "ok"}

    async def search(_db: object, keyword: str) -> list[dict[str, str]]:
        assert keyword == "施"
        return [{"feishu_open_id": "ou_1", "display_name": "施阳"}]

    monkeypatch.setattr(
        "app.modules.environment.settings_api.read_settings", read_settings
    )
    monkeypatch.setattr(
        "app.modules.environment.settings_api.save_settings", save_settings
    )
    monkeypatch.setattr(
        "app.modules.environment.settings_api.read_history_pull", read_pull
    )
    monkeypatch.setattr(
        "app.modules.environment.settings_api.begin_history_pull", begin_pull
    )
    monkeypatch.setattr(
        "app.modules.environment.settings_api.run_history_pull", run_pull
    )
    monkeypatch.setattr(
        "app.modules.environment.settings_api.test_settings", test_settings
    )
    monkeypatch.setattr("app.modules.environment.settings_api.search_users", search)

    async def hazard_config(_db: object) -> dict[str, object]:
        return {"app_token": "app", "tables": []}

    async def save_hazard(_db: object, **_kwargs: object) -> dict[str, str]:
        return {"app_token": "app"}

    async def resolve(_db: object, _url: str) -> dict[str, str]:
        return {"app_token": "app"}

    async def test_hazard(_db: object) -> dict[str, object]:
        return {"success": True}

    async def records(_db: object, _table_id: str) -> dict[str, list]:
        return {"columns": [], "rows": []}

    async def attachment(_db: object, **kwargs: object) -> tuple[bytes, str, dict]:
        assert kwargs["thumbnail"] in (True, False)
        return b"\xff\xd8\xff", "image/jpeg", {"X-Content-Type-Options": "nosniff"}

    monkeypatch.setattr("app.modules.environment.hazard_api.read_config", hazard_config)
    monkeypatch.setattr("app.modules.environment.hazard_api.save_config", save_hazard)
    monkeypatch.setattr(
        "app.modules.environment.hazard_api.resolve_ledger_url", resolve
    )
    monkeypatch.setattr("app.modules.environment.hazard_api.test_config", test_hazard)
    monkeypatch.setattr("app.modules.environment.hazard_api.list_records", records)
    monkeypatch.setattr(
        "app.modules.environment.hazard_api.read_attachment", attachment
    )

    async def stations(_db: object) -> list[MonitoringStationOut]:
        return [_station()]

    async def local(_db: object, **_kwargs: object) -> MonitoringReadingsOut:
        return _readings("hour", [("2026-07-08 00:00:00", 1.0)])

    async def trend(_db: object, **_kwargs: object) -> dict[str, str]:
        return {"period": "day"}

    async def backfill(_db: object, _service: object, *, mn: str, day: str) -> int:
        assert mn == "MN1" and day == "2026-07-08"
        return 2

    async def upstream(_db: object) -> object:
        return object()

    monkeypatch.setattr(
        "app.modules.environment.monitoring_api.list_local_stations", stations
    )
    monkeypatch.setattr("app.modules.environment.monitoring_api.local_readings", local)
    monkeypatch.setattr("app.modules.environment.monitoring_api.load_trend", trend)
    monkeypatch.setattr(
        "app.modules.environment.monitoring_api.backfill_minute_day", backfill
    )
    monkeypatch.setattr(
        "app.modules.environment.monitoring_api.upstream_service", upstream
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            settings_headers = {"X-Dazah-Page-Key": "environment:settings"}
            hazard_headers = {"X-Dazah-Page-Key": "environment:hazards"}
            monitor_headers = {"X-Dazah-Page-Key": "environment:monitoring"}
            assert (
                await client.get(
                    "/api/v1/environment/settings", headers=settings_headers
                )
            ).status_code == 200
            assert (
                await client.put(
                    "/api/v1/environment/settings",
                    headers=settings_headers,
                    json={"app_id": "cli", "anomaly_ratio": 1.5, "trend_points": 3},
                )
            ).status_code == 200
            assert (
                await client.get(
                    "/api/v1/environment/settings/pull", headers=settings_headers
                )
            ).status_code == 200
            assert (
                await client.post(
                    "/api/v1/environment/settings/pull", headers=settings_headers
                )
            ).status_code == 200
            assert (
                await client.post(
                    "/api/v1/environment/settings/test", headers=settings_headers
                )
            ).status_code == 200
            found = await client.get(
                "/api/v1/environment/settings/users",
                headers=settings_headers,
                params={"keyword": "施"},
            )
            assert found.status_code == 200
            assert (
                await client.get(
                    "/api/v1/environment/hazards/config", headers=settings_headers
                )
            ).status_code == 200
            assert (
                await client.put(
                    "/api/v1/environment/hazards/config",
                    headers=settings_headers,
                    json={
                        "app_token": "app",
                        "tables": [{"table_id": "tbl", "tab_name": "每日"}],
                    },
                )
            ).status_code == 200
            assert (
                await client.post(
                    "/api/v1/environment/hazards/resolve",
                    headers=settings_headers,
                    json={"url": "https://example.feishu.cn/base/app"},
                )
            ).status_code == 200
            assert (
                await client.post(
                    "/api/v1/environment/hazards/test", headers=settings_headers
                )
            ).status_code == 200
            assert (
                await client.get(
                    "/api/v1/environment/hazards/records",
                    headers=hazard_headers,
                    params={"table_id": "tblDaily"},
                )
            ).status_code == 200
            content = await client.get(
                "/api/v1/environment/hazards/records/rec1/attachments/content",
                headers=hazard_headers,
                params={"table_id": "tblDaily", "field": "整改前照片", "index": 0},
            )
            assert content.status_code == 200
            assert content.content.startswith(b"\xff\xd8\xff")
            thumb = await client.get(
                "/api/v1/environment/hazards/records/rec1/attachments/thumbnail",
                headers=hazard_headers,
                params={"table_id": "tblDaily", "field": "整改前照片", "index": 0},
            )
            assert thumb.status_code == 200
            missing = await client.get(
                "/api/v1/environment/monitoring/readings",
                headers=monitor_headers,
                params={"mn": "MN1", "granularity": "hour"},
            )
            assert missing.status_code == 422
            ready = await client.get(
                "/api/v1/environment/monitoring/readings",
                headers=monitor_headers,
                params={
                    "mn": "MN1",
                    "granularity": "hour",
                    "begin": "2026-07-01 00:00:00",
                    "end": "2026-07-02 00:00:00",
                },
            )
            assert ready.status_code == 200
            assert (
                await client.get(
                    "/api/v1/environment/monitoring/stations", headers=monitor_headers
                )
            ).status_code == 200
            assert (
                await client.get(
                    "/api/v1/environment/monitoring/trend",
                    headers=monitor_headers,
                    params={"mn": "MN1", "period": "day"},
                )
            ).status_code == 200
            filled = await client.post(
                "/api/v1/environment/monitoring/backfill",
                headers=monitor_headers,
                params={"mn": "MN1", "day": "2026-07-08"},
            )
            assert filled.status_code == 200
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)
