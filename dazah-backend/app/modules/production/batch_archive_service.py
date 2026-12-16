"""Read a batch case file and preserve the verified source versions."""

from datetime import datetime
from hashlib import sha256
from typing import Annotated
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.equipment.public_api import (
    DowntimeOut,
    batch_downtime,
    downtime_workshops,
)
from app.modules.production.batch_archive_models import BatchArchiveVersion
from app.modules.production.ipc_photo_models import IpcPhotoBatch, IpcPhotoVersion
from app.modules.production.production_stage_access import can_use_product_photo
from app.modules.production.public_api import (
    batch_summary,
    find_batch_record,
    visible_batch_products,
)
from app.modules.production.schedule_anomaly_api import ScheduleTrackingBatch
from app.platform.identity.models import User
from app.platform.identity.page_permissions import PagePermissionService

BatchId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_upper=True, min_length=1, max_length=64
    ),
]


class ArchivePhoto(BaseModel):
    id: UUID
    batch_id: UUID
    sheet_number: int
    version: int
    stage: str
    original_filename: str


class BatchContent(BaseModel):
    product: str
    batch: ScheduleTrackingBatch
    photos: list[ArchivePhoto]
    downtime: list[DowntimeOut]


class ArchiveRevision(BaseModel):
    version: int
    author: str
    reason: str
    missing_reason: str
    created_at: datetime
    digest: str


class BatchArchive(BaseModel):
    content: BatchContent
    digest: str
    versions: list[ArchiveRevision]
    version: int | None = None
    missing: list[str]


class ConfirmArchive(BaseModel):
    product: str = Field(pattern=r"^[A-Z]{2}$")
    batch_no: BatchId
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    expected_version: int = Field(ge=0)
    reason: str = Field("", max_length=500)
    missing_reason: str = Field("", max_length=500)


async def photo_access(db: AsyncSession, user: User, product: str) -> bool:
    if user.role == "admin":
        return True
    grants = await PagePermissionService().effective_grants(db, user=user)
    page = next(
        (g for g in grants if g.page_key == "production:shift-log:shift-log-quality"),
        None,
    )
    return bool(
        page
        and "query" in page.permissions
        and (page.visible_sections is None or product in page.visible_sections)
        and can_use_product_photo(grants, product, "query")
    )


async def archive_photos(
    db: AsyncSession, product: str, batch: str
) -> list[ArchivePhoto]:
    model = IpcPhotoVersion
    query = (
        select(model)
        .join(IpcPhotoBatch, model.batch_id == IpcPhotoBatch.id)
        .where(
            IpcPhotoBatch.product_code == product,
            IpcPhotoBatch.batch_no == batch,
            IpcPhotoBatch.is_deleted.is_(False),
            model.is_deleted.is_(False),
        )
        .distinct(model.sheet_number)
        .order_by(model.sheet_number, model.version.desc())
    )
    return [
        ArchivePhoto.model_validate(photo, from_attributes=True)
        for photo in await db.scalars(query)
    ]


def missing_items(content: BatchContent) -> list[str]:
    batch = content.batch
    fields = {
        "实际发酵罐": bool(batch.actual_tanks),
        "实际进罐": bool(batch.inoculated_at),
        "实际放罐": bool(batch.dumped_at),
        "单批产量": batch.yield_kg is not None,
        "生产数据复核": not batch.review_reason,
    }
    return [label for label, present in fields.items() if not present]


def _content_digest(content: BatchContent) -> str:
    # A shared stop's write revision also increments for other batches.
    # Preserve it in the snapshot, but compare only this batch's information.
    payload = content.model_dump_json(exclude={"downtime": {"__all__": {"revision"}}})
    return sha256(payload.encode()).hexdigest()


async def versions(
    db: AsyncSession, product: str, batch: str
) -> list[BatchArchiveVersion]:
    model = BatchArchiveVersion
    return list(
        await db.scalars(
            select(model)
            .where(
                model.product == product,
                model.batch_no == batch,
                model.is_deleted.is_(False),
            )
            .order_by(model.version.desc())
        )
    )


def restored_archive(
    selected: BatchArchiveVersion,
    revisions: list[ArchiveRevision],
    workshops: set[str] | None,
    photos_allowed: bool,
) -> BatchArchive:
    content = BatchContent.model_validate(selected.content)
    if not photos_allowed:
        content.photos = []
    if workshops is not None:
        content.downtime = [
            item for item in content.downtime if item.workshop_code in workshops
        ]
    return BatchArchive(
        content=content,
        digest=selected.digest,
        versions=revisions,
        version=selected.version,
        missing=missing_items(content),
    )


