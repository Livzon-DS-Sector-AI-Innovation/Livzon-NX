"""Keep ingestion fixtures independent of any application Redis instance."""

from unittest.mock import AsyncMock

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.modules.regulatory_tracker.services import site_listing_coordination


@pytest.fixture(autouse=True)
def isolated_listing_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    unavailable = AsyncMock()
    unavailable.eval.side_effect = RedisConnectionError("isolated ingestion fixture")
    monkeypatch.setattr(site_listing_coordination, "redis_client", unavailable)
