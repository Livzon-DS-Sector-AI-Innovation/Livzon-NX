"""Stable identities shared by production API, event and scheduled callers."""

from app.modules.production.overview_visibility import PRODUCT_NAMES


def origin(group: str, code: str) -> str:
    return f"production:{group}:{code}"


def config_key(name: str, target: str) -> str:
    code = next((k for k, v in PRODUCT_NAMES.items() if v == name), name)
    if target == "schedule_excel":
        return origin("schedule", code)
    if target == "seed_culture":
        return origin("seed", code)
    if target == "fl_batch":
        return origin("board", "FL")
    if name in ("生产计划", "销售计划"):
        return origin("plan", "sales" if target == "sales_plan" else "plan")
    if target == "dr_ledger" or (target == "production_plan" and code in ("FA", "MC")):
        return origin("ledger", code)
    return origin("other", target + ":" + code)


def workbook_key(setting: str) -> str:
    return origin("book", "FA" if setting == "fa450_workbook" else setting[:2].upper())
