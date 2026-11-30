"""Verify that only the authenticated Web entry points remain."""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.modules.agent import api


@pytest.mark.asyncio
async def test_runtime_routes_require_authentication_and_legacy_routes_are_absent():
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1/agent")
    app.dependency_overrides[get_db] = lambda: None
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        created = await client.post(
            "/api/v1/agent/runs",
            json={"message": "查询"},
            headers={"Idempotency-Key": str(uuid4())},
        )
        assert created.status_code == 401
        for path in (
            "chat/stream", "tools/search", "tools/execute", "llm/chat/completions",
        ):
            removed = await client.post(f"/api/v1/agent/{path}", json={})
            assert removed.status_code == 404
