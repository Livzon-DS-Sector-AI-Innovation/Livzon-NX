"""Scoped production analysis via the actual ASGI routes."""

from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import load_workbook

from app.modules.production.fermentation_batch_actual_models import (
    FermentationBatchActual,
)
from app.modules.production.production_stage_access import (
    DR_EXTRACTION,
    MC_EXTRACTION,
    WORKSHOP_1012,
    WORKSHOP_1021,
    WORKSHOP_STATINS,
)
from tests.integration.test_fa_insights import (
    FA_EXTRACTION_PAGE,
    OVERVIEW,
    REVIEW,
    TODAY,
    URL,
    grant,
)
from tests.integration.test_fa_insights import (
    context as context,
)

BASE = "/api/v1/production/insights"


@pytest.mark.parametrize(
    "workshop,product,page",
    [
        ("101-2", "MC", WORKSHOP_1012),
        ("101-2", "LN", WORKSHOP_1012),
        ("102-1", "DR", WORKSHOP_1021),
        ("103", "MV", WORKSHOP_STATINS),
        ("103", "LV", WORKSHOP_STATINS),
        ("unassigned", "TY", None),
    ],
)
async def test_product_inquiry_and_actions_are_scoped(
    client, context, db_session, workshop, product, page
):
    grants, model, fa = context
    path = f"{BASE}/{workshop}/{product}"
    assert (await client.get(path)).status_code == 403
    grants[1] = grant(OVERVIEW, "production_fermentation", ["FA", product])
    if page:
        assert (await client.get(path)).status_code == 403
        grants.append(grant(page))
    batch = f"{product}-{10000 + uuid4().int % 89999}"
    db_session.add(
        FermentationBatchActual(
            product_code=product, batch_no=batch, dump_date=TODAY, yield_kg=0
        )
    )
    await db_session.flush()
    result = await client.get(path)
    assert result.status_code == 200, result.text[:150]
    data = result.json()["data"]
    assert (data["workshop"], data["product"], data["stage"]) == (
        workshop,
        product,
        "fermentation",
    )
    assert fa.batch_no not in str(data)
    item = next(x for x in data["current"] if x["signal"]["target"] == batch)
    ref = {"digest": item["digest"], "revision": 0}
    assert (await client.post(URL + "/analyze", json=ref)).status_code == 404
    assert (await client.post(path + "/analyze", json=ref)).status_code == 200
    assert product in str(model.await_args) and fa.batch_no not in str(model.await_args)
    updated = await client.post(
        path + "/review", json={**ref, "revision": 1, "review": REVIEW}
    )
    assert updated.status_code == 200
    ref["revision"] = 2
    assert (await client.post(path + "/approve", json=ref)).status_code == 200
    assert (
        await client.get(path + "/export", params={**ref, "revision": 3})
    ).status_code == 200
    assert (
        await client.get(URL + "/export", params={**ref, "revision": 3})
    ).status_code == 404
    assert batch in str((await client.get(path)).json()["data"]["library"])
    assert batch not in str((await client.get(URL)).json()["data"]["library"])
    dialogs = path + "/dialogues"
    model.reset_mock()
    for text in (
        "苯丙氨酸最近一批呢？",
        "查询 FA26329 的产量",
        "其他产品的产量也查一下",
    ):
        assert (
            await client.post(dialogs + "/ask", json={"question": text})
        ).status_code == 422
    model.assert_not_awaited()
    model.side_effect = [{"datasets": ["output"], "batches": [batch]}, {"text": "逐批"}]
    r = await client.post(dialogs + "/ask", json={"question": batch + " 放罐产量"})
    assert r.status_code == 200, r.text[:130]
    t = r.json()["data"]
    assert t["turns"][0]["answer"]["tables"][0]["stats"]["total"] == 0
    assert fa.batch_no not in str(model.await_args_list)
    key = t["thread"]["id"]
    other = URL + "/dialogues/" + key
    assert (await client.get(other)).status_code == 404
    assert (await client.get(other + "/export?sequence=1")).status_code == 404
    assert (
        await client.patch(other, json={"revision": 1, "title": "越权"})
    ).status_code == 404
    assert key not in (await client.get(URL + "/dialogues")).text
    assert (
        await client.post(other + "/review", json={"sequence": 1, "batch": batch})
    ).status_code == 404
    assert (
        await client.post(
            dialogs + "/" + key + "/review", json={"sequence": 1, "batch": batch}
        )
    ).status_code == 200
    book = await client.get(dialogs + "/" + key + "/export?sequence=1")
    assert product in load_workbook(BytesIO(book.content)).active.title
    grants[1] = grant(OVERVIEW, "production_fermentation", ["FA"])
    assert (await client.get(dialogs + "/" + key)).status_code == 403


