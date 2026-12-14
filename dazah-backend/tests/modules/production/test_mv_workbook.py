"""Read-only MV workbook tests with a fake Feishu response."""

import re
from dataclasses import replace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient, AsyncHTTPTransport, Request, Response
from pytest import MonkeyPatch
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.production import fa450_feishu, feishu_links, mv_integrity
from app.modules.production import fermentation_board_api as fermentation
from app.modules.production.api import router
from app.modules.production.mv_fermentation_detail import (
    MvFermentationBatch,
    MvFermentationDetails,
)
from app.modules.production.mv_workbook import MV_WORKBOOK
from tests.modules.production.test_page_permission_acceptance import acceptance_app

_PATH = "/api/v1/production/mv/fermentation/source"
_HEADER = {"X-Dazah-Page-Key": "production:overview"}


async def test_mv_workbook_keeps_original_zero_and_sampling_columns(
    monkeypatch: MonkeyPatch,
    db_session: AsyncSession,
) -> None:
    monkeypatch.setattr(
        fermentation,
        "MV_WORKBOOK",
        replace(MV_WORKBOOK, setting_key=f"mv_test_{uuid4().hex}"),
    )
    monkeypatch.setattr(fa450_feishu, "encrypt_secret", lambda _: "test-only-encrypted")
    monkeypatch.setattr(fa450_feishu, "decrypt_secret", lambda _: "test-only-secret")
    sheet_ids = {f"s{index}": key for index, key in enumerate(MV_WORKBOOK.sheets)}
    workbook_token = f"synthetic{uuid4().hex}"
    indices = {fa450_feishu._column(index): index for index in range(58)}

    deny_wiki = True

    async def request(transport, request: Request) -> Response:
        path = request.url.path
        if path.endswith("/auth/v3/tenant_access_token/internal"):
            return Response(200, json={"code": 0, "tenant_access_token": "example"})
        assert request.method == "GET"
        if path.endswith("/wiki/v2/spaces/get_node"):
            assert request.url.params["token"] == "sampleWiki"
            if deny_wiki:
                return Response(400, json={"code": 99991672, "msg": "private-detail"})
            node = {"obj_type": "sheet", "obj_token": workbook_token}
            return Response(200, json={"code": 0, "data": {"node": node}})
        assert f"/spreadsheets/{workbook_token}/" in path
        if path.endswith("/sheets/query"):
            return Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "sheets": [
                            {"sheet_id": sid, "title": MV_WORKBOOK.sheets[key][0]}
                            for sid, key in sheet_ids.items()
                        ]
                    },
                },
            )
        section = sheet_ids[path.split("/")[-1].split("!")[0]]
        rows: list[list[object]] = [
            [None] * 58 for _ in range(MV_WORKBOOK.sheets[section][2])
        ]
        for address, headline in MV_WORKBOOK.headers[section].items():
            column, number = re.fullmatch(r"([A-Z]+)([0-9]+)", address).groups()
            rows[int(number) - 1][indices[column]] = headline
        if section == "oxygen":
            values = [None] * 20
            values[0] = "mv-26099"
            values[9] = 0
            values[11] = "1"
            rows.append(values)
        return Response(
            200,
            json={"code": 0, "data": {"revision": 5, "valueRange": {"values": rows}}},
        )

    monkeypatch.setattr(AsyncHTTPTransport, "handle_async_request", request)
    app, _ = acceptance_app(
        router,
        monkeypatch,
        "production:overview",
        actions=("sync_config",),
        scope_type="production_fermentation",
        visible_sections=["MV"],
    )
    connection = await db_session.connection()
    async with AsyncSession(
        bind=connection, join_transaction_mode="create_savepoint"
    ) as writable:
        app.dependency_overrides[get_db] = lambda: writable
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test", headers=_HEADER
        ) as client:
            configured = await client.put(
                _PATH,
                json={
                    "url": "https://example.feishu.cn/wiki/sampleWiki",
                    "app_id": "cli_mvsample",
                    "app_secret": "dummy",
                },
            )
            assert configured.status_code == 200
            assert "app_secret" not in configured.json()["data"]
            rejected = await client.post(f"{_PATH}/sync")
            assert rejected.status_code == 502
            assert "wiki:node:read" in rejected.text
            assert "99991672" in rejected.text
            assert "private-detail" not in rejected.text
            deny_wiki = False
            result = await client.post(f"{_PATH}/sync")
            assert result.status_code == 200
            synchronized = result.json()["data"]
            assert len(synchronized["sheets"]) == 11
            assert synchronized["rows"] == [
                {
                    "section": "oxygen",
                    "batch": "MV-26099",
                    "row": 4,
                    "values": {"A": "mv-26099", "J": "0", "L": "1"},
                    "formulas": {},
                }
            ]
            read = await client.get(_PATH)
            assert read.status_code == 200
            assert read.json()["data"]["version"] == synchronized["version"]
            assert synchronized["auto_sync"] is False
            assert synchronized["sync_runs"][0]["outcome"] == "updated"
            version = synchronized["version"]
            assert "MV-26099" in synchronized["first_seen_batches"]
            assert (
                synchronized["batch_updated_at"] == synchronized["first_seen_batches"]
            )
            update = {
                "action": "integrity_rules",
                "version": version,
                "revision": 0,
                "rules": {"delay_days": 1, "sheets": {"oxygen": {"columns": ["J"]}}},
            }
            invalid = await client.put(
                _PATH,
                json={**update, "rules": {"sheets": {"oxygen": {"columns": ["A"]}}}},
            )
            assert invalid.status_code == 422
            saved = await client.put(_PATH, json=update)
            assert saved.status_code == 200
            assert saved.json()["data"]["integrity_rules"]["sheets"]["oxygen"][
                "columns"
            ] == ["J"]
            assert (await client.put(_PATH, json=update)).status_code == 409
            monkeypatch.setattr(
                mv_integrity,
                "read_mv_fermentation_details",
                AsyncMock(
                    return_value=MvFermentationDetails(
                        archive_name=None,
                        batches=[
                            MvFermentationBatch(
                                batch_no="MV-26900", actual=None, members=[]
                            ),
                        ],
                    )
                ),
            )
            link = {
                "action": "integrity_link",
                "version": version,
                "revision": 1,
                "source_batch": "MV-26099",
                "system_batch": "MV-26900",
            }
            linked = await client.put(_PATH, json=link)
            assert linked.status_code == 200
            assert linked.json()["data"]["links"] == {"MV-26099": "MV-26900"}
            removed = await client.put(
                _PATH, json={**link, "revision": 2, "system_batch": None}
            )
            assert removed.status_code == 200
            assert removed.json()["data"]["links"] == {}
            setting = {"version": version, "auto_sync": True}
            stale = await client.put(_PATH, json={**setting, "version": str(uuid4())})
            assert stale.status_code == 409
            enabled = await client.put(_PATH, json=setting)
            assert enabled.json()["data"]["auto_sync"] is True
            layout = fermentation.MV_WORKBOOK
            await fa450_feishu.run_scheduled_workbook(writable, layout)
            assert len((await client.get(_PATH)).json()["data"]["sync_runs"]) == 1

            # Simulate the next interval without sleeping or accessing a real source.
            async def elapsed(*args):
                return []

            with monkeypatch.context() as timer:
                timer.setattr(fa450_feishu, "recent_runs", elapsed)
                await fa450_feishu.run_scheduled_workbook(writable, layout)
            latest = (await client.get(_PATH)).json()["data"]
            assert latest["version"] == version
            assert len(latest["versions"]) == 1
            assert latest["sync_runs"][0]["trigger"] == "scheduled"
            assert latest["sync_runs"][0]["outcome"] == "unchanged"
            deny_wiki = True
            with monkeypatch.context() as timer:
                timer.setattr(fa450_feishu, "recent_runs", elapsed)
                with pytest.raises(fa450_feishu.AppException):
                    await fa450_feishu.run_scheduled_workbook(writable, layout)
            failed = (await client.get(_PATH)).json()["data"]
            assert failed["version"] == version
            assert failed["sync_runs"][0]["outcome"] == "failed"
            assert "wiki:node:read" in failed["sync_runs"][0]["error"]
            assert "private-detail" not in str(failed)
            disabled = await client.put(_PATH, json={**setting, "auto_sync": False})
            assert disabled.json()["data"]["auto_sync"] is False
            with monkeypatch.context() as timer:
                timer.setattr(fa450_feishu, "recent_runs", elapsed)
                await fa450_feishu.run_scheduled_workbook(writable, layout)
            assert len((await client.get(_PATH)).json()["data"]["sync_runs"]) == 3


