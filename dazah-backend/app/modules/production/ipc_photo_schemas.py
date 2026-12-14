from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

IpcProduct = Literal["MC", "LN", "DR", "FA", "LV", "MV", "TY", "FL"]
IpcPhotoStage = Literal["seed", "fermentation", "both"]


class IpcPhotoBatchSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    product_code: IpcProduct
    batch_no: str
    sheet_count: int
    stages: list[IpcPhotoStage]
    last_uploaded_at: datetime
    archived_at: datetime | None


class IpcPhotoItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    sheet_number: int
    version: int
    stage: IpcPhotoStage
    original_filename: str
    created_at: datetime


class IpcPhotoBatchDetail(IpcPhotoBatchSummary):
    latest_photos: list[IpcPhotoItem]
