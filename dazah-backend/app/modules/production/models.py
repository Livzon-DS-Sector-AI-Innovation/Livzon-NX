"""Production ORM models live here."""

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.modules.production.insight_models import ProductionInsight as ProductionInsight
from app.shared.base_model import BaseModel
from app.shared.metric_history import MetricRecord, metric_table


class YieldCardEvent(BaseModel):
    """填报历史。当前卡片状态仍由产品配置行锁保护。"""

    __tablename__ = "yield_card_events"
    __table_args__ = (
        Index("ix_yield_event_batch", "product", "batch", "occurred_at"),
        Index("ix_yield_event_product", "product", "occurred_at"),
        {"schema": "production"},
    )
    product: Mapped[str] = mapped_column(String(8))
    batch: Mapped[str] = mapped_column(String(64))
    planned_at: Mapped[datetime] = mapped_column(DateTime)
    occurred_at: Mapped[datetime] = mapped_column(DateTime)
    kind: Mapped[str] = mapped_column(String(32))
    environment: Mapped[str] = mapped_column(String(24))
    note: Mapped[str] = mapped_column(String(500))
    actor: Mapped[str] = mapped_column(String(255))
    tank: Mapped[str] = mapped_column(String(128))


class BatchStatus(StrEnum):
    """批次状态枚举"""

    DRAFT = "draft"  # 草稿
    RELEASED = "released"  # 已下达
    IN_PROGRESS = "in_progress"  # 执行中
    COMPLETED = "completed"  # 已完成
    CANCELLED = "cancelled"  # 已取消


class ProcessSpecStatus(StrEnum):
    """工艺规程状态枚举"""

    DRAFT = "draft"  # 草稿
    APPROVED = "approved"  # 已批准
    EFFECTIVE = "effective"  # 已生效
    ARCHIVED = "archived"  # 已归档


class OperationType(StrEnum):
    """操作类型枚举"""

    MATERIAL_ADD = "material_add"  # 投料
    TRANSFER = "transfer"  # 转序
    SAMPLING = "sampling"  # 取样
    EQUIPMENT_CHECK = "equipment_check"  # 设备检查
    PARAMETER_RECORD = "parameter_record"  # 参数记录
    PACKAGING = "packaging"  # 包装


class Batch(BaseModel):
    """批次主表"""

    __tablename__ = "batches"
    __table_args__ = (
        UniqueConstraint("batch_no", name="uq_batches_batch_no"),
        {"schema": "production"},
    )

    batch_no: Mapped[str] = mapped_column(String(64), nullable=False, comment="批次号")
    product_code: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="产品编码"
    )
    product_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="产品名称"
    )
    specification: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="规格"
    )
    unit: Mapped[str | None] = mapped_column(String(20), nullable=True, comment="单位")
    status: Mapped[str] = mapped_column(
        String(32),
        default="draft",
        server_default="draft",
        nullable=False,
        comment="状态",
    )
    planned_qty: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="计划数量"
    )
    actual_qty: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="实际产出数量"
    )
    input_qty: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="实际投入数量"
    )
    process_spec_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("production.process_specs.id"),
        nullable=True,
        comment="工艺规程ID",
    )
    production_line: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="生产线"
    )
    workshop_code: Mapped[str | None] = mapped_column(
        String(32), nullable=True, index=True, comment="所属车间编码；空值表示待确认"
    )
    start_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="开始时间"
    )
    end_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="结束时间"
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")

    # 关系
    materials: Mapped[list["BatchMaterial"]] = relationship(
        "BatchMaterial", back_populates="batch", lazy="selectin"
    )
    records: Mapped[list["ProductionRecord"]] = relationship(
        "ProductionRecord", back_populates="batch", lazy="selectin"
    )
    material_balance: Mapped["MaterialBalance | None"] = relationship(
        "MaterialBalance", back_populates="batch", uselist=False, lazy="selectin"
    )


