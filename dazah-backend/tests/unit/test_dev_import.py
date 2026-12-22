import asyncio
import gc
import os
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from fastapi import Depends, FastAPI, Header
from fastapi.dependencies import utils
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core import dev_import, dev_reload


def test_development_baseline_excludes_later_cycles():
    # A separate interpreter keeps the test runner's GC generations intact.
    import subprocess
    import sys

    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import gc
import weakref
from app.core.dev_import import freeze_startup_objects
class Item:
    pass
freeze_startup_objects()
assert gc.get_freeze_count() and gc.isenabled()
item = Item()
item.ref = item
reference = weakref.ref(item)
del item
gc.collect()
assert reference() is None
""",
        ],
        check=True,
    )


def test_code_cache_checks_content_even_when_stat_is_unchanged(tmp_path, monkeypatch):
    path = tmp_path / "example.py"
    path.write_bytes(b"value = 1")
    stamp = path.stat().st_mtime_ns
    loader = dev_import.CachedLoader(
        "app.example", str(path), path.read_bytes(), tmp_path
    )
    compile_code = Mock(wraps=loader.source_to_code)
    monkeypatch.setattr(loader, "source_to_code", compile_code)
    loader.get_code("app.example")
    loader.get_code("app.example")
    compile_code.assert_called_once()
    path.write_bytes(b"value = 2")
    os.utime(path, ns=(stamp, stamp))
    fresh = dev_import.CachedLoader(
        "app.example", str(path), path.read_bytes(), tmp_path
    )
    assert 2 in fresh.get_code("app.example").co_consts


def test_import_scope_is_restored_on_error():
    before = gc.isenabled(), utils.analyze_param, utils.get_typed_signature
    with pytest.raises(SyntaxError), dev_import.route_cache():
        raise SyntaxError
    assert before == (gc.isenabled(), utils.analyze_param, utils.get_typed_signature)


def test_live_route_cache_is_private_to_staging_thread(monkeypatch):
    original = Mock(wraps=utils.get_typed_signature)
    monkeypatch.setattr(utils, "get_typed_signature", original)

    def endpoint(value: int):
        return value

    enabled = gc.isenabled()
    with ThreadPoolExecutor(1) as pool, dev_import.route_cache(live=True):
        assert gc.isenabled() == enabled
        for _ in range(2):
            utils.get_typed_signature(endpoint)
            pool.submit(utils.get_typed_signature, endpoint).result()
    assert original.call_count == 3


def test_dynamic_annotation_is_read_again_when_router_is_included():
    from fastapi import APIRouter

    class Updated(BaseModel):
        required: int

    router = APIRouter()
    app = FastAPI()
    with dev_import.route_cache():

        @router.post("/item")
        def submit(data: dict):
            return data

        submit.__annotations__["data"] = Updated
        app.include_router(router)
    assert TestClient(app).post("/item", json={}).status_code == 422
    assert "Updated" in app.openapi()["components"]["schemas"]


def test_live_response_analysis_is_shared_only_within_one_batch(monkeypatch):
    from fastapi import APIRouter

    class Output(BaseModel):
        amount: int

    create = Mock(wraps=dev_import.create_model_field)
    monkeypatch.setattr(dev_import, "create_model_field", create)
    for count in (1, 2):
        app = FastAPI()
        router = APIRouter()
        with dev_import.route_cache(live=True):

            @router.get("/item", response_model=Output)
            def item():
                return {"amount": "2", "hidden": True}

            app.include_router(router, prefix="/v1")
            app.include_router(router, prefix="/v2")
        assert create.call_count == count
        left, right = app.routes[-2:]
        assert left.response_field.name != right.response_field.name
        assert left.response_field.field_info is not right.response_field.field_info
        assert TestClient(app).get("/v2/item").json() == {"amount": 2}


def test_new_route_signature_model_and_dependencies_are_rebuilt():
    def build(version):
        app = FastAPI()

        class Payload(BaseModel):
            value: int

        def check(scope: str = Header()):
            return scope

        def endpoint(payload: Payload, item: int, role: str = Depends(check)):
            return [payload.value, item, role, version]

        with dev_import.route_cache():
            app.post("/items/{item}")(endpoint)
            app.post("/items")(endpoint)
        return app

    for version in range(2):
        app = build(version)
        client = TestClient(app)
        data = {"value": "3"}
        assert client.post("/items/1", json=data).status_code == 422
        client.headers.update({"scope": "read"})
        assert client.post("/items/1", json=data).json() == [3, 1, "read", version]
        assert client.post("/items?item=2", json=data).json() == [3, 2, "read", version]
        assert client.post("/items/1", json={"value": "x"}).status_code == 422
        assert len(app.openapi()["paths"]) == 2


def test_mount_analysis_is_local_and_preserves_guards_and_path_params(monkeypatch):
    from fastapi import APIRouter, Security
    from fastapi.security import SecurityScopes

    def read(scopes: SecurityScopes, item: int, role: str = Header()):
        return [scopes.scopes, item, role]

    router = APIRouter()

    @router.get("/read")
    def endpoint(result=Security(read, scopes=["read"])):
        return result

    @router.get("/write")
    def write(result=Security(read, scopes=["write"])):
        return result

    original = utils.get_dependant
    builds = []

    def count(**kwargs):
        if kwargs["call"] is read:
            builds.append(kwargs["path"])
        return original(**kwargs)

    monkeypatch.setattr(utils, "get_dependant", count)
    for version in (1, 2):
        app = FastAPI()
        with dev_import.mount_cache():
            for prefix in ("/a", "/b", "/c/{item}"):
                app.include_router(router, prefix=prefix)
        assert utils.get_dependant is count
        assert len(builds) == 4 * version
        left, right = (r.dependant.dependencies[0] for r in app.routes[-6::2][:2])
        assert left is not right and right.path == "/b/read"
        assert left.header_params[0].field_info is not right.header_params[0].field_info
        assert left.own_oauth_scopes is not right.own_oauth_scopes
        client = TestClient(app)
        assert client.get("/a/read?item=2").status_code == 422
        client.headers.update({"role": "staff"})
        assert client.get("/b/read?item=2").json() == [["read"], 2, "staff"]
        assert client.get("/b/write?item=3").json() == [["write"], 3, "staff"]
        assert client.get("/c/4/read").json() == [["read"], 4, "staff"]


def test_mount_cache_does_not_merge_cache_policy_or_override_other_threads():
    from fastapi import APIRouter

    calls = []

    def counter():
        calls.append(1)
        return len(calls)

    router = APIRouter()

    @router.get("/cached")
    def cached(a=Depends(counter), b=Depends(counter)):
        return [a, b]

    @router.get("/fresh")
    def fresh(a=Depends(counter), b=Depends(counter, use_cache=False)):
        return [a, b]

    app = FastAPI()
    with ThreadPoolExecutor(1) as pool, dev_import.mount_cache():
        app.include_router(router, prefix="/a")
        app.include_router(router, prefix="/b")
        other = pool.submit(utils.get_dependant, path="/other", call=fresh).result()
        assert other.path == "/other" and not other.dependencies[1].use_cache
    client = TestClient(app)
    assert client.get("/a/cached").json() == [1, 1]
    assert client.get("/b/fresh").json() == [2, 3]


@pytest.mark.asyncio
async def test_later_save_cancels_obsolete_import(monkeypatch, tmp_path):
    changed = asyncio.Event()
    cancelled = asyncio.Event()

    async def prepare(*args):
        changed.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    monkeypatch.setattr(dev_reload, "_prepare_worker", prepare)
    async with asyncio.timeout(2):
        assert await dev_reload._prepare_latest(changed, tmp_path, None) is None
    assert cancelled.is_set()
