"""Personal conversations against the dedicated PostgreSQL and real access checks."""

from io import BytesIO
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from openpyxl import load_workbook

from app.core.llm import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.main import app
from app.modules.production import inquiry_model
from app.modules.production.insight_service import PAGE
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User
from tests.integration.test_fa_insights import (
    FA_EXTRACTION_PAGE,
    OVERVIEW,
    URL,
    grant,
)
from tests.integration.test_fa_insights import (
    context as context,
)

BASE = URL + "/dialogues"


async def ask(client, model, batch, keys=None):
    model.side_effect = [
        {"datasets": keys or ["output"], "batches": [batch]},
        {"text": "请核对该批登记。"},
    ]
    r = await client.post(BASE + "/ask", json={"question": batch + " 的放罐产量"})
    assert r.status_code == 200, r.text[:350]
    return r.json()["data"]


async def test_round_trip_dialogue_and_read_only_sources(client, context):
    grants, model, actual = context
    batch = actual.batch_no
    assert inquiry_model.llm_client.chat_json is model
    result = await ask(client, model, batch)
    first = result["turns"][0]["answer"]
    assert first["tables"][0]["stats"]["total"] == 0
    assert first["tables"][0]["rows"][0]["batch"] == batch
    assert "712347" not in str(model.await_args_list)
    assert "外发人员" not in str(model.await_args_list)
    assert "LV" + batch not in str(model.await_args_list)
    assert all(
        c.kwargs["model_selection"].production_insights
        and c.kwargs["model_selection"].internal_only
        for c in model.await_args_list
    )
    header = result["thread"]
    path = BASE + "/" + header["id"]
    assert (await client.get(path)).json()["data"] == result
    assert (await client.get(BASE)).json()["data"]["threads"] == [header]
    model.side_effect = [
        {"datasets": ["output"], "batches": [batch], "group": "month"},
        LLMOutputError("private"),
    ]
    payload = {"question": "按月呢", "thread_id": header["id"], "revision": 1}
    reply = await client.post(BASE + "/ask", json=payload)
    assert reply.status_code == 200
    assert batch in str(model.await_args_list[-2])
    assert "暂不可用" in reply.json()["data"]["turns"][-1]["answer"]["interpretation"]
    assert (await client.post(BASE + "/ask", json=payload)).status_code == 409
    assert len((await client.get(path + "?before=2")).json()["data"]["turns"]) == 1
    download = await client.get(path + "/export?sequence=1")
    assert download.status_code == 200
    assert batch in str(list(load_workbook(BytesIO(download.content)).active.values))
    grants[0] = grant(PAGE)
    assert (await client.get(path + "/export?sequence=1")).status_code == 403
    assert (
        await client.patch(path, json={"revision": 2, "title": "月报"})
    ).status_code == 200
    assert (await client.delete(path + "?revision=3")).status_code == 403
    grants[0] = grant(PAGE, actions=["delete"])
    assert (await client.delete(path + "?revision=2")).status_code == 409
    assert (await client.delete(path + "?revision=3")).status_code == 200
    assert (await client.get(path)).status_code == 404
    assert not (await client.get(BASE)).json()["data"]["threads"]


async def test_transfer_shares_only_verified_fact(client, context, db_session):
    _, model, actual = context
    result = await ask(client, model, actual.batch_no)
    path = BASE + "/" + result["thread"]["id"] + "/review"
    data = {"sequence": 1, "batch": actual.batch_no}
    assert (
        await client.post(path, json={**data, "batch": "FA00000"})
    ).status_code == 422
    r = await client.post(path, json=data)
    assert r.status_code == 200, r.text[:200]
    item = r.json()["data"]
    assert item["signal"]["kind"] == "问数核查" and item["analysis"] is None
    assert (await client.post(path, json=data)).json()["data"]["digest"] == item[
        "digest"
    ]
    board = (await client.get(URL)).json()["data"]
    assert item in board["current"]
    review = {
        "digest": item["digest"],
        "revision": 1,
        "review": {"outcome": "误报", "reason": "已核实", "action": "关闭"},
    }
    assert (await client.post(URL + "/review", json=review)).status_code == 200
    actual.yield_kg = 100
    await db_session.flush()
    assert (await client.post(path, json=data)).status_code == 409


