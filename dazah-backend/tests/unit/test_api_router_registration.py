from fastapi.routing import APIRoute

from app.api.router import api_router
from app.api.v1.api import api_router as legacy_router
from app.core.config import get_settings
from app.main import app


def test_direct_mount_preserves_route_order_handlers_and_module_guards() -> None:
    prefix = get_settings().API_V1_PREFIX
    assert api_router is legacy_router
    standalone = [r for r in api_router.routes if isinstance(r, APIRoute)]
    mounted = [
        r
        for r in app.routes
        if isinstance(r, APIRoute) and r.path.startswith(prefix + "/")
    ]
    assert standalone
    for original, live in zip(standalone, mounted, strict=True):
        assert live.path == prefix + original.path
        assert live.methods == original.methods
        assert live.endpoint is original.endpoint
        assert live.tags == original.tags
        assert live.response_model == original.response_model
        assert live.dependency_overrides_provider is app
        assert [
            getattr(d.call, "_dazah_module_code", d.call)
            for d in live.dependant.dependencies
        ] == [
            getattr(d.call, "_dazah_module_code", d.call)
            for d in original.dependant.dependencies
        ]
