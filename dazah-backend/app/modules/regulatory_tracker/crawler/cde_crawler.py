"""CDE 国内药品技术指导原则采集适配器。

核心原则：
- 不手动构造 MmEwMD
- 不缓存 MmEwMD
- 不直接 requests 硬调接口
- 使用 Playwright 打开页面
- 监听页面自身触发的 getDomesticGuideList 响应
- 翻页通过页面操作触发
"""

import asyncio
import json
import logging
import os
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlparse

from app.modules.regulatory_tracker.crawler.types import SiteListingIssue

logger = logging.getLogger(__name__)

# 浏览器配置（通过环境变量覆盖，默认使用 Playwright 标准安装路径）
CRAWLER_HEADLESS = os.getenv("CRAWLER_HEADLESS", "true").lower() == "true"
CRAWLER_BROWSERS_PATH = os.getenv(
    "CRAWLER_BROWSERS_PATH", ""
)  # 空字符串 = Playwright 默认路径

LAUNCH_ARGS = [
    "--no-sandbox",
    "--disable-setuid-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--disable-blink-features=AutomationControlled",
    "--disable-infobars",
]

STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh', 'en']});
window.chrome = {runtime: {}};
const origQuery = window.navigator.permissions.query;
window.navigator.permissions.query = (p) => (
    p.name === 'notifications' ? Promise.resolve({state: Notification.permission}) : origQuery(p)
);
"""

# CDE 国内药品技术指导原则列表页 URL
CDE_GUIDELINE_LIST_URL = (
    "https://www.cde.org.cn/zdyz/listpage/9cd8db3b7530c6fa0c86485e563f93c7"
)

# 详情页 URL 模板
CDE_DETAIL_URL_TEMPLATE = (
    "https://www.cde.org.cn/zdyz/domesticinfopage?zdyzIdCODE={zdyzIdCODE}"
)


class CdeDomesticGuidelineAdapter:
    """CDE 国内药品技术指导原则采集适配器。

    使用 Playwright 页面驱动模式：
    1. 打开列表页
    2. 监听页面自身触发的 getDomesticGuideList 响应
    3. 通过点击分页按钮触发翻页
    """

    def __init__(self, headless: bool = True):
        self.headless = headless
        self.list_url = CDE_GUIDELINE_LIST_URL
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None

    async def start(self):
        """启动浏览器"""
        from playwright.async_api import async_playwright

        if CRAWLER_BROWSERS_PATH:
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = CRAWLER_BROWSERS_PATH

        self._pw = await async_playwright().start()
        launch_kwargs: dict[str, Any] = {
            "headless": self.headless,
            "args": LAUNCH_ARGS,
            "ignore_default_args": ["--enable-automation"],
        }
        self._browser = await self._pw.chromium.launch(**launch_kwargs)
        self._context = await self._browser.new_context(
            viewport={"width": 1920, "height": 1080},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
        )
        await self._context.add_init_script(STEALTH_JS)
        self._page = await self._context.new_page()
        logger.info("浏览器启动成功")

    async def stop(self):
        """关闭浏览器"""
        try:
            if self._context:
                await self._context.close()
            if self._browser:
                await self._browser.close()
            if self._pw:
                await self._pw.stop()
        except Exception as e:
            logger.warning(f"关闭浏览器时出错: {e}")
        finally:
            self._context = None
            self._browser = None
            self._pw = None
            self._page = None

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, *args):
        await self.stop()

    def _parse_guide_list_response(self, url: str, body: str) -> dict | None:
        """解析 getDomesticGuideList 响应，返回解析后的数据或 None"""
        if "getDomesticGuideList" not in url:
            return None

        try:
            if not body.strip().startswith("{"):
                return None
            data = json.loads(body)
        except Exception as e:
            logger.warning(f"解析响应失败: {e}")
            return None

        if data.get("code") != 200:
            logger.warning(
                f"API 返回非 200: code={data.get('code')}, msg={data.get('msg')}"
            )
            return None

        response_data = data.get("data")
        if not isinstance(response_data, dict):
            return None

        records = response_data.get("records")
        if not isinstance(records, list):
            return None
        total = response_data.get("total", 0)
        pages = response_data.get("pages")
        current = response_data.get("current", 0)

        # 从 URL 解析页码
        parsed = urlparse(url)
        params = parse_qs(parsed.query)
        page_num = int(params.get("pageNum", [0])[0])

        return {
            "page_num": page_num,
            "records": records,
            "total": total,
            "pages": pages,
            "current": current,
            "success": True,
        }

    async def _open_page_and_wait_for_first_response(
        self, timeout_ms: int = 30000
    ) -> dict | None:
        """打开列表页并等待第一次 getDomesticGuideList 响应"""
        captured = {"result": None}
        event = asyncio.Event()

        async def on_response(response):
            url = response.url
            if "cde.org.cn" not in url:
                return
            if "getDomesticGuideList" not in url:
                return
            try:
                body = await response.text()
                result = self._parse_guide_list_response(url, body)
                if result:
                    captured["result"] = result
                    event.set()
            except Exception as e:
                logger.warning(f"处理响应失败: {e}")

        self._page.on("response", on_response)

        try:
            await self._page.goto(
                self.list_url, wait_until="networkidle", timeout=timeout_ms
            )
            # 等待响应被捕获
            try:
                await asyncio.wait_for(event.wait(), timeout=timeout_ms / 1000)
            except TimeoutError:
                logger.warning("等待 getDomesticGuideList 响应超时")
        finally:
            self._page.remove_listener("response", on_response)

        return captured["result"]

    async def _click_next_page_and_capture(
        self, timeout_ms: int = 15000
    ) -> dict | None:
        """点击下一页按钮并捕获响应"""
        captured = {"result": None}
        event = asyncio.Event()

        async def on_response(response):
            url = response.url
            if "cde.org.cn" not in url:
                return
            if "getDomesticGuideList" not in url:
                return
            try:
                body = await response.text()
                result = self._parse_guide_list_response(url, body)
                if result:
                    captured["result"] = result
                    event.set()
            except Exception as e:
                logger.warning(f"处理响应失败: {e}")

        self._page.on("response", on_response)

        try:
            # 尝试多种选择器点击下一页
            next_btn_selectors = [
                "a:has-text('下一页')",
                "button:has-text('下一页')",
                ".next a",
                "a.next",
                "[class*='next']",
                ".el-pagination .btn-next",
                ".ant-pagination-next",
                "a:has-text('>')",
                "li.next > a",
            ]

            clicked = False
            for sel in next_btn_selectors:
                try:
                    el = self._page.locator(sel)
                    if await el.count() > 0 and await el.first.is_visible():
                        await el.first.click()
                        clicked = True
                        logger.info(f"点击翻页按钮: {sel}")
                        break
                except Exception:
                    continue

            if not clicked:
                # 尝试通过 JS 点击
                clicked_text = await self._page.evaluate("""() => {
                    const btns = document.querySelectorAll('a, button, li');
                    for (const b of btns) {
                        const text = b.textContent.trim();
                        if (text === '下一页' || text === '>' || text === '›' || text === '>>') {
                            b.click();
                            return text;
                        }
                    }
                    return null;
                }""")
                if clicked_text:
                    clicked = True
                    logger.info(f"JS 点击翻页: {clicked_text}")

            if not clicked:
                logger.warning("未找到下一页按钮")
                return None

            # 等待响应
            try:
                await asyncio.wait_for(event.wait(), timeout=timeout_ms / 1000)
            except TimeoutError:
                logger.warning("翻页等待响应超时")
        finally:
            self._page.remove_listener("response", on_response)

        return captured["result"]

    @staticmethod
    def _failed_page(
        page_num: int,
        message: str,
        issue: SiteListingIssue = SiteListingIssue.UNAVAILABLE,
    ) -> dict[str, Any]:
        return {
            "page_num": page_num,
            "records": [],
            "total": 0,
            "pages": 0,
            "success": False,
            "error": message,
            "issue": issue,
        }

    @staticmethod
    def _page_matches(result: dict[str, Any], expected: int) -> bool:
        current = result.get("current")
        if type(current) is not int or current < 1:
            current = result.get("page_num")
        return type(current) is int and current == expected

    async def sync_page(self, page_num: int = 1) -> dict[str, Any]:
        """Synchronize one page using the same validation as a range."""
        return (await self.sync_pages(start_page=page_num, end_page=page_num))[0]

    async def sync_pages(
        self,
        start_page: int = 1,
        end_page: int | None = 3,
        *,
        timeout_seconds: float | None = None,
    ) -> list[dict[str, Any]]:
        """Read the inclusive range, using the reported count for a full backfill."""
        if start_page < 1:
            return [self._failed_page(start_page, "页码必须 >= 1")]
        if end_page is not None and end_page < start_page:
            return [self._failed_page(start_page, "结束页早于起始页")]

        results: list[dict[str, Any]] = []
        deadline = asyncio.timeout(timeout_seconds)
        try:
            async with deadline:
                await self._collect_pages(start_page, end_page, results)
        except TimeoutError:
            if not deadline.expired():
                raise
            next_page = results[-1]["page_num"] + 1 if results else start_page
            results.append(self._failed_page(
                next_page, "CDE 回填列表抓取超时", SiteListingIssue.TIMEOUT,
            ))
        return results

    async def _collect_pages(
        self,
        start_page: int,
        end_page: int | None,
        results: list[dict[str, Any]],
    ) -> None:
        first = await self._open_page_and_wait_for_first_response()
        if not first or not self._page_matches(first, 1):
            results.append(self._failed_page(start_page, "未确认 CDE 首页"))
            return

        if start_page == 1:
            results.append({**first, "page_num": 1, "error": None})

        reported = first.get("pages")
        last_page = None
        if type(reported) is int and (reported > 0 or (reported == 0 and not first["records"])):
            last_page = max(1, reported)

        if end_page is None:
            if last_page is None:
                results.append(self._failed_page(
                    max(start_page, 2), "无法确认 CDE 总页数",
                    SiteListingIssue.INVALID_RESPONSE,
                ))
                return
            end_page = last_page
        elif last_page is not None:
            end_page = min(end_page, last_page)

        if start_page > end_page:
            results.append(self._failed_page(start_page, "CDE 起始页超出可用页数"))
            return

        for target_page in range(2, end_page + 1):
            await asyncio.sleep(1)
            result = await self._click_next_page_and_capture()
            if not result or not self._page_matches(result, target_page):
                results.append(self._failed_page(target_page, f"未确认 CDE 第 {target_page} 页"))
                return
            if target_page >= start_page:
                results.append({**result, "page_num": target_page, "error": None})

    async def get_total_pages(self) -> int | None:
        """获取总页数（需要先打开页面）"""
        result = await self._open_page_and_wait_for_first_response()
        if result:
            return result.get("pages")
        return None

    @staticmethod
    def normalize_record(record: dict) -> dict[str, Any]:
        """将 CDE 原始记录标准化。

        Args:
            record: CDE API 返回的单条记录

        Returns:
            标准化后的字典
        """
        zdyz_id = record.get("zdyzIdCODE", "")
        issue_date_str = record.get("issueDate", "").strip()

        # 解析日期
        publish_date = None
        if issue_date_str and len(issue_date_str) == 8:
            try:
                publish_date = datetime.strptime(issue_date_str, "%Y%m%d").date()
            except ValueError:
                logger.warning(f"日期解析失败: {issue_date_str}")

        # 构造原文链接
        original_url = ""
        if zdyz_id:
            original_url = CDE_DETAIL_URL_TEMPLATE.format(zdyzIdCODE=zdyz_id)

        # 分类字段（可能是逗号分隔的多个分类）
        fclass = record.get("fclass", "") or ""

        return {
            "document_id": zdyz_id,
            "title": record.get("title", ""),
            "publish_date": publish_date,
            "status_text": record.get("nowstate", ""),
            "classification": fclass,
            "original_url": original_url,
            "raw_data": record,
        }
