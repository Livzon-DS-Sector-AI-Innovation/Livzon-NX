import runpy
from unittest.mock import AsyncMock

import dotenv
import pytest

from app.modules.production import fa_acid_sync, fa_feishu_scheduler, fa_feishu_sync


@pytest.mark.parametrize("module", [fa_acid_sync, fa_feishu_scheduler, fa_feishu_sync])
def test_fa_sync_imports_do_not_load_an_environment_file(module, monkeypatch):
    def unexpected_load(*args, **kwargs):
        pytest.fail("FA module imports must leave environment loading to Settings")

    monkeypatch.setattr(dotenv, "load_dotenv", unexpected_load)
    runpy.run_path(module.__file__)


@pytest.mark.asyncio
async def test_acid_sync_does_not_clear_data_without_module_config(monkeypatch):
    db = AsyncMock()
    monkeypatch.setattr(
        fa_feishu_scheduler,
        "_get_fa_spreadsheet_config",
        AsyncMock(side_effect=RuntimeError("missing module config")),
    )
    read = AsyncMock()
    monkeypatch.setattr(fa_acid_sync, "read_text_sheet", read)
    with pytest.raises(RuntimeError, match="missing module"):
        await fa_acid_sync.run(db)
    read.assert_not_awaited()
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_acid_sync_uses_the_configured_workbook_before_writes(monkeypatch):
    db = AsyncMock()
    monkeypatch.setattr(
        fa_feishu_scheduler,
        "_get_fa_spreadsheet_config",
        AsyncMock(
            return_value={
                "app_id": "production-app",
                "app_secret": "production-secret",
                "spreadsheet_token": "configured-workbook",
            }
        ),
    )
    read = AsyncMock(side_effect=TimeoutError())
    monkeypatch.setattr(fa_acid_sync, "read_text_sheet", read)
    with pytest.raises(TimeoutError):
        await fa_acid_sync.run(db)
    read.assert_awaited_once_with(
        app_id="production-app",
        app_secret="production-secret",
        spreadsheet_token="configured-workbook",
        sheet_id=fa_feishu_scheduler.FA_ACIDIFICATION_SHEET,
    )
    db.execute.assert_not_awaited()