@pytest.mark.parametrize(
    "revoke", ["another_admin", "another_user", "anomaly", "203", "MV", "extraction"]
)
async def test_cannot_replay_old_dialogue_after_access_change(
    client, context, monkeypatch, revoke
):
    grants, model, actual = context
    grants.append(grant("production:anomalies", products=["FA"]))
    result = await ask(client, model, actual.batch_no, ["output", "anomaly"])
    assert "受控异常原因" not in str(model.await_args_list)
    assert result["turns"][0]["answer"]["tables"][1]["stats"]["count"] == 1
    if revoke.startswith("another"):
        other = User(
            id=uuid4(),
            role="admin" if revoke == "another_admin" else "user",
            username="other",
            name="其他",
            status="active",
            grant_version=0,
        )
        monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: other)
    elif revoke == "anomaly":
        grants.pop()
    elif revoke == "203":
        grants[2] = grant(FA_EXTRACTION_PAGE)
    else:
        grants[1] = grant(
            OVERVIEW,
            "production_extraction"
            if revoke == "extraction"
            else "production_fermentation",
            ["MV"] if revoke == "MV" else ["FA"],
        )
    model.reset_mock()
    header = result["thread"]
    path = BASE + "/" + header["id"]
    r = await client.get(BASE)
    assert r.status_code == 403 or not r.json()["data"]["threads"]
    for response in [
        await client.get(path),
        await client.get(path + "/export?sequence=1"),
        await client.patch(path, json={"title": "其他", "revision": 1}),
        await client.delete(path + "?revision=1"),
        await client.post(
            path + "/review", json={"sequence": 1, "batch": actual.batch_no}
        ),
        await client.post(
            BASE + "/ask",
            json={"question": "再查", "thread_id": header["id"], "revision": 1},
        ),
    ]:
        assert response.status_code in {403, 404}, (
            response.request.method,
            response.text[:120],
        )
    model.assert_not_awaited()


async def test_forbidden_queries_and_hidden_sources(client, context, monkeypatch):
    grants, model, _ = context
    path = BASE + "/ask"
    assert (await client.get(BASE + "?workshop=203")).status_code == 422
    for body in (
        {"question": "查询其他车间产量"},
        {"question": "查", "product": "LV"},
        {"question": " "},
    ):
        assert (await client.post(path, json=body)).status_code == 422
    model.assert_not_awaited()
    for key in ["equipment", "anomaly", "photo", "archive"]:
        model.return_value = {"datasets": [key]}
        assert (
            await client.post(path, json={"question": "查看数据"})
        ).status_code == 403
    model.reset_mock()
    monkeypatch.setattr(
        "app.modules.production.insight_service.production_model_status",
        AsyncMock(return_value="unbound"),
    )
    assert (await client.post(path, json={"question": "查产量"})).status_code == 503
    grants[0] = grant(PAGE, write=False)
    assert (await client.post(path, json={"question": "查产量"})).status_code == 403
    model.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (LLMConfigError("sensitive"), 503),
        (LLMRateLimitError("sensitive"), 429),
        (LLMOutputError("sensitive"), 502),
        (LLMProviderError("sensitive"), 502),
        (TimeoutError(), 504),
        ({"datasets": ["output"], "sql": "sensitive"}, 502),
        ({"datasets": ["output"], "start": "2026-12-31", "end": "2025-01-01"}, 502),
        ({"datasets": ["output"], "batches": ["MV12345"]}, 502),
    ],
)
async def test_model_errors_have_no_history(client, context, error, status):
    _, model, _ = context
    model.side_effect = [error]
    response = await client.post(BASE + "/ask", json={"question": "本月产量"})
    assert response.status_code == status
    assert "sensitive" not in response.text
    assert not (await client.get(BASE)).json()["data"]["threads"]


