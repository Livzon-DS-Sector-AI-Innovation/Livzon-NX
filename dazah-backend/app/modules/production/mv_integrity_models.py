"""Settings and validated edits for MV workbook integrity checks."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class MvSheetRule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    required: bool = False
    columns: list[str] = Field(default_factory=list, max_length=58)
    # Null allows any count. Zero flags multiple records for review.
    max_rows: int | None = Field(default=0, ge=0, le=1000)


class MvIntegrityRules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    delay_days: int = Field(default=0, ge=0, le=30)
    sheets: dict[str, MvSheetRule] = Field(default_factory=dict, max_length=11)


class MvIntegrityUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["integrity_rules"]
    version: UUID
    revision: int = Field(ge=0)
    rules: MvIntegrityRules


class MvSourceLinkUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["integrity_link"]
    version: UUID
    revision: int = Field(ge=0)
    source_batch: str = Field(min_length=1, max_length=128)
    system_batch: str | None = Field(default=None, max_length=128)
