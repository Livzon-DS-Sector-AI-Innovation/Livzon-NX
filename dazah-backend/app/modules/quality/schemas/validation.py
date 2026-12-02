"""Validation Pydantic schemas."""

from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, Field


class ValidationListItem(BaseModel):
    id: uuid.UUID
    validation_type: str
    record_code: str
    title: str
    status: str | None = None
    department: str | None = None
    equipment_code: str | None = None
    product_codes: list[str] | None = None
    planned_end_date: date | None = None
    # 设备确认/工艺验证/清洁验证/其他验证 专属字段
    group_chat: str | None = None
    participants: str | None = None
    owner_name: str | None = None
    plan_name: str | None = None
    plan_code: str | None = None
    drafted_at: date | None = None
    approved_at: date | None = None
    report_no: str | None = None
    drafted_at_1: date | None = None
    approved_at_1: date | None = None
    revalidation_cycle_years: int | None = None
    created_at: datetime
    updated_at: datetime


class ValidationDetail(ValidationListItem):
    created_by: uuid.UUID | None = None
    updated_by: uuid.UUID | None = None


class FeishuValidationListQuery(BaseModel):
    validation_type: str | None = Field(default=None, description="验证类型")
    status: str | None = None
    keyword: str | None = None
    department: str | None = None
    planned_end_date_from: date | None = None
    planned_end_date_to: date | None = None
    drafted_at_from: date | None = None
    drafted_at_to: date | None = None
    year: int | None = Field(
        default=None, ge=2000, le=2100, description="年度表，留空读总表"
    )
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=500)


class FeishuValidationReference(BaseModel):
    id: str
    name: str
    avatar_url: str


class FeishuValidationListItem(BaseModel):
    record_id: str
    table_id: str | None = None
    record_code: str = ""
    validation_type: str
    validation_type_source: str | None = None
    title: str
    status: str | None = None
    department: str | None = None
    equipment_code: str | None = None
    product_codes: list[str] | None = None
    planned_end_date: str | None = Field(
        default=None, description="飞书到期时间文本，可仅填写年份或年月"
    )
    group_chat: list[FeishuValidationReference] | str | None = None
    participants: list[FeishuValidationReference] | str | None = None
    owner_name: list[FeishuValidationReference] | str | None = None
    plan_name: str | None = None
    plan_code: str | None = None
    drafted_at: date | None = None
    approved_at: date | None = None
    report_no: str | None = None
    drafted_at_1: date | None = None
    approved_at_1: date | None = None
    revalidation_cycle_years: int | None = None
    created_at: datetime
    updated_at: datetime
    is_empty_row: bool = False


class FeishuValidationSnapshotResult(BaseModel):
    entity_code: str
    validation_type: str | None = None
    record_count: int = Field(ge=0, description="刷新后符合所选类别的记录数")


class ValidationPersonOption(BaseModel):
    """验证与确认人员选择器候选（人事管理-飞书联系人，在职人员）。"""

    open_id: str
    name: str
    department: str | None = None
    job_title: str | None = None


class ValidationExecutionListItem(BaseModel):
    id: uuid.UUID
    master_validation_id: uuid.UUID
    title: str
    status: str | None = None
    department: str | None = None
    product_codes: list[str] | None = None
    group_chat: str | None = None
    participants: str | None = None
    owner_name: str | None = None
    plan_name: str | None = None
    plan_code: str | None = None
    drafted_at: date | None = None
    approved_at: date | None = None
    report_no: str | None = None
    drafted_at_1: date | None = None
    approved_at_1: date | None = None
    revalidation_cycle_years: int | None = None
    created_at: datetime
    updated_at: datetime


class UpdateValidationExecutionRequest(BaseModel):
    group_chat: str | None = None
    participants: str | None = None
    owner_name: str | None = None
    plan_name: str | None = None
    plan_code: str | None = None
    drafted_at: date | None = None
    approved_at: date | None = None
    report_no: str | None = None
    drafted_at_1: date | None = None
    approved_at_1: date | None = None
    revalidation_cycle_years: int | None = None


class CreateValidationRequest(BaseModel):
    validation_type: str
    record_code: str
    title: str
    status: str | None = None
    department: str | None = None
    equipment_code: str | None = None
    product_codes: list[str] | None = None
    planned_end_date: date | None = None
    # 设备确认/工艺验证/清洁验证/其他验证 专属字段
    group_chat: str | None = None
    participants: str | None = None
    owner_name: str | None = None
    plan_name: str | None = None
    plan_code: str | None = None
    drafted_at: date | None = None
    approved_at: date | None = None
    report_no: str | None = None
    drafted_at_1: date | None = None
    approved_at_1: date | None = None
    revalidation_cycle_years: int | None = None


class UpdateValidationRequest(BaseModel):
    validation_type: str | None = None
    record_code: str | None = None
    title: str | None = None
    status: str | None = None
    department: str | None = None
    equipment_code: str | None = None
    product_codes: list[str] | None = None
    planned_end_date: date | None = None
    # 设备确认/工艺验证/清洁验证/其他验证 专属字段
    group_chat: str | None = None
    participants: str | None = None
    owner_name: str | None = None
    plan_name: str | None = None
    plan_code: str | None = None
    drafted_at: date | None = None
    approved_at: date | None = None
    report_no: str | None = None
    drafted_at_1: date | None = None
    approved_at_1: date | None = None
    revalidation_cycle_years: int | None = None