class BatchMaterial(BaseModel):
    """批次物料表"""

    __tablename__ = "batch_materials"
    __table_args__ = {"schema": "production"}

    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("production.batches.id"),
        nullable=False,
        comment="批次ID",
    )
    material_code: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="物料编码"
    )
    material_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="物料名称"
    )
    material_type: Mapped[str | None] = mapped_column(
        String(50), nullable=True, comment="物料类型"
    )
    unit: Mapped[str | None] = mapped_column(String(20), nullable=True, comment="单位")
    planned_qty: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="计划用量"
    )
    actual_qty: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="实际用量"
    )
    lot_no: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="批号/批次"
    )
    stage: Mapped[str | None] = mapped_column(
        String(50), nullable=True, comment="工序阶段"
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")

    # 关系
    batch: Mapped["Batch"] = relationship("Batch", back_populates="materials")


class ProductionPlan(BaseModel):
    """生产计划表 — 产销计划中的生产计划"""

    __tablename__ = "production_plans"
    __table_args__ = (
        Index("ix_production_plans_product", "product_name"),
        Index("ix_production_plans_date", "plan_date"),
        {"schema": "production"},
    )

    workshop: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="车间"
    )
    row_order: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="飞书表行序（同步写入，用于稳定排序）",
    )
    product_name: Mapped[str] = mapped_column(
        String(128), nullable=False, comment="产品"
    )
    plan_date: Mapped[date | None] = mapped_column(Date, nullable=True, comment="日期")
    planned_yield: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="计划产量"
    )
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="单位")
    actual_completion: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="实际完成"
    )
    completion_rate: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="完成率"
    )
    safety_status: Mapped[str | None] = mapped_column(
        String(128), nullable=True, comment="安环情况"
    )
    quality_status: Mapped[str | None] = mapped_column(
        String(128), nullable=True, comment="质量情况"
    )
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")
    source: Mapped[str | None] = mapped_column(
        String(32),
        default="manual",
        server_default="manual",
        nullable=True,
        comment="数据来源: manual / feishu",
    )


class SalesPlanDetail(BaseModel):
    """销售计划执行表 — 产销计划明细"""

    __tablename__ = "sales_plan_details"
    __table_args__ = (
        Index("ix_sales_plan_product", "product_name"),
        Index("ix_sales_plan_data_month", "data_month"),
        {"schema": "production"},
    )

    product_name: Mapped[str] = mapped_column(
        String(128), nullable=False, comment="产品名称"
    )
    data_month: Mapped[str | None] = mapped_column(
        String(7),
        nullable=True,
        comment="数据月份(YYYY-MM)，按源数据表名归属",
    )
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="单位")
    last_month_delivered_uninvoiced: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="上月已发货未开票"
    )
    current_year_delivered: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="当年当月发货量"
    )
    month_planned_delivery: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="本月计划发货量"
    )
    month_delivered_qty: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="本月已发货量"
    )
    undelivered_qty: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="未发货量"
    )
    month_planned_invoice: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="本月预计开票量"
    )
    invoiced_qty: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="已开票量"
    )
    delivery_completion_rate: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="本月发货完成率"
    )
    last_month_end_inventory: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="上月底库存"
    )
    month_planned_capacity: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="本月预计产能"
    )
    month_end_inventory: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="本月底库存"
    )
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")
    source: Mapped[str | None] = mapped_column(
        String(32),
        default="manual",
        server_default="manual",
        nullable=True,
        comment="数据来源",
    )
    source_table_name: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="来源飞书数据表名（同步时写入，如“5月份销售计划执行表”）",
    )


class ProductionLineStatus(BaseModel):
    """产品生产线停产状态 — 人工维护的即时状态，全平台可见。"""

    __tablename__ = "production_line_status"
    __table_args__ = (
        UniqueConstraint("product_code", name="uq_production_line_status_product"),
        {"schema": "production"},
    )

    product_code: Mapped[str] = mapped_column(
        String(16), nullable=False, comment="产品代码（FA/MC/DR/LV/MV/TY/FL）"
    )
    halted: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        comment="是否停产中",
    )


