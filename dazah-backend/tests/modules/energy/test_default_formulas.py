"""Default monthly report formulas via the real workbook endpoints."""

from copy import deepcopy
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.modules.energy.ledger_default_formulas import october_formulas
from app.modules.energy.ledger_models import EnergyImportBatch
from app.modules.energy.ledger_report_headers import report_headers
from app.modules.energy.ledger_schemas import WorkbookReport
from tests.modules.energy.test_workbook_edits import ROOT
from tests.modules.energy.test_workbook_edits import workbook_client as workbook_client


async def report(client: AsyncClient, dataset: str, month: int = 2) -> WorkbookReport:
    response = await client.get(
        f"{ROOT}/workbook", params={"year": 2092, "month": month, "dataset": dataset}
    )
    assert response.status_code == 200
    return WorkbookReport.model_validate(response.json()["data"])


async def enter(
    client: AsyncClient,
    dataset: str,
    edits: list[tuple[int, int, int]],
    month: int = 2,
    version: int = 0,
) -> None:
    response = await client.put(
        f"{ROOT}/workbook",
        json={
            "year": 2092,
            "month": month,
            "dataset": dataset,
            "version": version,
            "reason": "核实读数",
            "cells": [
                {
                    "day": day,
                    "column": column,
                    "input": {"kind": "number", "content": str(value)},
                }
                for day, column, value in edits
            ],
        },
    )
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_new_month_raw_inputs_drive_reports_and_month_end(workbook_client):
    client, _ = workbook_client
    empty = await report(client, "日用量")
    assert empty.available_count == 0
    assert empty.rows[0].cells["6"].provenance["formula"] == "=电量!B2"
    await enter(
        client,
        "电量",
        [
            (1, 44, 80),
            (1, 45, 30),
            (1, 14, 20),
            (1, 40, 77),
            (14, 14, 33),
            (15, 14, 66),
        ],
    )
    power = await report(client, "电量")
    assert [power.rows[0].cells[str(c)].value for c in (2, 41, 42, 43)] == [
        110,
        20,
        90,
        110,
    ]
    assert power.rows[1].cells["41"].value is None
    assert (await report(client, "101车间")).rows[14].cells["3"].value == 33
    await enter(
        client,
        "蒸汽码",
        [(1, 29, 100), (2, 29, 130), (1, 30, 50), (2, 30, 60), (29, 29, 500)],
    )
    day = (await report(client, "日用量")).rows[0].cells
    assert [day[str(j)].value for j in range(2, 7)] == [
        30,
        10,
        40,
        Decimal("0.25"),
        110,
    ]
    assert (await report(client, "蒸汽量")).rows[-1].cells["2"].value is None
    await enter(client, "蒸汽码", [(1, 29, 568)], month=3)
    assert (await report(client, "蒸汽量")).rows[-1].cells["2"].value == 68
    assert (await report(client, "日用量")).rows[-1].cells["2"].value == 68
    await enter(client, "电量", [(1, 44, 0)], version=1)
    assert (await report(client, "日用量")).rows[0].cells["6"].value == 30


@pytest.mark.asyncio
async def test_legacy_value_only_reports_recompute_without_mutating_import(
    workbook_client, db_session
):
    client, _ = workbook_client

    def sheet(name, items):
        return {
            "name": name,
            "headers": report_headers(name),
            "cells": [
                {"column": column, "date": f"2092-02-{day:02}", "value": str(value)}
                for day, column, value in items
            ],
        }

    payload = {
        "import_mode": "numbers",
        "periods": ["2092-02"],
        "sheets": [
            sheet("空气码", [(d, c, c * 10 + d) for d in (1, 2) for c in range(2, 6)]),
            sheet("空气量", [(1, 2, 900), (1, 3, 950)]),
            sheet("101车间", [(1, 6, 888)]),
            sheet("日用量", [(1, 8, 777)]),
        ],
    }
    original = deepcopy(payload)
    batch = EnergyImportBatch(
        content_hash=uuid4().hex * 2, status="imported", payload=payload
    )
    db_session.add(batch)
    await db_session.flush()
    assert (await report(client, "日用量")).rows[0].cells["8"].value == 4
    assert (await report(client, "101车间")).rows[0].cells["6"].value == 1
    await enter(client, "空气码", [(2, 2, 30)])
    assert (await report(client, "日用量")).rows[0].cells["8"].value == 12
    assert (await report(client, "101车间")).rows[0].cells["6"].value == 9
    assert batch.payload == original


def test_october_variants_use_monthly_grid_rows():
    assert all(
        sum(len(cols) for cols in october_formulas(d).values()) == 147
        for d in range(1, 32)
    )
    assert october_formulas(31)["203-3车间"]["B"] == "电量!V30+电量!AI30"
    assert october_formulas(24)["201-1车间"]["F"] == "冰水量!L25-冰水量!R25"
    assert october_formulas(25)["201-1车间"]["F"] == "冰水量!D26"
    assert october_formulas(27)["冰水量"]["B"].endswith("+N28")
    assert october_formulas(28)["冰水量"]["B"].endswith("+L29")
    assert october_formulas(30)["蒸汽量"]["AI"] == "W31-X31-Y31"
    assert (
        october_formulas(2)["蒸汽量"]["AF"]
        == "(蒸汽码!AG4-蒸汽码!AG3)*1000*3600/2756.4/1000"
    )


@pytest.mark.asyncio
async def test_default_guards_and_override_restore(workbook_client):
    client, _ = workbook_client
    await enter(client, "饮用水码", [(1, 2, 17), (2, 2, 12), (3, 2, 12)])
    water = await report(client, "饮用水量")
    assert water.rows[0].cells["4"].status == "reading_rollback"
    assert water.rows[0].cells["4"].value is None
    assert water.rows[1].cells["4"].value == 0
    await enter(client, "电量", [(1, 44, 10), (1, 45, 20), (1, 39, 0)])
    power = await report(client, "电量")
    assert power.rows[0].cells["41"].value == 0
    assert power.rows[1].cells["43"].value is None
    patch = {
        "year": 2092,
        "month": 2,
        "dataset": "电量",
        "version": 1,
        "cells": [
            {"day": 1, "column": 2, "input": {"kind": "number", "content": "42"}}
        ],
    }
    assert (await client.put(f"{ROOT}/workbook", json=patch)).status_code == 422
    patch["reason"] = "确认覆盖"
    assert (await client.put(f"{ROOT}/workbook", json=patch)).status_code == 200
    assert (await report(client, "日用量")).rows[0].cells["6"].value == 42
    patch.update(version=2, cells=[{"day": 1, "column": 2, "input": None}])
    assert (await client.put(f"{ROOT}/workbook", json=patch)).status_code == 200
    assert (await report(client, "日用量")).rows[0].cells["6"].value == 30
