import re
from datetime import date
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pytest import MonkeyPatch
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import AppException
from app.modules.production import fa450_feishu as workbook
from app.modules.production.api import router
from app.modules.production.fa_stage_access import (
    FA_EXTRACTION_PAGE,
    FA_FERMENTATION_PAGE,
)
from app.modules.production.fermentation_models import FermentationRecord
from tests.modules.production.test_page_permission_acceptance import acceptance_app

_PATH = "/api/v1/production/fa/450-fermentation/source"


def _sheet(key: str) -> list[list[object]]:
    rows: list[list[object]] = [[None] * 58 for _ in range(3)]
    columns = {workbook._column(index): index for index in range(58)}
    for cell, label in workbook._HEADERS[key].items():
        column, row = re.fullmatch(r"([A-Z]+)(\d+)", cell).groups()
        rows[int(row) - 1][columns[column]] = label
    return rows


def test_fa_headers_preserve_text_fragments_and_ignore_invisible_spacing() -> None:
    sheet = _sheet("summary")
    sheet[1][11] = [
        {"type": "text", "text": "种子"},
        {"type": "text", "text": "\u200b糖"},
    ]
    sheet[1][14] = "\ufeff发酵\n罐批"
    headers, rows = workbook.project_sheet("summary", sheet, [])
    assert headers[1]["L"] == "种子\u200b糖"
    assert not rows


@pytest.mark.parametrize(
    "wrong", [None, "消前pH", "种子糖浓度", [{"text": "种子糖"}, {"type": "image"}]]
)
def test_fa_header_does_not_accept_missing_or_changed_l2(wrong: object) -> None:
    sheet = _sheet("summary")
    sheet[1][11] = wrong
    with pytest.raises(AppException) as exc:
        workbook.project_sheet("summary", sheet, [])
    assert "L2" in exc.value.message
    assert "种子糖" in exc.value.message


def _online_headers(key: str) -> list[list[object]]:
    rows = _sheet(key)
    if key == "summary":
        rows[1][11] = "种子糖(KL)"
        rows[1][27] = "总耗糖\n(正放)KL"
        rows[1][50], rows[1][51] = "加热后含量", None
    elif key == "analysis":
        rows[0][40:43] = ["单产KG", "停糖周期H", "放罐周期H"]
    return rows


def test_fa_online_headers_keep_units_and_values_in_original_columns() -> None:
    for key in ("summary", "analysis"):
        sheet = _online_headers(key)
        data = [None] * 58
        if key == "summary":
            data[14] = "304A-1"
            data[11], data[27] = 11, 27
            data[50:55] = [1, 2, 3, 4, 5600]
        else:
            data[1] = "304A-1"
            data[40:43] = [5600, 44, 45]
            sheet = sheet[:1]
        headers, rows = workbook.project_sheet(key, [*sheet, data], [])
        values = rows[0].values
        if key == "summary":
            assert headers[1]["AY"] == "加热后含量"
            assert headers[1]["L"] == "种子糖(KL)"
            assert values["L"] == "11" and values["AB"] == "27"
            assert [values[c] for c in ("AY", "AZ", "BA", "BB", "BC")] == [
                "1",
                "2",
                "3",
                "4",
                "5600",
            ]
        else:
            assert [values[c] for c in ("AO", "AP", "AQ")] == ["5600", "44", "45"]


@pytest.mark.parametrize(
    ("key", "row", "column", "wrong"),
    [
        ("summary", 1, 11, "种子糖(KG)"),
        ("summary", 1, 27, "总耗糖(正放)L"),
        ("summary", 1, 50, "加热前含量"),
        ("summary", 1, 51, "其他字段"),
        ("summary", 2, 50, "D"),
        ("summary", 2, 51, "C"),
        ("analysis", 0, 40, "单产T"),
        ("analysis", 0, 41, "停糖周期min"),
        ("analysis", 0, 42, "停糖周期H"),
    ],
)
def test_fa_online_headers_reject_wrong_units_or_columns(
    key: workbook.SheetKey, row: int, column: int, wrong: str
) -> None:
    sheet = _online_headers(key)
    sheet[row][column] = wrong
    with pytest.raises(AppException):
        workbook.project_sheet(key, sheet, [])


