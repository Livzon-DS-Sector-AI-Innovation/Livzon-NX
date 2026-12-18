from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.response import success_response
from app.modules.environment.hazard_ledger import (
    create_record,
    form_fields,
    list_records,
    list_tabs,
    read_attachment,
    read_config,
    resolve_ledger_url,
    save_config,
    search_people,
    sync_ledger,
    test_config,
)

router = APIRouter()


class HazardTabIn(BaseModel):
    table_id: str
    tab_name: str


class HazardConfigIn(BaseModel):
    app_token: str = ""
    tables: list[HazardTabIn] = Field(default_factory=list)


class HazardResolveIn(BaseModel):
    url: str


class HazardFileIn(BaseModel):
    name: str = ""
    content_base64: str = ""


class HazardCreateIn(BaseModel):
    table_id: str = Field(min_length=1, max_length=100)
    values: dict[str, str] = Field(default_factory=dict)
    people: dict[str, list[str]] = Field(default_factory=dict)
    files: dict[str, list[HazardFileIn]] = Field(default_factory=dict)


@router.get("/hazards/config", summary="读取环保隐患台账绑定")
async def get_hazard_config(db: AsyncSession = Depends(get_db)) -> object:
    return success_response(data=await read_config(db))


@router.put("/hazards/config", summary="保存环保隐患台账绑定")
async def put_hazard_config(
    body: HazardConfigIn, db: AsyncSession = Depends(get_db)
) -> object:
    saved = await save_config(
        db,
        app_token=body.app_token,
        tables=[item.model_dump() for item in body.tables],
    )
    return success_response(data=saved)


@router.post("/hazards/resolve", summary="解析环保隐患多维表格链接")
async def post_hazard_resolve(
    body: HazardResolveIn, db: AsyncSession = Depends(get_db)
) -> object:
    return success_response(data=await resolve_ledger_url(db, body.url))


@router.post("/hazards/test", summary="测试环保隐患台账绑定")
async def post_hazard_test(db: AsyncSession = Depends(get_db)) -> object:
    return success_response(data=await test_config(db))


@router.post("/hazards/sync", summary="把环保隐患台账同步到本地")
async def post_hazard_sync(db: AsyncSession = Depends(get_db)) -> object:
    return success_response(data=await sync_ledger(db))


@router.get("/hazards/tabs", summary="环保隐患台账页签")
async def get_hazard_tabs(db: AsyncSession = Depends(get_db)) -> object:
    return success_response(data=await list_tabs(db))


@router.get("/hazards/fields", summary="环保隐患新建表单字段")
async def get_hazard_fields(
    table_id: str = Query(min_length=1),
    db: AsyncSession = Depends(get_db),
) -> object:
    return success_response(data=await form_fields(db, table_id))


@router.get("/hazards/people", summary="搜索可写入隐患台账的人员")
async def get_hazard_people(
    keyword: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
) -> object:
    return success_response(data=await search_people(db, keyword))


@router.post("/hazards/records", summary="新建环保隐患并写入飞书")
async def post_hazard_record(
    body: HazardCreateIn, db: AsyncSession = Depends(get_db)
) -> object:
    created = await create_record(
        db,
        table_id=body.table_id,
        values=body.values,
        people=body.people,
        files={
            name: [item.model_dump() for item in items]
            for name, items in body.files.items()
        },
    )
    return success_response(data=created)


@router.get("/hazards/records", summary="环保隐患台账记录")
async def get_hazard_records(
    table_id: str = Query(min_length=1),
    db: AsyncSession = Depends(get_db),
) -> object:
    return success_response(data=await list_records(db, table_id))


@router.get(
    "/hazards/records/{record_id}/attachments/content",
    summary="环保隐患附件原图",
)
async def get_hazard_attachment(
    record_id: str,
    table_id: str = Query(min_length=1),
    field: str = Query(min_length=1),
    index: int = Query(ge=0),
    db: AsyncSession = Depends(get_db),
) -> Response:
    content, content_type, headers = await read_attachment(
        db,
        table_id=table_id,
        record_id=record_id,
        field=field,
        index=index,
        thumbnail=False,
    )
    return Response(content=content, media_type=content_type, headers=headers)


@router.get(
    "/hazards/records/{record_id}/attachments/thumbnail",
    summary="环保隐患附件缩略图",
)
async def get_hazard_attachment_thumbnail(
    record_id: str,
    table_id: str = Query(min_length=1),
    field: str = Query(min_length=1),
    index: int = Query(ge=0),
    db: AsyncSession = Depends(get_db),
) -> Response:
    content, content_type, headers = await read_attachment(
        db,
        table_id=table_id,
        record_id=record_id,
        field=field,
        index=index,
        thumbnail=True,
    )
    return Response(content=content, media_type=content_type, headers=headers)
