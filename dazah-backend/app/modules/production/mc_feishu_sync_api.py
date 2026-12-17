"""MC 霉酚酸 — 飞书电子表格同步 API

提供从飞书电子表格同步 MC 台账数据的 HTTP 接口。
"""

from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.production.mc_feishu_sheets_sync import (
    MC_SYNC_MODULES,
    MODULE_LABELS,
    SYNC_HANDLERS,
    mc_created_record_count,
    mc_sheet_sync_times,
    run_mc_sync,
)
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE

router = create_module_router(MODULES_BY_CODE["production"])


class SyncTriggerRequest(BaseModel):
    modules: list[str] = Field(
        default=list(MC_SYNC_MODULES),
        description="要同步的模块列表",
    )


@router.post("/mc/sync/trigger", summary="从飞书电子表格同步MC台账数据")
async def trigger_mc_sync(
    body: SyncTriggerRequest,
    session: AsyncSession = Depends(get_db),
) -> Any:
    """触发从飞书电子表格 "2026年生产台账-mc" 同步数据到本地数据库。

    支持的模块:
    - crude: 粗提
    - extraction: 提取
    - refinement: 二次精制
    - blending: 混粉杂质计算
    - qc: 混粉入库
    - ba: 丁酯盘点
    """
    valid_modules = [m for m in body.modules if m in SYNC_HANDLERS]
    invalid = [m for m in body.modules if m not in SYNC_HANDLERS]

    if not valid_modules:
        return success_response(
            {"error": "没有有效的模块", "invalid": invalid},
            message="请指定至少一个有效模块",
            status_code=400,
        )

    from app.shared import sync_control as control

    async with control.executing("production:ledger:MC", control.MANUAL) as log:
        if log is None:
            raise HTTPException(409, "同步任务正在执行")
        results = await run_mc_sync(valid_modules, session)
        control.record_result(log, results)

    now_iso = datetime.now(UTC).isoformat()
    total_created = mc_created_record_count(results)
    total_updated = sum(
        r.get("updated_records", 0) + r.get("updated_inputs", 0)
        for r in results.values()
        if "error" not in r
    )

    return success_response(
        {
            "results": results,
            "invalid": invalid,
            "total_created": total_created,
            "total_updated": total_updated,
            "synced_at": now_iso,
        },
        message=f"同步完成，共创建 {total_created} 条记录，更新 {total_updated} 条记录",
    )


@router.get("/mc/sync/status", summary="查看MC飞书同步状态")
async def get_mc_sync_status() -> Any:
    """返回各模块的上次同步时间"""
    last_sync = mc_sheet_sync_times()
    return success_response(
        {
            "spreadsheet": "2026年生产台账-mc",
            "modules": {
                mod: {
                    "label": label,
                    "last_sync": last_sync.get(mod),
                }
                for mod, label in MODULE_LABELS.items()
            },
        }
    )
