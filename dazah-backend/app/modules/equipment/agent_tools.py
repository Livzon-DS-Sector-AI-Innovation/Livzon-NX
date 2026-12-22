"""Read-only equipment tools bound to workshop pages."""

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import HTTPException
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    model_validator,
)

from app.modules.agent.tools import ToolContext, agent_tool
from app.modules.equipment.page_scope import require_workshop
from app.modules.equipment.service import (
    equipment,
    inspection_feishu_mirror,
    repair_ledger,
)
from app.modules.equipment.workshop_codes import canonical_workshop
from app.shared.schemas import PageParams

Workshop = Annotated[
    str,
    Field(pattern=r"^[a-z0-9][a-z0-9-]{0,8}[a-z0-9]$"),
    AfterValidator(canonical_workshop),
]


class EquipmentPage[Row: BaseModel](BaseModel):
    items: list[Row]
    total: int
    page: int
    page_size: int


class EquipmentQuery(PageParams):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    workshop: Workshop | None = Field(default=None, description="车间代码")
    keyword: str | None = Field(default=None, min_length=1, max_length=100)
    page_size: int = Field(default=20, ge=1, le=50)


class EquipmentLedgerQuery(EquipmentQuery):
    status: str | None = Field(default=None, min_length=1, max_length=20)


class EquipmentLedgerRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    equipment_no: str
    name: str
    workshop_code: str
    status: str
    model: str | None


@agent_tool(
    name="equipment.list_assets",
    summary="按设备编号、名称、车间或状态查询设备台账",
    input_model=EquipmentLedgerQuery,
    method="GET",
    path="/equipment/equipments",
    page_keys=("equipment:assets",),
    write=False,
    risk_level="low",
    output_schema=EquipmentPage[EquipmentLedgerRow].model_json_schema(),
    output_hint="拥有部分车间权限时，必须提供已授权的车间代码。",
)
async def list_assets(
    context: ToolContext,
    data: EquipmentLedgerQuery,
) -> dict[str, JsonValue]:
    require_workshop(data.workshop)
    rows, total = await equipment.get_equipments(
        context.db,
        workshop_code=data.workshop,
        keyword=data.keyword,
        status=data.status,
        page=data.page,
        page_size=data.page_size,
    )
    return EquipmentPage[EquipmentLedgerRow](
        items=[EquipmentLedgerRow.model_validate(row) for row in rows],
        total=total,
        page=data.page,
        page_size=data.page_size,
    ).model_dump(mode="json")


class WorkshopInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workshop: Workshop = Field(description="车间代码")


class InspectionProgress(BaseModel):
    workshop: str
    date: date
    total_devices: int
    inspected: int
    abnormal: int
    am_inspected: int
    pm_inspected: int
    last_synced_at: datetime | None
    sync_status: str | None


@agent_tool(
    name="equipment.get_inspection_progress",
    summary="查询指定车间今日应巡、已巡、异常和上午下午巡检进度",
    input_model=WorkshopInput,
    method="GET",
    path="/equipment/inspection/feishu/today-summary",
    page_keys=("equipment:inspection",),
    write=False,
    risk_level="low",
    output_schema=InspectionProgress.model_json_schema(),
    result_kind="statistics",
    output_hint="来自本地巡检镜像，汇报时说明同步时间。逾期需结合业务截止时间核实。",
)
async def get_inspection_progress(
    context: ToolContext,
    data: WorkshopInput,
) -> dict[str, JsonValue]:
    require_workshop(data.workshop)
    states = await inspection_feishu_mirror.get_sync_states(context.db, data.workshop)
    state = next((item for item in states if item["table_key"] == "today"), None)
    if state is None or state["last_synced_at"] is None:
        raise HTTPException(404, "该车间暂无已同步的今日巡检镜像")
    result = await inspection_feishu_mirror.today_summary(context.db, data.workshop)
    return InspectionProgress.model_validate(
        {
            **result,
            "workshop": data.workshop,
            "last_synced_at": state["last_synced_at"],
            "sync_status": state["last_status"],
        }
    ).model_dump(mode="json")


class RepairQuery(EquipmentQuery):
    workshop: Workshop = Field(description="车间代码")
    date_from: date | None = None
    date_to: date | None = None
    result_status: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_period(self) -> "RepairQuery":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("起始日期不得晚于结束日期")
        return self


class RepairLedgerRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workshop_code: str
    equipment_text: str | None
    repaired_at: date | None
    result: str | None


@agent_tool(
    name="equipment.list_repair_records",
    summary="按授权车间、日期、设备关键词或维修后状态查询检修台账",
    input_model=RepairQuery,
    method="GET",
    path="/equipment/repair/records",
    page_keys=("equipment:summary", "equipment:maintenance"),
    write=False,
    risk_level="low",
    output_schema=EquipmentPage[RepairLedgerRow].model_json_schema(),
    output_hint="维修后状态来自检修台账原文。缺失状态时无法核实进度。",
)
async def list_repair_records(
    context: ToolContext,
    data: RepairQuery,
) -> dict[str, JsonValue]:
    require_workshop(data.workshop)
    rows, total = await repair_ledger.list_records(
        context.db,
        workshop=data.workshop,
        date_from=data.date_from,
        date_to=data.date_to,
        keyword=data.keyword,
        result_status=data.result_status,
        page=data.page,
        page_size=data.page_size,
    )
    return EquipmentPage[RepairLedgerRow](
        items=[RepairLedgerRow.model_validate(row) for row in rows],
        total=total,
        page=data.page,
        page_size=data.page_size,
    ).model_dump(mode="json")


class FrequencyQuery(WorkshopInput):
    date_from: date | None = None
    date_to: date | None = None
    limit: int = Field(default=10, ge=1, le=50)

    @model_validator(mode="after")
    def validate_period(self) -> "FrequencyQuery":
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("起始日期不得晚于结束日期")
        return self


class RepeatedRepair(BaseModel):
    equipment_text: str
    times: int
    last_repaired_at: date | None


class RepairRanking(BaseModel):
    workshop: str
    rows: list[RepeatedRepair]
    limit: int


@agent_tool(
    name="equipment.get_repeat_repairs",
    summary="按授权车间和日期统计重复维修设备及检修频次排行",
    input_model=FrequencyQuery,
    method="GET",
    path="/equipment/repair/frequency",
    page_keys=("equipment:maintenance",),
    write=False,
    risk_level="low",
    result_kind="statistics",
    output_schema=RepairRanking.model_json_schema(),
    output_hint=(
        "按检修台账中的设备名称原文分组，至少两次，仅展示前 limit 组。"
        "同名可能并非同一资产。"
    ),
)
async def get_repeat_repairs(
    context: ToolContext, data: FrequencyQuery,
) -> dict[str, JsonValue]:
    require_workshop(data.workshop)
    rows = await repair_ledger.frequency(context.db, **data.model_dump(), repeated=True)
    return RepairRanking(
        workshop=data.workshop, limit=data.limit,
        rows=[RepeatedRepair.model_validate(row) for row in rows],
    ).model_dump(mode="json")
