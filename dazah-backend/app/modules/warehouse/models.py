"""Warehouse ORM models live here."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base_model import BaseModel


class RawMaterialInventory(BaseModel):
    __tablename__ = "raw_material_inventories"
    __table_args__ = (
        Index("ix_warehouse_raw_materials_code", "code"),
        Index("ix_warehouse_raw_materials_product_line", "product_line"),
        Index("ix_warehouse_raw_materials_import_key", "import_key", unique=True),
        {"schema": "warehouse"},
    )

    source_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="来源记录 ID"
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False, comment="物料编码")
    name: Mapped[str] = mapped_column(String(255), nullable=False, comment="物料名称")
    spec: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="规格")
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="单位")
    available: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="可用库存"
    )
    safety: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="安全库存"
    )
    last_month: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="上月库存/用量"
    )
    two_months_ago: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="前月库存/用量"
    )
    today_balance: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="今日结存"
    )
    front_stock: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="前台库存"
    )
    this_month_use: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="本月用量"
    )
    warning: Mapped[str | None] = mapped_column(
        String(128), nullable=True, comment="预警"
    )
    product_line: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="使用产品/类别"
    )
    erp_no: Mapped[str | None] = mapped_column(
        String(128), nullable=True, comment="ERP 编号"
    )
    delivery: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="到货时间"
    )
    remark: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")
    import_key: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="导入唯一键"
    )
    source: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="数据来源"
    )
    last_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=datetime.utcnow,
        server_default=func.now(),
        comment="最近同步时间",
    )


class PackagingMaterialInventory(BaseModel):
    __tablename__ = "packaging_material_inventories"
    __table_args__ = (
        Index("ix_warehouse_packaging_materials_code", "code"),
        Index(
            "ix_warehouse_packaging_materials_product_line",
            "product_line",
        ),
        Index(
            "ix_warehouse_packaging_materials_import_key",
            "import_key",
            unique=True,
        ),
        {"schema": "warehouse"},
    )

    source_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="来源记录 ID"
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False, comment="包材编码")
    name: Mapped[str] = mapped_column(String(255), nullable=False, comment="名称")
    spec: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="规格")
    batch: Mapped[str | None] = mapped_column(Text, nullable=True, comment="批次")
    available: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="可用库存"
    )
    safety: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="安全库存"
    )
    last_month: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="上月库存/用量"
    )
    two_months_ago: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="前月库存/用量"
    )
    today_balance: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="今日结存"
    )
    front_stock: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="前台库存"
    )
    this_month_use: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="本月用量"
    )
    warning: Mapped[str | None] = mapped_column(
        String(128), nullable=True, comment="预警"
    )
    product_line: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="使用产品"
    )
    erp_no: Mapped[str | None] = mapped_column(
        String(128), nullable=True, comment="ERP 编号"
    )
    delivery: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="到货时间"
    )
    remark: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")
    import_key: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="导入唯一键"
    )
    source: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="数据来源"
    )
    last_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=datetime.utcnow,
        server_default=func.now(),
        comment="最近同步时间",
    )


class ProductInventory(BaseModel):
    __tablename__ = "product_inventories"
    __table_args__ = (
        Index("ix_warehouse_products_name", "name"),
        Index("ix_warehouse_products_import_key", "import_key", unique=True),
        {"schema": "warehouse"},
    )

    source_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="来源记录 ID"
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False, comment="产品名称")
    spec: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="包装规格"
    )
    order_quantity: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="订单量"
    )
    pending_quantity: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="待检数量"
    )
    qualified_quantity: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="合格数量"
    )
    subtotal_quantity: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="小计"
    )
    remaining_quantity: Mapped[float] = mapped_column(
        Float, nullable=False, default=0, comment="剩余量"
    )
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="单位")
    remark: Mapped[str | None] = mapped_column(Text, nullable=True, comment="备注")
    import_key: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="导入唯一键"
    )
    source: Mapped[str | None] = mapped_column(
        String(255), nullable=True, comment="数据来源"
    )
    last_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=datetime.utcnow,
        server_default=func.now(),
        comment="最近同步时间",
    )


class MaterialPageSnapshot(BaseModel):
    __tablename__ = "material_page_snapshots"
    __table_args__ = (
        Index("ix_warehouse_material_page_snapshots_page_key", "page_key", unique=True),
        Index("ix_warehouse_material_page_snapshots_table_id", "table_id"),
        {"schema": "warehouse"},
    )

    page_key: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="页面唯一键"
    )
    page_title: Mapped[str] = mapped_column(
        String(255), nullable=False, comment="页面标题"
    )
    table_name: Mapped[str] = mapped_column(
        String(255), nullable=False, comment="来源表名"
    )
    table_id: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="飞书 table_id"
    )
    source: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="feishu_bitable",
        server_default="feishu_bitable",
        comment="快照来源",
    )
    columns: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
        comment="列结构快照",
    )
    total_rows: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="同步行数",
    )
    last_error: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="最近一次同步错误"
    )
    last_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=datetime.utcnow,
        server_default=func.now(),
        comment="最近同步时间",
    )


class MaterialPageRow(BaseModel):
    __tablename__ = "material_page_rows"
    __table_args__ = (
        Index("ix_warehouse_material_page_rows_page_id", "page_snapshot_id"),
        Index(
            "ix_warehouse_material_page_rows_source_record_id",
            "source_record_id",
        ),
        Index(
            "ix_warehouse_material_page_rows_page_record",
            "page_snapshot_id",
            "source_record_id",
            unique=True,
        ),
        {"schema": "warehouse"},
    )

    page_snapshot_id: Mapped[Any] = mapped_column(
        ForeignKey("warehouse.material_page_snapshots.id"),
        nullable=False,
        comment="所属页面快照 ID",
    )
    source_record_id: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="飞书记录 ID"
    )
    row_order: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="行序号",
    )
    cells: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
        comment="行内容快照",
    )
    search_text: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="",
        server_default="",
        comment="关键字检索串",
    )
    last_synced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=datetime.utcnow,
        server_default=func.now(),
        comment="最近同步时间",
    )


class MaterialStatusTransition(BaseModel):
    """质量状态变更日志。

    同步时对比新旧镜像行的受监控字段（检测结果/质量状态）捕获，
    occurred_at 取飞书记录 last_modified_time，用于检验周期统计。
    """

    __tablename__ = "material_status_transitions"
    __table_args__ = (
        Index(
            "ix_warehouse_material_status_transitions_page_record",
            "page_key",
            "source_record_id",
        ),
        Index(
            "ix_warehouse_material_status_transitions_occurred_at",
            "occurred_at",
        ),
        {
            "schema": "warehouse",
            "comment": "物料/成品质量状态变更日志（检验周期统计数据源）",
        },
    )

    page_key: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="页面唯一键"
    )
    page_snapshot_id: Mapped[Any] = mapped_column(
        ForeignKey("warehouse.material_page_snapshots.id"),
        nullable=False,
        comment="所属页面快照 ID",
    )
    source_record_id: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="飞书记录 ID"
    )
    field_name: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="监控字段名（检测结果/质量状态）"
    )
    old_value: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="变更前取值（初始记录为空）"
    )
    new_value: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="变更后取值（清空时为空）"
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="状态发生时刻（飞书记录最后修改时间）",
    )
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="同步捕获时刻",
    )


class WarehousePageFeishuConfig(BaseModel):
    """页面飞书多维表格配置（支持动态切换数据源）"""

    __tablename__ = "warehouse_page_feishu_configs"
    __table_args__ = {
        "schema": "warehouse",
    }

    page_key: Mapped[str] = mapped_column(
        String(50), primary_key=True, comment="页面唯一键"
    )
    app_token: Mapped[str] = mapped_column(
        String(100), nullable=False, comment="飞书多维表格 app_token"
    )
    table_id: Mapped[str] = mapped_column(
        String(50), nullable=False, comment="飞书多维表格 table_id"
    )
    table_name: Mapped[str] = mapped_column(
        String(100), nullable=False, comment="飞书多维表格名称"
    )
    view_id: Mapped[str | None] = mapped_column(
        String(50), nullable=True, comment="飞书多维表格视图 ID（可选）"
    )
    # 飞书多维表单分享链接（入库/出库登记新增入口；为空表示未配置）
    feishu_inbound_form_url: Mapped[str | None] = mapped_column(
        String(512), nullable=True, comment="飞书多维表单分享链接（入库登记入口）"
    )
    feishu_outbound_form_url: Mapped[str | None] = mapped_column(
        String(512), nullable=True, comment="飞书多维表单分享链接（出库登记入口）"
    )


class LiquidWeighNotifySettings(BaseModel):
    """液体过磅入库通知设置（单行配置）。"""

    __tablename__ = "liquid_weigh_notify_settings"
    __table_args__ = {"schema": "warehouse"}

    enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
        comment="是否发送通知",
    )
    enabled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="最近一次开启时间"
    )
    scale_base_url: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        default="",
        server_default="",
        comment="地磅接口地址",
    )
    scale_username: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default="", comment="地磅账号"
    )
    scale_organ_code: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="",
        server_default="",
        comment="地磅组织编码",
    )
    encrypted_scale_password: Mapped[str | None] = mapped_column(
        String(1024), nullable=True, comment="加密后的地磅口令"
    )
    recipient_open_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
        comment="接收人 open_id",
    )
    recipient_chat_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
        comment="接收群 chat_id",
    )
    poll_interval_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=5,
        server_default="5",
        comment="抓取频率，分钟",
    )
    last_polled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="最近一次抓取时间"
    )


class LiquidWeighTicket(BaseModel):
    """一张待仓库确认的液体过磅入库单。"""

    __tablename__ = "liquid_weigh_tickets"
    __table_args__ = (
        Index(
            "uq_warehouse_liquid_weigh_tickets_weight_code",
            "weight_code",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        Index(
            "ix_warehouse_liquid_weigh_tickets_batch",
            "material_code",
            "year_month",
            "serial",
        ),
        {"schema": "warehouse"},
    )

    weight_code: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="地磅磅单号"
    )
    page_key: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="写入的仓储页面键"
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        comment="pending/awaiting_weight/submitted/failed",
    )
    material_name: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        default="",
        server_default="",
        comment="入库物料名称",
    )
    material_code: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default="",
        comment="厂内物料代码",
    )
    batch_no: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default="",
        comment="预占入库批号",
    )
    year_month: Mapped[str] = mapped_column(
        String(4), nullable=False, default="", server_default="", comment="批号年月"
    )
    serial: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="当月流水号"
    )
    draft_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}", comment="卡片预填字段"
    )
    scale_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}", comment="地磅原始摘要"
    )
    message_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
        comment="已发送卡片消息",
    )
    sent_targets: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
        comment="已成功送达的接收目标",
    )
    cards_updated: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
        comment="提交后卡片是否已更新",
    )
    feishu_record_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="提交后的飞书记录 ID"
    )
    submitted_by_open_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="提交人 open_id"
    )
    error_message: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="最近一次失败原因"
    )


class SolidInboundTicket(BaseModel):
    """一张待仓库确认的非槽车原辅料及包材入库单。"""

    __tablename__ = "solid_inbound_tickets"
    __table_args__ = (
        Index(
            "uq_warehouse_solid_inbound_tickets_weight_code",
            "weight_code",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        Index(
            "ix_warehouse_solid_inbound_tickets_batch",
            "material_code",
            "year_month",
            "serial",
        ),
        {"schema": "warehouse"},
    )

    weight_code: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="地磅磅单号"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, comment="pending/submitted/failed"
    )
    material_name: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        default="",
        server_default="",
        comment="入库物料名称",
    )
    material_code: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="",
        server_default="",
        comment="厂内物料代码",
    )
    batch_no: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default="", comment="厂内批号"
    )
    year_month: Mapped[str] = mapped_column(
        String(4), nullable=False, default="", server_default="", comment="批号年月"
    )
    serial: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="当月流水号"
    )
    draft_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}", comment="卡片预填字段"
    )
    scale_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}", comment="地磅原始摘要"
    )
    message_ids: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
        comment="已发送卡片消息",
    )
    sent_targets: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default="[]",
        comment="已成功送达的接收目标",
    )
    cards_updated: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
        comment="提交后卡片是否已更新",
    )
    feishu_record_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="提交后的飞书记录 ID"
    )
    submitted_by_open_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="提交人 open_id"
    )
    error_message: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="最近一次失败原因"
    )


# The migrated page mirror is the active implementation; these imports keep
# the former Feishu ORM names and tables available for old Agent integrations.
from app.modules.warehouse.legacy_models import (  # noqa: E402,F401
    WarehouseFeishuAnalysisProfile,
    WarehouseFeishuAnalysisResult,
    WarehouseFeishuAnalysisRun,
    WarehouseFeishuConfig,
    WarehouseFeishuField,
    WarehouseFeishuPageBinding,
    WarehouseFeishuPromptVersion,
    WarehouseFeishuRecord,
    WarehouseFeishuRecordSnapshot,
    WarehouseFeishuSourceRoot,
    WarehouseFeishuSyncRun,
    WarehouseFeishuTable,
)
