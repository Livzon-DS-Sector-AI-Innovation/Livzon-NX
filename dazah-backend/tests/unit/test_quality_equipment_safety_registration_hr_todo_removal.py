from contextlib import nullcontext

import pytest
from httpx import ASGITransport, AsyncClient

from app.core import maintenance_middleware
from app.main import app


@pytest.mark.anyio
@pytest.mark.parametrize(
    "module", ["quality", "equipment", "safety", "registration", "hr"]
)
async def test_retired_todo_endpoint_returns_404(
    module: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        maintenance_middleware, "business_activity", lambda _kind: nullcontext()
    )
    path = f"/api/v1/{module}/my-todos"
    assert path not in app.openapi()["paths"]

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(path)

    assert response.status_code == 404


def test_retired_todo_response_schemas_are_removed() -> None:
    schemas = app.openapi()["components"]["schemas"]
    assert "BusinessTodoItem" not in schemas
    assert "BusinessTodoPage" not in schemas
