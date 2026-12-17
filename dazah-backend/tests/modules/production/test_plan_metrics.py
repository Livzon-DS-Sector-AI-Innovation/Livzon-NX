from datetime import date
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.modules.production import metrics
from app.modules.production.metrics import MissingPlanQuery, PlanAnalysis, PlanQuery
from app.modules.production.models import ProductionPlan
from app.platform.identity.models import User
from app.shared.metric_history import shift


def test_dates_and_limits():
    assert shift(date(2024, 1, 30), -1) == date(2023, 12, 1)
    for args in (
        {"months": 25},
        {"end_month": "2024-02-10"},
        {"months": 0},
        {"history": True, "tenant": "spoof"},
    ):
        with pytest.raises(ValidationError):
            PlanQuery.model_validate(args)


@pytest.mark.asyncio
async def test_trends_versions_permissions_and_missing_rows(db_session, monkeypatch):
    today = date(2024, 3, 12)
    monkeypatch.setattr(metrics, "today", lambda: today)
    tenant = uuid4().hex
    actor = User(role="admin", name="计划分析", tenant_key=tenant)
    peer = User(role="admin", name="同范围", tenant_key=tenant)
    other = User(role="admin", name="其他范围", tenant_key=uuid4().hex)
    marker = uuid4().hex

    def row(month, day, plan, actual, unit="kg"):
        return ProductionPlan(
            plan_date=date(2024, month, day),
            workshop=marker,
            unit=unit,
            planned_yield=plan,
            actual_completion=actual,
            product_name="样品",
        )

    current = row(3, 1, 10, 8)
    db_session.add_all(
        [
            actor,
            peer,
            other,
            row(2, 1, 10, 6),
            row(2, 29, 90, 44),
            row(3, 1, 0, 0, "箱"),
            row(3, 2, 2, None, "批"),
            row(3, 3, 1, 1, None),
            row(3, 20, 10, 2),
            current,
        ]
    )
    await db_session.flush()
    service = PlanAnalysis(db_session, actor)
    q = PlanQuery(end_month=date(2024, 3, 1), months=2, workshop=marker)
    first = await service.trend(q)
    assert first.total == 5
    feb, march = first.rows[:2]
    assert feb.values["完成率(%)"] == 50
    assert march.values["环比(百分点)"] == 20
    assert march.status == "partial" and march.through == today
    assert all(i.values["完成率(%)"] is None for i in first.rows[2:])
    assert (await service.trend(q)).rows == first.rows
    page = await service.trend(q.model_copy(update={"page_size": 1}))
    assert page.has_more and page.total == 5
    pending = await service.missing(
        MissingPlanQuery.model_validate(q.model_dump(exclude={"by_product"}))
    )
    assert pending.total == 1 and pending.items[0].unit == "批"
    current.actual_completion = 9
    await db_session.flush()
    updated = await service.trend(q)
    assert updated.rows[1].revision != march.revision
    hist = q.model_copy(update={"history": True})
    assert (await PlanAnalysis(db_session, peer).trend(hist)).total == 6
    assert (await PlanAnalysis(db_session, other).trend(hist)).total == 0
    today = date(2024, 3, 30)
    march_end = (await service.trend(q)).rows[1]
    assert march_end.values["环比(百分点)"] is None
    assert "上月无相同截止日" in march_end.issues[-1]
    peer.role = "user"
    with pytest.raises(HTTPException) as exc:
        PlanAnalysis(db_session, peer)
    assert exc.value.status_code == 403
    empty = await service.trend(q.model_copy(update={"workshop": uuid4().hex}))
    assert empty.rows[0].status == "no_data"