async def read_archive(
    db: AsyncSession, user: User, product: str, batch: str, version: int | None = None
) -> BatchArchive:
    if product not in await visible_batch_products(db, user):
        raise HTTPException(403, "无权查询该产品的批次档案")
    saved = await versions(db, product, batch)
    workshops = await downtime_workshops(db, user)
    photos_allowed = await photo_access(db, user, product)
    revisions = [
        ArchiveRevision.model_validate(item, from_attributes=True) for item in saved
    ]
    if version is not None:
        selected = next((item for item in saved if item.version == version), None)
        if selected is None:
            raise HTTPException(404, "档案版本不存在")
        return restored_archive(selected, revisions, workshops, photos_allowed)
    batches = await batch_summary(db, product)
    record = find_batch_record(batches, batch)
    if record is None:
        if saved:
            return restored_archive(saved[0], revisions, workshops, photos_allowed)
        raise HTTPException(404, "未找到该产品的完整批号")
    content = BatchContent(
        product=product,
        batch=record,
        photos=await archive_photos(db, product, batch) if photos_allowed else [],
        downtime=await batch_downtime(db, product, batch, workshops),
    )
    digest = _content_digest(content)
    return BatchArchive(
        content=content,
        digest=digest,
        versions=revisions,
        missing=missing_items(content),
    )


async def confirm_archive(
    db: AsyncSession, user: User, request: ConfirmArchive
) -> BatchArchive:
    product, batch = request.product, request.batch_no
    if product not in await visible_batch_products(db, user, write=True):
        raise HTTPException(403, "无权归档该产品的批次")
    await db.execute(
        select(
            func.pg_advisory_xact_lock(
                func.hashtextextended(f"batch-archive:{product}:{batch}", 0)
            )
        )
    )
    live = await read_archive(db, user, product, batch)
    if live.version is not None:
        raise HTTPException(409, "实时批次记录已不可用，可继续查看已归档的版本")
    latest = live.versions[0] if live.versions else None
    if live.digest != request.digest:
        raise HTTPException(409, "批次资料已更新，请刷新核对后再归档")
    if latest and latest.digest == live.digest:
        return await read_archive(db, user, product, batch, latest.version)
    # Compare older snapshots without rewriting their recorded digests.
    prior_content = None
    if latest:
        prior = await db.scalar(
            select(BatchArchiveVersion).where(
                BatchArchiveVersion.product == product,
                BatchArchiveVersion.batch_no == batch,
                BatchArchiveVersion.version == latest.version,
                BatchArchiveVersion.is_deleted.is_(False),
            )
        )
        if prior is not None:
            prior_content = BatchContent.model_validate(prior.content)
            if _content_digest(prior_content) == live.digest:
                return await read_archive(db, user, product, batch, latest.version)
    if (latest.version if latest else 0) != request.expected_version:
        raise HTTPException(409, "档案版本已更新，请刷新后再提交")
    if not live.content.batch.dumped_at:
        raise HTTPException(422, "请先确认实际放罐，再归档本批")
    reason, missing_reason = request.reason.strip(), request.missing_reason.strip()
    if latest and not reason:
        raise HTTPException(422, "请填写修订原因")
    if live.missing and not missing_reason:
        raise HTTPException(422, "请说明缺项或待核对事项")
    if prior_content is not None:
        workshops = await downtime_workshops(db, user)
        has_hidden_downtime = workshops is not None and any(
            item.workshop_code not in workshops for item in prior_content.downtime
        )
        has_hidden_photos = bool(prior_content.photos) and not await photo_access(
            db, user, product
        )
        if has_hidden_downtime or has_hidden_photos:
            raise HTTPException(
                403, "修订前需要具备上一版本所含设备和质控资料的查看权限"
            )
    version = request.expected_version + 1
    db.add(
        BatchArchiveVersion(
            product=product,
            batch_no=batch,
            version=version,
            digest=live.digest,
            content=live.content.model_dump(mode="json"),
            author=user.name,
            reason=reason or "首次归档",
            missing_reason=missing_reason,
            created_by=user.id,
        )
    )
    await db.flush()
    result = await read_archive(db, user, product, batch, version)
    await db.commit()
    return result