async def test_fa450_snapshot_versions_and_failed_refresh(
    monkeypatch: MonkeyPatch,
    db_session: AsyncSession,
) -> None:
    monkeypatch.setattr(workbook, "_SETTING", f"fa450_test_{uuid4().hex}")
    monkeypatch.setattr(workbook, "encrypt_secret", lambda _: "test-only-encrypted")
    monkeypatch.setattr(workbook, "decrypt_secret", lambda _: "test-only-secret")
    sheet_ids = {f"s{index}": key for index, key in enumerate(workbook._LAYOUT_HEADERS)}
    current_value = 0
    changed_header = False
    changed_while_reading = False
    token = f"synthetic{uuid4().hex}"

    async def request(client, method, path, **kwargs):
        assert method == "GET"
        if path.endswith("/get_node"):
            return {"node": {"obj_type": "sheet", "obj_token": token}}
        if path.endswith("/sheets/query"):
            return {
                "sheets": [
                    {"sheet_id": sid, "title": workbook._LAYOUT_HEADERS[key][0]}
                    for sid, key in sheet_ids.items()
                ]
            }
        key = sheet_ids[path.split("/")[-1].split("!")[0]]
        if "!A1:" in path:
            _, end, header_rows, *_ = workbook._LAYOUT_HEADERS[key]
            assert path.endswith(f"!A1:{end}{header_rows}")
            assert kwargs["params"]["valueRenderOption"] == "FormattedValue"
        rows = _online_headers(key)
        if key == "summary":
            if changed_header:
                rows[1][54] = "错误表头"
            data = [None] * 58
            data[14] = "304A-1"
            data[54] = (
                "=0"
                if kwargs["params"]["valueRenderOption"] == "Formula"
                else current_value
            )
            rows.append(data)
        revision = (
            2
            if changed_while_reading
            and kwargs["params"]["valueRenderOption"] == "Formula"
            else 1
        )
        return {"revision": revision, "valueRange": {"values": rows}}

    monkeypatch.setattr(workbook.FeishuClient, "request", request)
    app, _ = acceptance_app(
        router, monkeypatch, FA_FERMENTATION_PAGE, actions=("sync_config",)
    )
    connection = await db_session.connection()
    async with AsyncSession(
        bind=connection, join_transaction_mode="create_savepoint"
    ) as writable:
        app.dependency_overrides[get_db] = lambda: writable
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Dazah-Page-Key": FA_FERMENTATION_PAGE},
        ) as client:
            check = {
                "url": "https://example.feishu.cn/wiki/testnode?sheet=s0",
                "app_id": "cli_test450",
                "app_secret": "dummy",
            }
            probe = await client.post(f"{_PATH}/test", json=check)
            assert probe.status_code == 200
            assert probe.json()["data"] == {"kind": "sheets", "matched": 5}
            assert await workbook._setting(writable) is None
            configured = await client.put(
                _PATH,
                json={
                    "url": f"https://example.feishu.cn/sheets/{token}?sheet=s0",
                    "app_id": "cli_test450",
                    "app_secret": "dummy",
                },
            )
            assert configured.status_code == 200
            assert configured.json()["data"]["url"].endswith(token)
            assert "app_secret" not in configured.json()["data"]

            first = await client.post(f"{_PATH}/sync", json=check)
            assert first.status_code == 200
            data = first.json()["data"]
            version = data["version"]
            assert data["sync_runs"][0]["outcome"] == "updated"
            assert data["url"].endswith("/wiki/testnode")
            enabled = await client.put(
                _PATH, json={"auto_sync": True, "version": version}
            )
            assert enabled.status_code == 200
            assert enabled.json()["data"]["auto_sync"] is True
            check.pop("app_secret")
            check["url"] = f"https://example.feishu.cn/sheets/{token}"
            assert (await client.post(f"{_PATH}/test", json=check)).status_code == 200
            changed_header = True
            bad_headers = await client.post(f"{_PATH}/test", json=check)
            assert bad_headers.status_code == 422
            changed_header = False
            assert (await client.get(_PATH)).json()["data"] == enabled.json()["data"]
            stale = await client.put(
                _PATH,
                json={
                    "auto_sync": False,
                    "version": "00000000-0000-0000-0000-000000000001",
                },
            )
            assert stale.status_code == 409
            assert data["rows"] == [
                {
                    "section": "summary",
                    "row": 4,
                    "batch": "304A-1",
                    "values": {"O": "304A-1", "BC": "0"},
                    "formulas": {"BC": "=0"},
                }
            ]
            unchanged = await client.post(f"{_PATH}/sync")
            assert unchanged.json()["data"]["version"] == version

            current_value = 3
            second = await client.post(f"{_PATH}/sync")
            assert second.json()["data"]["version"] != version
            assert len(second.json()["data"]["versions"]) == 2
            historic = await client.get(_PATH, params={"version": version})
            assert historic.json()["data"]["rows"][0]["values"]["BC"] == "0"

            system_batch = f"TEST-{uuid4().hex[:8]}"
            writable.add(
                FermentationRecord(
                    batch_no=system_batch,
                    product_name="L-苯丙氨酸",
                    fermenter="302A",
                    entry_date=date(2026, 12, 11),
                )
            )
            await writable.flush()
            link = await client.put(
                f"{_PATH}/batch-link",
                json={
                    "system_batch": system_batch,
                    "source_batch": "304A-1",
                },
            )
            assert link.status_code == 200
            assert link.json()["data"]["links"] == {system_batch.upper(): "304A-1"}
            unlink = await client.put(
                f"{_PATH}/batch-link",
                json={
                    "system_batch": system_batch,
                    "source_batch": None,
                },
            )
            assert unlink.json()["data"]["links"] == {}

            changed_while_reading = True
            raced = await client.post(f"{_PATH}/sync")
            assert raced.status_code == 409
            changed_while_reading = False

            changed_header = True
            bad = await client.post(f"{_PATH}/sync")
            assert bad.status_code == 422
            current = await client.get(_PATH)
            assert current.json()["data"]["rows"][0]["values"]["BC"] == "3"
            assert len(current.json()["data"]["versions"]) == 2
            assert current.json()["data"]["sync_runs"][0]["outcome"] == "failed"
            changed_header = False
            current_value = 4
            # Simulate the next interval, outside the deduplication window.
            with monkeypatch.context() as clock:
                clock.setattr(workbook, "recent_runs", AsyncMock(return_value=[]))
                await workbook.run_scheduled_workbook(writable, workbook.fa450_layout())
            latest = (await client.get(_PATH)).json()["data"]
            assert latest["sync_runs"][0]["trigger"] == "scheduled"
            assert latest["rows"][0]["values"]["BC"] == "4"
            assert len(latest["versions"]) == 3


