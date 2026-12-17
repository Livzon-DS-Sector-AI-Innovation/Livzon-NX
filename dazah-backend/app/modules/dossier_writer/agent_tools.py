"""Dossier records use the registration page grant, including for non-admins."""

from collections.abc import Iterator
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.modules.agent.tools import ToolContext, agent_tool
from app.modules.dossier_writer.schemas import ChapterResponse
from app.modules.dossier_writer.service import DossierService
from app.shared.schemas import PageParams


class DirectoryQuery(PageParams):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    page_size: int = Field(20, ge=1, le=50)


class DossierQuery(DirectoryQuery):
    keyword: str | None = Field(
        None, min_length=1, max_length=100, description="品种名称"
    )


class ChapterQuery(DirectoryQuery):
    dossier_id: UUID


class DossierRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    product_name: str
    status: str
    parse_status: str
    chapter_count: int


class ChapterRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    chapter_code: str | None
    chapter_title: str
    has_content: bool
    asset_count: int


class DirectoryPage[T: BaseModel](BaseModel):
    items: list[T]
    page: int
    page_size: int
    total: int


@agent_tool(
    name="registration.list_dossiers",
    summary="查询申报资料撰写品种、撰写状态、模板解析进度和章节数",
    input_model=DossierQuery,
    method="GET",
    path="/dossier-writer/products",
    page_keys=("registration:dossier-writer",),
    write=False,
    risk_level="low",
    output_schema=DirectoryPage[DossierRow].model_json_schema(),
)
async def list_dossiers(
    context: ToolContext, data: DossierQuery
) -> dict[str, JsonValue]:
    rows, total = await DossierService(context.db).list_product_dossiers(
        skip=(data.page - 1) * data.page_size,
        limit=data.page_size,
        keyword=data.keyword,
    )
    return DirectoryPage[DossierRow](
        items=[DossierRow.model_validate(row) for row in rows],
        total=total,
        page=data.page,
        page_size=data.page_size,
    ).model_dump(mode="json")


def _flatten(nodes: list[ChapterResponse]) -> Iterator[ChapterResponse]:
    for node in nodes:
        yield node
        yield from _flatten(node.children)


@agent_tool(
    name="registration.list_dossier_chapters",
    summary="按申报资料品种 ID 查询章节目录、内容填写状态及素材数",
    input_model=ChapterQuery,
    method="GET",
    path="/dossier-writer/products/{dossier_id}/chapters",
    page_keys=("registration:dossier-writer",),
    write=False,
    risk_level="low",
    output_schema=DirectoryPage[ChapterRow].model_json_schema(),
)
async def list_chapters(
    context: ToolContext, data: ChapterQuery
) -> dict[str, JsonValue]:
    service = DossierService(context.db)
    if await service.get_product_dossier(data.dossier_id) is None:
        raise HTTPException(404, "未找到品种资料")
    rows = list(_flatten(await service.get_chapter_tree(data.dossier_id)))
    offset = (data.page - 1) * data.page_size
    return DirectoryPage[ChapterRow](
        items=[
            ChapterRow.model_validate(row)
            for row in rows[offset : offset + data.page_size]
        ],
        total=len(rows),
        page=data.page,
        page_size=data.page_size,
    ).model_dump(mode="json")
