"""菌种排产任务 service：从排产归档生成清单、查询、勾选完成。"""

import uuid
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from app.modules.production.seed_culture_schedule_models import SeedCultureScheduleTask
from app.modules.production.seed_culture_schedule_parser import (
    PRODUCT_CODES,
    SeedScheduleParseError,
    parse_seed_culture_schedule,
)


class SeedCultureScheduleService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def generate_from_archive(self, product_name: str) -> dict[str, Any]:
        """从该产品最新的排产归档解析生成任务清单。

        全量重建该产品任务；与旧任务 (日期, 类型, 批次号) 相同的行保留
        已勾选状态（重新生成不清掉完成记录）。
        """
        product_code = PRODUCT_CODES.get(product_name)
        if product_code is None:
            raise SeedScheduleParseError(f"品种排产暂未接入：{product_name}")

        result = await self.session.execute(
            select(ScheduleExcelArchive)
            .where(ScheduleExcelArchive.product_code == product_code)
            .order_by(ScheduleExcelArchive.created_at.desc())
            .limit(1)
        )
        archive = result.scalars().first()
        if archive is None:
            raise LookupError(f"暂无 {product_name} 的排产归档，请先上传排产 Excel")

        parsed = parse_seed_culture_schedule(archive.rows)

        # 旧任务的勾选状态按 (date, type, batch) 保留
        existing = await self.session.execute(
            select(SeedCultureScheduleTask).where(
                SeedCultureScheduleTask.product_name == product_name
            )
        )
        done_map = {
            (t.task_date, t.task_type, t.batch_no): t.done
            for t in existing.scalars().all()
        }
        await self.session.execute(
            delete(SeedCultureScheduleTask).where(
                SeedCultureScheduleTask.product_name == product_name
            )
        )

        rows: list[SeedCultureScheduleTask] = []
        for block in parsed["blocks"]:
            for item in block["tasks"]:
                key = (item["task_date"], item["task_type"], item["batch_no"])
                rows.append(
                    SeedCultureScheduleTask(
                        product_name=product_name,
                        task_date=item["task_date"],
                        task_type=item["task_type"],
                        label=item["label"],
                        batch_no=item["batch_no"],
                        done=done_map.get(key, False),
                        source_archive_id=archive.id,
                    )
                )
        self.session.add_all(rows)
        await self.session.commit()
        return {
            "product_name": product_name,
            "archive_id": str(archive.id),
            "created": len(rows),
            "kept_done": sum(1 for row in rows if row.done),
            "blocks": [
                {
                    "year": block["year"],
                    "month": block["month"],
                    "tasks": len(block["tasks"]),
                }
                for block in parsed["blocks"]
            ],
        }

    async def list_tasks(self, product_name: str) -> list[SeedCultureScheduleTask]:
        result = await self.session.execute(
            select(SeedCultureScheduleTask)
            .where(SeedCultureScheduleTask.product_name == product_name)
            .order_by(
                SeedCultureScheduleTask.task_date,
                SeedCultureScheduleTask.task_type,
                SeedCultureScheduleTask.batch_no,
            )
        )
        return list(result.scalars().all())

    async def set_done(self, task_id: uuid.UUID, done: bool) -> SeedCultureScheduleTask:
        task = await self.session.get(SeedCultureScheduleTask, task_id)
        if task is None:
            raise LookupError("任务不存在")
        task.done = done
        await self.session.commit()
        await self.session.refresh(task)
        return task

    @staticmethod
    def supported_products() -> list[str]:
        return sorted(PRODUCT_CODES)
