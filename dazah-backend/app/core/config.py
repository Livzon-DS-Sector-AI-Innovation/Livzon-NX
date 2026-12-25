import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AgentModelTask = Literal["planner", "reply", "summary", "vision"]
AgentModelName = Annotated[
    str,
    Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$"),
]
AgentModelCandidates = Annotated[
    list[AgentModelName | None], Field(min_length=1, max_length=3)
]

_WORKSPACE_ROOT = Path(__file__).resolve().parents[3]

# Known placeholder values that must never sign production tokens.
_UNSAFE_SECRET_KEYS = {
    "change-me-in-production",
    "local-development-only-change-me",
}


def _get_env_file() -> str:
    """开发和测试读取根目录 .env.local，生产读取根目录 .env。"""
    app_env = os.getenv("APP_ENV", "development")
    filename = ".env" if app_env == "production" else ".env.local"
    return str(_WORKSPACE_ROOT / filename)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_get_env_file(),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # App
    APP_NAME: str = "dazah-backend"
    APP_ENV: str = "development"
    DEBUG: bool = False
    DEV_BYPASS_AUTH: bool = False
    QUALITY_READ_MIRROR_SCHEDULER: Literal["api", "worker"] = "api"

    @field_validator("DEBUG", mode="before")
    @classmethod
    def coerce_debug_bool(cls, v: object) -> bool:
        """兼容 VS Code 等注入的非布尔值（如 DEBUG=release）。"""
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            if v.lower() in ("true", "1", "yes"):
                return True
            return False
        return bool(v)

    SECRET_KEY: str = "change-me-in-production"
    ENCRYPTION_KEY: str | None = None

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/dazah"
    TEST_DATABASE_URL: str | None = None
    DATABASE_POOL_SIZE: int = Field(default=10, ge=1, le=30)
    DATABASE_MAX_OVERFLOW: int = Field(default=2, ge=0, le=30)
    DATABASE_POOL_TIMEOUT: float = Field(default=5, gt=0, le=60)

    @model_validator(mode="before")
    @classmethod
    def preserve_partial_pool_config(cls, values: object) -> object:
        # Existing deployments may configure just one limit. Keep their
        # original connection budget, including an explicit zero overflow.
        if isinstance(values, dict):
            size, overflow = "DATABASE_POOL_SIZE", "DATABASE_MAX_OVERFLOW"
            if (size in values) != (overflow in values):
                return {size: 5, overflow: 5, **values}
        return values

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Audit
    AUDIT_RETENTION_DAYS: int = 7
    USER_OPERATION_AUDIT_RETENTION_DAYS: int = Field(default=30, ge=1)
    # Security/business audit evidence is retained for three years by default.
    # Set to 0 to keep non-operation audit records indefinitely.
    AUDIT_NON_OPERATION_RETENTION_DAYS: int = Field(default=1095, ge=0)

    # Feishu / Lark — platform app shared by SSO, org sync, IM and common Bitable.
    FEISHU_APP_ID: str = ""
    FEISHU_HTTPS_PROXY: str = ""
    FEISHU_APP_SECRET: str = ""
    FEISHU_REDIRECT_URI: str = ""
    FEISHU_SCOPES: str = (
        "contact:contact.base:readonly contact:user.base:readonly offline_access"
    )
    FRONTEND_URL: str = ""
    BACKEND_PUBLIC_URL: str = ""
    FEISHU_WS_ENABLED: bool = True
    FEISHU_WS_ISOLATED: bool = False
    # 本机专用应用及群必须同时匹配，不能从业务库复制获得授权。
    YIELD_TEST_APP_ID: str = ""
    YIELD_TEST_CHAT_ID: str = ""
    PRODUCTION_IPC_FEISHU_CHAT_ID: str = ""
    PRODUCTION_IPC_FEISHU_APP_ID: str = ""
    PRODUCTION_IPC_FEISHU_APP_SECRET: str = Field(default="", repr=False)

    # 手写签名公网中转（内网部署专用）：手机飞书点签名链接时打开公网
    # 网关（如测试服务器 180.76.112.99）的手写板，签名图暂存网关，
    # 内网服务器后台轮询拉回验签落库。内网侧配 GATEWAY_BASE + KEY，
    # 公网网关侧只开 GATEWAY_ENABLED。三端留空 = 不启用，链接走本环境。
    SIGN_RELAY_GATEWAY_BASE: str = ""
    SIGN_RELAY_KEY: str = ""
    SIGN_RELAY_POLL_SECONDS: int = 10
    SIGN_RELAY_GATEWAY_ENABLED: bool = False

    # Feishu 设备部
    FEISHU_EQUIPMENT_DEPT_ID: str = ""
    FEISHU_EQUIPMENT_CHAT_ID: str = "oc_ba1a54a70a0d611315f29581621c50b5"
    FEISHU_SAFETY_CHAT_ID: str = ""

    # Feishu 组织架构同步
    FEISHU_SYNC_ROOT_DEPT_ID: str = ""  # 部门同步的根部门 ID（API 触发）
    FEISHU_SYNC_MEMBER_DEPT_ID: str = ""  # 成员同步的目标部门 ID（每日 00:00）

    # Feishu 设备模块交互机器人（独立应用凭证）
    EQUIPMENT_FEISHU_APP_ID: str = ""
    EQUIPMENT_FEISHU_APP_SECRET: str = ""
    EQUIPMENT_FEISHU_WS_ENABLED: bool = True

    # 故障报修工单台账（平台 → 飞书多维表格实时镜像；为空停用）
    REPAIR_LEDGER_APP_TOKEN: str = ""
    REPAIR_LEDGER_TABLE_ID: str = ""
    REPAIR_LEDGER_SUMMARY_TABLE_ID: str = ""

    # 设备巡检飞书多维表格镜像同步（只读展示，录入在飞书）
    EQUIPMENT_FEISHU_BITABLE_APP_TOKEN: str = ""
    EQUIPMENT_FEISHU_BITABLE_TODAY_TABLE_ID: str = ""
    EQUIPMENT_FEISHU_BITABLE_HISTORY_TABLE_ID: str = ""
    EQUIPMENT_FEISHU_BITABLE_DEVICE_TABLE_ID: str = ""

    # Upload
    UPLOAD_DIR: str = "./uploads"
    MAX_UPLOAD_SIZE_MB: int = 50
    # 标签复核视频单独放宽；其余上传继续使用 MAX_UPLOAD_SIZE_MB。
    VIDEO_UPLOAD_MAX_MB: int = Field(default=500, ge=1, le=4096)

    # MinIO / S3-compatible object storage
    MINIO_ENABLED: bool = False
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin"
    MINIO_BUCKET_PREFIX: str = "dazah"
    MINIO_SECURE: bool = False

    # Energy
    ENERGY_AUTO_COLLECT_ENABLED: bool = False

    # Maintenance Plan — 自动生成工单
    MAINTENANCE_PLAN_AUTO_ENABLED: bool = True

    # JWT
    JWT_EXPIRE_SECONDS: int = 86400  # 24 hours

    # Local auth. When unset, development enables it and production disables it.
    # Use admin_only only for a time-boxed production recovery window. Enabling
    # the regular local login in production additionally requires
    # ALLOW_PRODUCTION_LOCAL_LOGIN=true.
    LOCAL_LOGIN_MODE: Literal["disabled", "admin_only", "enabled"] | None = None
    ALLOW_PRODUCTION_LOCAL_LOGIN: bool = False

    # Additional browser origins (comma-separated, e.g. "http://192.168.40.125:3000")
    # allowed to send authenticated write requests when the frontend is accessed
    # via a LAN address instead of FRONTEND_URL. Empty by default.
    BROWSER_EXTRA_ORIGINS: str = ""

    # Module access is grant-based in production. ``all`` is retained only as
    # a development compatibility override for older local environments.
    MODULE_ACCESS_MODE: Literal["roles", "all"] | None = None

    # Local auth bootstrap (development or emergency administrator accounts)
    BOOTSTRAP_ADMIN_USERNAME: str = ""
    BOOTSTRAP_ADMIN_PASSWORD: str = ""
    BOOTSTRAP_ADMIN_NAME: str = "系统管理员"
    BOOTSTRAP_ADMIN_EMAIL: str = ""
    BOOTSTRAP_USER_USERNAME: str = ""
    BOOTSTRAP_USER_PASSWORD: str = ""
    BOOTSTRAP_USER_NAME: str = "普通用户"
    BOOTSTRAP_USER_EMAIL: str = ""
    SSO_ADMIN_IDENTIFIERS: str = ""

    # Feishu Bitable — HR 模块多维表格同步（表绑定现以各模块设置页 DB 配置
    # 为准，以下 env 仅作为设置页预填/老厂离职等历史通道保留）
    FEISHU_BOT_NAME: str = ""
    FEISHU_BITABLE_APP_TOKEN: str = ""
    FEISHU_BITABLE_EMPLOYEE_TABLE_ID: str = ""
    FEISHU_BITABLE_DEPARTMENT_TABLE_ID: str = ""
    FEISHU_BITABLE_OFFBOARDING_TABLE_ID: str = ""
    FEISHU_BITABLE_DEPARTURE_TABLE_ID: str = ""
    FEISHU_BITABLE_APPROVAL_TABLE_ID: str = ""
    FEISHU_BITABLE_CONTRACT_MANAGEMENT_TABLE_ID: str = ""
    FEISHU_BITABLE_POSITION_TRANSFER_TABLE_ID: str = ""

    # HR Feishu member synchronization. These are optional and intentionally
    # empty by default; deployments opt in through their environment.
    HR_FEISHU_MEMBER_ROOT_DEPT_ID: str = ""
    HR_FEISHU_MEMBER_EXTRA_ROOT_DEPT_IDS: str = ""
    HR_FEISHU_MEMBER_EMPLOYEE_NO_PREFIX: str = "112"
    HR_FEISHU_MEMBER_SYNC_INTERVAL_HOURS: int = 12
    HR_OFFBOARDING_REMINDER_OPEN_ID: str = ""

    # Feishu Bitable — 产品模块
    FEISHU_BITABLE_PRODUCT_APP_TOKEN: str = ""
    FEISHU_BITABLE_PRODUCT_TABLE_ID: str = ""

    # Feishu Bitable — 质量模块环境兜底。质量模块仍以模块内配置表为主；
    # 这些字段仅用于兼容既有部署和初始化预填。
    QUALITY_FEISHU_APP_TOKEN: str = ""
    QUALITY_FEISHU_DEVIATION_REPORT_TABLE_ID: str = ""
    QUALITY_FEISHU_DEVIATION_INVESTIGATION_PUSH_TABLE_ID: str = ""
    QUALITY_FEISHU_CAPA_TABLE_ID: str = ""
    QUALITY_FEISHU_CAPA_PLAN_TABLE_ID: str = ""
    QUALITY_CHANGE_LEDGER_FEISHU_APP_TOKEN: str = ""
    QUALITY_CHANGE_LEDGER_FEISHU_TABLE_ID: str = ""
    QUALITY_CHANGE_ACTION_PLAN_FEISHU_APP_TOKEN: str = ""
    QUALITY_CHANGE_ACTION_PLAN_FEISHU_TABLE_ID: str = ""
    QUALITY_VALIDATION_FEISHU_APP_TOKEN: str = ""
    QUALITY_VALIDATION_FEISHU_TABLE_ID: str = ""

    # Feishu 附件字节缓存（质量模块附件代理下载共用）
    # 缓存层故障自动降级到原链路，关闭后等同原行为。
    # 平台级飞书附件字节缓存（质量/安全等模块共用；历史命名带 QUALITY 前缀）
    QUALITY_ATTACHMENT_CACHE_ENABLED: bool = True
    QUALITY_ATTACHMENT_CACHE_DIR: str = "./storage/feishu-attachment-cache"
    QUALITY_ATTACHMENT_CACHE_MAX_MEMORY_MB: int = 64
    QUALITY_ATTACHMENT_CACHE_MAX_DISK_MB: int = 10240
    QUALITY_ATTACHMENT_CACHE_TTL_SECONDS: int = 7200

    # Feishu 附件预热任务（每日定时拉取近期附件字节到本地缓存）
    QUALITY_ATTACHMENT_WARMUP_ENABLED: bool = True
    QUALITY_ATTACHMENT_WARMUP_DAYS: int = 30
    QUALITY_ATTACHMENT_WARMUP_CRON: str = "0 2 * * *"

    # Training Notification Bitable
    FEISHU_BITABLE_TRAINING_NOTIFICATION_APP_TOKEN: str = ""
    FEISHU_BITABLE_TRAINING_NOTIFICATION_TABLE_ID: str = ""

    # AI — HR 离职分析提示词；模型连接统一使用 core.llm_configs。
    AI_SYSTEM_PROMPT: str = (
        "你是「小H」，原料药工厂人事管理助手。"
        "只基于查询结果回答人事问题，禁止编造。"
        "回答极其简洁，只陈述事实，不分析、不解释、不推理。"
        "禁止出现'根据规则'、'依据以上信息'等元话语。"
    )

    # Regulatory Tracker — 定时同步
    DAILY_SYNC_CRON: str = "0 2 * * *"
    CRAWLER_HEADLESS: bool = True

    # 污染源自动监控（环保模块）。口令是第三方平台的 MD5，不写进代码。
    ENVIRONMENT_MONITORING_BASE_URL: str = ""
    ENVIRONMENT_MONITORING_LOGIN: str = ""
    ENVIRONMENT_MONITORING_PASSWORD_MD5: str = ""
    CRAWLER_BROWSERS_PATH: str = ""  # 空字符串 = Playwright 默认路径
    CDE_GUIDELINE_URL: str = (
        "https://www.cde.org.cn/zdyz/listpage/9cd8db3b7530c6fa0c86485e563f93c7"
    )

    # Storage
    STORAGE_ROOT: str = "./storage"

    # Registration local workbooks/templates. Business attachments remain in
    # the deployment storage and are never copied from the migration source.
    REGISTRATION_AUTHORIZATION_SOURCE_DIR: str = "./data/registration/授权书"
    REGISTRATION_WORKBOOK_DIR: str = "./data/registration"
    REGISTRATION_PROJECT_LEDGER_WORKBOOK_NAME: str = "1. 注册台账.xlsx"
    REGISTRATION_DECLARATION_PROGRESS_WORKBOOK_NAME: str = (
        "宁夏-注册项目信息统计表-2026.06.25.xlsx"
    )
    REGISTRATION_CERTIFICATE_WORKBOOK_NAME: str = "2. 药政证书台账.xlsx"

    # Feishu event verification is optional for local deployments.
    FEISHU_EVENT_ENCRYPT_KEY: str = ""
    FEISHU_EVENT_VERIFICATION_TOKEN: str = ""

    # LLM (AI 解析配置)
    LLM_ENCRYPTION_KEY: str | None = None
    # Exact origins approved by operations for private model deployments.
    LLM_ALLOWED_PRIVATE_API_ORIGINS: str = ""
    # An exact HTTPS API base and model identifier pair. Empty disables insights AI.
    LLM_PRODUCTION_INSIGHTS_TARGET: str = ""
    LLM_API_KEY: str | None = None
    LLM_BASE_URL: str | None = "https://api.deepseek.com"
    LLM_MODEL: str | None = "deepseek-chat"

    # Retired MCP flags remain parseable so stale deployments fail explicitly.
    MCP_ENABLED: bool = False
    MCP_AGENT_API_KEYS: str = ""

    # 中枢 Agent
    AGENT_PROCUREMENT_PILOT: bool = False
    AGENT_RUNTIME_OPEN_RUN_LIMIT: int = Field(default=13, ge=1, le=100)
    AGENT_RUNTIME_CONCURRENT_RUN_LIMIT: int = Field(default=3, ge=1, le=20)
    AGENT_RUNTIME_MAX_CLAIMS: int = Field(default=5, ge=1, le=20)
    AGENT_RUNTIME_MAX_TOOL_CALLS: int = Field(default=30, ge=1, le=200)
    AGENT_RUNTIME_EXECUTION_TIMEOUT_SECONDS: int = Field(default=300, ge=1, le=1800)
    AGENT_RUNTIME_SANDBOX_ENABLED: bool = False
    AGENT_RUNTIME_MODEL_ROUTES: dict[AgentModelTask, AgentModelCandidates] = Field(
        default_factory=dict
    )

    @field_validator("AGENT_RUNTIME_MODEL_ROUTES")
    @classmethod
    def validate_agent_model_routes(
        cls, routes: dict[AgentModelTask, AgentModelCandidates]
    ) -> dict[AgentModelTask, AgentModelCandidates]:
        if any(
            len(candidates) != len(set(candidates)) for candidates in routes.values()
        ):
            raise ValueError("An Agent model route cannot repeat a candidate")
        return routes

    AGENT_USER_MEMORY_MODE: Literal["auto", "explicit_only", "disabled"] = "auto"
    AGENT_USER_MEMORY_NOTICE_VERSION: int = 1
    LIVZON_FEISHU_ALLOWED_GROUPS: str = ""
    AGENT_WRITE_CONFIRM_TTL_SECONDS: int = 300

    # API
    API_V1_PREFIX: str = "/api/v1"

    @property
    def agent_procurement_write_enabled(self) -> bool:
        if (
            self.is_production
            or not self.AGENT_PROCUREMENT_PILOT
            or not self.TEST_DATABASE_URL
        ):
            return False
        target = urlsplit(self.DATABASE_URL)
        testing = urlsplit(self.TEST_DATABASE_URL)
        return (
            target.hostname == testing.hostname
            and target.port == testing.port
            and target.path == testing.path
            and bool(testing.hostname)
            and "test" in testing.path.lower().rsplit("/", 1)[-1]
        )

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"

    @property
    def cookie_secure(self) -> bool:
        """Secure cookies require HTTPS; browsers silently drop them on
        HTTP deployments (e.g. bare-IP environments without TLS)."""
        return self.FRONTEND_URL.startswith("https")

    @property
    def browser_origins(self) -> list[str]:
        """Origins permitted to use browser credentials with the API."""
        parsed = urlsplit(self.FRONTEND_URL)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return []
        origin = f"{parsed.scheme}://{parsed.netloc}"
        origins = [origin]
        if not self.is_production and parsed.hostname in {"localhost", "127.0.0.1"}:
            other = "127.0.0.1" if parsed.hostname == "localhost" else "localhost"
            port = f":{parsed.port}" if parsed.port else ""
            origins.append(f"{parsed.scheme}://{other}{port}")
        for extra in self.BROWSER_EXTRA_ORIGINS.split(","):
            extra = extra.strip()
            if not extra:
                continue
            parsed_extra = urlsplit(extra)
            if (
                parsed_extra.scheme in {"http", "https"}
                and parsed_extra.netloc
                and not parsed_extra.path
            ):
                normalized = f"{parsed_extra.scheme}://{parsed_extra.netloc}"
                if normalized not in origins:
                    origins.append(normalized)
        return origins

    @property
    def effective_local_login_mode(
        self,
    ) -> Literal["disabled", "admin_only", "enabled"]:
        if self.LOCAL_LOGIN_MODE is not None:
            return self.LOCAL_LOGIN_MODE
        return "disabled" if self.is_production else "enabled"

    @property
    def effective_module_access_mode(self) -> Literal["roles", "all"]:
        # Never let a stale production .env disable the module authorization
        # fact source. This also makes upgrades safe when the host kept the
        # former MODULE_ACCESS_MODE=all value from an older release.
        if self.is_production:
            return "roles"
        if self.MODULE_ACCESS_MODE is not None:
            return self.MODULE_ACCESS_MODE
        return "roles"

    def check(self) -> None:
        """启动时校验关键配置，避免漏配导致运行时异常。"""
        missing: list[str] = []
        if not self.SECRET_KEY:
            missing.append("SECRET_KEY")
        if self.is_production and (
            self.SECRET_KEY.strip() in _UNSAFE_SECRET_KEYS
            or len(self.SECRET_KEY.strip()) < 32
        ):
            missing.append("SECRET_KEY（生产必须使用至少 32 位随机值，禁止示例默认值）")
        if self.is_production and self.DEV_BYPASS_AUTH:
            missing.append("DEV_BYPASS_AUTH（生产必须为 false）")
        if self.MCP_ENABLED:
            missing.append(
                "MCP_ENABLED（旧 MCP 已停用，请使用带用户身份的 Agent 工具网关）"
            )
        if (
            self.is_production
            and self.effective_local_login_mode == "enabled"
            and not self.ALLOW_PRODUCTION_LOCAL_LOGIN
        ):
            missing.append("ALLOW_PRODUCTION_LOCAL_LOGIN（生产启用本地登录需显式允许）")
        if self.is_production and not self.ENCRYPTION_KEY:
            missing.append("ENCRYPTION_KEY")
        if self.is_production and not self.LLM_ENCRYPTION_KEY:
            missing.append("LLM_ENCRYPTION_KEY（凭证加密必需，禁止明文保存）")
        if self.LLM_ENCRYPTION_KEY:
            try:
                Fernet(self.LLM_ENCRYPTION_KEY.encode())
            except (ValueError, TypeError):
                missing.append("LLM_ENCRYPTION_KEY（必须为有效的 Fernet 密钥）")
        if not self.FRONTEND_URL:
            missing.append("FRONTEND_URL")
        if self.is_production:
            has_sso_admin = bool(self.SSO_ADMIN_IDENTIFIERS.strip())
            has_emergency_admin = (
                self.effective_local_login_mode in {"admin_only", "enabled"}
                and bool(self.BOOTSTRAP_ADMIN_USERNAME.strip())
                and bool(self.BOOTSTRAP_ADMIN_PASSWORD)
            )
            if not has_sso_admin and not has_emergency_admin:
                missing.append(
                    "SSO_ADMIN_IDENTIFIERS（或启用本地登录并配置 BOOTSTRAP_ADMIN_*）"
                )
        if missing:
            raise RuntimeError(
                "以下环境配置项缺失或无效，请检查:\n  " + "\n  ".join(missing),
            )


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.check()
    return settings
