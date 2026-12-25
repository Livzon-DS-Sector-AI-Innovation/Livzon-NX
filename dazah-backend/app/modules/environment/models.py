"""环保模块监测数据、飞书凭证和通知记录。"""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, Numeric, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.base_model import Base, BaseModel


class MonitoringStation(BaseModel):
    """污染源监测站点。MN 在未删除行上唯一。"""

    __tablename__ = "monitoring_stations"
    __table_args__ = (
        Index(
            "uq_environment_monitoring_stations_mn_active",
            "mn",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        {"schema": "environment"},
    )

    mn: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    pollute_type: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    pollute_type_name: Mapped[str] = mapped_column(
        String(16), nullable=False, default=""
    )
    oper_state: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    oper_state_name: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    is_online: Mapped[bool] = mapped_column(nullable=False, default=False)
    latest_data_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_sync_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_failure_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_failure_reason: Mapped[str] = mapped_column(
        String(200), nullable=False, default=""
    )


class MonitoringFactorDef(BaseModel):
    """因子显示名和修正单位。编码在未删除行上唯一。"""

    __tablename__ = "monitoring_factor_defs"
    __table_args__ = (
        Index(
            "uq_environment_monitoring_factor_defs_code_active",
            "code",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        {"schema": "environment"},
    )

    code: Mapped[str] = mapped_column(String(32), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    unit: Mapped[str] = mapped_column(String(32), nullable=False, default="")


class MonitoringReading(BaseModel):
    """一个站点、一种粒度、一个时间点上的一个因子值。"""

    __tablename__ = "monitoring_readings"
    __table_args__ = (
        Index(
            "uq_environment_monitoring_readings_active",
            "station_id",
            "granularity",
            "data_time",
            "factor_code",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        {"schema": "environment"},
    )

    station_id: Mapped[UUID] = mapped_column(
        ForeignKey("environment.monitoring_stations.id"), nullable=False
    )
    granularity: Mapped[str] = mapped_column(String(16), nullable=False)
    data_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    factor_code: Mapped[str] = mapped_column(String(32), nullable=False)
    value: Mapped[float | None] = mapped_column(Numeric(18, 6), nullable=True)
    flag: Mapped[str] = mapped_column(String(8), nullable=False, default="")


class EnvironmentFeishuSettings(BaseModel):
    """环保模块自己的飞书应用凭证。全模块一行。"""

    __tablename__ = "feishu_app_settings"
    __table_args__ = {"schema": "environment"}

    app_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    app_secret: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    last_tested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_test_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=""
    )
    last_test_error: Mapped[str] = mapped_column(
        String(200), nullable=False, default=""
    )
    anomaly_ratio: Mapped[float] = mapped_column(
        Numeric(6, 2), nullable=False, default=1.5
    )
    trend_points: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    monitoring_base_url: Mapped[str] = mapped_column(
        String(200), nullable=False, default=""
    )
    monitoring_login: Mapped[str] = mapped_column(
        String(100), nullable=False, default=""
    )
    monitoring_password_md5: Mapped[str] = mapped_column(
        String(500), nullable=False, default=""
    )
    pull_status: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    pull_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pull_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pull_message: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    pull_error: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    pull_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class MonitoringRecipient(BaseModel):
    """污染源站点的飞书通知接收人。必须对应系统用户的 open_id。"""

    __tablename__ = "monitoring_recipients"
    __table_args__ = (
        Index(
            "uq_environment_monitoring_recipients_active",
            "station_mn",
            "feishu_open_id",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        {"schema": "environment"},
    )

    station_mn: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("identity.users.id"), nullable=True
    )
    feishu_open_id: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)


class MonitoringNotification(BaseModel):
    """一次飞书通知。同一站点、因子、条件和日期只记一次。"""

    __tablename__ = "monitoring_notifications"
    __table_args__ = (
        Index(
            "uq_environment_monitoring_notifications_active",
            "station_mn",
            "factor_code",
            "condition",
            "notify_day",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        {"schema": "environment"},
    )

    station_mn: Mapped[str] = mapped_column(String(32), nullable=False)
    factor_code: Mapped[str] = mapped_column(String(32), nullable=False)
    condition: Mapped[str] = mapped_column(String(16), nullable=False)
    notify_day: Mapped[date] = mapped_column(Date, nullable=False)
    success: Mapped[bool] = mapped_column(nullable=False, default=False)
    detail: Mapped[str] = mapped_column(String(2000), nullable=False, default="")
    data_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    investigation_text: Mapped[str] = mapped_column(
        String(1000), nullable=False, default=""
    )
    investigated_by: Mapped[str] = mapped_column(
        String(128), nullable=False, default=""
    )
    investigated_name: Mapped[str] = mapped_column(
        String(100), nullable=False, default=""
    )
    investigated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class HazardLedgerConfig(BaseModel):
    """环保隐患台账绑定。未删除行只有一行，页签顺序存在 tables。"""

    __tablename__ = "hazard_ledger_configs"
    __table_args__ = (
        Index(
            "uq_environment_hazard_ledger_configs_active",
            "is_deleted",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        {"schema": "environment"},
    )

    app_token: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    tables: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    last_tested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_test_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=""
    )
    last_test_error: Mapped[str] = mapped_column(
        String(200), nullable=False, default=""
    )


class HazardLedgerSnapshot(BaseModel):
    """某一页签的隐患台账副本。页面只读这里，不在打开时访问飞书。"""

    __tablename__ = "hazard_ledger_snapshots"
    __table_args__ = (
        Index(
            "uq_environment_hazard_ledger_snapshots_table_active",
            "table_id",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        {"schema": "environment"},
    )

    table_id: Mapped[str] = mapped_column(String(100), nullable=False)
    tab_name: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    columns: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    rows: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class InspectionLedgerSnapshot(BaseModel):
    """某一车间的巡查台账副本。页面只读这里，不在打开时访问飞书。"""

    __tablename__ = "inspection_ledger_snapshots"
    __table_args__ = (
        Index(
            "uq_environment_inspection_ledger_snapshots_table_active",
            "table_id",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        {"schema": "environment"},
    )

    table_id: Mapped[str] = mapped_column(String(100), nullable=False)
    tab_name: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    fields: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    records: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class InspectionLedgerConfig(BaseModel):
    """设施巡查台账绑定。未删除行只有一行，页签顺序存在 tables。"""

    __tablename__ = "inspection_ledger_configs"
    __table_args__ = (
        Index(
            "uq_environment_inspection_ledger_configs_active",
            "is_deleted",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        {"schema": "environment"},
    )

    app_token: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    tables: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    last_tested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_test_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=""
    )
    last_test_error: Mapped[str] = mapped_column(
        String(200), nullable=False, default=""
    )
    recipients: Mapped[list[dict[str, str]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    last_notified_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    notify_time: Mapped[str] = mapped_column(String(5), nullable=False, default="")
    notify_sent: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict
    )


class InspectionNotification(BaseModel):
    """一次车间巡查通知。同一车间同一天只记一次。"""

    __tablename__ = "inspection_notifications"
    __table_args__ = (
        Index(
            "uq_environment_inspection_notifications_active",
            "table_id",
            "notify_day",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        {"schema": "environment"},
    )

    table_id: Mapped[str] = mapped_column(String(64), nullable=False)
    workshop: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    notify_day: Mapped[date] = mapped_column(Date, nullable=False)
    success: Mapped[bool] = mapped_column(nullable=False, default=False)
    detail: Mapped[str] = mapped_column(String(4000), nullable=False, default="")
    investigation_text: Mapped[str] = mapped_column(
        String(1000), nullable=False, default=""
    )
    investigated_by: Mapped[str] = mapped_column(
        String(128), nullable=False, default=""
    )
    investigated_name: Mapped[str] = mapped_column(
        String(100), nullable=False, default=""
    )
    investigated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    delivered_open_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list
    )


class FeishuDirectoryEntry(Base):
    """环保设置缓存的飞书通讯录。主键是 open_id，不走通用审计列。"""

    __tablename__ = "feishu_directory"
    __table_args__ = {"schema": "environment"}

    feishu_open_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
