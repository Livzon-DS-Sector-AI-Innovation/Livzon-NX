"""Workbook definition for the original MV production data sheets."""

import json
from pathlib import Path

from app.modules.production.fa450_feishu import FermentationWorkbookLayout

MV_WORKBOOK = FermentationWorkbookLayout(
    setting_key="mv_fermentation_workbook",
    title="美伐他汀生产实绩",
    numeric_batch_prefix="MV-",
    managed_sync=True,
    sheets={
        "summary": ("基础数据", "BF", 4, 2, "A", "批号"),
        "materials": ("基础料统计", "AC", 4, 2, "A", "批号"),
        "sterilization": ("灭菌降温统计", "W", 2, 1, "A", "批号"),
        "air": ("空气流量", "T", 3, 1, "A", "批号"),
        "speed": ("转速", "T", 3, 1, "A", "批号"),
        "oxygen": ("溶氧", "T", 3, 1, "A", "批号"),
        "ph": ("pH", "T", 3, 1, "A", "批号"),
        "sugar": ("总糖", "T", 3, 1, "A", "批号"),
        "reducingSugar": ("还原糖", "L", 3, 1, "A", "批号"),
        "biomass": ("菌浓", "T", 3, 1, "A", "批号"),
        "glycerol": ("补甘油量", "M", 3, 2, "A", "批号"),
    },
    headers=json.loads(
        Path(__file__).with_name("mv_workbook_headers.json").read_text(encoding="utf-8")
    ),
)
