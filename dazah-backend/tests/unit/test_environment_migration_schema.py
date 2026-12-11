from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from app.core.config import Settings

_CHAIN = (
    ("c4e8a1b7d903", "b3e9f1a5c7d2"),
    ("c5d9b2e8a104", "c4e8a1b7d903"),
    ("c6f1a4d8b207", "c5d9b2e8a104"),
    ("c7a2e6b9d318", "c6f1a4d8b207"),
    ("c8b3f7c1e420", "c7a2e6b9d318"),
    ("d2a8c4e6b917", "c8b3f7c1e420"),
    ("e4c8a2f6b1d0", "d2a8c4e6b917"),
)


def _script() -> ScriptDirectory:
    backend_root = Path(__file__).resolve().parents[2]
    config = Config(str(backend_root / "alembic.ini"))
    config.set_main_option("script_location", str(backend_root / "alembic"))
    return ScriptDirectory.from_config(config)


def test_environment_migrations_stay_on_one_line() -> None:
    script = _script()
    for revision, parent in _CHAIN:
        found = script.get_revision(revision)
        assert found is not None
        assert found.down_revision == parent


def test_environment_jobs_are_wired_into_the_app() -> None:
    text = (Path(__file__).resolve().parents[2] / "app" / "main.py").read_text(
        encoding="utf-8"
    )
    for name in (
        "environment_realtime_sync_task",
        "environment_hourly_sync_task",
        "environment_daily_sync_task",
        "environment_notification_task",
    ):
        assert name in text


def test_monitoring_and_proxy_settings_default_to_empty() -> None:
    assert Settings.model_fields["FEISHU_HTTPS_PROXY"].default == ""
    assert Settings.model_fields["ENVIRONMENT_MONITORING_BASE_URL"].default == ""
    assert Settings.model_fields["ENVIRONMENT_MONITORING_LOGIN"].default == ""
    assert Settings.model_fields["ENVIRONMENT_MONITORING_PASSWORD_MD5"].default == ""