class LineHaltEvent(BaseModel):
    """产品生产线停产/复产事件 — 追加式时间线，仅用于历史查看。

    当前状态以 ProductionLineStatus 为准；本表只增不改，切换一次记一条。
    """

    __tablename__ = "line_halt_events"
    __table_args__ = ({"schema": "production"},)

    product_code: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        comment="产品代码（FA/MC/LN/DR/LV/MV/TY/FL）",
    )
    halted: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        comment="true=停产 false=复产",
    )
    reason: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="原因备注（选填：转产/检修/季节性停产/误操作等）",
    )
    operator_name: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="操作人姓名",
    )


class ProductionFeishuReadSourceRoot(BaseModel):
    """兼容生产模块原有的只读飞书镜像数据模型。"""

    __tablename__ = "feishu_read_source_roots"
    __table_args__ = (
        UniqueConstraint(
            "config_id",
            "source_type",
            "root_token",
            "is_deleted",
            name="uq_production_feishu_read_source_root",
        ),
        Index("ix_production_feishu_read_roots_config", "config_id", "is_active"),
        {"schema": "production"},
    )

    config_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    root_token: Mapped[str] = mapped_column(String(256), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    discovery_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", server_default="pending"
    )
    last_discovered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    discovery_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ProductionFeishuReadResource(BaseModel):
    __tablename__ = "feishu_read_resources"
    __table_args__ = (
        UniqueConstraint(
            "app_token",
            "table_id",
            "is_deleted",
            name="uq_production_feishu_read_resource",
        ),
        Index("ix_production_feishu_read_resources_root", "source_root_id"),
        {"schema": "production"},
    )

    source_root_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    app_token: Mapped[str] = mapped_column(String(256), nullable=False)
    table_id: Mapped[str] = mapped_column(String(256), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    source_path: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    schema_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    active_mirror_version: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    last_complete_sync_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    sync_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", server_default="pending"
    )
    sync_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ProductionFeishuReadField(BaseModel):
    __tablename__ = "feishu_read_fields"
    __table_args__ = (
        UniqueConstraint(
            "resource_id",
            "field_id",
            "is_deleted",
            name="uq_production_feishu_read_field",
        ),
        Index("ix_production_feishu_read_fields_resource", "resource_id", "sort_order"),
        {"schema": "production"},
    )

    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    field_id: Mapped[str] = mapped_column(String(256), nullable=False)
    field_name: Mapped[str] = mapped_column(String(255), nullable=False)
    field_type: Mapped[str] = mapped_column(String(64), nullable=False)
    property: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )


class ProductionFeishuReadRecord(BaseModel):
    __tablename__ = "feishu_read_records"
    __table_args__ = (
        UniqueConstraint(
            "resource_id",
            "record_id",
            "mirror_version",
            name="uq_production_feishu_read_record_version",
        ),
        Index(
            "ix_production_feishu_read_records_page",
            "resource_id",
            "mirror_version",
            "record_id",
        ),
        {"schema": "production"},
    )

    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    record_id: Mapped[str] = mapped_column(String(256), nullable=False)
    mirror_version: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    raw_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    normalized_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    search_text: Mapped[str] = mapped_column(
        Text, nullable=False, default="", server_default=""
    )
    source_created_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    source_modified_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=func.now()
    )


class ProductionFeishuReadPageBinding(BaseModel):
    __tablename__ = "feishu_read_page_bindings"
    __table_args__ = (
        UniqueConstraint(
            "page_key",
            "resource_id",
            "is_deleted",
            name="uq_production_feishu_read_page_binding",
        ),
        Index("ix_production_feishu_read_bindings_page", "page_key", "sort_order"),
        {"schema": "production"},
    )

    page_key: Mapped[str] = mapped_column(String(255), nullable=False)
    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    tab_name: Mapped[str] = mapped_column(String(255), nullable=False)
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    visible_field_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )


