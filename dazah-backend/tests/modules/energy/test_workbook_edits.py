from datetime import date
from io import BytesIO
from json import loads
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from openpyxl import load_workbook
from sqlalchemy import select

from app.core.database import get_db
from app.main import app
from app.modules.energy import entry_cards
from app.modules.energy.entry_card_schedule import EntryCardRun
from app.modules.energy.ledger_models import (
    EnergyImportBatch,
    EnergyLedgerRevision,
    EnergyNotificationRun,
)
from app.modules.energy.ledger_schemas import BotDefinition, WorkbookReport
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.ledger_workbook import EnergyWorkbookService
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User

PERIOD = {"year": 2092, "month": 2}
ROOT = "/api/v1/energy/reporting"


@pytest.fixture
async def workbook_client(db_session):
    actor = User(
        id=uuid4(),
        username=f"workbook-{uuid4().hex}",
        name="报表编辑测试",
        role="admin",
        status="active",
        auth_source="local",
        feishu_user_id="test-reader",
    )
    db_session.add(actor)
    await db_session.flush()

    async def user():
        return actor

    async def database():
        yield db_session

    app.dependency_overrides[get_current_user] = user
    app.dependency_overrides[get_db] = database
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={"X-Dazah-Page-Key": "energy:reports"},
        ) as client:
            yield client, actor
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_db, None)


def cell(day: int, column: int, kind: str, content: str):
    return {"day": day, "column": column, "input": {"kind": kind, "content": content}}


