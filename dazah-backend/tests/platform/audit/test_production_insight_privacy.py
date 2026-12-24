import pytest
from starlette.requests import Request

from app.platform.audit.middleware import _request_body


@pytest.mark.parametrize(
    "operation",
    ["review", "analyze", "approve", "dialogues/ask", "dialogues/example/review"],
)
async def test_production_insight_text_not_in_operation_audit(operation):
    request = Request(
        {
            "type": "http",
            "path": f"/api/v1/production/insights/103/FA/{operation}",
            "method": "POST",
            "headers": [],
        }
    )
    assert await _request_body(request) == (None, "sensitive_route")
