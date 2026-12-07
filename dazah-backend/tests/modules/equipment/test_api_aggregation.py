"""设备模块 API 聚合入口：路由挂载完整性。"""

from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.modules.equipment.api import router


def test_equipment_api_aggregation_exposes_key_routes() -> None:
    paths = {route.path for route in router.routes}
    # 车间注册表（本批新增）
    assert "/workshops" in paths
    assert "/workshops/all" in paths
    # 飞书应用库（本批新增；inspection_feishu 路由挂 /inspection 前缀下）
    assert "/inspection/feishu/apps" in paths
    # 设备核心与维护域
    assert "/equipments" in paths or "" in paths
    assert "/maintenance/work-orders" in paths
    assert "/maintenance/plans" in paths


def test_equipment_keeps_only_audited_list_variants() -> None:
    actual = {
        (method, route.path)
        for route in router.routes if isinstance(route, APIRoute)
        for method in route.methods
    }
    for path in (
        "/spare-parts",
        "/maintenance/plans",
        "/maintenance/work-orders",
    ):
        assert ("GET", path) in actual
        assert ("GET", f"{path}/") not in actual
    assert ("POST", "/maintenance/work-orders") in actual
    assert ("POST", "/maintenance/work-orders/") in actual


async def test_retired_equipment_literals_cannot_redirect_or_match_parameter_routes():
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", follow_redirects=False
    ) as client:
        for path in (
            "/maintenance/plans/",
            "/maintenance/plans/overdue",
            "/maintenance/work-orders/statistics",
            "/maintenance/work-orders/efficiency",
            "/personnel/roles",
            "/spare-parts/",
        ):
            response = await client.get(f"/api/v1/equipment{path}")
            assert response.status_code == 404, path

        retired_write = await client.post("/api/v1/equipment/workshops", json={})
        assert retired_write.status_code == 404
