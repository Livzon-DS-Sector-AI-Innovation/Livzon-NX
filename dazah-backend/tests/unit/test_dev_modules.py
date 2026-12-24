import sys
from types import ModuleType

import pytest
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from app.core import dev_hot, dev_modules

SCHEMA = """from pydantic import BaseModel
class Payload(BaseModel):
    amount: int
"""
SERVICE = """from app.modules.sample.schema import Payload
def render(data: Payload):
    return data.amount
"""
API = """from fastapi import APIRouter
from app.modules.sample.service import render as value
from app.modules.sample.schema import Payload
router = APIRouter()
@router.post('/amount')
async def submit(data: Payload):
    return value(data)
"""


@pytest.fixture
def branch(tmp_path, monkeypatch):
    monkeypatch.setattr(dev_hot, "_sources", {})
    monkeypatch.setattr(dev_modules, "_mounts", [])
    package = ModuleType("app.modules.sample")
    monkeypatch.setitem(sys.modules, package.__name__, package)
    paths = {}
    for label, source in [("schema", SCHEMA), ("service", SERVICE), ("api", API)]:
        path = paths[label] = tmp_path / f"{label}.py"
        path.write_text(source)
        name = f"{package.__name__}.{label}"
        module = ModuleType(name)
        module.__file__ = str(path)
        module.__package__ = package.__name__
        monkeypatch.setitem(sys.modules, name, module)
        setattr(package, label, module)
        dev_hot.SourceLoader(name, str(path)).exec_module(module)

    def guard(allowed: bool = False):
        if not allowed:
            raise HTTPException(403, "blocked")

    app = FastAPI()
    root = APIRouter()
    with dev_modules.track_mounts():
        root.include_router(
            package.api.router, prefix="/sample", dependencies=[Depends(guard)]
        )
        app.include_router(root, prefix="/v1")
    return app, package, paths


@pytest.mark.asyncio
async def test_rebuild_only_affected_routes_and_importers(branch):
    app, package, paths = branch
    old = app.routes[0]
    assert "/v1/sample/amount" in app.openapi()["paths"]
    paths["schema"].write_text(SCHEMA.replace("amount: int", "count: int"))
    paths["service"].write_text(
        "from math import ceil\n"
        + SERVICE.replace("data: Payload", "data: Payload, scale=3").replace(
            "data.amount", "ceil(data.count * scale)"
        )
    )
    paths["api"].write_text(API.replace("/amount", "/count"))
    assert await dev_modules.update(app, {str(p) for p in paths.values()})
    assert app.routes[0] is old
    assert package.api.value is package.service.render
    assert package.service.Payload is package.schema.Payload
    assert set(app.openapi()["paths"]) == {"/v1/sample/count"}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as c:
        url = "/v1/sample/count"
        assert (await c.post("/v1/sample/amount")).status_code == 404
        assert (await c.post(url, json={"count": 1})).status_code == 403
        assert (
            await c.post(url + "?allowed=true", json={"amount": 1})
        ).status_code == 422
        result = await c.post(url + "?allowed=true", json={"count": 2})
        assert result.status_code == 200 and result.json() == 6
        paths["schema"].write_text(SCHEMA.replace("amount: int", "count: int = 4"))
        assert await dev_modules.update(app, {str(paths["schema"])})
        assert package.service.render.__annotations__["data"] is package.schema.Payload
        assert (await c.post(url + "?allowed=true", json={})).json() == 12
        paths["api"].write_text(
            API + "\n@router.get('/next')\ndef next_item(): return 1\n"
        )
        assert await dev_modules.update(app, {str(paths["api"])})
        assert (await c.get("/v1/sample/next")).status_code == 403
        assert (await c.get("/v1/sample/next?allowed=true")).json() == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        "from app.modules.sample.schema import Missing",
        "class Table:\n    __tablename__ = 'unsafe'",
        "router.add_event_handler('startup', submit)",
        "raise RuntimeError()",
    ],
)
async def test_unsupported_graph_is_not_published(branch, bad):
    app, package, paths = branch
    routes, service, schema = app.routes, package.service, app.openapi()
    paths["api"].write_text(API + "\n" + bad)
    paths["service"].write_text(
        SERVICE.replace("data: Payload", "data: Payload, option=None")
    )
    assert not await dev_modules.update(app, {str(paths["service"]), str(paths["api"])})
    assert package.service is service and app.routes is routes
    assert app.openapi() is schema
    assert package.api.value is service.render


@pytest.mark.asyncio
async def test_detached_router_cannot_mutate_an_imported_router(branch):
    app, package, paths = branch
    original = package.api.router
    paths["service"].write_text(
        SERVICE + "\nfrom app.modules.sample.api import router\n"
        "@router.get('/leak')\ndef extra(): return 0\n"
    )
    assert not await dev_modules.update(app, {str(paths["service"])})
    assert len(original.routes) == 1


