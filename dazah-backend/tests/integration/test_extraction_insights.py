"""The real API must isolate the seven extraction scopes before any model call."""

from datetime import date, datetime, timedelta
from io import BytesIO
from uuid import uuid4

import pytest
from openpyxl import load_workbook

from app.modules.production.fermentation_board_service import unified_accounting_period
from app.modules.production.insight_signals import BEIJING
from app.modules.production.models import ProductionPlan
from app.modules.production.production_stage_access import DR_EXTRACTION, MC_EXTRACTION
from app.modules.warehouse.models import MaterialPageRow, MaterialPageSnapshot
from app.platform.identity.schemas import (
    PageDataScopeInput,
    PagePermissionRoleSourceOut,
)
from tests.integration.test_fa_insights import (
    FA_EXTRACTION_PAGE,
    OVERVIEW,
    REVIEW,
    TODAY,
    grant,
)
from tests.integration.test_fa_insights import context as context

ROOT = "/api/v1/production/insights"
PENDING = f"{ROOT}/pending-extract"
ALL = [
    ("203", "FA", FA_EXTRACTION_PAGE),
    ("201-2-mc", "MC", MC_EXTRACTION),
    ("201-3", "DR", DR_EXTRACTION),
    *(("pending-extract", product, None) for product in ("LV", "MV", "TY", "LN")),
]


@pytest.mark.parametrize("area,product,page", ALL)
async def test_each_extraction_scope_requires_its_product_stage_and_page(
    client, context, area, product, page
):
    grants, model, _ = context
    url = f"{ROOT}/{area}/{product}"
    grants[1] = grant(OVERVIEW, "production_fermentation", [product])
    assert (await client.get(url)).status_code == 403
    grants[1] = grant(OVERVIEW, "production_extraction", [product])
    if page:
        assert (await client.get(url)).status_code == 403
        grants.append(grant(page))
    response = await client.get(url)
    assert response.status_code == 200
    board = response.json()["data"]
    assert (board["product"], board["stage"]) == (product, "extraction")
    assert board["source_access"] == ["production"]
    keys = (await client.get(url + "/dialogues")).json()["data"]["available"]
    assert {"extract_plan", "reported", "finished", "confirmed", "unconfirmed"} <= set(
        keys
    )
    assert not set(keys) & {"output", "equipment", "photo", "schedule", "inbound"}
    assert ("receipts" in keys) == bool(page)
    if not page:
        model.return_value = {"datasets": ["receipts"]}
        assert (
            await client.post(url + "/dialogues/ask", json={"question": "查接收"})
        ).status_code == 403
        assert (await client.get(f"{ROOT}/203/{product}")).status_code == 404
    grants[1] = grant(
        OVERVIEW, "production_extraction", ["MV" if product != "MV" else "LV"]
    )
    assert (await client.get(url + "/dialogues")).status_code == 403


async def test_no_cross_product_stage_or_private_history(client, context, db_session):
    grants, model, _ = context
    grants[1] = grant(OVERVIEW, "all", ["TY", "MV"])
    db_session.add(
        ProductionPlan(
            product_name="L-色氨酸",
            workshop="提炼车间",
            plan_date=TODAY,
            unit="kg",
            planned_yield=123,
        )
    )
    await db_session.flush()
    model.side_effect = [{"datasets": ["extract_plan"]}, {"text": "概况"}]
    url = f"{PENDING}/TY/dialogues"
    r = await client.post(url + "/ask", json={"question": "查询提炼计划"})
    assert r.status_code == 200
    body = r.json()["data"]
    key = body["thread"]["id"]
    assert body["turns"][0]["answer"]["tables"][0]["stats"]["total"] == 123
    for other in (f"{ROOT}/unassigned/TY/dialogues", f"{PENDING}/MV/dialogues"):
        assert key not in (await client.get(other)).text
        assert (await client.get(other + "/" + key)).status_code == 404
        assert (
            await client.get(other + "/" + key + "/export?sequence=1")
        ).status_code == 404
        assert (
            await client.post(
                other + "/ask",
                json={"question": "再看明细", "thread_id": key, "revision": 1},
            )
        ).status_code == 404
    grants[1] = grant(OVERVIEW, "production_fermentation", ["TY"])
    assert (await client.get(url + "/" + key)).status_code == 403
    assert (await client.get(url + "/" + key + "/export?sequence=1")).status_code == 403
    assert model.await_count == 2


def inbound(name, workshop, kg, number, confirmed=True, day=TODAY):
    return {
        "产品名称": name,
        "生产车间": workshop,
        "入库数量（KG）": kg,
        "入库量": kg,
        "入库日期": int(
            datetime.combine(day, datetime.min.time(), tzinfo=BEIJING).timestamp()
            * 1000
        ),
        "入库标签批号": number,
        "入库确认": confirmed,
        "备注": "原始备注不能发送",
    }