@pytest.mark.parametrize(
    "workshop,product,page",
    [
        ("201-2-mc", "MC", MC_EXTRACTION),
        ("201-3", "DR", DR_EXTRACTION),
        ("203", "FA", FA_EXTRACTION_PAGE),
        ("unassigned", "FL", None),
    ],
)
async def test_nonfermentation_scopes_have_no_fermentation_data(
    client, context, workshop, product, page
):
    grants, model, fa = context
    path = f"{BASE}/{workshop}/{product}"
    assert (await client.get(path)).status_code == 403
    grants[1] = grant(OVERVIEW, "production_extraction", [product])
    if page:
        grants.append(grant(page))
    r = await client.get(path)
    assert r.status_code == 200, r.text[:180]
    assert fa.batch_no not in r.text
    available = (await client.get(path + "/dialogues")).json()["data"]["available"]
    assert not set(available) & {"fa450", "missing", "output", "equipment", "ledger"}
    model.return_value = {"datasets": ["output"]}
    assert (
        await client.post(path + "/dialogues/ask", json={"question": "查询记录"})
    ).status_code == 403
    assert (await client.get(URL)).status_code == 403


async def test_extraction_dual_permissions_and_private_history(
    client, context, db_session
):
    from app.modules.production.mc_crude_extract_models import FermentationLiquid

    grants, model, fa = context
    grants[1] = grant(OVERVIEW, "all", ["MC"])
    grants.extend([grant(MC_EXTRACTION), grant(WORKSHOP_1012)])
    number = "MC-101-" + str(10000 + uuid4().int % 89999)
    db_session.add(
        FermentationLiquid(
            batch_no=number,
            workshop="101",
            year=TODAY.year,
            product_qty=12.5,
            create_date=TODAY,
            remarks="不应外发的原文",
        )
    )
    await db_session.flush()
    path = BASE + "/201-2-mc/MC/dialogues"
    model.side_effect = [
        {"datasets": ["receipts"], "batches": [number]},
        {"text": "99999 kg 来自其他产品"},
    ]
    reply = await client.post(path + "/ask", json={"question": number + "的产品量"})
    assert reply.status_code == 200, reply.text[:120]
    body = reply.json()["data"]
    answer = body["turns"][0]["answer"]
    assert answer["tables"][0]["stats"]["total"] == 12.5
    assert "99999 kg" not in answer["interpretation"]
    assert "不应外发" not in str(model.await_args_list)
    key = body["thread"]["id"]
    other = BASE + "/101-2/MC/dialogues"
    assert key not in (await client.get(other)).text
    assert (await client.get(other + "/" + key)).status_code == 404
    assert (
        await client.post(
            other + "/ask",
            json={"question": "上一批呢", "thread_id": key, "revision": 1},
        )
    ).status_code == 404
    assert (await client.delete(other + "/" + key + "?revision=1")).status_code == 403
    grants[0] = grant("production:insights", actions=["delete"])
    assert (await client.delete(other + "/" + key + "?revision=1")).status_code == 404
    assert (await client.get(path + "/" + key)).status_code == 200
    assert fa.batch_no not in str(model.await_args_list)


