from datetime import UTC, datetime
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.modules.safety.api.daily_risk_reports import (
    daily_risk_reports_router,
    get_current_user,
)
from app.modules.safety.models import DailyRiskReport


async def test_approval_is_one_conditional_write_and_preserves_api(db_session):
    reports = [
        DailyRiskReport(
            report_no=uuid4().hex,
            report_date=datetime.now(UTC),
            operation_description="test",
            status=status,
            is_deleted=deleted,
        )
        for status, deleted in (
            ("submitted", False),
            ("submitted", True),
            ("draft", False),
            ("rejected", False),
        )
    ]
    db_session.add_all(reports)
    await db_session.flush()
    conn = await db_session.connection()

    async def session():
        async with AsyncSession(
            conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ) as db:
            yield db

    api = FastAPI()
    api.include_router(daily_risk_reports_router)
    api.dependency_overrides[get_db] = session
    api.dependency_overrides[get_current_user] = lambda: None
    statements = []

    def count(conn, cursor, statement, parameters, context, many):
        if "daily_risk_reports" in statement:
            statements.append(statement.split()[0])

    event.listen(conn.sync_connection, "before_cursor_execute", count)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=api), base_url="http://test"
        ) as client:
            for report in reports:
                detail = await client.get(f"/daily-risk-reports/{report.id}")
                assert detail.status_code == 200
                if report.is_deleted:
                    assert detail.json()["code"] == 404
                else:
                    assert detail.json()["code"] == 200
                    assert detail.json()["data"]["id"] == str(report.id)
                    assert detail.json()["data"]["status"] == report.status
            assert statements == ["SELECT"] * len(reports)
            statements.clear()
            path = "/daily-risk-reports/{}/approve"
            response = await client.post(path.format(reports[0].id))
            assert response.status_code == 200 and response.json()["code"] == 200
            assert response.json()["data"]["status"] == "approved"
            assert response.json()["data"]["approved_at"]
            assert statements == ["UPDATE"]
            for key in [report.id for report in reports] + [uuid4()]:
                refused = await client.post(path.format(key))
                assert refused.status_code == 200
                assert refused.json()["code"] == 400
                assert refused.json()["data"] is None
    finally:
        event.remove(conn.sync_connection, "before_cursor_execute", count)
    for report in reports:
        await db_session.refresh(report)
    assert [report.status for report in reports] == [
        "approved",
        "submitted",
        "draft",
        "rejected",
    ]
    assert all(report.approved_at is None for report in reports[1:])
