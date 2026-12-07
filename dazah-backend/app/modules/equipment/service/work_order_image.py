"""Work order image service."""

import os
import uuid

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppException, NotFoundException
from app.modules.equipment import repository as repo
from app.modules.equipment.models.work_order_image import WorkOrderImage
from app.modules.equipment.page_scope import require_workshop
from app.modules.equipment.schemas.work_order_image import WORK_ORDER_IMAGE_LIMIT
from app.platform.identity.data_scope import current_page_visible_sections

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}


async def upload_images(
    db: AsyncSession,
    work_order_id: uuid.UUID,
    files: list[UploadFile],
) -> list[WorkOrderImage]:
    from app.core.storage import is_enabled as minio_enabled
    from app.core.storage import upload_object

    settings = get_settings()
    scoped = current_page_visible_sections.get() is not None
    wo = (
        await repo.get_work_order_by_id(db, work_order_id, for_update=True)
        if scoped else await repo.get_work_order_by_id(db, work_order_id)
    )
    if not wo:
        raise NotFoundException("工单", str(work_order_id))
    if scoped:
        require_workshop(wo.equipment.workshop_code if wo.equipment else None)

    existing = await repo.get_images_by_work_order(db, work_order_id)
    if len(existing) + len(files) > 9:
        raise AppException(
            status_code=400,
            message="每个工单最多上传9张图片",
            detail={"error_code": WORK_ORDER_IMAGE_LIMIT},
        )

    validated_files: list[tuple[UploadFile, str, int]] = []
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    for file in files:
        ext = os.path.splitext(file.filename or "")[1].lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise AppException(status_code=415, message="不支持的文件类型")

        file_size = file.size
        if file_size is None:
            raise AppException(message="无法获取文件大小")
        if file_size > max_bytes:
            raise AppException(
                status_code=413,
                message=f"文件大小超过限制（{settings.MAX_UPLOAD_SIZE_MB}MB）",
            )
        validated_files.append((file, ext, file_size))

    upload_dir = os.path.join(settings.UPLOAD_DIR, "work-orders", str(work_order_id))
    os.makedirs(upload_dir, exist_ok=True)
    images = []
    for file, ext, file_size in validated_files:
        stored_name = f"{uuid.uuid4()}{ext}"
        content = await file.read()

        if minio_enabled():
            object_key = f"work-orders/{work_order_id}/{stored_name}"
            upload_object(
                module="equipment",
                object_key=object_key,
                data=content,
                length=len(content),
                content_type=file.content_type or "image/jpeg",
            )
            stored_path = object_key
        else:
            file_path = os.path.join(upload_dir, stored_name)
            with open(file_path, "wb") as f:
                f.write(content)
            stored_path = file_path

        image = await repo.create_image(
            db,
            {
                "work_order_id": work_order_id,
                "file_name": file.filename or stored_name,
                "file_path": stored_path,
                "file_size": file_size,
            },
        )
        images.append(image)

    return images


async def get_images(
    db: AsyncSession, work_order_id: uuid.UUID
) -> list[WorkOrderImage]:
    return await repo.get_images_by_work_order(db, work_order_id)


async def delete_image(db: AsyncSession, image_id: uuid.UUID) -> None:
    from app.core.storage import delete_object
    from app.core.storage import is_enabled as minio_enabled

    image = await repo.get_image_by_id(db, image_id)
    if not image:
        raise NotFoundException("图片", str(image_id))

    if minio_enabled():
        try:
            delete_object("equipment", image.file_path)
        except Exception:
            pass
    elif os.path.exists(image.file_path):
        os.remove(image.file_path)

    await repo.delete_image(db, image)
