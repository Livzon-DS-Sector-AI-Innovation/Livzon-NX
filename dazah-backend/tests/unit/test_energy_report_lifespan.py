from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import main


async def test_report_runtime_owned_by_one_application_lifespan(monkeypatch):
    @asynccontextmanager
    async def empty_lifespan(app):
        yield

    monkeypatch.setattr(main, "lifespan", empty_lifespan)
    api = FastAPI()
    async with main.managed_lifespan(api):
        runtime = api.state.energy_reports
        assert runtime._pool is None
    assert runtime._closed
    assert not hasattr(api.state, "energy_reports")
