"""生产日报，使用测试库事务内的真实归档记录和路由。"""

import uuid
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from openpyxl import load_workbook
from playwright.async_api import BrowserType, async_playwright
from pypdf import PdfReader
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.main import app
from app.modules.production import daily_report_api as api
from app.modules.production import daily_report_service as service
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User

URL = "/api/v1/production/daily-reports"


@pytest.fixture
async def reports(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> Any:
    user = User(
        id=uuid.uuid4(),
        name="测试日报",
        username=uuid.uuid4().hex,
        role="admin",
        status="active",
        auth_source="local",
        grant_version=0,
    )
    db_session.add(user)
    await db_session.flush()
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db_session)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    return client


async def test_reports_permissions_and_empty(
    reports: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    params = {"day": "2026-09-20", "products": "LV,MV,LV"}
    result = await reports.get(URL, params=params)
    assert result.status_code == 200, result.text[:200]
    assert [i["product"] for i in result.json()["data"]["content"]["items"]] == [
        "LV",
        "MV",
    ]
    assert (
        await reports.get(URL, params={**params, "products": "FL"})
    ).status_code == 422
    assert (
        await reports.get(URL, params={**params, "version": 100})
    ).status_code == 404

    async def denied(*args: Any) -> bool:
        return False

    monkeypatch.setattr(api, "_can_read_batch_actuals", denied)
    assert (await reports.get(URL, params=params)).status_code == 403
    assert (
        await reports.get(URL + "/export", params={**params, "format": "pdf"})
    ).status_code == 403
    assert (
        await reports.post(
            URL + "/archive", json={**params, "digest": "f" * 64, "expected_version": 0}
        )
    ).status_code == 403


async def test_archive_revision_and_exports(
    reports: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    params = {"day": "2026-09-20", "products": "LV"}
    weight = 133000

    async def summary(*args: Any, **kwargs: Any) -> dict[str, Any]:
        def batch(no: str, day: str, kg: int | None) -> dict[str, Any]:
            return dict(
                batch_no=no,
                members=[no],
                events=[],
                changes=[],
                anomalies=[],
                missing=[],
                inoculated_at=None,
                dumped_at=day,
                yield_kg=kg,
            )

        return {
            "days": [
                dict(
                    date=params["day"],
                    changes=[],
                    anomalies=[],
                    events=[dict(batch_no="LV-26053", stage="dump", change_kind=None)],
                )
            ],
            "batches": [
                batch("LV-26053", params["day"], weight),
                batch("LV-26052", "2026-09-01", 100),
                batch("LV-26054", params["day"], None),
            ],
        }

    monkeypatch.setattr(service.schedule_daily_service, "build_daily_summary", summary)
    current = (await reports.get(URL, params=params)).json()["data"]
    item = current["content"]["items"][0]
    assert (item["planned"], item["actual"], item["output"], item["month_output"]) == (
        1,
        2,
        133000,
        133100,
    )
    assert item["pending"] == ["LV-26054 产量缺失"]
    payload = {**params, "digest": current["digest"], "expected_version": 0}
    for _ in range(2):
        result = await reports.post(URL + "/archive", json=payload)
        assert result.status_code == 200, result.text[:180]
        assert result.json()["data"]["version"] == 1
    weight = 0
    assert (await reports.post(URL + "/archive", json=payload)).status_code == 409
    changed = (await reports.get(URL, params=params)).json()["data"]
    payload.update(expected_version=1, digest=changed["digest"])
    assert (await reports.post(URL + "/archive", json=payload)).status_code == 422
    result = await reports.post(URL + "/archive", json={**payload, "reason": "复核"})
    assert result.json()["data"]["version"] == 2
    assert result.json()["data"]["content"]["items"][0]["output"] == 0
    stored = (await reports.get(URL, params={**params, "version": 1})).json()["data"]
    assert stored["content"] == current["content"]
    assert [v["reason"] for v in stored["versions"]] == ["复核", "首次归档"]
    book = await reports.get(
        URL + "/export", params={**params, "version": 1, "format": "xlsx"}
    )
    assert load_workbook(BytesIO(book.content))["放罐汇总"]["E3"].value == 133000
    pdf_params = {**params, "version": 1, "format": "pdf"}
    # 开发和交付镜像带 Chromium，独立测试工具镜像只有 Playwright 驱动。
    async with async_playwright() as driver:
        installed = Path(driver.chromium.executable_path).is_file()
    pdf = await reports.get(URL + "/export", params=pdf_params)
    if installed:
        assert pdf.status_code == 200
        assert pdf.content.startswith(b"%PDF")
        pages = PdfReader(BytesIO(pdf.content)).pages
        assert "133000" in "".join(page.extract_text() for page in pages)
    else:
        assert pdf.status_code == 503
        assert pdf.json()["code"] == 503
        assert pdf.json()["message"] == "PDF 渲染不可用，请稍后重试或导出 Excel"

    # 独立核对传给浏览器的归档内容和下载响应，避免依赖系统字体及 PDF 排版。
    browser = AsyncMock()
    page = browser.new_page.return_value
    page.pdf.return_value = b"%PDF-1.7\narchived-report"
    monkeypatch.setattr(BrowserType, "launch", AsyncMock(return_value=browser))
    exported = await reports.get(URL + "/export", params=pdf_params)
    assert exported.status_code == 200
    assert exported.headers["content-type"] == "application/pdf"
    assert "_V1.pdf" in exported.headers["content-disposition"]
    assert exported.content == page.pdf.return_value
    browser.new_page.assert_awaited_once_with(java_script_enabled=False)
    page.set_content.assert_awaited_once()
    html = page.set_content.await_args.args[0]
    assert "V1" in html and "首次归档" in html
    assert "LV-26053" in html and f"<td>{item['output']}</td>" in html
    assert "LV-26054 产量缺失" in html
    page.pdf.assert_awaited_once()
    assert page.pdf.await_args.kwargs["format"] == "A4"
    assert page.pdf.await_args.kwargs["landscape"] is True
    browser.close.assert_awaited_once()


async def test_future_archive_rejected(reports: AsyncClient) -> None:
    assert (
        await reports.post(
            URL + "/archive",
            json={
                "products": "LV",
                "day": date.max.isoformat(),
                "digest": "a" * 64,
                "expected_version": 0,
            },
        )
    ).status_code == 422