@pytest.mark.asyncio
async def test_module_alias_cannot_be_silently_left_stale(branch, monkeypatch):
    app, package, paths = branch
    monkeypatch.setattr(package.api, "other", package.service, raising=False)
    paths["service"].write_text(
        SERVICE.replace("data: Payload", "data: Payload, scale=1")
    )
    assert not await dev_modules.update(app, {str(paths["service"])})
    assert package.api.other is package.service


@pytest.mark.asyncio
async def test_external_consumer_requires_process_fallback(branch, monkeypatch):
    app, package, paths = branch
    consumer = ModuleType("app.shared.example")
    consumer.callback = package.service.render
    monkeypatch.setitem(sys.modules, consumer.__name__, consumer)
    paths["service"].write_text(
        SERVICE.replace("data: Payload", "data: Payload, scale=1")
    )
    assert not await dev_modules.update(app, {str(paths["service"])})
    assert consumer.callback is package.service.render


@pytest.mark.asyncio
async def test_cached_router_code_rebinds_new_service_and_dependency(branch):
    app, package, paths = branch
    paths["api"].write_text(
        API.replace("import APIRouter", "import APIRouter, Depends")
        .replace("submit(data: Payload)", "submit(result=Depends(value))")
        .replace("return value(data)", "return result")
    )
    assert await dev_modules.update(app, {str(paths["api"])})
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        for scale in (2, 5, 2):
            paths["service"].write_text(
                SERVICE.replace("data: Payload", f"data: Payload, scale: int = {scale}")
                .replace("data.amount", "data.amount * scale")
            )
            assert await dev_modules.update(app, {str(paths["service"])})
            assert package.api.value is package.service.render
            url = "/v1/sample/amount?allowed=true"
            result = await client.post(url, json={"amount": 3})
            assert result.status_code == 200 and result.json() == 3 * scale
            invalid = await client.post(url + "&scale=no", json={"amount": 3})
            assert invalid.status_code == 422


@pytest.mark.asyncio
async def test_repeated_structure_changes_refresh_relative_imports_and_models(branch):
    app, package, paths = branch
    paths["service"].write_text(
        SERVICE.replace("app.modules.sample.schema", ". schema").replace(
            "return data.amount", "return data"
        )
    )
    assert await dev_modules.update(app, {str(paths["service"])})
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        for index in range(4):
            field = f"amount{index}"
            paths["schema"].write_text(SCHEMA.replace("amount", field))
            paths["api"].write_text(
                API.replace("'/amount'", f"'/v{index}', response_model=Payload")
            )
            assert await dev_hot.update_batch(
                {str(paths["schema"]), str(paths["api"])}, application=app
            )
            annotation = package.service.render.__annotations__["data"]
            assert annotation is package.schema.Payload
            assert package.api.value is package.service.render
            url = f"/v1/sample/v{index}"
            assert set(app.openapi()["paths"]) == {url}
            assert (await client.post(url, json={field: 3})).status_code == 403
            url += "?allowed=true"
            assert (await client.post(url, json={"amount": 3})).status_code == 422
            result = await client.post(url, json={field: 3})
            assert result.status_code == 200 and result.json() == {field: 3}


@pytest.mark.asyncio
async def test_control_channel_rebuilds_and_keeps_sibling_route(
    branch, tmp_path, monkeypatch
):
    import socket
    from pathlib import Path

    import uvicorn

    from app.core import dev_reload

    app, _, paths = branch

    @app.get("/sibling")
    def sibling():
        return "same"

    untouched = app.routes[-1]
    server = dev_reload._DevelopmentServer(uvicorn.Config(app), app, tmp_path)
    paths["api"].write_text(API.replace("/amount", "/edited"))
    read = Path.read_bytes
    reads = []

    def counted(path):
        if path == paths["api"]:
            reads.append(path)
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", counted)
    parent, child = socket.socketpair()
    with parent, child:
        parent.setblocking(False)
        child.setblocking(False)
        server.handover_channel = child
        parent.send(bytes(paths["api"]))
        await server._receive_update(child)
        assert parent.recv(1) == dev_reload._UPDATED
    assert set(app.openapi()["paths"]) == {"/v1/sample/edited", "/sibling"}
    assert app.routes[-1] is untouched
    assert len(reads) == 2  # One shared input, one final concurrency check.


@pytest.mark.asyncio
async def test_new_package_alias_cannot_import_old_module_during_batch(branch):
    app, package, paths = branch
    previous = package.service
    paths["api"].write_text("from app.modules.sample import service\n" + API)
    paths["service"].write_text(SERVICE.replace("data: Payload", "data: Payload, n=1"))
    assert not await dev_modules.update(app, {str(paths["api"]), str(paths["service"])})
    assert package.service is previous
