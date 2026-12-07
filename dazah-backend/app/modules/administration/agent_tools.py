"""Read-only Agent tools for administrative notices and dormitories."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.modules.administration.notice_service import NoticeService
from app.modules.administration.service import AdministrationDormitoryService
from app.modules.agent.tools import ToolContext, agent_tool
from app.shared.schemas import PageParams

NOTICE_PAGE = "admin:notice"
DORMITORY_PAGE = "admin:dormitory"


class NoticeListInput(PageParams):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    page_size: int = Field(default=20, ge=1, le=100)
    keyword: str | None = Field(default=None, min_length=1, max_length=255)
    notice_category: str | None = Field(
        default=None, min_length=1, max_length=50, description="公告类别"
    )


class NoticeDetailInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notice_id: UUID = Field(description="公告台账记录 ID")


class DormitoryStatsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoticeSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    notice_no: str
    title: str
    publisher: str
    published_at: str | None
    category: str


class NoticeListResult(BaseModel):
    items: list[NoticeSummary]
    total: int
    page: int
    page_size: int


class DormitoryStats(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    total_rooms: int
    empty_rooms: int
    full_rooms: int
    partial_rooms: int
    total_beds: int
    occupied_beds: int
    occupancy_rate: float = Field(description="床位入住率，使用 0 到 1 的比例")
    synced_at: datetime | None = Field(description="宿舍清单最近一次完整同步时间")


@agent_tool(
    name="administration.list_notices",
    summary="按关键词或类别查询行政公告编号、标题、发布人和发布日期",
    input_model=NoticeListInput,
    method="GET",
    path="/administration/notices",
    page_keys=(NOTICE_PAGE,),
    risk_level="low",
    output_schema=NoticeListResult.model_json_schema(),
)
async def list_notices(
    context: ToolContext, data: NoticeListInput
) -> dict[str, JsonValue]:
    result = await NoticeService(context.db).list_notices(
        page=data.page,
        page_size=data.page_size,
        keyword=data.keyword,
        category=data.notice_category,
    )
    return NoticeListResult(
        items=[NoticeSummary.model_validate(item) for item in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
    ).model_dump(mode="json")


@agent_tool(
    name="administration.get_notice",
    summary="按台账记录 ID 查询一条行政公告的编号、标题、发布人、日期和类别",
    input_model=NoticeDetailInput,
    method="GET",
    path="/administration/notices/{notice_id}",
    page_keys=(NOTICE_PAGE,),
    risk_level="low",
    output_schema=NoticeSummary.model_json_schema(),
)
async def get_notice(
    context: ToolContext, data: NoticeDetailInput
) -> dict[str, JsonValue]:
    item = await NoticeService(context.db).get_notice_item(data.notice_id)
    return NoticeSummary.model_validate(item).model_dump(mode="json")


@agent_tool(
    name="administration.get_dormitory_stats",
    summary="查询宿舍房间和床位总数、入住率、空房和满房数量及数据同步时间",
    input_model=DormitoryStatsInput,
    method="GET",
    path="/administration/dormitory/dashboard-stats",
    page_keys=(DORMITORY_PAGE,),
    risk_level="low",
    result_kind="statistics",
    output_schema=DormitoryStats.model_json_schema(),
    output_hint="以宿舍清单镜像为准。最近完整同步时间为空时，说明数据状态未核实。",
)
async def get_dormitory_stats(
    context: ToolContext, _data: DormitoryStatsInput
) -> dict[str, JsonValue]:
    result = await AdministrationDormitoryService(context.db).get_dashboard_stats()
    return DormitoryStats.model_validate(result).model_dump(mode="json")
