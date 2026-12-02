import ast
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.modules.production import feishu_sheet_source as source
from app.platform.integrations.feishu import auth


def test_production_sheet_importers_share_the_worksheet_reader() -> None:
    directory = Path(source.__file__).resolve().parent
    importers = [
        *sorted(directory.glob("dr_*sync.py")),
        directory / "fa_acid_sync.py",
        directory / "fa_feishu_scheduler.py",
        directory / "fa_feishu_sync.py",
        directory / "mc_feishu_sheets_sync.py",
    ]
    assert len(importers) == 10
    for path in importers:
        text = path.read_text(encoding="utf-8")
        nodes = list(ast.walk(ast.parse(text, filename=str(path))))
        assert any(
            isinstance(node, ast.ImportFrom)
            and node.module == source.__name__
            and any(alias.name == "read_text_sheet" for alias in node.names)
            for node in nodes
        ), path.name
        assert "/sheets/v2/spreadsheets/" not in text, path.name
        assert not any(
            isinstance(node, ast.Name) and node.id == "_token_cache" for node in nodes
        ), path.name


async def _read(
    secret: str = "test-app-secret", cell_range: str | None = "A1:C20"
) -> list[list[str]]:
    return await source.read_text_sheet(
        app_id="test-app",
        app_secret=secret,
        spreadsheet_token="test-worksheet",
        sheet_id="sheet-x",
        cell_range=cell_range,
    )


def _install_transport(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    real_client = httpx.AsyncClient

    def create_client(**kwargs):
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(source.httpx, "AsyncClient", create_client)


@pytest.mark.asyncio
@pytest.mark.parametrize("cell_range", ["A1:C20", None])
async def test_sheet_requests_use_cached_auth_until_rotation_or_expiry(
    monkeypatch: pytest.MonkeyPatch, cell_range: str | None
) -> None:
    now = 1000.0
    exchanges = 0
    headers: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal exchanges
        if request.method == "POST":
            assert request.url.path.endswith("/auth/v3/tenant_access_token/internal")
            exchanges += 1
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "tenant_access_token": f"test-token-{exchanges}",
                    "expire": 120,
                },
            )
        assert request.method == "GET"
        range_ref = f"sheet-x!{cell_range}" if cell_range is not None else "sheet-x"
        assert request.url.path.endswith(
            f"/spreadsheets/test-worksheet/values/{range_ref}"
        )
        assert dict(request.url.params) == {
            "valueRenderOption": "ToString",
            "dateTimeRenderOption": "FormattedString",
        }
        assert request.extensions["timeout"]["read"] == 60
        headers.append(request.headers["Authorization"])
        return httpx.Response(
            200,
            json={"code": 0, "data": {"valueRange": {"values": [[1, None, "text"]]}}},
        )

    monkeypatch.setattr(auth.FeishuAuth, "_token_cache", {})
    monkeypatch.setattr(auth, "time", SimpleNamespace(time=lambda: now))
    _install_transport(monkeypatch, handle)

    assert await _read(cell_range=cell_range) == [["1", "", "text"]]
    assert await _read(cell_range=cell_range) == [["1", "", "text"]]
    assert await _read("rotated-test-secret", cell_range) == [["1", "", "text"]]
    now += 61
    assert await _read("rotated-test-secret", cell_range) == [["1", "", "text"]]
    assert exchanges == 3
    assert headers == [
        "Bearer test-token-1",
        "Bearer test-token-1",
        "Bearer test-token-2",
        "Bearer test-token-3",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (httpx.Response(503, text="private-details"), "飞书表格 HTTP 503"),
        (httpx.Response(200, json={"code": 8, "msg": "private-details"}), "code=8"),
        (httpx.Response(200, text="private-details"), "不是有效 JSON"),
        (httpx.Response(200, json={"code": 0, "data": []}), "行格式无效"),
        (
            httpx.Response(
                200, json={"code": 0, "data": {"valueRange": {"values": ["row"]}}}
            ),
            "行格式无效",
        ),
    ],
)
async def test_failed_sheet_reads_keep_provider_details_out(
    monkeypatch: pytest.MonkeyPatch, response: httpx.Response, expected: str
) -> None:
    monkeypatch.setattr(
        auth.FeishuAuth, "get_tenant_access_token", AsyncMock(return_value="test-token")
    )
    _install_transport(monkeypatch, lambda _: response)
    with pytest.raises(RuntimeError, match=expected) as error:
        await _read()
    assert "private-details" not in str(error.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("auth_fails", "expected"),
    [(True, "飞书认证 HTTP 503"), (False, "飞书连接失败 .*ReadTimeout")],
)
async def test_auth_http_error_and_sheet_timeout_are_bounded(
    monkeypatch: pytest.MonkeyPatch, auth_fails: bool, expected: str
) -> None:
    methods: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "POST":
            if auth_fails:
                return httpx.Response(503, text="private-details")
            return httpx.Response(
                200, json={"code": 0, "tenant_access_token": "test-token"}
            )
        raise httpx.ReadTimeout("private-details", request=request)

    monkeypatch.setattr(auth.FeishuAuth, "_token_cache", {})
    _install_transport(monkeypatch, handle)
    with pytest.raises(RuntimeError, match=expected) as error:
        await _read()

    assert "private-details" not in str(error.value)
    assert methods == (["POST"] if auth_fails else ["POST", "GET"])


def test_sheet_cells_keep_trim_numeric_and_empty_row_contracts() -> None:
    assert source.sheet_cell(["", " label "], 1) == "label"
    assert source.sheet_cell([], 0) == ""
    assert source.sheet_number([" 1.25 "], 0) == 1.25
    for raw in ("-", "#DIV/0!", "invalid", ""):
        assert source.sheet_number([raw], 0) is None
    assert source.is_empty_sheet_row(["", " "])
    assert source.is_empty_sheet_row([])
    assert not source.is_empty_sheet_row(["", "text"])