async def test_mv_process_data_denies_extraction_only_access(monkeypatch: MonkeyPatch):
    app, _ = acceptance_app(
        router,
        monkeypatch,
        "production:overview",
        actions=("sync_config",),
        scope_type="production_extraction",
        visible_sections=["MV"],
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers=_HEADER
    ) as client:
        assert (await client.get(_PATH)).status_code == 403
        request = {"version": str(uuid4()), "auto_sync": True}
        assert (await client.put(_PATH, json=request)).status_code == 403
        rules = {
            "action": "integrity_rules",
            "version": str(uuid4()),
            "revision": 0,
            "rules": {},
        }
        assert (await client.put(_PATH, json=rules)).status_code == 403
        assert (await client.post(f"{_PATH}/sync")).status_code == 403


@pytest.mark.parametrize(
    ("stage", "expected"),
    [
        ("工作表列表", "电子表格只读权限"),
        ("工作表内容", "电子表格只读权限"),
        ("知识库节点", "wiki:node:read"),
    ],
)
def test_workbook_scope_error_by_stage(stage: str, expected: str) -> None:
    err = feishu_links.FeishuApiError(99991672, "private")
    result = feishu_links.rejection(err, stage)
    assert result.status_code == 502
    assert expected in result.message
    assert "private" not in result.message


def test_workbook_http_error_does_not_echo_remote_content() -> None:
    request = Request("GET", "https://example.test/private")
    for response in (
        Response(403, text="private"),
        Response(400, json={"code": 123, "msg": "private"}),
    ):
        err = httpx.HTTPStatusError("private", request=request, response=response)
        result = feishu_links.rejection(err, "工作表列表")
        assert result.status_code == 502
        assert "private" not in result.message
        assert "工作表列表" in result.message
        assert "wiki:node:read" not in result.message


@pytest.mark.parametrize(
    ("original", "expected"),
    [
        ("26089", "MV-26089"),
        ("mv-26089", "MV-26089"),
        ("26068", "MV-26068"),
        ("303B-26045", "303B-26045"),
        ("26089/090", "26089/090"),
        ("MV-26087/088", "MV-26087/088"),
    ],
)
def test_mv_sheet_only_expands_standalone_five_digit_batches(
    original: str, expected: str
) -> None:
    headers = [[""] * 20 for _ in range(3)]
    for address, heading in MV_WORKBOOK.headers["oxygen"].items():
        headers[int(address[1:]) - 1][ord(address[0]) - ord("A")] = heading
    _, rows = fa450_feishu.project_sheet(
        "oxygen", [*headers, [original]], [], MV_WORKBOOK
    )
    assert rows[0].batch == expected
    assert rows[0].values["A"] == original
