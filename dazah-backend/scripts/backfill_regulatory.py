"""首次部署初始化脚本 — 同步 CDE 国内药品技术指导原则历史数据。

使用方法：
    python scripts/backfill_regulatory.py
    python scripts/backfill_regulatory.py --start-page 4 --end-page 6

前置条件：
    1. 数据库已迁移：alembic upgrade head
    2. 种子数据已初始化：python scripts/seed_regulatory_tracker.py
"""

import argparse
import asyncio
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.database import async_session_factory
from app.modules.regulatory_tracker import repository as repo
from app.modules.regulatory_tracker.crawler.types import CdeListingOptions
from app.modules.regulatory_tracker.services.sync_service import run_sync_job
from app.platform.identity.models import User  # noqa: F401

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def parse_options(argv: list[str] | None = None) -> CdeListingOptions:
    parser = argparse.ArgumentParser(description="回填指定范围的 CDE 历史法规")
    parser.add_argument("--start-page", type=int, default=1, help="起始页，默认 1")
    parser.add_argument(
        "--end-page", type=int, default=3, help="结束页，默认 3，包含此页",
    )
    parser.add_argument("--headed", action="store_true", help="显示浏览器窗口")
    args = parser.parse_args(argv)
    try:
        return CdeListingOptions(args.start_page, args.end_page, not args.headed)
    except ValueError as exc:
        parser.error(str(exc))


async def backfill(options: CdeListingOptions = CdeListingOptions(end_page=3)) -> bool:
    """同步指定页范围内符合筛选规则的历史数据。"""
    logger.info("=" * 60)
    logger.info("开始初始化法规追踪历史数据")
    logger.info("=" * 60)

    async with async_session_factory() as db:
        # 检查数据源
        source = await repo.get_data_source_by_code(db, "CDE")
        if not source:
            logger.error(
                "❌ CDE 数据源不存在，请先执行："
                "python scripts/seed_regulatory_tracker.py"
            )
            return False

        channel = await repo.get_channel_by_code(
            db, source.id, "cde_domestic_guideline"
        )
        if not channel:
            logger.error("❌ cde_domestic_guideline 栏目不存在，请先执行 seed")
            return False

        logger.info(f"✅ 数据源: {source.name}")
        logger.info(f"✅ 栏目: {channel.name}")

        # 检查是否已有数据
        doc_count = await repo.count_documents(db, source.id, channel.id)
        if doc_count > 0:
            logger.warning(f"⚠️  已存在 {doc_count} 条法规数据，是否继续？(y/n)")
            response = input()
            if response.lower() != "y":
                logger.info("取消初始化")
                return False

        # 执行同步
        logger.info("开始同步 CDE 第 %s–%s 页", options.start_page, options.end_page)
        result = await run_sync_job(
            db=db,
            source=source,
            channel=channel,
            job_type="backfill",
            cde_options=options,
        )

        logger.info("=" * 60)
        logger.info("回填任务结束")
        logger.info("=" * 60)
        logger.info(f"状态: {result['status']}")
        logger.info(f"检查: {result['checked']} 条")
        logger.info(f"新增: {result['new']} 条")
        logger.info(f"更新: {result['updated']} 条")
        if result.get("error"):
            logger.error(f"错误: {result['error']}")

        return result["status"] == "success"


if __name__ == "__main__":
    success = asyncio.run(backfill(parse_options()))
    sys.exit(0 if success else 1)