class ProductionFeishuReadSyncRun(BaseModel):
    __tablename__ = "feishu_read_sync_runs"
    __table_args__ = (
        Index("ix_production_feishu_read_runs_resource", "resource_id", "started_at"),
        {"schema": "production"},
    )

    resource_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    mirror_version: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="running", server_default="running"
    )
    expected_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actual_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class ProcessSpec(BaseModel):
    """工艺规程主表"""

    __tablename__ = "process_specs"
    __table_args__ = (
        UniqueConstraint("spec_code", "version", name="uq_process_specs_code_version"),
        {"schema": "production"},
    )

    spec_code: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="规程编号"
    )
    spec_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="规程名称"
    )
    product_code: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="产品编码"
    )
    product_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="产品名称"
    )
    version: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="1.0", comment="版本号"
    )
    status: Mapped[str] = mapped_column(
        String(32),
        default="draft",
        server_default="draft",
        nullable=False,
        comment="状态",
    )
    effective_date: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="生效日期"
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("identity.users.id"),
        nullable=True,
        comment="批准人",
    )
    approved_by_name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="批准人姓名"
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="批准时间"
    )
    supersedes_version: Mapped[str | None] = mapped_column(
        String(20), nullable=True, comment="替代版本"
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")

    # 关系
    steps: Mapped[list["ProcessStep"]] = relationship(
        "ProcessStep", back_populates="spec", lazy="selectin"
    )


class ProcessStep(BaseModel):
    """工艺步骤表"""

    __tablename__ = "process_steps"
    __table_args__ = {"schema": "production"}

    spec_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("production.process_specs.id"),
        nullable=False,
        comment="规程ID",
    )
    step_no: Mapped[int] = mapped_column(Integer, nullable=False, comment="步骤序号")
    step_name: Mapped[str] = mapped_column(
        String(255), nullable=False, comment="步骤名称"
    )
    description: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="步骤描述"
    )
    equipment_type: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="设备类型"
    )
    equipment_spec: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="设备规格"
    )
    duration_minutes: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="持续时间(分钟)"
    )
    sequence_order: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="排序顺序"
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")

    # 关系
    spec: Mapped["ProcessSpec"] = relationship("ProcessSpec", back_populates="steps")
    parameters: Mapped[list["ProcessParameter"]] = relationship(
        "ProcessParameter", back_populates="step", lazy="selectin"
    )


class ProcessParameter(BaseModel):
    """工艺参数表"""

    __tablename__ = "process_parameters"
    __table_args__ = {"schema": "production"}

    step_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("production.process_steps.id"),
        nullable=False,
        comment="步骤ID",
    )
    param_name: Mapped[str] = mapped_column(
        String(255), nullable=False, comment="参数名称"
    )
    param_code: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="参数编码"
    )
    unit: Mapped[str | None] = mapped_column(String(20), nullable=True, comment="单位")
    min_value: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="最小值"
    )
    max_value: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="最大值"
    )
    target_value: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="目标值"
    )
    is_critical: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="是否关键参数"
    )
    data_type: Mapped[str | None] = mapped_column(
        String(20), nullable=True, comment="数据类型:numeric/text/boolean"
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")

    # 关系
    step: Mapped["ProcessStep"] = relationship(
        "ProcessStep", back_populates="parameters"
    )


class ProductionRecord(BaseModel):
    """生产记录表"""

    __tablename__ = "production_records"
    __table_args__ = (
        UniqueConstraint(
            "batch_id", "record_no", name="uq_production_records_batch_record"
        ),
        {"schema": "production"},
    )

    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("production.batches.id"),
        nullable=False,
        comment="批次ID",
    )
    record_no: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="记录编号"
    )
    step_no: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="步骤序号"
    )
    step_name: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="步骤名称"
    )
    operator: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("identity.users.id"),
        nullable=True,
        comment="操作人",
    )
    operator_name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="操作人姓名"
    )
    operation_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        comment="操作时间",
    )
    operation_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        comment="操作类型",
    )
    parameters: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="参数JSON"
    )
    result: Mapped[str | None] = mapped_column(Text, nullable=True, comment="操作结果")
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")

    # 关系
    batch: Mapped["Batch"] = relationship("Batch", back_populates="records")