async def test_dr_scope_and_follow_up(client, context, db_session):
    from app.modules.production.dr_models import DrFermentationBatch

    grants, model, _ = context
    grants[1] = grant(OVERVIEW, "production_extraction", ["DR"])
    grants.append(grant(DR_EXTRACTION))
    numbers = ["DR-77000018", "DR-77000019"]
    db_session.add_all(
        [
            DrFermentationBatch(batch_no=n, workshop=w, tank_date="2025.02.23")
            for n, w in zip(numbers, ["201-3", "102-1"], strict=True)
        ]
    )
    await db_session.flush()
    path = BASE + "/201-3/DR/dialogues/ask"
    model.side_effect = [
        {"datasets": ["receipts"], "batches": numbers},
        {"text": "逐批"},
        {"datasets": ["receipts"], "group": "month", "batches": numbers},
        {"text": "分组"},
    ]
    first = await client.post(
        path, json={"question": "这两个批号" + ",".join(numbers) + "接收记录"}
    )
    assert first.status_code == 200
    key = first.json()["data"]["thread"]["id"]
    reply = await client.post(
        path, json={"question": "改为按月统计", "thread_id": key, "revision": 1}
    )
    second = reply.json()["data"]["turns"][-1]["answer"]["tables"][0]
    assert second["stats"]["count"] == 1 and second["stats"]["total"] is None
    assert second["groups"][0]["label"] == "2025-02"
    assert second["rows"][0]["batch"] == numbers[0]


async def test_premix_does_not_count_planned_or_unconfirmed(
    client, context, db_session, monkeypatch
):
    from unittest.mock import AsyncMock

    from app.modules.production import fl_board_api
    from app.modules.production.fl_models import FlBatch

    grants, model, _ = context
    grants[1] = grant(OVERVIEW, "production_extraction", ["FL"])
    batch = "FL-5100999"
    db_session.add(FlBatch(batch_no=batch, order_date=TODAY, inbound_date=TODAY))
    await db_session.flush()
    warehouse = AsyncMock(
        return_value=[
            {"batch_no": batch, "confirmed": c, "qty": qty, "inbound_date": TODAY}
            for c, qty in [(True, 7), (True, 3), (False, 550)]
        ]
    )
    monkeypatch.setattr(fl_board_api, "_warehouse_rows", warehouse)
    path = BASE + "/unassigned/FL/dialogues/ask"
    model.side_effect = [
        {"datasets": ["flow", "inbound"], "batches": [batch]},
        {"text": "99999 kg"},
        {"datasets": ["inbound"]},
    ]
    response = await client.post(
        path, json={"question": "查" + batch + "计划和实际入库"}
    )
    assert response.status_code == 200, response.text[:120]
    answer = response.json()["data"]["turns"][0]["answer"]
    flow, inbound = answer["tables"]
    assert flow["stats"]["total"] is None
    assert inbound["stats"]["count"] == 1 and inbound["stats"]["total"] == 10
    assert "99999" not in answer["interpretation"]
    warehouse.return_value = None
    assert (await client.post(path, json={"question": "入库"})).status_code == 424


async def test_composite_registered_once_with_drilldown(client, context, db_session):
    grants, model, _ = context
    grants[1] = grant(OVERVIEW, "production_fermentation", ["MV"])
    grants.append(grant(WORKSHOP_STATINS))
    numbers = ["MV-71001/002", "MV-71003", "MV-71004"]
    for n, kg in zip(numbers, [40.25, 30.5, 20], strict=True):
        db_session.add(
            FermentationBatchActual(
                product_code="MV", batch_no=n, dump_date=TODAY, yield_kg=kg
            )
        )
    await db_session.flush()
    path = BASE + "/103/MV/dialogues/ask"
    model.side_effect = [
        {"datasets": ["output"], "batches": numbers},
        {"text": "逐批"},
        {"text": "逐批"},
    ]
    first = await client.post(path, json={"question": "列出产量" + ",".join(numbers)})
    assert first.status_code == 200
    body = first.json()["data"]
    assert body["turns"][0]["answer"]["tables"][0]["stats"]["total"] == 90.75
    reply = await client.post(
        path,
        json={
            "question": "去掉MV-71001/002，剩下的两批产量？",
            "thread_id": body["thread"]["id"],
            "revision": 1,
        },
    )
    assert reply.status_code == 200
    second = reply.json()["data"]["turns"][-1]["answer"]["tables"][0]
    assert second["stats"]["count"] == 2 and second["stats"]["total"] == 50.5
    assert (
        {g["label"] for g in second["groups"]}
        == {r["batch"] for r in second["rows"]}
        == set(numbers[1:])
    )
