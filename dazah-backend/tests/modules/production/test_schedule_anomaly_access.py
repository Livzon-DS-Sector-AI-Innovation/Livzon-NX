"""排产异常接口按产品可见范围校验。

回归：按产品授权原先只在界面上隐藏产品页签，后端接口对异常记录页不校验，
受限用户直接请求即可读写其他产品的异常记录。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta

import pytest
from fastapi import HTTPException

from app.modules.production import schedule_anomaly_api, schedule_daily_service
from app.platform.identity.data_scope import (
    current_page_key,
    current_page_visible_sections,
)

ANOMALY_PAGES = ("production:anomalies", "production:overview")


@contextmanager
def _page(page_key: str, sections: list[str] | None) -> Iterator[None]:
    key_token = current_page_key.set(page_key)
    sections_token = current_page_visible_sections.set(sections)
    try:
        yield
    finally:
        current_page_visible_sections.reset(sections_token)
        current_page_key.reset(key_token)


@pytest.mark.parametrize("page_key", ANOMALY_PAGES)
def test_rejects_product_outside_visible_sections(page_key: str) -> None:
    """只开放 FA 的用户，在异常记录页和概览页都不能读写 MC 的异常记录。"""
    with _page(page_key, ["FA"]):
        with pytest.raises(HTTPException) as exc_info:
            schedule_anomaly_api._require_visible_product("MC")
        assert exc_info.value.status_code == 403
        assert "未获授权" in exc_info.value.detail


@pytest.mark.parametrize("page_key", ANOMALY_PAGES)
def test_allows_product_inside_visible_sections(page_key: str) -> None:
    with _page(page_key, ["FA", "MC"]):
        schedule_anomaly_api._require_visible_product("MC")


def test_unrestricted_grant_keeps_all_products_visible() -> None:
    """未限定产品范围的授权（与管理员一致）不拦截任何产品。"""
    with _page("production:anomalies", None):
        schedule_anomaly_api._require_visible_product("DR")


def test_scheduling_page_scope_still_enforced() -> None:
    """排产计划页原有的按产品校验保持不变。"""
    with _page("production:plan:scheduling", ["FA"]):
        with pytest.raises(HTTPException) as exc_info:
            schedule_anomaly_api._require_visible_product("LV")
        assert exc_info.value.status_code == 403


def test_daily_range_rejects_product_outside_visible_sections() -> None:
    """按日期汇总同样按产品校验，且先于日期校验。"""
    with _page("production:overview", ["FA"]):
        with pytest.raises(HTTPException) as exc_info:
            schedule_anomaly_api._check_daily_range(
                "MC", date(2026, 12, 1), date(2026, 12, 31)
            )
        assert exc_info.value.status_code == 403


def test_daily_range_validates_dates() -> None:
    start = date(2026, 12, 1)
    limit = schedule_daily_service.MAX_RANGE_DAYS
    with pytest.raises(HTTPException) as reversed_dates:
        schedule_anomaly_api._check_daily_range("FA", date(2026, 12, 9), start)
    assert reversed_dates.value.status_code == 400
    assert "开始日期不能晚于结束日期" in reversed_dates.value.detail

    with pytest.raises(HTTPException) as too_long:
        schedule_anomaly_api._check_daily_range(
            "FA", start, start + timedelta(days=limit)
        )
    assert too_long.value.status_code == 400
    assert f"一次最多查询 {limit} 天" in too_long.value.detail

    # 恰好到上限（含首尾）允许
    last_day = start + timedelta(days=limit - 1)
    schedule_anomaly_api._check_daily_range("FA", start, last_day)