class MaterialBalance(BaseModel):
    """物料平衡表"""

    __tablename__ = "material_balances"
    __table_args__ = {"schema": "production"}

    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("production.batches.id"),
        nullable=False,
        unique=True,
        comment="批次ID",
    )
    input_qty: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="投入总量"
    )
    output_qty: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="产出总量"
    )
    loss_qty: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="损耗总量"
    )
    balance_rate: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="平衡率(%)"
    )
    min_balance_rate: Mapped[float] = mapped_column(
        Float, default=95.0, comment="最低平衡率(%)"
    )
    is_balanced: Mapped[bool] = mapped_column(
        Boolean, default=False, comment="是否平衡"
    )
    deviation_rate: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="偏差率(%)"
    )
    calculated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="计算时间"
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")

    # 关系
    batch: Mapped["Batch"] = relationship("Batch", back_populates="material_balance")


class LabelVerification(BaseModel):
    """标签复核记录表"""

    __tablename__ = "label_verifications"
    __table_args__ = ({"schema": "production"},)

    # 基础信息
    batch_number: Mapped[str] = mapped_column(
        String(32), nullable=False, comment="批号，如 QS32603006"
    )
    product_name: Mapped[str] = mapped_column(
        String(128), nullable=False, comment="产品名称"
    )
    production_date: Mapped[date] = mapped_column(
        Date, nullable=False, comment="生产日期"
    )
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False, comment="有效期至")

    # 桶数与重量信息
    total_barrels: Mapped[int] = mapped_column(
        Integer, nullable=False, comment="总桶数"
    )
    standard_barrels: Mapped[int] = mapped_column(
        Integer, nullable=False, comment="整桶数"
    )
    remainder_barrel: Mapped[int] = mapped_column(
        Integer, nullable=False, comment="零头桶数（0或1）"
    )
    standard_weight: Mapped[float] = mapped_column(
        Float, nullable=False, comment="整桶重量（kg）"
    )
    remainder_weight: Mapped[float] = mapped_column(
        Float, nullable=False, comment="零头重量（kg）"
    )
    total_weight: Mapped[float] = mapped_column(
        Float, nullable=False, comment="总重量（kg）"
    )

    # 8项结论状态（True=一致，False=不一致）
    check_batch_number: Mapped[bool] = mapped_column(
        Boolean, nullable=False, comment="批号对比结果"
    )
    check_production_date: Mapped[bool] = mapped_column(
        Boolean, nullable=False, comment="生产日期对比结果"
    )
    check_expiry_date: Mapped[bool] = mapped_column(
        Boolean, nullable=False, comment="有效期至对比结果"
    )
    check_standard_barrels: Mapped[bool] = mapped_column(
        Boolean, nullable=False, comment="整桶信息对比结果"
    )
    check_remainder_barrel: Mapped[bool] = mapped_column(
        Boolean, nullable=False, comment="零头信息对比结果"
    )
    check_total_weight: Mapped[bool] = mapped_column(
        Boolean, nullable=False, comment="总重量对比结果"
    )
    check_all_barrels_identified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, comment="是否识别到每一桶"
    )
    check_exception_handled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, comment="异常处理结果"
    )

    # 总体结论
    result_status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="全部一致",
        server_default="全部一致",
        comment="总体结论：全部一致/存在差异",
    )
    result_summary: Mapped[str] = mapped_column(
        Text, nullable=False, comment="结论摘要，如 ✅✅✅ 全部一致"
    )

    # 视频来源信息
    video_file_key: Mapped[str] = mapped_column(
        String(256), nullable=False, comment="视频文件 key（用于去重）"
    )
    video_file_name: Mapped[str] = mapped_column(
        String(256), nullable=True, comment="视频文件名"
    )
    video_frame_count: Mapped[int] = mapped_column(
        Integer, nullable=True, comment="提取帧数"
    )
    video_fps: Mapped[float] = mapped_column(
        Float, nullable=True, comment="帧率（2.0 或 3.0）"
    )

    # 复核时间
    verification_date: Mapped[date] = mapped_column(
        Date, nullable=False, comment="复核日期"
    )
    verification_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, comment="复核时间"
    )

    # 备注
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")