async def warehouse(db, rows, detail=False, age=0):
    page = "product-inbound-detail" if detail else "product-inbound-ledger"
    snap = MaterialPageSnapshot(
        page_key=page,
        page_title="成品",
        table_name="成品",
        table_id=page,
        last_synced_at=datetime.now(BEIJING) - timedelta(hours=age),
    )
    db.add(snap)
    await db.flush()
    for index, cells in enumerate(rows):
        db.add(
            MaterialPageRow(
                page_snapshot_id=snap.id,
                source_record_id=str(index),
                row_order=index,
                cells=cells,
            )
        )
    await db.flush()


async def test_original_insight_role_must_authorize_product_for_each_action(
    client, context
):
    grants, model, _ = context
    grants[1] = grant(OVERVIEW, "production_extraction", ["MV", "LV", "LN"])
    page = grants[0]
    page.source = "role"
    page.role_sources = [
        PagePermissionRoleSourceOut(
            role_id=uuid4(),
            role_name=code,
            permissions=permissions,
            sensitive_actions=actions,
            visible_sections=[code],
            data_scope=PageDataScopeInput(scope_type="all"),
        )
        for code, permissions, actions in [
            ("LV", ["access", "query"], []),
            ("MV", ["access", "query", "operate"], ["approve", "sensitive_export"]),
        ]
    ]
    r = await client.get(PENDING + "/LV")
    assert r.status_code == 200
    assert not any(
        r.json()["data"][k] for k in ("can_operate", "can_export", "can_approve")
    )
    reply = await client.post(
        PENDING + "/LV/dialogues/ask", json={"question": "查计划"}
    )
    assert reply.status_code == 403
    assert (await client.get(PENDING + "/LN")).status_code == 403
    other = (await client.get(PENDING + "/MV")).json()["data"]
    assert other["can_approve"] and other["can_export"] and other["can_operate"]
    page.sensitive_actions.append("delete")
    page.role_sources[0].permissions.append("operate")
    page.role_sources[0].sensitive_actions.append("delete")
    for code, access in [("LV", True), ("MV", False)]:
        assert (await client.get(PENDING + "/" + code)).json()["data"][
            "can_delete"
        ] == access
    assert (
        await client.delete(PENDING + f"/MV/dialogues/{uuid4()}?revision=1")
    ).status_code == 403
    model.assert_not_awaited()


async def test_issue_review_export_and_library_remain_scoped(
    client, context, db_session
):
    grants, model, _ = context
    grants[1] = grant(OVERVIEW, "all", ["TY", "MV"])
    url = PENDING + "/TY"
    name = "L-色氨酸"
    start, end = unified_accounting_period(TODAY)
    db_session.add(
        ProductionPlan(
            product_name=name,
            workshop="提炼车间",
            plan_date=end.replace(day=1),
            unit="kg",
            planned_yield=400,
            actual_completion=121,
        )
    )
    valid = inbound(name, "", 50, "TY24001")
    await warehouse(
        db_session,
        [
            valid,
            inbound(name, "103车间", 718888, "TY24002"),
            inbound(name, "", 718889, "TY24003") | {"工段": "发酵"},
            inbound("美伐他汀", "", 718890, "MV24004"),
        ],
        age=800,
    )
    await warehouse(
        db_session,
        [valid, valid, inbound(name, "", 80, "TY24003", False)],
        True,
        age=800,
    )
    r = await client.get(url)
    assert r.status_code == 200
    board = r.json()["data"]
    card = board["extraction"]
    assert card["start"] == start.isoformat() and card["end"] == end.isoformat()
    assert (card["inbound"], card["completion"], card["gap"], card["pending"]) == (
        50,
        12.5,
        350,
        1,
    )
    assert (
        card["last_inbound"] == TODAY.isoformat()
        and card["ledger_synced"]
        and card["detail_synced"]
    )
    titles = {i["signal"]["title"]: i["digest"] for i in board["current"]}
    assert {
        "核对相同入库明细",
        "成品入库待确认",
        "计划表与仓储入库量有差异",
    } <= titles.keys()
    assert not any("同步" in name or "过期" in name for name in titles)
    ref = {"digest": titles["计划表与仓储入库量有差异"], "revision": 0}
    assert (await client.post(url + "/analyze", json=ref)).status_code == 200
    assert "统计月份" in str(model.await_args)
    assert "71888" not in str(model.await_args)
    ref["revision"] = 1
    assert (
        await client.post(url + "/review", json={**ref, "review": REVIEW})
    ).status_code == 200
    ref["revision"] = 2
    for other in [PENDING + "/MV", ROOT + "/unassigned/TY"]:
        assert (await client.post(other + "/approve", json=ref)).status_code == 404
        assert (await client.get(other + "/export", params=ref)).status_code == 404
    assert (await client.post(url + "/approve", json=ref)).status_code == 200
    ref["revision"] = 3
    assert (await client.get(url + "/export", params=ref)).status_code == 200
    assert (await client.get(url)).json()["data"]["library"][0]["digest"] == ref[
        "digest"
    ]
    assert ref["digest"] not in (await client.get(PENDING + "/MV")).text
    grants[1] = grant(OVERVIEW, "production_fermentation", ["TY"])
    assert (await client.get(url + "/export", params=ref)).status_code == 403


