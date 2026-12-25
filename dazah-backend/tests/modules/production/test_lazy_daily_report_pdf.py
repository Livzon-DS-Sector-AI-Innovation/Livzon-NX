from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from app.modules.production.daily_report_export import render_pdf


async def test_pdf_renderer_preserves_browser_error_response(monkeypatch):
    from playwright.async_api import BrowserType, Error

    monkeypatch.setattr(BrowserType, "launch", AsyncMock(side_effect=Error("offline")))
    with pytest.raises(HTTPException) as exc:
        await render_pdf("<p>report</p>")
    assert exc.value.status_code == 503
    assert "offline" not in exc.value.detail
