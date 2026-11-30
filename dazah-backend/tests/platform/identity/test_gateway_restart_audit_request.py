"""The retired Agent gateway can no longer record restart events."""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.platform.audit import middleware
from app.platform.audit.middleware import AuditMiddleware
from app.platform.audit.models import AuditLog
from app.platform.identity.api import feishu_config_router


class AuditSession:
    def __init__(self) -> None:
        self.records: list[AuditLog] = []

    async def __aenter__(self) -> "AuditSession":
        return self

    async def __aexit__(self, *_args: object) -> None:
        pass

    def add(self, record: AuditLog) -> None:
        self.records.append(record)

    async def commit(self) -> None:
        pass


@pytest.mark.asyncio
async def test_retired_gateway_restart_cannot_record_an_operation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AuditSession()
    monkeypatch.setattr(middleware, "async_session_factory", lambda: session)
    app = FastAPI()
    app.include_router(feishu_config_router, prefix="/api/v1/identity")
    app.add_middleware(AuditMiddleware)
    path = "/api/v1/identity/feishu-config/gateway/restart"

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(path)

    assert response.status_code == 404
    assert response.headers.get("X-Request-ID")
    assert session.records == []