async def test_seven_product_ledger_isolation_and_comparison(
    client, context, db_session
):
    from app.modules.production.insight_scope import resolve

    grants, model, _ = context
    grants[1] = grant(OVERVIEW, "production_extraction", [p for _, p, _ in ALL])
    rows = []
    for index, (route, code, page) in enumerate(ALL):
        scope = resolve(route, code)
        if page:
            grants.append(grant(page))
        amount = 1000 + index
        site = scope.site if page else ""
        rows.append(
            inbound(scope.name, site, amount, code + "24001", day=date(2024, 1, 9))
        )
        rows.append(
            inbound(
                scope.name, site, amount - 100, code + "23001", day=date(2023, 1, 5)
            )
        )
        rows.append(inbound(scope.name, "103车间", 80000, code + "24002"))
    await warehouse(db_session, rows)
    await warehouse(db_session, rows, True)
    for index, (route, code, _) in enumerate(ALL):
        url = f"{ROOT}/{route}/{code}/dialogues/ask"
        model.side_effect = [
            {
                "datasets": ["finished", "confirmed"],
                "group": "month",
                "start": "2024-01-01",
                "end": "2024-01-31",
                "compare": {"start": "2023-01-01", "end": "2023-01-31"},
            },
            {"text": "概况"},
        ]
        r = await client.post(
            url, json={"question": "2024年1月按月比较去年同期入库总账和已确认明细"}
        )
        assert r.status_code == 200
        answer = r.json()["data"]["turns"][0]["answer"]
        assert "增加 100.00 kg" in answer["summary"]
        for i, t in enumerate(answer["tables"]):
            amount = 1000 + index - 100 * (i % 2)
            assert (
                t["stats"]["total"]
                == t["groups"][0]["total"]
                == t["rows"][0]["kg"]
                == amount
            )
            assert t["stats"]["count"] == 1
            if t["source"] == "confirmed":
                assert t["rows"][0]["batch"].startswith(code)


async def test_kg_and_period_provenance_and_foreign_rows(client, context, db_session):
    grants, model, _ = context
    grants[1] = grant(OVERVIEW, "production_extraction", ["FA"])
    grants.append(grant(FA_EXTRACTION_PAGE))
    url = f"{ROOT}/203/FA"
    name = "L-苯丙氨酸"
    for area, unit, qty in [
        ("203车间", "KG", 200),
        ("203三车间", "kg", 99991),
        ("103发酵车间", "kg", 99992),
        ("203车间", "批", 99993),
    ]:
        db_session.add(
            ProductionPlan(
                product_name=name,
                workshop=area,
                plan_date=date(2024, 1, 1),
                unit=unit,
                planned_yield=qty,
                actual_completion=110,
            )
        )
    rows = [
        inbound(name, "203", 80, "FA24001", day=date(2023, 12, 27)),
        inbound(name, "203车间", 20, "FA24001", day=date(2024, 1, 12)),
        inbound(name, "203三车间", 99994, "FA24003"),
        inbound("美伐他汀", "203", 99995, "MV24001"),
    ]
    await warehouse(db_session, rows)
    await warehouse(
        db_session,
        rows + [inbound(name, "203", 30, "FA24002", False, date(2024, 1, 13))],
        True,
    )
    model.side_effect = [
        {
            "datasets": ["extract_plan", "reported", "finished"],
            "start": "2024-01-01",
            "end": "2024-01-31",
            "group": "month",
        },
        {"text": "虚构结果 99999"},
        {"datasets": ["confirmed"]},
        {"text": "逐批"},
        {"datasets": ["unconfirmed"]},
        {"text": "明细"},
    ]
    reply = await client.post(
        url + "/dialogues/ask",
        json={"question": "2024年1月提炼计划、实际完成和仓储入库完成率"},
    )
    assert reply.status_code == 200
    body = reply.json()["data"]
    ans = body["turns"][0]["answer"]
    assert [t["stats"]["total"] for t in ans["tables"]] == [200, 110, 100]
    assert "50.00%" in ans["summary"] and "99999" not in ans["interpretation"]
    assert ans["tables"][2]["groups"][0]["label"] == "2024-01"
    key = body["thread"]["id"]
    for rev, question, value in [(1, "这些入库明细呢", 100), (2, "还有未确认的吗", 30)]:
        r = await client.post(
            url + "/dialogues/ask",
            json={"thread_id": key, "revision": rev, "question": question},
        )
        assert r.status_code == 200
        ans = r.json()["data"]["turns"][-1]["answer"]
        assert ans["tables"][0]["stats"]["total"] == value
        assert ans["plan"]["start"] == "2024-01-01"
    book = await client.get(url + "/dialogues/" + key + "/export?sequence=1")
    assert book.status_code == 200
    assert "50.00%" in str(load_workbook(BytesIO(book.content)).active["B1"].value)
    for rejected in (
        "99991",
        "99992",
        "99993",
        "99994",
        "99995",
        "原始备注不能发送",
        "FA24003",
        "MV24001",
    ):
        assert rejected not in str(model.await_args_list)
