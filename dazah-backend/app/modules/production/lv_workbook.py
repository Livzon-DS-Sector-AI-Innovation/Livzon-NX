"""Workbook layout for the LV fermentation records."""

from app.modules.production.fa450_feishu import FermentationWorkbookLayout, SheetKey

_SHEETS: dict[SheetKey, tuple[str, str, int, int, str, str]] = {
    "summary": ("基础数据", "BE", 4, 2, "A", "批号"),
    "materials": ("基础料统计", "AD", 3, 1, "A", "批号"),
    "sterilization": ("灭菌降温统计", "W", 2, 1, "A", "批号"),
    # 原表 A 列无标题，按下方分组表头与 LV 批号校验。
    "biomass": ("菌浓", "U", 3, 2, "A", ""),
    "sugar": ("总糖", "S", 3, 2, "A", "批号"),
    "ph": ("pH", "S", 3, 2, "A", "批号"),
    "reducingSugar": ("还原糖", "S", 3, 2, "A", "批号"),
    "air": ("空气流量", "T", 3, 2, "A", "批号"),
    "speed": ("转速", "R", 3, 2, "A", "批号"),
    "oxygen": ("溶氧", "R", 3, 2, "A", "批号"),
    "soybeanOil": ("补豆油", "O", 3, 2, "A", "批号"),
    "sugarFeed": ("补糖量", "R", 3, 2, "A", "批号"),
}

LV_WORKBOOK = FermentationWorkbookLayout(
    setting_key="lv_fermentation_workbook",
    title="洛伐他汀生产实绩",
    numeric_batch_prefix="LV-",
    batch_pattern=r"LV-\d{3,6}(?:/\d{1,6})?",
    managed_sync=True,
    sheets=_SHEETS,
    optional_sheets=frozenset(key for key in _SHEETS if key != "summary"),
    headers={
        "summary": {
            "V3": "罐号",
            "W3": "进罐日期",
            "AR3": "放罐日期",
            "BB4": "总产量",
        },
        "materials": {"B1": "罐号", "C1": "种子罐", "K1": "罐号", "L1": "发酵罐"},
        "sterilization": {"E1": "种子灭菌降温统计", "N1": "发酵灭菌降温统计"},
        "biomass": {
            "B2": "罐号",
            "C1": "种子罐",
            "C2": "菌浓",
            "H1": "发酵罐",
            "H2": "菌浓",
        },
        "sugar": {"C1": "种子罐", "C2": "总糖", "H1": "发酵罐", "H2": "总糖"},
        "ph": {"C1": "种子罐", "C2": "pH", "H1": "发酵罐", "H2": "pH"},
        "reducingSugar": {
            "C1": "种子罐",
            "C2": "还原糖",
            "H1": "发酵罐",
            "H2": "还原糖",
        },
        "air": {"C1": "种子罐", "C2": "流量", "H1": "发酵罐", "H2": "流量"},
        "speed": {"C1": "种子罐", "C2": "转速", "H1": "发酵罐", "H2": "转速"},
        "oxygen": {"C1": "种子罐", "C2": "溶氧", "H1": "发酵罐", "H2": "溶氧"},
        "soybeanOil": {"B2": "罐号", "D2": "豆油L", "O3": "总补豆油L"},
        "sugarFeed": {"B2": "罐号", "C2": "开始补糖", "R3": "总补糖量L"},
    },
)
