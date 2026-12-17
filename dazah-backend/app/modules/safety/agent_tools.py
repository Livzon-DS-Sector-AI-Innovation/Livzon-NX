"""Read-only Agent tools for the safety hazard ledger."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator

from app.core.exceptions import NotFoundException
from app.modules.agent.tools import ToolContext, agent_tool
from app.modules.safety.schemas.enums import HazardCategory, HazardLevel, HazardType
from app.modules.safety.schemas.hazards import HazardStatsResponse
from app.modules.safety.service import SafetyService
from app.modules.safety.service.work_permit_ledger import list_mirrored_permits
from app.shared.schemas import PageParams

HAZARD_LEDGER_PAGE = "safety:risk-hazard:hazard-inspection:hazard-inspection-ledger"


class HazardListInput(PageParams):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    page_size: int = Field(default=20, ge=1, le=100)
    status: str | None = Field(default=None, min_length=1, max_length=32)
    rectification_status: str | None = Field(default=None, min_length=1, max_length=32)
    hazard_type: HazardType | None = None
    hazard_level: HazardLevel | None = None
    hazard_category: HazardCategory | None = None
    department: str | None = Field(default=None, min_length=1, max_length=100)
    keyword: str | None = Field(
        default=None, min_length=1, max_length=100, description="隐患编号或描述关键词"
    )


class HazardDetailInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hazard_id: UUID = Field(description="隐患台账记录 ID")


class HazardStatsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HazardSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    hazard_no: str
    department: str | None
    description: str = Field(max_length=500)
    hazard_type: str
    hazard_level: str
    hazard_category: str | None
    discovered_at: datetime
    deadline: datetime | None
    status: str
    rectification_status: str

    @field_validator("description", mode="before")
    @classmethod
    def limit_description(cls, value: str) -> str:
        return value if len(value) <= 500 else value[:499] + "…"


class HazardListResult(BaseModel):
    items: list[HazardSummary]
    total: int
    page: int
    page_size: int


@agent_tool(
    name="safety.list_hazards",
    summary="按责任部门、隐患等级、整改状态或关键词查询授权范围内的安全隐患台账",
    input_model=HazardListInput,
    method="GET",
    path="/safety/hazards",
    page_keys=(HAZARD_LEDGER_PAGE,),
    risk_level="low",
    sensitivity="sensitive",
    output_schema=HazardListResult.model_json_schema(),
)
async def list_hazards(
    context: ToolContext, data: HazardListInput
) -> dict[str, JsonValue]:
    rows, total = await SafetyService(context.db).get_hazards(
        skip=(data.page - 1) * data.page_size,
        limit=data.page_size,
        status=data.status,
        rectification_status=data.rectification_status,
        hazard_type=data.hazard_type,
        hazard_level=data.hazard_level,
        hazard_category=data.hazard_category,
        department=data.department,
        keyword=data.keyword,
    )
    return HazardListResult(
        items=[HazardSummary.model_validate(row) for row in rows],
        total=total,
        page=data.page,
        page_size=data.page_size,
    ).model_dump(mode="json")


@agent_tool(
    name="safety.get_hazard",
    summary="按台账记录 ID 查询单条安全隐患、责任部门和整改进度",
    input_model=HazardDetailInput,
    method="GET",
    path="/safety/hazards/{hazard_id}",
    page_keys=(HAZARD_LEDGER_PAGE,),
    risk_level="low",
    sensitivity="sensitive",
    output_schema=HazardSummary.model_json_schema(),
)
async def get_hazard(
    context: ToolContext, data: HazardDetailInput
) -> dict[str, JsonValue]:
    row = await SafetyService(context.db).get_hazard(data.hazard_id)
    if row is None:
        raise NotFoundException("隐患")
    return HazardSummary.model_validate(row).model_dump(mode="json")


@agent_tool(
    name="safety.get_hazard_stats",
    summary="统计授权部门的安全隐患总数、整改和复核进度及逾期数量",
    input_model=HazardStatsInput,
    method="GET",
    path="/safety/hazards/stats",
    page_keys=(HAZARD_LEDGER_PAGE,),
    risk_level="low",
    result_kind="statistics",
    output_schema=HazardStatsResponse.model_json_schema(),
    output_hint="统计覆盖当前授权部门，不应用台账查询筛选。逾期和整改进度可能重叠，不能相加。",
)
async def get_hazard_stats(
    context: ToolContext, _data: HazardStatsInput
) -> dict[str, JsonValue]:
    result = await SafetyService(context.db).get_hazard_stats()
    return HazardStatsResponse.model_validate(result).model_dump(mode="json")


class SafetyQueryPage[Row: BaseModel](BaseModel):
    items: list[Row]
    total: int
    page: int
    page_size: int


class SafetyCheckQuery(PageParams):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: str | None = Field(default=None, min_length=1, max_length=32)
    check_type: str | None = Field(default=None, min_length=1, max_length=32)
    department: str | None = Field(default=None, min_length=1, max_length=100)
    page_size: int = Field(default=20, ge=1, le=50)


class SafetyCheckSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    check_no: str
    check_type: str
    check_date: datetime
    department: str | None
    status: str
    result: str | None
    rectification_required: bool
    rectification_status: str | None
    rectification_deadline: datetime | None


@agent_tool(
    name="safety.list_checks",
    summary="查询授权部门的安全检查记录、检查结果与整改进度",
    input_model=SafetyCheckQuery,
    method="GET",
    path="/safety/checks",
    page_keys=("safety:training-check:safety-check",),
    write=False,
    risk_level="low",
    output_schema=SafetyQueryPage[SafetyCheckSummary].model_json_schema(),
)
async def list_checks(
    context: ToolContext, data: SafetyCheckQuery,
) -> dict[str, JsonValue]:
    rows, total = await SafetyService(context.db).get_checks(
        skip=(data.page - 1) * data.page_size, limit=data.page_size,
        status=data.status, check_type=data.check_type, department=data.department,
    )
    return SafetyQueryPage[SafetyCheckSummary](
        items=[SafetyCheckSummary.model_validate(row) for row in rows],
        total=total, page=data.page, page_size=data.page_size,
    ).model_dump(mode="json")


class WorkPermitQuery(PageParams):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    permit_type: str | None = Field(default=None, min_length=1, max_length=8)
    status: str | None = Field(default=None, min_length=1, max_length=16)
    permit_no: str | None = Field(
        default=None, min_length=1, max_length=100, description="作业票编号",
    )
    created_from: date | None = None
    created_to: date | None = None
    page_size: int = Field(default=20, ge=1, le=50)


class WorkPermitStatus(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    permit_no: str
    permit_type: str
    permit_type_label: str | None
    status: str
    status_label: str | None
    created_at_miao: datetime | None
    current_step: int | None


@agent_tool(
    name="safety.list_work_permit_status",
    summary="从作业票镜像按票号、票种、状态或创建日期查询作业票状态",
    input_model=WorkPermitQuery,
    method="GET",
    path="/safety/work-permits",
    page_keys=("safety:ops-safety:work-permits",),
    write=False,
    risk_level="low",
    output_schema=SafetyQueryPage[WorkPermitStatus].model_json_schema(),
    output_hint="返回本地镜像的票号和状态。作业审批及票面详情由原业务页面提供。",
)
async def list_work_permit_status(
    context: ToolContext, data: WorkPermitQuery,
) -> dict[str, JsonValue]:
    rows, total = await list_mirrored_permits(
        context.db, permit_type=data.permit_type, status=data.status,
        permit_no=data.permit_no, created_from=data.created_from,
        created_to=data.created_to,
        page=data.page, page_size=data.page_size,
    )
    return SafetyQueryPage[WorkPermitStatus](
        items=[WorkPermitStatus.model_validate(row) for row in rows],
        total=total, page=data.page, page_size=data.page_size,
    ).model_dump(mode="json")