# ── 导入子模块模型，确保 Alembic 可发现 ──
from app.modules.production.ai_analysis_models import AiAnalysis  # noqa: F401, E402
from app.modules.production.batch_archive_models import (  # noqa: F401, E402
    BatchArchiveVersion,
)
from app.modules.production.broth_receive_models import BrothReceive  # noqa: F401, E402
from app.modules.production.centrifuge1_models import Centrifuge1  # noqa: F401, E402
from app.modules.production.centrifuge2_models import Centrifuge2  # noqa: F401, E402
from app.modules.production.ceramic_models import (  # noqa: F401, E402
    CeramicEquipmentLog,
    CeramicFeed,
    CeramicMaterialSeparation,
    CeramicMembraneClean,
    CeramicMembraneOps,
)
from app.modules.production.chart_threshold_models import (  # noqa: F401, E402
    ChartThreshold,
)
from app.modules.production.conc1_models import Conc1  # noqa: F401, E402
from app.modules.production.conc2_models import Conc2  # noqa: F401, E402
from app.modules.production.daily_report_models import (  # noqa: F401, E402
    DailyReportVersion,
)
from app.modules.production.decolor1_models import Decolor1  # noqa: F401, E402
from app.modules.production.dry_models import Dry  # noqa: F401, E402
from app.modules.production.fermentation_models import (  # noqa: F401, E402
    FermentationRecord,  # noqa: F401, E402
)
from app.modules.production.filter1_models import Filter1  # noqa: F401, E402
from app.modules.production.filter2_models import Filter2  # noqa: F401, E402
from app.modules.production.ipc_photo_models import (  # noqa: F401, E402
    IpcPhotoBatch,
    IpcPhotoVersion,
)
from app.modules.production.mc_blend_models import (  # noqa: F401, E402
    BlendingInput,
    BlendingRecord,
)
from app.modules.production.mc_crude_extract_models import (  # noqa: F401, E402
    FermentationLiquid,
    RefiningBatch,
    SubTankAcidStep,
    SubTankRecord,
    SubTankSodiumStep,
)
from app.modules.production.mc_extraction_models import (  # noqa: F401, E402
    ExtractionInput,
    ExtractionRecord,
)
from app.modules.production.mc_qc_ba_models import (  # noqa: F401, E402
    QcInspection,
    QcInspectionInput,
    QcInspectionItem,
)
from app.modules.production.mc_refinement_models import (  # noqa: F401, E402
    McRefinementInput,
    McRefinementRecord,
)
from app.modules.production.nce_models import NonConformingEvent  # noqa: F401, E402
from app.modules.production.pack_models import Pack  # noqa: F401, E402
from app.modules.production.pretreatment_models import Pretreatment  # noqa: F401, E402
from app.modules.production.recrystallize_models import (  # noqa: F401, E402
    Recrystallize,  # noqa: F401, E402
)
from app.modules.production.schedule_constraint_models import (  # noqa: F401, E402
    ScheduleConstraintSetting,
)
from app.modules.production.schedule_draft_models import (  # noqa: F401, E402
    ScheduleDraftRecord,
)
from app.modules.production.schedule_excel_models import (  # noqa: F401, E402
    ScheduleExcelArchive,
)
from app.modules.production.seed_culture_models import SeedCulture  # noqa: F401, E402
from app.modules.production.seed_culture_schedule_models import (  # noqa: F401, E402
    SeedCultureScheduleTask,
)
from app.modules.production.shift_handover_models import (  # noqa: F401, E402
    ShiftHandover,  # noqa: F401, E402
)
from app.modules.production.shift_log_models import ShiftLog  # noqa: F401, E402
from app.modules.production.tank_maintenance_models import (  # noqa: F401, E402
    TankMaintenance,
)


class ProductionMetric(MetricRecord):
    __table_args__ = metric_table("production")
