"""Find and version the original photos of a production IPC record."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import UUID

from fastapi import UploadFile
from PIL import Image
from sqlalchemy import Select, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppException, ForbiddenException, NotFoundException
from app.core.upload_security import read_upload_secure, safe_upload_filename
from app.modules.production.ipc_photo_models import IpcPhotoBatch, IpcPhotoVersion
from app.modules.production.ipc_photo_schemas import (
    IpcPhotoBatchDetail,
    IpcPhotoBatchSummary,
    IpcPhotoItem,
    IpcPhotoStage,
    IpcProduct,
)

_IMAGE_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_ORIGINAL_BYTES = 15 * 1024 * 1024
_MAX_PIXELS = 50_000_000


@dataclass(frozen=True, slots=True)
class OriginalPhoto:
    name: str
    content: bytes
    content_type: str
    sha256: str


def _inspect_original(name: str | None, content: bytes) -> OriginalPhoto:
    try:
        with Image.open(BytesIO(content), formats=list(_IMAGE_TYPES)) as image:
            if (
                image.width * image.height > _MAX_PIXELS
                or getattr(image, "n_frames", 1) != 1
            ):
                raise AppException(400, "请上传不超过 5000 万像素的单张照片")
            content_type = _IMAGE_TYPES[image.format or ""]
            image.verify()
    except (
        OSError,
        SyntaxError,
        ValueError,
        KeyError,
        Image.DecompressionBombError,
    ) as exc:
        raise AppException(400, "照片已损坏或格式不支持，请重新选择") from exc
    filename = safe_upload_filename(
        name, fallback=f"质控原图.{content_type.removeprefix('image/')}"
    )
    if Path(filename).suffix.lower() not in _IMAGE_EXTENSIONS:
        raise AppException(400, "请提供 JPEG、PNG 或 WebP 照片")
    return OriginalPhoto(filename, content, content_type, sha256(content).hexdigest())


async def read_original(file: UploadFile) -> OriginalPhoto:
    name, content = await read_upload_secure(
        file,
        max_bytes=MAX_ORIGINAL_BYTES,
        allowed_extensions=_IMAGE_EXTENSIONS,
        allowed_mimes=set(_IMAGE_TYPES.values()),
        what="原图",
    )
    return await asyncio.to_thread(_inspect_original, name, content)


async def read_received_original(name: str | None, content: bytes) -> OriginalPhoto:
    if not content or len(content) > MAX_ORIGINAL_BYTES:
        raise AppException(400, "请选择不超过 15 MB 的照片")
    return await asyncio.to_thread(_inspect_original, name, content)


def photo_path(photo_id: UUID) -> Path:
    return Path(get_settings().UPLOAD_DIR) / "production-ipc-photos" / photo_id.hex


def _write_original(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    try:
        temporary.write_bytes(content)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


class IpcPhotoService:
    def __init__(self, db: AsyncSession, *, allowed_products: frozenset[str]) -> None:
        self.db = db
        self.allowed_products = allowed_products

    def _require_product(self, product_code: str) -> None:
        if product_code not in self.allowed_products:
            raise ForbiddenException("未获授权访问该产品的质控台账")

    async def _batch(self, batch_id: UUID, *, lock: bool = False) -> IpcPhotoBatch:
        query = select(IpcPhotoBatch).where(
            IpcPhotoBatch.id == batch_id,
            IpcPhotoBatch.is_deleted.is_(False),
            IpcPhotoBatch.product_code.in_(self.allowed_products),
        )
        if lock:
            query = query.with_for_update()
        batch = await self.db.scalar(query)
        if batch is None:
            raise NotFoundException("质控原始记录")
        return batch

    def _photos(self, batch_id: UUID) -> Select[tuple[IpcPhotoVersion]]:
        return select(IpcPhotoVersion).where(
            IpcPhotoVersion.batch_id == batch_id, IpcPhotoVersion.is_deleted.is_(False)
        )

    async def batch_id_by_number(self, product: IpcProduct, batch_no: str) -> UUID:
        self._require_product(product)
        batch_id = await self.db.scalar(
            select(IpcPhotoBatch.id).where(
                IpcPhotoBatch.is_deleted.is_(False),
                IpcPhotoBatch.product_code == product,
                IpcPhotoBatch.batch_no == batch_no.strip().upper(),
            )
        )
        if batch_id is None:
            raise AppException(404, "这个批次还没有台账，请先使用「新建」")
        return batch_id

    async def list_batches(
        self,
        *,
        product_code: IpcProduct | None,
        batch_no: str,
        page: int,
        page_size: int,
    ) -> tuple[list[IpcPhotoBatchSummary], int]:
        query = select(IpcPhotoBatch).where(
            IpcPhotoBatch.is_deleted.is_(False),
            IpcPhotoBatch.product_code.in_(self.allowed_products),
        )
        if product_code:
            self._require_product(product_code)
            query = query.where(IpcPhotoBatch.product_code == product_code)
        if batch_no.strip():
            query = query.where(
                IpcPhotoBatch.batch_no.contains(
                    batch_no.strip().upper(), autoescape=True
                )
            )
        total = await self.db.scalar(select(func.count()).select_from(query.subquery()))
        sheet_count = (
            select(func.count(func.distinct(IpcPhotoVersion.sheet_number)))
            .where(
                IpcPhotoVersion.batch_id == IpcPhotoBatch.id,
                IpcPhotoVersion.is_deleted.is_(False),
            )
            .scalar_subquery()
        )
        stages = (
            select(func.array_agg(func.distinct(IpcPhotoVersion.stage)))
            .where(
                IpcPhotoVersion.batch_id == IpcPhotoBatch.id,
                IpcPhotoVersion.is_deleted.is_(False),
            )
            .scalar_subquery()
        )
        rows = await self.db.execute(
            query.add_columns(sheet_count, stages)
            .order_by(IpcPhotoBatch.last_uploaded_at.desc(), IpcPhotoBatch.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return [
            self._summary(batch, count, values or []) for batch, count, values in rows
        ], total or 0

    @staticmethod
    def _summary(
        batch: IpcPhotoBatch, sheet_count: int, stages: list[str]
    ) -> IpcPhotoBatchSummary:
        return IpcPhotoBatchSummary.model_validate(
            {
                "id": batch.id,
                "product_code": batch.product_code,
                "batch_no": batch.batch_no,
                "sheet_count": sheet_count,
                "stages": stages,
                "last_uploaded_at": batch.last_uploaded_at,
                "archived_at": batch.archived_at,
            }
        )

    async def detail(self, batch_id: UUID) -> IpcPhotoBatchDetail:
        batch = await self._batch(batch_id)
        photos = (
            await self.db.scalars(
                self._photos(batch_id)
                .distinct(IpcPhotoVersion.sheet_number)
                .order_by(IpcPhotoVersion.sheet_number, IpcPhotoVersion.version.desc())
            )
        ).all()
        return IpcPhotoBatchDetail(
            **self._summary(
                batch, len(photos), sorted({p.stage for p in photos})
            ).model_dump(),
            latest_photos=[IpcPhotoItem.model_validate(photo) for photo in photos],
        )

    async def history(
        self, batch_id: UUID, sheet_number: int, page: int, page_size: int
    ) -> tuple[list[IpcPhotoItem], int]:
        await self._batch(batch_id)
        query = self._photos(batch_id).where(
            IpcPhotoVersion.sheet_number == sheet_number
        )
        total = await self.db.scalar(select(func.count()).select_from(query.subquery()))
        photos = await self.db.scalars(
            query.order_by(IpcPhotoVersion.version.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return [IpcPhotoItem.model_validate(photo) for photo in photos], total or 0

    async def create_batch(
        self,
        product_code: IpcProduct,
        batch_no: str,
        stage: IpcPhotoStage,
        original: OriginalPhoto,
        actor_id: UUID,
        *,
        allow_same_original: bool = False,
    ) -> IpcPhotoBatchDetail:
        self._require_product(product_code)
        number = batch_no.strip().upper()
        if not number or len(number) > 64 or not number.isprintable():
            raise AppException(422, "请输入有效的生产批号")
        inserted = await self.db.scalar(
            insert(IpcPhotoBatch)
            .values(
                product_code=product_code,
                batch_no=number,
                created_by=actor_id,
                updated_by=actor_id,
            )
            .on_conflict_do_nothing(
                index_elements=[IpcPhotoBatch.product_code, IpcPhotoBatch.batch_no],
                index_where=text("is_deleted = false"),
            )
            .returning(IpcPhotoBatch)
        )
        if inserted is None:
            if allow_same_original:
                batch_id = await self.batch_id_by_number(product_code, number)
                first = await self.db.scalar(
                    self._photos(batch_id).where(
                        IpcPhotoVersion.sheet_number == 1,
                        IpcPhotoVersion.version == 1,
                        IpcPhotoVersion.sha256 == original.sha256,
                    )
                )
                if first is not None and first.stage == stage:
                    return await self.detail(batch_id)
            raise AppException(409, "该产品和批号已有台账，请打开现有台账上传")
        photo = await self._save(inserted, 1, 1, stage, original, actor_id)
        return IpcPhotoBatchDetail(
            **self._summary(inserted, 1, [stage]).model_dump(),
            latest_photos=[IpcPhotoItem.model_validate(photo)],
        )

    async def add_photo(
        self,
        batch_id: UUID,
        *,
        sheet_number: int | None,
        stage: IpcPhotoStage | None,
        original: OriginalPhoto,
        actor_id: UUID,
    ) -> IpcPhotoItem:
        batch = await self._batch(batch_id, lock=True)
        if batch.archived_at is not None:
            raise AppException(409, "该批质控记录已归档")
        query = self._photos(batch_id)
        if sheet_number is None:
            if stage is None:
                raise AppException(422, "新增一页时请选择记录阶段")
            duplicate = await self.db.scalar(
                query.where(IpcPhotoVersion.sha256 == original.sha256).limit(1)
            )
            if duplicate is not None:
                return IpcPhotoItem.model_validate(duplicate)
            last_sheet = await self.db.scalar(
                query.with_only_columns(func.max(IpcPhotoVersion.sheet_number))
            )
            photo = await self._save(
                batch, (last_sheet or 0) + 1, 1, stage, original, actor_id
            )
        else:
            sheet = query.where(IpcPhotoVersion.sheet_number == sheet_number)
            duplicate = await self.db.scalar(
                sheet.where(IpcPhotoVersion.sha256 == original.sha256).limit(1)
            )
            if duplicate is not None:
                return IpcPhotoItem.model_validate(duplicate)
            latest = await self.db.scalar(
                sheet.order_by(IpcPhotoVersion.version.desc()).limit(1)
            )
            if latest is None:
                raise NotFoundException("纸质记录页")
            photo = await self._save(
                batch,
                sheet_number,
                latest.version + 1,
                latest.stage,
                original,
                actor_id,
            )
        return IpcPhotoItem.model_validate(photo)

    async def _save(
        self,
        batch: IpcPhotoBatch,
        sheet_number: int,
        version: int,
        stage: str,
        original: OriginalPhoto,
        actor_id: UUID,
    ) -> IpcPhotoVersion:
        batch.last_uploaded_at = datetime.now(UTC)
        batch.updated_by = actor_id
        photo = IpcPhotoVersion(
            batch_id=batch.id,
            sheet_number=sheet_number,
            version=version,
            stage=stage,
            original_filename=original.name,
            content_type=original.content_type,
            sha256=original.sha256,
            created_by=actor_id,
        )
        self.db.add(photo)
        await self.db.flush()
        try:
            await asyncio.to_thread(
                _write_original, photo_path(photo.id), original.content
            )
        except OSError as exc:
            raise AppException(503, "原图暂时无法保存，请重试") from exc
        return photo

    async def finalize(self, batch_id: UUID, actor_id: UUID) -> IpcPhotoBatchDetail:
        batch = await self._batch(batch_id, lock=True)
        if batch.archived_at is None:
            batch.archived_at = datetime.now(UTC)
            batch.archived_by = actor_id
            batch.updated_by = actor_id
            await self.db.flush()
        return await self.detail(batch_id)

    async def get_photo(self, batch_id: UUID, photo_id: UUID) -> IpcPhotoVersion:
        await self._batch(batch_id)
        photo = await self.db.scalar(
            self._photos(batch_id).where(IpcPhotoVersion.id == photo_id)
        )
        if photo is None:
            raise NotFoundException("原图")
        return photo
