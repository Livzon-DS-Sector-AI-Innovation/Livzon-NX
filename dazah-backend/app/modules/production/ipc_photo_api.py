"""Batch-scoped access to original intermediate quality control photos."""

import asyncio
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, File, Form, Path, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.exceptions import NotFoundException
from app.core.response import paginated_response, success_response
from app.modules.production.ipc_photo_config import (
    IpcPhotoFeishuConfigUpdate,
    IpcPhotoFeishuConfigView,
    view_ipc_photo_feishu_config,
    write_ipc_photo_feishu_config,
)
from app.modules.production.ipc_photo_schemas import (
    IpcPhotoBatchDetail,
    IpcPhotoBatchSummary,
    IpcPhotoItem,
    IpcPhotoStage,
    IpcProduct,
)
from app.modules.production.ipc_photo_service import (
    IpcPhotoService,
    photo_path,
    read_original,
)
from app.modules.production.production_stage_access import can_use_product_photo
from app.platform.identity.data_scope import (
    current_page_key,
    current_page_visible_sections,
)
from app.platform.identity.deps import require_current_user
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_policy import IPC_PHOTO_PAGE_KEY, PAGE_VISIBLE_SECTIONS
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE
from app.shared.schemas import ApiResponseEnvelope

router = create_module_router(MODULES_BY_CODE["production"])
DbSession = Annotated[AsyncSession, Depends(get_db)]
Actor = Annotated[User, Depends(require_current_user)]
PhotoFile = Annotated[UploadFile, File(description="纸质记录原图")]


_feishu_config_lock = asyncio.Lock()


async def _photo_service(
    db: DbSession, actor: Actor, request: Request
) -> IpcPhotoService:
    products = PAGE_VISIBLE_SECTIONS[IPC_PHOTO_PAGE_KEY]
    if actor.role != "admin":
        sections = (
            current_page_visible_sections.get()
            if current_page_key.get() == IPC_PHOTO_PAGE_KEY
            else None
        )
        products = products.intersection(sections or ())
        if products - {"FL"}:
            required: Literal["query", "operate"] = (
                "query" if request.method in {"GET", "HEAD"} else "operate"
            )
            grants = await PagePermissionService().effective_grants(db, user=actor)
            products = frozenset(
                product
                for product in products
                if can_use_product_photo(grants, product, required)
            )
    return IpcPhotoService(db, allowed_products=products)


PhotoService = Annotated[IpcPhotoService, Depends(_photo_service)]


@router.get(
    "/ipc-photo-batches/settings/feishu",
    response_model=ApiResponseEnvelope[IpcPhotoFeishuConfigView],
    summary="查看质控原图飞书机器人配置",
)
async def get_ipc_photo_feishu_config(db: DbSession) -> JSONResponse:
    return success_response(await view_ipc_photo_feishu_config(db))


@router.put(
    "/ipc-photo-batches/settings/feishu",
    response_model=ApiResponseEnvelope[IpcPhotoFeishuConfigView],
    summary="保存质控原图飞书机器人配置",
)
async def put_ipc_photo_feishu_config(
    body: IpcPhotoFeishuConfigUpdate, db: DbSession
) -> JSONResponse:
    from app.modules.production.ws_client import restart_ws_from_db

    async with _feishu_config_lock:
        config = await write_ipc_photo_feishu_config(db, body)
        await restart_ws_from_db()
    return success_response(config)


@router.get(
    "/ipc-photo-batches",
    response_model=ApiResponseEnvelope[list[IpcPhotoBatchSummary]],
    summary="查询中间体质控原始照片台账",
)
async def list_ipc_photo_batches(
    service: PhotoService,
    product_code: IpcProduct | None = None,
    batch_no: str = Query("", max_length=64),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> JSONResponse:
    rows, total = await service.list_batches(
        product_code=product_code, batch_no=batch_no, page=page, page_size=page_size
    )
    return paginated_response(rows, page, page_size, total)


@router.post(
    "/ipc-photo-batches",
    response_model=ApiResponseEnvelope[IpcPhotoBatchDetail],
    summary="按生产批号保存首张质控原图",
    status_code=201,
)
async def create_ipc_photo_batch(
    service: PhotoService,
    actor: Actor,
    file: PhotoFile,
    product_code: Annotated[IpcProduct, Form()],
    batch_no: Annotated[str, Form(min_length=1, max_length=64)],
    stage: Annotated[IpcPhotoStage, Form()],
) -> JSONResponse:
    result = await service.create_batch(
        product_code, batch_no, stage, await read_original(file), actor.id
    )
    return success_response(result, status_code=201)


@router.get(
    "/ipc-photo-batches/{batch_id}",
    response_model=ApiResponseEnvelope[IpcPhotoBatchDetail],
    summary="查看质控批次及每页最新照片",
)
async def get_ipc_photo_batch(batch_id: UUID, service: PhotoService) -> JSONResponse:
    return success_response(await service.detail(batch_id))


@router.post(
    "/ipc-photo-batches/{batch_id}/photos",
    response_model=ApiResponseEnvelope[IpcPhotoItem],
    summary="新增纸质记录页或保留同页的新版本",
)
async def add_ipc_photo(
    batch_id: UUID,
    service: PhotoService,
    actor: Actor,
    file: PhotoFile,
    sheet_number: Annotated[int | None, Form(ge=1)] = None,
    stage: Annotated[IpcPhotoStage | None, Form()] = None,
) -> JSONResponse:
    photo = await service.add_photo(
        batch_id,
        sheet_number=sheet_number,
        stage=stage,
        original=await read_original(file),
        actor_id=actor.id,
    )
    return success_response(photo)


@router.get(
    "/ipc-photo-batches/{batch_id}/sheets/{sheet_number}/versions",
    response_model=ApiResponseEnvelope[list[IpcPhotoItem]],
    summary="按页查询原图版本",
)
async def get_ipc_photo_history(
    batch_id: UUID,
    sheet_number: Annotated[int, Path(ge=1)],
    service: PhotoService,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> JSONResponse:
    rows, total = await service.history(batch_id, sheet_number, page, page_size)
    return paginated_response(rows, page, page_size, total)


@router.get(
    "/ipc-photo-batches/{batch_id}/photos/{photo_id}/image",
    response_class=FileResponse,
    responses={
        200: {
            "content": {
                "image/jpeg": {},
                "image/png": {},
                "image/webp": {},
            }
        }
    },
    summary="预览原始照片",
)
async def get_ipc_photo_image(
    batch_id: UUID, photo_id: UUID, service: PhotoService
) -> FileResponse:
    photo = await service.get_photo(batch_id, photo_id)
    path = photo_path(photo.id)
    if not await asyncio.to_thread(path.is_file):
        raise NotFoundException("原图文件")
    return FileResponse(
        path,
        media_type=photo.content_type,
        filename=photo.original_filename,
        content_disposition_type="inline",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/ipc-photo-batches/{batch_id}/archive",
    response_model=ApiResponseEnvelope[IpcPhotoBatchDetail],
    summary="归档已完成的中间体质控原始记录",
)
async def archive_ipc_photo_batch(
    batch_id: UUID, service: PhotoService, actor: Actor
) -> JSONResponse:
    return success_response(await service.finalize(batch_id, actor.id))
