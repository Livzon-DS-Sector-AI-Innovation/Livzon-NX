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
    ("f6c1a8e24b90", "e4c8a2f6b1d0"),
    ("a1b7e4c9d2f6", "f6c1a8e24b90"),
    ("b8e4c1a7d2f6", "a1b7e4c9d2f6"),
    ("c9d4e2a7b1f8", "b8e4c1a7d2f6"),
    ("d4a8c2e6b1f0", "c9d4e2a7b1f8"),
    ("b7e2c4a9d1f6", "9c4e7a2d61bf"),
    ("c3f8a1d6e2b4", "b7e2c4a9d1f6"),
    ("e8a1c4d7b2f0", "c3f8a1d6e2b4"),
    ("f2b8d4a1c6e9", ("c3124b7e095f", "e8a1c4d7b2f0")),
    ("a8c3e1f6b2d4", "f2b8d4a1c6e9"),
    ("c9e4a7b2d1f0", ("6fa91b7e2cd8", "a8c3e1f6b2d4")),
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
        "inspection_notification_task",
        "hazard_snapshot_task",
        "inspection_snapshot_task",
    ):
        assert name in text


def test_inspection_snapshot_table_keeps_workshop_copies() -> None:
    from app.modules.environment.models import InspectionLedgerSnapshot

    table = InspectionLedgerSnapshot.__table__
    assert table.schema == "environment"
    assert table.name == "inspection_ledger_snapshots"
    assert {"table_id", "tab_name", "fields", "records", "synced_at"} <= set(
        table.c.keys()
    )


def test_monitoring_and_proxy_settings_default_to_empty() -> None:
    assert Settings.model_fields["FEISHU_HTTPS_PROXY"].default == ""
    assert Settings.model_fields["ENVIRONMENT_MONITORING_BASE_URL"].default == ""
    assert Settings.model_fields["ENVIRONMENT_MONITORING_LOGIN"].default == ""
    assert Settings.model_fields["ENVIRONMENT_MONITORING_PASSWORD_MD5"].default == ""
