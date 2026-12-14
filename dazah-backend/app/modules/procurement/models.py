"""Procurement ORM models live here."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.platform.identity.models import User  # noqa: F401
from app.shared.base_model import Base, BaseModel


class InvoiceRecognitionRecord(BaseModel):
    """采购发票识别结果记录表。"""

    __tablename__ = "invoice_recognition_records"
    __table_args__ = (
        Index(
            "ix_procurement_invoice_recognition_invoice_number",
            "invoice_number",
        ),
        Index(
            "ix_procurement_invoice_recognition_duplicate_key",
            "duplicate_key",
        ),
        Index(
            "ix_procurement_invoice_recognition_source_file_sha256",
            "source_file_sha256",
        ),
        Index(
            "ix_procurement_invoice_recognition_seller_name",
            "seller_name",
        ),
        Index(
            "ix_procurement_invoice_recognition_created_at",
            "created_at",
        ),
        {"schema": "procurement"},
    )

    file_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="上传文件名",
    )
    include_details: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
        comment="是否开启明细识别",
    )
    invoice_number: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="发票号码",
    )
    duplicate_key: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        comment="发票业务去重指纹",
    )
    source_file_sha256: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="上传文件 SHA256",
    )
    invoice_date: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
        comment="开票日期",
    )
    seller_name: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="销售方名称",
    )
    total_tax_amount: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2),
        nullable=True,
        comment="税额合计",
    )
    total_amount_with_tax_small: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2),
        nullable=True,
        comment="价税合计（小写）",
    )
    line_items: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
        comment="识别到的发票明细",
    )
    raw_text: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default="",
        comment="PDF 文本层原文",
    )


class Supplier(BaseModel):
    """采购供应商清单。"""

    __tablename__ = "suppliers"
    __table_args__ = (
        Index("ix_procurement_supplier_code", "supplier_code"),
        Index("ix_procurement_supplier_name", "supplier_name"),
        Index("ix_procurement_supplier_material_code", "material_code"),
        Index("ix_procurement_supplier_material_name", "material_name"),
        Index("ix_procurement_supplier_category", "purchase_category"),
        Index("ix_procurement_supplier_updated_date", "last_updated_date"),
        {"schema": "procurement"},
    )

    supplier_code: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="",
        server_default="",
        comment="供应商代码",
    )
    supplier_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="供应商名称",
    )
    material_code: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="",
        server_default="",
        comment="物料编码",
    )
    material_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="物料名称",
    )
    manufacturer_code: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="",
        server_default="",
        comment="生产厂家编码",
    )
    manufacturer_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="生产厂家名称",
    )
    purchase_category: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="",
        server_default="",
        comment="采购品类名称",
    )
    last_updated_by: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="",
        server_default="",
        comment="最后更新人",
    )
    last_updated_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
        comment="最后更新日期",
    )
    import_file_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="导入文件名",
    )
    import_sheet_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="",
        server_default="",
        comment="导入工作表",
    )
    import_row_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment="导入文件行号",
    )
    import_columns: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
        comment="导入文件字段顺序",
    )
    raw_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
        comment="导入原始行数据",
    )


class ContractRecord(BaseModel):
    """采购合同生成记录。"""

    __tablename__ = "contract_records"
    __table_args__ = (
        Index("ix_procurement_contract_record_title", "title"),
        Index("ix_procurement_contract_record_category", "category"),
        Index("ix_procurement_contract_record_contract_number", "contract_number"),
        Index("ix_procurement_contract_record_seller_name", "seller_name"),
        Index("ix_procurement_contract_record_created_at", "created_at"),
        {"schema": "procurement"},
    )

    title: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="合同标题",
    )
    category: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="合同分类",
    )
    contract_number: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="合同编号",
    )
    contract_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        comment="签订日期",
    )
    seller_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="卖方名称",
    )
    filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="合同文件名",
    )
    file_path: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
        comment="合同文件路径或对象存储 key",
    )
    content_type: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="文件 MIME 类型",
    )
    file_size: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment="文件大小（字节）",
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
        comment="合同生成请求快照",
    )


class PurchaseRequest(BaseModel):
    """采购申请单主表。"""

    __tablename__ = "purchase_requests"
    __table_args__ = (
        Index("ix_procurement_purchase_request_category", "category"),
        Index("ix_procurement_purchase_request_status", "status"),
        Index("ix_procurement_purchase_request_request_date", "request_date"),
        Index("ix_procurement_purchase_request_department", "request_department"),
        Index("ix_procurement_purchase_request_created_at", "created_at"),
        {"schema": "procurement"},
    )

    category: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="采购分类",
    )
    request_department: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="申购部门",
    )
    request_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        comment="申请日期",
    )
    attachment_note: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default="",
        comment="附件说明",
    )
    status: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="draft",
        server_default="draft",
        comment="流程状态",
    )
    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
        comment="申请总额",
    )
    rejected_step: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="驳回步骤",
    )
    status_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="状态更新时间",
    )
    import_duplicate_key: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        index=True,
        comment="导入幂等键（文件内容哈希+工作表名），防止同一表格重复导入",
    )


class PurchaseRequestItem(BaseModel):
    """采购申请单明细。"""

    __tablename__ = "purchase_request_items"
    __table_args__ = (
        Index(
            "ix_procurement_purchase_request_item_request_id",
            "purchase_request_id",
        ),
        {"schema": "procurement"},
    )

    purchase_request_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
        comment="采购申请 ID",
    )
    sequence: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment="序号",
    )
    item_category: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default="",
        comment="明细实际采购类型",
    )
    product_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="商品名称",
    )
    specification: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="规格",
    )
    material_code: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default="",
        comment="物料编码",
    )
    material_description: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="物料说明",
    )
    rule_model: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="规格型号",
    )
    purpose: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="用途",
    )
    material: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="材质",
    )
    brand: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="品牌",
    )
    quantity: Mapped[Decimal] = mapped_column(
        Numeric(18, 4),
        nullable=False,
        comment="数量",
    )
    unit: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default="",
        comment="单位",
    )
    unit_price: Mapped[Decimal] = mapped_column(
        Numeric(18, 4),
        nullable=False,
        comment="单价",
    )
    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        comment="总额",
    )
    remarks: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default="",
        comment="备注",
    )


class MaterialSourceConfig(BaseModel):
    """采购物料编码联想使用的飞书多维表格配置。"""

    __tablename__ = "material_source_configs"
    __table_args__ = (
        UniqueConstraint(
            "config_key",
            name="uq_procurement_material_source_config_key",
        ),
        CheckConstraint(
            "sync_run_id IS NULL OR "
            "(sync_status = 'syncing' AND sync_heartbeat_at IS NOT NULL)",
            name="ck_material_source_active_sync_run",
        ),
        Index(
            "ix_procurement_material_source_config_active",
            "config_key",
            "is_deleted",
        ),
        {"schema": "procurement"},
    )

    config_key: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="material-master",
        server_default="material-master",
        comment="配置业务键",
    )
    source_url: Mapped[str] = mapped_column(
        String(1024),
        nullable=False,
        comment="飞书多维表格原始链接",
    )
    app_token: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="解析后的多维表格 app_token",
    )
    table_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="解析后的多维表格 table_id",
    )
    view_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        comment="解析后的多维表格 view_id",
    )
    material_code_field: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="物料编码实际字段名",
    )
    material_code_field_type: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="飞书物料编码字段类型",
    )
    material_description_field: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="物料说明实际字段名",
    )
    rule_model_field: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="规格型号实际字段名",
    )
    material_unit_field: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        comment="主要单位实际字段名",
    )
    material_template_field: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        comment="物料模板实际字段名",
    )
    material_category_field: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        comment="物料大类实际字段名",
    )
    material_subcategory_field: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        comment="物料小类实际字段名",
    )
    material_cost_category_field: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        comment="物料成本大类实际字段名",
    )
    last_test_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="not_tested",
        server_default="not_tested",
        comment="最近测试状态",
    )
    last_test_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="最近测试错误（不含第三方原始响应）",
    )
    last_tested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="最近测试时间",
    )
    sync_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="not_synced",
        server_default="not_synced",
        comment="最近同步状态",
    )
    sync_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="最近同步错误（不含第三方原始响应）",
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="最近成功同步时间",
    )
    last_sync_record_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="最近成功同步记录数",
    )
    sync_total_records: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="本次同步飞书侧预计记录数（同步进行中）",
    )
    sync_fetched_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="本次同步已拉取记录数（同步进行中）",
    )
    sync_phase: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="idle",
        server_default="idle",
        comment="同步阶段",
    )
    sync_persisted_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="本次同步已持久化记录数",
    )
    sync_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="同步最近心跳时间",
    )
    sync_run_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    last_successful_modified_time: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
        comment="最近成功同步观察到的飞书最大修改时间；未启用可靠过滤前仅作水位记录",
    )


class MaterialCatalogRecord(BaseModel):
    """采购物料编码库的飞书本地镜像记录。"""

    __tablename__ = "material_catalog_records"
    __table_args__ = (
        UniqueConstraint(
            "source_config_id",
            "feishu_record_id",
            name="uq_procurement_material_catalog_source_record",
        ),
        Index(
            "ix_procurement_material_catalog_source_active",
            "source_config_id",
            "is_deleted",
        ),
        Index(
            "ix_procurement_material_catalog_code",
            "source_config_id",
            "material_code",
        ),
        Index(
            "ix_procurement_material_catalog_description",
            "source_config_id",
            "material_description",
        ),
        Index(
            "ix_procurement_material_catalog_rule_model",
            "source_config_id",
            "rule_model",
        ),
        {"schema": "procurement"},
    )

    source_config_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("procurement.material_source_configs.id"),
        nullable=False,
        comment="物料数据源配置 ID",
    )
    feishu_record_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="飞书记录 ID",
    )
    material_code: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="物料编码",
    )
    material_description: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="物料说明",
    )
    rule_model: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="规格型号",
    )
    material_unit: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default="",
        comment="主要单位",
    )
    material_template: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="物料模板",
    )
    material_category: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="物料大类",
    )
    material_subcategory: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="物料小类",
    )
    material_cost_category: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="物料成本大类",
    )
    feishu_created_time: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
        comment="飞书创建时间",
    )
    feishu_last_modified_time: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
        comment="飞书最近修改时间",
    )
    last_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="最近同步时间",
    )


class MaterialCatalogSnapshotStage(Base):
    """Unpublished projected catalog rows for one claimed sync run."""

    __tablename__ = "material_catalog_snapshot_stage"
    __table_args__ = {"schema": "procurement"}

    run_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    feishu_record_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    payload: Mapped[dict[str, str | int | None]] = mapped_column(JSONB, nullable=False)


class PurchaseRequestApproval(BaseModel):
    """采购申请审批记录。"""

    __tablename__ = "purchase_request_approvals"
    __table_args__ = (
        Index(
            "ix_procurement_purchase_request_approval_request_id",
            "purchase_request_id",
        ),
        Index("ix_procurement_purchase_request_approval_role", "approval_role"),
        Index(
            "ix_procurement_purchase_request_approval_role_result_time",
            "approval_role",
            "result",
            "approval_time",
        ),
        Index("ix_procurement_purchase_request_approval_time", "approval_time"),
        {"schema": "procurement"},
    )

    purchase_request_id: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
        comment="采购申请 ID",
    )
    approval_role: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="审批角色",
    )
    result: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        comment="审批结果",
    )
    opinion: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default="",
        comment="审批意见",
    )
    approver_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="",
        server_default="",
        comment="审批人姓名",
    )
    approval_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="审批时间",
    )


class MaterialPriceRecord(BaseModel):
    """历史物料采购价格（ERP 收发存与后续离线表格导入）。"""

    __tablename__ = "material_price_records"
    __table_args__ = (
        Index("uq_procurement_price_row_key", "row_key", unique=True),
        Index("ix_procurement_price_code", "material_code"),
        Index("ix_procurement_price_name", "material_name"),
        Index("ix_procurement_price_year", "data_year"),
        Index("ix_procurement_price_category", "cost_category"),
        Index("ix_procurement_price_supplier", "supplier_name"),
        Index("ix_procurement_price_source", "source_type"),
        {"schema": "procurement"},
    )

    data_year: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment="数据年度",
    )
    data_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
        comment="业务日期（订单/入库单有，年度汇总表为空）",
    )
    doc_no: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        default="",
        server_default="",
        comment="单据号",
    )
    department: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        default="",
        server_default="",
        comment="申购部门",
    )
    sub_inventory: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default="",
        comment="子库存",
    )
    batch_no: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        default="",
        server_default="",
        comment="批次号",
    )
    material_code: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="物料编码",
    )
    material_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="物料名称",
    )
    material_alias: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="物料别名",
    )
    unit: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="",
        server_default="",
        comment="主单位",
    )
    material_category: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        default="",
        server_default="",
        comment="物料类别",
    )
    cost_category: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default="",
        comment="成本类别",
    )
    unit_price: Mapped[Decimal] = mapped_column(
        Numeric(18, 4),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
        comment="单位价格",
    )
    quantity: Mapped[Decimal] = mapped_column(
        Numeric(18, 4),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
        comment="采购数量",
    )
    amount: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        nullable=False,
        default=Decimal("0"),
        server_default="0",
        comment="金额",
    )
    supplier_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="供应商名称",
    )
    price_flag: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="normal",
        server_default="normal",
        comment="价格标记：normal/suspicious",
    )
    source_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="erp_stock",
        server_default="erp_stock",
        comment="来源类型：erp_stock/erp_order/manual",
    )
    row_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="幂等指纹",
    )
    source_file: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="来源文件名",
    )
    source_sheet: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        default="",
        server_default="",
        comment="来源工作表",
    )
    source_row: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="来源行号",
    )
    raw_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
        comment="原始行数据",
    )


class ContractLedgerConfig(BaseModel):
    """采购合同台账绑定的飞书电子表格。全库只保留一行。"""

    __tablename__ = "contract_ledger_configs"
    __table_args__ = (
        UniqueConstraint(
            "config_key",
            name="uq_procurement_contract_ledger_config_key",
        ),
        {"schema": "procurement"},
    )

    config_key: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="contract-ledger",
        server_default="contract-ledger",
        comment="配置业务键",
    )
    source_url: Mapped[str] = mapped_column(
        String(1024),
        nullable=False,
        comment="飞书电子表格原始链接",
    )
    spreadsheet_token: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="解析后的电子表格 token",
    )
    spreadsheet_title: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="电子表格标题",
    )
    sheets: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
        comment="可见子表及是否识别为合同台账",
    )
    last_test_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="not_tested",
        server_default="not_tested",
        comment="最近测试状态",
    )
    last_test_error: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default="",
        comment="最近测试错误",
    )
    last_tested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="最近测试时间",
    )
    sync_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="not_synced",
        server_default="not_synced",
        comment="同步状态",
    )
    sync_error: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default="",
        comment="最近同步错误",
    )
    sync_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="本次同步开始时间",
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="最近成功同步时间",
    )
    synced_row_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="最近成功同步的合同行数",
    )


class ContractLedgerRow(BaseModel):
    """合同台账同步后的本地行。页面只读这里。"""

    __tablename__ = "contract_ledger_rows"
    __table_args__ = (
        Index(
            "ix_procurement_contract_ledger_rows_year_month",
            "year",
            "month",
        ),
        Index("ix_procurement_contract_ledger_rows_signer", "signer"),
        Index(
            "ix_procurement_contract_ledger_rows_contract_name",
            "contract_name",
        ),
        Index(
            "ix_procurement_contract_ledger_rows_sheet_row",
            "config_id",
            "sheet_id",
            "source_row",
        ),
        {"schema": "procurement"},
    )

    config_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("procurement.contract_ledger_configs.id"),
        nullable=False,
        comment="所属台账配置",
    )
    sheet_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="来源子表 ID",
    )
    sheet_name: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        default="",
        server_default="",
        comment="来源子表名称",
    )
    source_row: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment="来源行号（1 起）",
    )
    serial_no: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="",
        server_default="",
        comment="序号",
    )
    signed_on: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
        comment="签订日期",
    )
    signed_on_text: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="",
        server_default="",
        comment="签订日期原文",
    )
    year: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="签订年份",
    )
    month: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="签订月份",
    )
    contract_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="合同名称",
    )
    counterparty: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="合同对象",
    )
    contract_number: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        default="",
        server_default="",
        comment="合同号",
    )
    total_amount: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default="",
        comment="合同总价原文",
    )
    amount_excluding_tax: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default="",
        comment="不含税金额原文",
    )
    taxpayer_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default="",
        comment="合同对象纳税人识别号",
    )
    signer: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default="",
        comment="签订人",
    )
    remark: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default="",
        comment="备注",
    )
    tax_rate: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="",
        server_default="",
        comment="税率原文",
    )