async def test_source_catalog_and_full_scope(client, context, monkeypatch):
    _, model, actual = context
    actor = app.dependency_overrides[get_current_user]()
    monkeypatch.setattr(actor, "role", "admin")
    keys = (await client.get(BASE)).json()["data"]["available"]
    assert len(keys) == len(inquiry_model.NAMES)
    result = await ask(client, model, actual.batch_no, keys)
    assert len(result["turns"][0]["answer"]["tables"]) == len(keys)


async def test_ledger_is_separate_and_only_counts_fa(
    client, context, db_session, monkeypatch
):
    from app.modules.production.fa450_feishu import (
        Fa450SourceRow,
        Fa450WorkbookSnapshot,
    )
    from app.modules.production.fermentation_models import FermentationRecord
    from tests.integration.test_fa_insights import TODAY

    _, model, actual = context
    for name, amount in [("L-苯丙氨酸", 456.78), ("美伐他汀", 87123.35)]:
        db_session.add(
            FermentationRecord(
                product_name=name,
                batch_no=actual.batch_no,
                entry_date=TODAY,
                fermenter="304A",
                tank_yield=amount,
                remarks="内部备注",
            )
        )
    await db_session.flush()
    snapshot = Fa450WorkbookSnapshot(
        rows=[
            Fa450SourceRow(
                section="summary",
                batch="302A-112",
                row=4,
                values={"O": "302A-112", "BC": "1250.57"},
                formulas={},
            )
        ]
    )
    monkeypatch.setattr(
        "app.modules.production.inquiry_data.read_snapshot",
        AsyncMock(return_value=snapshot),
    )
    result = await ask(client, model, actual.batch_no, ["output", "ledger"])
    out, ledger = result["turns"][0]["answer"]["tables"]
    assert out["stats"]["total"] == 0 and ledger["stats"]["total"] == 456.78
    assert "内部备注" not in str(model.await_args_list)
    result = await ask(client, model, "302A-112", ["fa450"])
    row = result["turns"][0]["answer"]["tables"][0]["rows"][0]
    assert row["kg"] == 1250.57 and row["tank"] == "302A"
    assert "未关联" in row["kind"]


@pytest.mark.parametrize("count", [5, 15, 42])
async def test_exclude_one_batch_from_whole_previous_result(
    client, context, db_session, count
):
    from datetime import date

    from app.modules.production.fermentation_batch_actual_models import (
        FermentationBatchActual as Actual,
    )

    _, model, _ = context
    day = date(2089, 7, 4)
    batches = [f"FA{38000 + i}" for i in range(count)]
    db_session.add_all(
        [
            Actual(product_code="FA", batch_no=b, dump_date=day, yield_kg=i)
            for i, b in enumerate(batches)
        ]
    )
    await db_session.flush()
    plan = dict(datasets=["output"], start=str(day), end=str(day), latest=count)
    model.side_effect = [plan, {"text": "已汇总"}]
    first = await client.post(BASE + "/ask", json={"question": f"这天最近{count}批"})
    assert first.status_code == 200
    data = first.json()["data"]
    assert data["turns"][0]["answer"]["tables"][0]["stats"]["count"] == count

    # A model can enumerate a partial page. Only its interpretation is needed.
    async def partial_plan(*args, **kwargs):
        if kwargs["expected_keys"] == ["datasets"]:
            return {"datasets": ["output"], "batches": batches[-10:-1]}
        return {"text": "已核对"}

    model.side_effect = partial_plan
    reply = await client.post(
        BASE + "/ask",
        json={
            "question": f"那把 {batches[-1]} 这一批排除，其他条件保持不变。还剩几批？",
            "thread_id": data["thread"]["id"],
            "revision": 1,
        },
    )
    assert reply.status_code == 200
    answer = reply.json()["data"]["turns"][-1]["answer"]
    table = answer["tables"][0]
    assert table["stats"]["count"] == count - 1
    assert table["stats"]["total"] == sum(range(count - 1))
    assert {row["batch"] for row in table["rows"]} == set(batches[:-1])
    assert answer["plan"]["start"] == str(day)
    assert answer["plan"]["latest"] is None


