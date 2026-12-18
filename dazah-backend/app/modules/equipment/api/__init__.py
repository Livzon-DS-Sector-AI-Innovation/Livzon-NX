"""设备工作台 API 和退役页面的管理员兼容入口。"""

from fastapi.routing import APIRoute
from starlette.routing import BaseRoute

from app.modules.equipment.api.calibration import (
    router as calibration_router,
)
from app.modules.equipment.api.claim import router as claim_router
from app.modules.equipment.api.config import router as config_router
from app.modules.equipment.api.cost import router as cost_router
from app.modules.equipment.api.downtime import router as downtime_router
from app.modules.equipment.api.equipment import (
    router as equipment_router,
)
from app.modules.equipment.api.failure_codes import (
    router as failure_codes_router,
)
from app.modules.equipment.api.health import router as health_router
from app.modules.equipment.api.images import router as images_router
from app.modules.equipment.api.inspection_feishu import (
    router as inspection_feishu_router,
)
from app.modules.equipment.api.inspection_templates import (
    router as inspection_templates_router,
)
from app.modules.equipment.api.knowledge import router as knowledge_router
from app.modules.equipment.api.maintainers import router as maintainers_router
from app.modules.equipment.api.maintenance_plans import (
    router as maintenance_plans_router,
)
from app.modules.equipment.api.personnel import router as personnel_router
from app.modules.equipment.api.purchase_suggestion import (
    router as purchase_suggestion_router,
)
from app.modules.equipment.api.repair_ledger import router as repair_ledger_router
from app.modules.equipment.api.spare_parts import (
    router as spare_parts_router,
)
from app.modules.equipment.api.sync_overview import router as sync_overview_router
from app.modules.equipment.api.work_orders import (
    router as work_orders_router,
)
from app.modules.equipment.api.workshops import router as workshops_router
from app.platform.identity.equipment_api_contract import (
    EQUIPMENT_API_PREFIX,
    EQUIPMENT_DEPRECATED_ADMIN_ROUTES,
    EQUIPMENT_RETIRED_API_ROUTES,
)
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE

router = create_module_router(MODULES_BY_CODE["equipment"])

# 设备台账路由
router.include_router(equipment_router)

# 备件管理路由
# 备件采购建议路由（方案C）：须先于 spare_parts 注册，
# 否则 GET /spare-parts/purchase-suggestions 会被 /spare-parts/{id} 拦截
router.include_router(
    purchase_suggestion_router,
    prefix="/spare-parts/purchase-suggestions",
)
router.include_router(spare_parts_router, prefix="/spare-parts")

# 维护模块路由
router.include_router(failure_codes_router, prefix="/maintenance/failure-codes")
# 维修成本路由（方案C）：先于 work_orders 注册，避免 /cost-report 被 /{id} 拦截
router.include_router(cost_router, prefix="/maintenance")
router.include_router(work_orders_router, prefix="/maintenance/work-orders")
router.include_router(calibration_router, prefix="/maintenance/calibration")
router.include_router(maintenance_plans_router, prefix="/maintenance/plans")
router.include_router(
    inspection_templates_router,
    prefix="/maintenance/inspection-templates",
)
router.include_router(images_router, prefix="/maintenance/work-orders")
router.include_router(claim_router, prefix="/maintenance/work-orders")
router.include_router(config_router, prefix="/maintenance/config")
router.include_router(maintainers_router, prefix="/maintenance/staff")
router.include_router(personnel_router, prefix="/personnel")
# 巡检模块路由（飞书镜像只读；本地任务式巡检旧轨 HTTP 已下线）
router.include_router(inspection_feishu_router, prefix="/inspection")

# 设备检修台账路由（飞书维修记录镜像只读 + 频次分析 + 同步配置）
router.include_router(repair_ledger_router, prefix="/repair")

# 设备健康档案与维修知识案例路由（方案B）
router.include_router(health_router, prefix="/health")
router.include_router(knowledge_router, prefix="/repair-knowledge")

# 车间注册表路由（工作台车间数据源与历史管理入口）
router.include_router(workshops_router, prefix="/workshops")
router.include_router(sync_overview_router)
router.include_router(downtime_router)

# 在模块挂载前筛选 HTTP 入口，子域业务实现仍可由内部调用方使用。
mounted_routes: list[BaseRoute] = []
for route in router.routes:
    if isinstance(route, APIRoute):
        route_keys = {
            (method, f"{EQUIPMENT_API_PREFIX}{route.path}") for method in route.methods
        }
        if route_keys & EQUIPMENT_RETIRED_API_ROUTES:
            if not route_keys <= EQUIPMENT_RETIRED_API_ROUTES:
                raise RuntimeError(f"设备路由混用了下线和在用方法：{route.path}")
            continue
        if route_keys <= EQUIPMENT_DEPRECATED_ADMIN_ROUTES:
            route.deprecated = True
    mounted_routes.append(route)
router.routes[:] = mounted_routes
