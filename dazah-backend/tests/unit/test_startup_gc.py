import gc
from unittest.mock import Mock

import pytest

from app import main
from app.core import database


@pytest.mark.parametrize(
    ("environment", "frozen", "expected"),
    [
        ("production", 0, ["collect", "freeze", "session"]),
        ("production", 1, ["session"]),
        ("development", 0, ["session"]),
        ("test", 0, ["session"]),
    ],
)
async def test_startup_heap_is_frozen_once_before_sessions(
    environment, frozen, expected, monkeypatch
):
    events: list[str] = []

    def stop():
        events.append("session")
        raise RuntimeError("before database access")

    monkeypatch.setattr(main.settings, "APP_ENV", environment)
    monkeypatch.setattr(database, "async_session_factory", stop)
    monkeypatch.setattr(
        main.app.state, "startup_heap_frozen", bool(frozen), raising=False
    )
    monkeypatch.setattr(
        gc, "collect", Mock(side_effect=lambda: events.append("collect"))
    )
    monkeypatch.setattr(gc, "freeze", Mock(side_effect=lambda: events.append("freeze")))
    with pytest.raises(RuntimeError, match="before database access"):
        async with main.lifespan(main.app):
            pytest.fail("unexpected database access")
    assert events == expected
    assert main.app.state.startup_heap_frozen == (
        bool(frozen) or environment == "production"
    )