async def test_fa450_source_requires_103_and_sync_action(
    monkeypatch: MonkeyPatch,
) -> None:
    wrong_stage, _ = acceptance_app(router, monkeypatch, FA_EXTRACTION_PAGE)
    async with AsyncClient(
        transport=ASGITransport(app=wrong_stage), base_url="http://test"
    ) as client:
        assert (
            await client.get(_PATH, headers={"X-Dazah-Page-Key": FA_EXTRACTION_PAGE})
        ).status_code == 403

    read_only, _ = acceptance_app(router, monkeypatch, FA_FERMENTATION_PAGE)
    async with AsyncClient(
        transport=ASGITransport(app=read_only), base_url="http://test"
    ) as client:
        denied = await client.post(
            f"{_PATH}/sync", headers={"X-Dazah-Page-Key": FA_FERMENTATION_PAGE}
        )
        assert denied.status_code == 403
        denied = await client.post(
            f"{_PATH}/test",
            headers={"X-Dazah-Page-Key": FA_FERMENTATION_PAGE},
            json={"url": "https://example.feishu.cn/base/test", "app_id": "cli_test"},
        )
        assert denied.status_code == 403


async def test_base_probe_reads_fields_without_records(
    monkeypatch: MonkeyPatch, db_session: AsyncSession
) -> None:
    monkeypatch.setattr(workbook, "_SETTING", f"test_{uuid4().hex}")
    monkeypatch.setattr(workbook, "encrypt_secret", lambda _: "dummy")
    monkeypatch.setattr(workbook, "decrypt_secret", lambda _: "dummy")

    async def request(client, method, path, **kwargs):
        assert method == "GET"
        if path.endswith("/get_node"):
            return {"node": {"obj_type": "bitable", "obj_token": "sample"}}
        if path.endswith("/tables"):
            return {"items": [{"name": "FA发酵数据汇总", "table_id": "summary"}]}
        assert path.endswith("/fields")
        return {"items": [{"field_name": "发酵罐批"}, {"field_name": "BC"}]}

    monkeypatch.setattr(workbook.FeishuClient, "request", request)
    for prefix in ("base", "wiki"):
        probe = await workbook.probe_connection(
            db_session,
            workbook.Fa450Connection.model_validate(
                {
                    "url": f"https://example.feishu.cn/{prefix}/sample",
                    "app_id": "cli_test",
                    "app_secret": "dummy",
                }
            ),
        )
        assert probe.kind == "base" and probe.matched == 1
    assert await workbook._setting(db_session) is None
