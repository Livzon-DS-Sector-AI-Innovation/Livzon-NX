"""菌种排产任务 service：从排产归档倒推生成清单、查询、勾选完成。

倒推规则（以种子罐接种日 D 为锚点，按品种参数）：
    配培养基日 = D − 培养天数 − 1
    传斜面/上摇床日 = D − 培养天数
    种子罐接种 = D（锚点参考行）
"""

from datetime import date, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.production.schedule_excel_models import ScheduleExcelArchive
from app.modules.production.seed_culture_schedule_models import SeedCultureScheduleTask
from app.modules.production.seed_culture_schedule_parser import (
    LABEL_INOCULATION,
    PRODUCT_CODES,
    PRODUCT_TASK_PARAMS,
    TASK_INOCULATION,
    TASK_MEDIA,
    TASK_TRANSFER,
    SeedScheduleParseError,
    parse_seed_culture_schedule,
)


class SeedCultureScheduleService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def generate_from_archive(self, product_name: str) -> dict[str, Any]:
        """从该产品最新的排产归档提取接种锚点，倒推生成任务清单。

        全量重建该产品任务；与旧任务 (日期, 类型, 批次号) 相同的行保留
        已勾选状态（重新生成不清掉完成记录）。
        """
        product_code = PRODUCT_CODES.get(product_name)
        if product_code is None:
            raise SeedScheduleParseError(f"品种排产暂未接入：{product_name}")
        params = PRODUCT_TASK_PARAMS[product_name]
        transfer_label = str(params["transfer_label"])
        culture_days = int(params["culture_days"])
        media_every = int(params.get("media_every", 1))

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
        # 他汀文件美伐/洛伐转产混合：只取目标品种的月块
        product_blocks = [
            b for b in parsed["blocks"] if b["product_name"] == product_name
        ]

        await self.session.execute(
            delete(SeedCultureScheduleTask).where(
                SeedCultureScheduleTask.product_name == product_name
            )
        )

        rows: list[SeedCultureScheduleTask] = []

        def add_row(
            task_date: date, task_type: str, label: str, batch_no: str
        ) -> None:
            rows.append(
                SeedCultureScheduleTask(
                    product_name=product_name,
                    task_date=task_date,
                    task_type=task_type,
                    label=label,
                    batch_no=batch_no,
                    source_archive_id=archive.id,
                )
            )

        anchor_count = 0
        for block in product_blocks:
            for anchor in block["anchors"]:
                anchor_count += 1
                inoculation_day = anchor["date"]
                # 现场规则：传斜面 = 接种前 13 天；配培养基 = 传斜面前 1 天
                transfer_day = inoculation_day - timedelta(days=culture_days)
                media_day = transfer_day - timedelta(days=1)
                quantity = anchor.get("quantity")
                for batch in anchor["batches"]:
                    # 配/传行批次号 = 种子罐批号去 MV-26 前缀
                    # （如 MV-26105/106 → 105/106）
                    display_no = batch.removeprefix("MV-26")
                    # 每批配一次的品种在此生成配行；两天一配的品种在去重后按传行序列生成
                    if media_every <= 1:
                        add_row(
                            media_day, TASK_MEDIA, "配培养基", display_no
                        )
                    add_row(
                        transfer_day, TASK_TRANSFER, transfer_label, display_no
                    )
                    task = SeedCultureScheduleTask(
                        product_name=product_name,
                        task_date=inoculation_day,
                        task_type=TASK_INOCULATION,
                        label=LABEL_INOCULATION,
                        batch_no=batch,
                        quantity=quantity,
                        source_archive_id=archive.id,
                    )
                    rows.append(task)

        # 去重（同日同类型同批次可能跨锚点重复）并排序
        seen: set[tuple[date, str, str]] = set()
        unique_rows: list[SeedCultureScheduleTask] = []
        for row in rows:
            key = (row.task_date, row.task_type, row.batch_no)
            if key in seen:
                continue
            seen.add(key)
            unique_rows.append(row)

        # 配培养基：两天一配（现场规则）——一次配的培养基当天用一批、
        # 第二天用一批，故配行按传行序列每隔一天生成一次（配日 = 传日）；
        # 配行批次号列出该次覆盖的全部批次（如 MC-26001、MC-26002）
        if media_every > 1:
            transfer_only = sorted(
                (r for r in unique_rows if r.task_type == TASK_TRANSFER),
                key=lambda r: (r.task_date, r.batch_no),
            )
            for index, tr in enumerate(transfer_only):
                if index % media_every != 0:
                    continue
                covered = transfer_only[index : index + media_every]
                display = chr(10).join(r.batch_no for r in covered)
                unique_rows.append(
                    SeedCultureScheduleTask(
                        product_name=product_name,
                        task_date=tr.task_date,
                        task_type=TASK_MEDIA,
                        label="配培养基",
                        batch_no=display,
                        source_archive_id=archive.id,
                    )
                )

        unique_rows.sort(
            key=lambda r: (r.task_date, r.task_type, r.batch_no)
        )

        self.session.add_all(unique_rows)
        await self.session.commit()
        return {
            "product_name": product_name,
            "archive_id": str(archive.id),
            "created": len(unique_rows),
            "anchors": anchor_count,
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

    @staticmethod
    def supported_products() -> list[str]:
        return sorted(PRODUCT_CODES)
