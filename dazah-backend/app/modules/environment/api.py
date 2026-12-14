from app.modules.environment.hazard_api import router as hazard_router
from app.modules.environment.inspection_api import router as inspection_router
from app.modules.environment.monitoring_api import router as monitoring_router
from app.modules.environment.overview_api import router as overview_router
from app.modules.environment.settings_api import router as settings_router
from app.shared.module_api import create_module_router
from app.shared.module_registry import MODULES_BY_CODE

router = create_module_router(MODULES_BY_CODE["environment"])
router.include_router(overview_router)
router.include_router(monitoring_router)
router.include_router(settings_router)
router.include_router(hazard_router)
router.include_router(inspection_router)
