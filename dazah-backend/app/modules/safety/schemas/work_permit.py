"""妙搭作业票只读台账 Schema。

原作业票引擎已下线（发起/审批/签字全部由飞书妙搭承接）。本平台只保留
只读台账：列表/统计来自本地镜像表，详情按需拉妙搭 OpenAPI（含签名图），
PDF 由妙搭服务端生成、本平台代理下载。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class MiaoPermitStepItem(BaseModel):
    """审批步骤（妙搭列表/详情原样映射，字段名 snake_case）。"""

    id: str | None = None
    step_order: int = 0
    step_name: str = ""
    approver_id: str | None = None
    approver_name: str | None = None
    sign_mode: str | None = None
    status: str = "pending"
    status_label: str | None = None
    comment: str | None = None
    signed_at: datetime | None = None
    signature_url: str | None = Field(
        default=None, description="手写签名图（PNG base64 data URL）"
    )


class MiaoPermitItem(BaseModel):
    """台账列表行（镜像字段）。"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    permit_no: str
    permit_type: str
    permit_type_label: str | None = None
    status: str
    status_label: str | None = None
    applicant_unit: str | None = None
    work_unit: str | None = None
    content: str | None = None
    location: str | None = None
    planned_start: str | None = None
    planned_end: str | None = None
    created_at_miao: datetime | None = None
    created_by_miao: str | None = None
    applicant_name: str | None = None
    current_step: int | None = None
    steps: list[MiaoPermitStepItem] = Field(default_factory=list)


class MiaoPermitListResponse(BaseModel):
    items: list[MiaoPermitItem] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20


class MiaoPermitStatsResponse(BaseModel):
    total: int = 0
    by_status: dict[str, int] = Field(default_factory=dict)
    by_type: dict[str, int] = Field(default_factory=dict)


class MiaoPermitDetailResponse(MiaoPermitItem):
    """台账详情：镜像字段 + 妙搭详情缓存（含签名图）。"""

    guardian_id: str | None = None
    guardian_name: str | None = None
    form_data: dict[str, str] = Field(default_factory=dict)
    risk_selected: list[int] = Field(default_factory=list)
    measures: dict[str, list[int]] = Field(default_factory=dict)
    gas_records: list[dict[str, Any]] = Field(default_factory=list)
    measure_signs: list[dict[str, Any]] = Field(default_factory=list)
    logs: list[dict[str, Any]] = Field(default_factory=list)
    rendered: dict[str, Any] = Field(
        default_factory=dict,
        description="妙搭整票全文（rendered.measureSections 含条文原文/勾选态/签字人）",
    )
    detail_fetched_at: datetime | None = None


class MiaoSyncResult(BaseModel):
    """手动同步结果。"""

    status: str
    synced: int = 0
    removed: int = 0
    error: str | None = None


__all__ = [
    "MiaoPermitDetailResponse",
    "MiaoPermitItem",
    "MiaoPermitListResponse",
    "MiaoPermitStatsResponse",
    "MiaoPermitStepItem",
    "MiaoSyncResult",
]