async def test_recent_entry_distinct_from_last_dump(client, context, db_session):
    from datetime import UTC, date, datetime

    from app.modules.production.fermentation_batch_actual_models import (
        FermentationBatchActual as Actual,
    )

    _, model, _ = context
    db_session.add_all(
        [
            Actual(
                product_code="FA",
                batch_no=f"FA8700{i}",
                yield_kg=i,
                dumped_at=datetime(2087, 4, 2, 15 - i),
                dump_date=date(2087, 4, 2),
                created_at=datetime(2087, 4, i, tzinfo=UTC),
            )
            for i in (1, 2)
        ]
    )
    await db_session.flush()
    for term, expected in (("最近登记的1批放罐产量", 2), ("最近放罐的1批", 1)):
        model.side_effect = [
            {"datasets": ["output"], "latest": 1, "batches": ["FA87001", "FA87002"]},
            {"text": "请核对。"},
        ]
        result = await client.post(BASE + "/ask", json={"question": term})
        assert result.status_code == 200
        table = result.json()["data"]["turns"][0]["answer"]["tables"][0]
        assert table["stats"]["total"] == expected
        assert ("创建时间" in table["note"]) == (expected == 2)


@pytest.mark.parametrize(
    "question",
    [
        "排除 {batch}",
        "那把 {batch} 这一批排除，其他条件保持不变。还剩多少批？",
        "只在这5批里去掉 {batch}，剩下4批的合计是多少？不要加入更早的批次。",
    ],
)
async def test_exclusion_does_not_require_a_second_model_query_plan(
    client, context, db_session, question
):
    from app.modules.production.fermentation_batch_actual_models import (
        FermentationBatchActual as Actual,
    )

    _, model, first = context
    batches = [first.batch_no] + [
        f"FA{uuid4().int % 90000000 + 10000000}" for _ in range(4)
    ]
    db_session.add_all(
        [
            Actual(
                product_code="FA", batch_no=b, dump_date=first.dump_date, yield_kg=kg
            )
            for b, kg in zip(batches[1:], [10, 20, 30, 40], strict=True)
        ]
    )
    await db_session.flush()
    model.side_effect = [{"datasets": ["output"], "batches": batches}, {"text": "五批"}]
    initial = await client.post(BASE + "/ask", json={"question": "这五批合计是多少？"})
    assert initial.status_code == 200
    header = initial.json()["data"]["thread"]

    async def unsupported_exclusion(*args, **kwargs):
        if kwargs["expected_keys"] == ["datasets"]:
            return {"datasets": ["output"], "exclude_batches": [batches[1]]}
        return {"text": "四批合计90 kg。"}

    model.reset_mock()
    model.side_effect = unsupported_exclusion
    reply = await client.post(
        BASE + "/ask",
        json={
            "thread_id": header["id"],
            "revision": 1,
            "question": question.format(batch=batches[1]),
        },
    )
    assert reply.status_code == 200
    result = reply.json()["data"]["turns"][-1]["answer"]
    assert result["tables"][0]["stats"]["total"] == 90
    assert result["tables"][0]["stats"]["count"] == 4
    assert result["tables"][0]["stats"]["average"] == 22.5
    assert model.await_count == 1
    assert model.await_args.kwargs["expected_keys"] == ["text"]
    assert result["interpretation"] == "四批合计90 kg。"