@pytest.mark.asyncio
async def test_monthly_workbook_routes_keep_formula_provenance_and_recalculate(
    workbook_client, db_session
):
    client, actor = workbook_client
    source, report = "A 计量输入", "蒸汽调整表"
    for name in (source, report):
        created = await client.post(f"{ROOT}/datasets", json={**PERIOD, "name": name})
        assert created.status_code == 200, created.text
        assert created.json()["data"]["custom"] is True
    duplicate = await client.post(
        f"{ROOT}/datasets", json={**PERIOD, "name": "a 计量输入"}
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["error_code"] == "ENERGY_WORKBOOK_NAME_EXISTS"
    invalid = await client.post(
        f"{ROOT}/datasets", json={**PERIOD, "name": "非法:名称"}
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["error_code"] == "ENERGY_WORKBOOK_NAME"

    empty = await client.get(f"{ROOT}/workbook", params={**PERIOD, "dataset": report})
    data = WorkbookReport.model_validate(empty.json()["data"])
    assert data.columns == [] and len(data.rows) == 29 and data.edit_version == 1
    source_patch = {**PERIOD, "dataset": source, "version": 1}
    saved = await client.put(
        f"{ROOT}/workbook",
        json={
            **source_patch,
            "fields": [{"column": 2, "label": "实测", "create": True}],
            "cells": [cell(1, 2, "number", "4"), cell(2, 2, "number", "0")],
        },
    )
    assert saved.status_code == 200, saved.text
    report_patch = {**PERIOD, "dataset": report, "version": 1}
    saved = await client.put(
        f"{ROOT}/workbook",
        json={
            **report_patch,
            "fields": [
                {"column": i, "label": name, "create": True}
                for i, name in enumerate(
                    ["开发验证：核算", "车间开发验证备注", "开发验证循环"], 2
                )
            ],
            "cells": [
                cell(
                    1,
                    2,
                    "formula",
                    "=IF('a 计量输入'!b2>0,ROUND(SUM('A 计量输入'!B2:B3)/3,2),0)",
                ),
                cell(1, 3, "text", "=备注"),
                cell(1, 4, "formula", "=D2"),
                cell(2, 2, "formula", "=IF(B2<>0,AVERAGE('A 计量输入'!B2:B6),0)"),
            ],
        },
    )
    assert saved.status_code == 200, saved.text
    assert [column["label"] for column in saved.json()["data"]["columns"]] == [
        "核算",
        "车间开发验证备注",
        "循环",
    ]
    first = saved.json()["data"]["rows"][0]["cells"]
    assert first["2"]["value"] == "1.33000000"
    assert first["2"]["edit_input"]["kind"] == "formula"
    assert first["3"]["edit_input"] == {"kind": "text", "content": "=备注"}
    assert first["4"]["status"] == "source_formula_cycle"
    assert saved.json()["data"]["rows"][1]["cells"]["2"]["value"] == "2.00000000"

    stale = await client.put(
        f"{ROOT}/workbook", json={**source_patch, "cells": [cell(1, 2, "number", "8")]}
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["error_code"] == "ENERGY_WORKBOOK_STALE"
    out_of_range = await client.put(
        f"{ROOT}/workbook",
        json={**source_patch, "version": 2, "cells": [cell(30, 2, "number", "8")]},
    )
    assert out_of_range.status_code == 422
    assert out_of_range.json()["detail"]["error_code"] == "ENERGY_WORKBOOK_CELL"
    saved = await client.put(
        f"{ROOT}/workbook",
        json={**source_patch, "version": 2, "cells": [cell(1, 2, "number", "9")]},
    )
    assert saved.status_code == 200, saved.text
    refreshed = await client.get(
        f"{ROOT}/workbook", params={**PERIOD, "dataset": report}
    )
    assert refreshed.json()["data"]["rows"][0]["cells"]["2"]["value"] == "3.00000000"
    other_month = await client.get(f"{ROOT}/datasets", params={**PERIOD, "month": 3})
    assert report not in [sheet["name"] for sheet in other_month.json()["data"]]
    audit_row = await db_session.scalar(
        select(EnergyLedgerRevision).where(
            EnergyLedgerRevision.entity_kind == "workbook_edit",
            EnergyLedgerRevision.version == 3,
            EnergyLedgerRevision.created_by == actor.id,
        )
    )
    assert audit_row.payload["before_cells"]["B2"]["content"] == "4"

    exported = await client.get(
        f"{ROOT}/workbook/export", params={**PERIOD, "dataset": report}
    )
    book = load_workbook(BytesIO(exported.content))
    assert [book[report][f"{letter}1"].value for letter in "BCD"] == [
        "核算",
        "车间开发验证备注",
        "循环",
    ]
    assert book[report]["B2"].value == 3
    assert "ROUND" in book[report]["B2"].comment.text
    assert book[report]["C2"].value == "=备注"
    assert book[report]["C2"].data_type == "s"
    book.close()


@pytest.mark.asyncio
async def test_feishu_reads_current_fields_and_rejects_a_stale_card(
    workbook_client, db_session, monkeypatch
):
    client, actor = workbook_client
    name = "月报卡片"
    assert (
        await client.post(f"{ROOT}/datasets", json={**PERIOD, "name": name})
    ).status_code == 200
    payload = {**PERIOD, "dataset": name, "version": 1}
    configured = await client.put(
        f"{ROOT}/workbook",
        json={
            **payload,
            "fields": [
                {
                    "column": 2,
                    "label": "开发验证 · 锅炉抄表",
                    "create": True,
                    "feishu_input": True,
                },
                {
                    "column": 3,
                    "label": "核算公式",
                    "create": True,
                    "feishu_input": True,
                },
            ],
            "cells": [cell(1, 3, "formula", "=B2*2")],
        },
    )
    assert configured.status_code == 200, configured.text
    day = date(2092, 2, 1)
    bot = BotDefinition(app_id="test", enabled=True, base_url="https://example.test")
    monkeypatch.setattr(entry_cards, "entry_actor", AsyncMock(return_value=actor))
    delivered = []
    for _ in range(2):
        record = EnergyNotificationRun(
            id=uuid4(),
            task_id=uuid4(),
            definition=EntryCardRun(
                dataset=name,
                reading_date=day,
                dispatch="manual",
                target=actor.id,
            ).model_dump(mode="json"),
        )
        _, card = await entry_cards.prepare_entry_card(db_session, record, bot)
        inputs = [
            element
            for element in loads(card)["body"]["elements"][1]["elements"]
            if element["tag"] == "input"
        ]
        assert [element["label"]["content"] for element in inputs] == ["锅炉抄表"]
        saved = EntryCardRun.model_validate(record.definition)
        assert saved.workbook_mode
        delivered.append(entry_cards._submission(saved, {inputs[0]["name"]: "7"}))
    edits = await EnergyWorkbookService(EnergyLedgerService(db_session, actor)).edits(
        day.year, day.month
    )
    await edits.apply_card(name, day, delivered[0])
    result = await client.get(f"{ROOT}/workbook", params={**PERIOD, "dataset": name})
    assert result.json()["data"]["rows"][0]["cells"]["3"]["value"] == "14.00000000"
    from app.core.exceptions import AppException

    with pytest.raises(AppException) as rejected:
        await edits.apply_card(name, day, delivered[1])
    assert rejected.value.status_code == 409


@pytest.mark.asyncio
async def test_numeric_report_without_meter_records_can_receive_feishu_readings(
    workbook_client, db_session, monkeypatch
):
    client, actor = workbook_client
    db_session.add(
        EnergyImportBatch(
            content_hash=uuid4().hex,
            status="imported",
            payload={
                "import_mode": "numbers",
                "periods": ["2092-02"],
                "sheets": [
                    {
                        "name": "空气码",
                        "headers": ["日期", "开发验证：主站〔B列〕", "自动换算"],
                        "cells": [
                            {"date": "2092-02-02", "column": 2, "value": "5"},
                            {
                                "date": "2092-02-02",
                                "column": 3,
                                "value": "10",
                                "formula": "=B3*2",
                            },
                        ],
                    }
                ],
            },
        )
    )
    await db_session.flush()
    day = date(2092, 2, 1)
    monkeypatch.setattr(entry_cards, "entry_actor", AsyncMock(return_value=actor))
    run = EnergyNotificationRun(
        id=uuid4(),
        definition=EntryCardRun(
            dataset="空气码",
            reading_date=day,
            dispatch="manual",
            target=actor.id,
        ).model_dump(mode="json"),
    )
    prepared = await entry_cards.prepare_entry_card(
        db_session, run, BotDefinition(app_id="test")
    )
    assert prepared is not None
    card = EntryCardRun.model_validate(run.definition)
    assert card.workbook_mode
    assert "主站" in prepared[1] and "自动换算" not in prepared[1]
    values = entry_cards._submission(card, {next(iter(card.fields)): "7"})
    edits = await EnergyWorkbookService(EnergyLedgerService(db_session, actor)).edits(
        day.year, day.month
    )
    await edits.apply_card("空气码", day, values)
    response = await client.get(
        f"{ROOT}/workbook", params={**PERIOD, "dataset": "空气码"}
    )
    report = WorkbookReport.model_validate(response.json()["data"])
    assert report.rows[0].cells["2"].value == 7
    assert report.rows[1].cells["2"].value == 5
