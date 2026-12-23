"""LLM configuration management."""

import os
from dataclasses import dataclass

from sqlalchemy import Boolean, Float, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import async_session_factory
from app.shared.base_model import BaseModel

from .encryption import decrypt_api_key
from .exceptions import LLMConfigError


@dataclass
class LLMConfigData:
    """LLM configuration data."""

    id: str
    config_name: str
    config_type: str  # Auto-detected capability: "text" or "vision"
    api_base_url: str
    api_key: str  # Decrypted API key
    model_name: str
    temperature: float
    timeout_seconds: int
    is_active: bool
    enable_thinking: bool = False
    custom_context: str | None = None
    context_window_tokens: int = 200000
    compress_threshold: float = 0.8
    stream_output: bool = True


class LLMConfigModel(BaseModel):
    """Database model for LLM configuration."""

    __tablename__ = "llm_configs"
    __table_args__ = {"schema": "core", "comment": "LLM configuration table"}

    config_name: Mapped[str] = mapped_column(
        String(128), nullable=False, comment="Configuration name"
    )
    config_type: Mapped[str] = mapped_column(
        String(20),
        default="text",
        server_default="text",
        nullable=False,
        comment="Auto-detected capability: text or vision",
    )
    api_base_url: Mapped[str] = mapped_column(
        String(500), nullable=False, comment="API base URL"
    )
    encrypted_api_key: Mapped[str] = mapped_column(
        String(1000), nullable=False, comment="Encrypted API key"
    )
    model_name: Mapped[str] = mapped_column(
        String(128), nullable=False, comment="Model name"
    )
    temperature: Mapped[float] = mapped_column(
        Float, default=0.1, server_default="0.1", nullable=False, comment="Temperature"
    )
    timeout_seconds: Mapped[int] = mapped_column(
        Integer,
        default=120,
        server_default="120",
        nullable=False,
        comment="Timeout seconds",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        comment="Is active config",
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True, comment="Notes")
    enable_thinking: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        comment="是否开启思考模式（返回 reasoning_content）",
    )
    custom_context: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="自定义上下文提示词（追加到系统提示词末尾）"
    )
    context_window_tokens: Mapped[int] = mapped_column(
        Integer,
        default=200000,
        server_default="200000",
        nullable=False,
        comment="上下文窗口大小（token）",
    )
    compress_threshold: Mapped[float] = mapped_column(
        Float,
        default=0.8,
        server_default="0.8",
        nullable=False,
        comment="上下文压缩阈值（比例）",
    )
    stream_output: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="true",
        nullable=False,
        comment="是否流式输出",
    )

    def has_usable_credential(self) -> bool:
        """Reject blank or unreadable stored credentials before module binding."""
        try:
            return bool(decrypt_api_key(self.encrypted_api_key).strip())
        except LLMConfigError:
            return False

    def to_config_data(self) -> LLMConfigData:
        """Convert to config data with decrypted API key."""
        return LLMConfigData(
            id=str(self.id),
            config_name=self.config_name,
            config_type=self.config_type,
            api_base_url=self.api_base_url,
            api_key=decrypt_api_key(self.encrypted_api_key),
            model_name=self.model_name,
            temperature=self.temperature,
            timeout_seconds=self.timeout_seconds,
            is_active=self.is_active,
            enable_thinking=self.enable_thinking,
            custom_context=self.custom_context,
            context_window_tokens=self.context_window_tokens,
            compress_threshold=self.compress_threshold,
            stream_output=self.stream_output,
        )


def model_supports_vision(model_name: str) -> bool:
    """模型名已经能确定支持看图时，不依赖一次可能失败的能力探测。"""
    name = model_name.lower().replace("_", "-")
    markers = (
        "qwen3.8",
        "qwen-vl",
        "qwen2.5-vl",
        "qwen3-vl",
        "gpt-4o",
        "gpt-4.1",
    )
    return any(marker in name for marker in markers)


def _usable_for_vision(config: LLMConfigModel) -> bool:
    if config.config_type == "vision":
        return True
    if config.config_type == "text":
        return False
    return model_supports_vision(config.model_name)


async def get_active_config(config_type: str = "text") -> LLMConfigData | None:
    """Get active LLM config from database.

    Args:
        config_type: "text" or "vision"

    Returns:
        LLMConfigData or None if not found
    """
    async with async_session_factory() as session:
        result = await session.execute(
            select(LLMConfigModel)
            .where(
                LLMConfigModel.is_active.is_(True),
                LLMConfigModel.is_deleted.is_(False),
            )
            .order_by(LLMConfigModel.updated_at.desc())
        )
        configs = list(result.scalars().all())
    for config in configs:
        if config_type == "vision" and not _usable_for_vision(config):
            continue
        return config.to_config_data()
    return None


def get_env_config() -> LLMConfigData | None:
    """Get LLM config from environment variables (for local dev).

    Returns:
        LLMConfigData or None if not configured
    """
    api_key = os.getenv("LLM_API_KEY")
    base_url = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
    model = os.getenv("LLM_MODEL", "deepseek-chat")

    if not api_key:
        return None

    return LLMConfigData(
        id="env",
        config_name="Environment Config",
        config_type="text",
        api_base_url=base_url,
        api_key=api_key,
        model_name=model,
        temperature=0.1,
        timeout_seconds=120,
        is_active=True,
    )


async def get_config(config_type: str = "text") -> LLMConfigData:
    """Get LLM config - tries DB first, falls back to env.

    Args:
        config_type: "text" or "vision"

    Returns:
        LLMConfigData

    Raises:
        LLMConfigError: If no config is available
    """
    # Try DB config first (production/staging)
    config = await get_active_config(config_type)
    if config:
        return config
    # 没有单独的视觉配置时，仍使用当前已启用的模型。
    if config_type == "vision":
        config = await get_active_config("text")
        if config:
            return config

    # Fall back to env config (local dev)
    config = get_env_config()
    if config:
        return config

    raise LLMConfigError(
        "LLM not configured. Set LLM_API_KEY in .env.local or configure via admin UI."
    )
