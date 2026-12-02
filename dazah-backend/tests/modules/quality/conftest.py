from __future__ import annotations

import warnings
from collections.abc import Iterator
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic.warnings import PydanticDeprecatedSince20

from app.main import app
from app.modules.quality.service.quality_feishu_sync import (
    QualityFeishuEntityRuntimeConfig,
    QualityFeishuRuntimeConfig,
)
from app.platform.identity.deps import get_current_user
from app.platform.identity.models import User

# Keep quality test output focused on quality warnings only.
warnings.filterwarnings("ignore", category=PydanticDeprecatedSince20)
warnings.filterwarnings(
    "ignore",
    message=r".*utcfromtimestamp\(\) is deprecated.*",
    category=DeprecationWarning,
)
warnings.filterwarnings(
    "ignore",
    message=r".*There is no current event loop.*",
    category=DeprecationWarning,
)


@pytest.fixture
def validation_source() -> tuple[
    QualityFeishuRuntimeConfig, QualityFeishuEntityRuntimeConfig
]:
    runtime = QualityFeishuRuntimeConfig(
        app_id="fixture-app", app_secret="fixture-secret", is_app_enabled=True,
        legacy_app_token=None, entities={},
    )
    entity = QualityFeishuEntityRuntimeConfig(
        app_token="fixture-base", table_id="fixture-table", is_enabled=True,
        enable_push_to_feishu=True, enable_pull_from_feishu=True, field_mappings={},
    )
    return runtime, entity


@pytest.fixture
def uncached_validation_ledger(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep mocked Feishu results scoped to the test that supplies them."""
    from app.modules.quality.service import quality_feishu_pages

    async def load_current_ledger(_key, load, **_kwargs):
        return (await load()).value

    monkeypatch.setattr(
        quality_feishu_pages._validation_list_cache, "get_or_load", load_current_ledger
    )


@pytest.fixture(autouse=True)
def _grant_quality_permissions(monkeypatch: pytest.MonkeyPatch) -> None:
    """质量端点内精校验依赖 resolve_user_permissions；测试用户视为通配权限。

    针对子域/记录归属的精细化行为由 test_edit_scope.py 自行打桩覆盖。
    """
    from app.modules.quality.api import deps as quality_deps

    monkeypatch.setattr(
        quality_deps,
        "resolve_user_permissions",
        AsyncMock(return_value=["*"]),
    )


@pytest.fixture(autouse=True)
def _authenticate_quality_routes() -> Iterator[None]:
    """Run quality API tests through the platform's module authorization guard."""
    user = User(
        id=uuid4(),
        name="质量模块测试管理员",
        username="quality-test-admin",
        role="admin",
        status="active",
        auth_source="local",
    )

    async def _override_current_user() -> User:
        return user

    app.dependency_overrides[get_current_user] = _override_current_user
    yield
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture(autouse=True)
def _disable_attachment_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """质量链路测试禁用附件字节缓存单例，避免跨用例共享污染。

    缓存是可选加速层（默认开启），业务逻辑测试应直接走回源路径；
    缓存自身的正确性由 tests/platform/integrations/feishu/test_attachment_cache.py
    用独立实例覆盖。
    """
    from app.platform.integrations.feishu import attachment_cache as cache_mod

    original = cache_mod._attachment_cache
    cache_mod._attachment_cache = cache_mod.AttachmentCache(
        enabled=False,
        cache_dir="./data/feishu-attachment-cache-test",
        max_memory_mb=1,
        max_disk_mb=1,
        ttl_seconds=1,
    )
    yield
    cache_mod._attachment_cache = original
