"""Read-only R&D project directory."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.modules.agent.tools import ToolContext, agent_tool
from app.modules.research import service
from app.modules.research.schemas import ResearchProjectStage, ResearchProjectStatus
from app.shared.schemas import PageParams


class ProjectQuery(PageParams):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    keyword: str | None = Field(None, min_length=1, max_length=100)
    project_type: str | None = Field(None, min_length=1, max_length=100)
    stage: ResearchProjectStage | None = None
    status: ResearchProjectStatus | None = None
    page_size: int = Field(20, ge=1, le=50)


class ProjectRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    project_no: str
    name: str
    project_type: str | None
    stage: str
    status: str


class ProjectPage(BaseModel):
    items: list[ProjectRow]
    total: int
    page: int
    page_size: int


@agent_tool(
    name="research.list_projects",
    summary="按关键词、项目类型、研发阶段或状态查询研发项目",
    input_model=ProjectQuery,
    method="GET",
    path="/research/projects",
    page_keys=("rd:projects",),
    write=False,
    risk_level="low",
    output_schema=ProjectPage.model_json_schema(),
)
async def list_projects(
    context: ToolContext, data: ProjectQuery
) -> dict[str, JsonValue]:
    rows, total = await service.get_projects(context.db, **data.model_dump())
    return ProjectPage(
        items=[ProjectRow.model_validate(row) for row in rows],
        total=total,
        page=data.page,
        page_size=data.page_size,
    ).model_dump(mode="json")
