"""Equipment ORM models."""

from app.modules.equipment.models.calibration import (
    CalibrationPlan,
    CalibrationRecord,
)
from app.modules.equipment.models.downtime import DowntimeEvent, DowntimeImpact
from app.modules.equipment.models.equipment import (
    Equipment,
    EquipmentCategory,
    EquipmentCategoryLink,
    Location,
)
from app.modules.equipment.models.equipment_ledger_archive import (
    EquipmentLedgerArchive,
)
from app.modules.equipment.models.failure_code import (
    FailureAction,
    FailureCause,
    FailureSymptom,
)
from app.modules.equipment.models.feishu_app import EquipmentFeishuApp
from app.modules.equipment.models.health import (
    EquipmentHealthSnapshot,
    EquipmentMonthlyReport,
    RepairProfile,
)
from app.modules.equipment.models.inspection import (
    InspectionPhoto,
    InspectionTask,
)
from app.modules.equipment.models.inspection_feishu_config import (
    EquipmentInspectionFeishuConfig,
)
from app.modules.equipment.models.inspection_feishu_mirror import (
    EquipmentInspectionFeishuDevice,
    EquipmentInspectionFeishuRecord,
    EquipmentInspectionFeishuSyncState,
)
from app.modules.equipment.models.inspection_template import (
    InspectionRecord,
    InspectionTemplate,
    InspectionTemplateItem,
)
from app.modules.equipment.models.knowledge import RepairKnowledgeCase
from app.modules.equipment.models.labor_rate import MaintenanceLaborRate
from app.modules.equipment.models.maintenance_config import MaintenanceConfig
from app.modules.equipment.models.maintenance_plan import MaintenancePlan
from app.modules.equipment.models.personnel import (
    EquipmentPersonnel,
    EquipmentPersonnelCategory,
    EquipmentPersonnelRole,
    EquipmentRole,
)
from app.modules.equipment.models.purchase_suggestion import (
    SparePartPurchaseSuggestion,
)
from app.modules.equipment.models.repair_ledger import (
    RepairFeishuConfig,
    RepairRecord,
    RepairSyncState,
)
from app.modules.equipment.models.spare_part import (
    EquipmentSparePart,
    SparePart,
    SparePartStock,
    SparePartTransaction,
)
from app.modules.equipment.models.work_order import WorkOrder
from app.modules.equipment.models.work_order_event import WorkOrderEvent
from app.modules.equipment.models.work_order_image import WorkOrderImage
from app.modules.equipment.models.workshop import EquipmentWorkshop

__all__ = [
    "DowntimeEvent",
    "DowntimeImpact",
    "CalibrationPlan",
    "CalibrationRecord",
    "Equipment",
    "EquipmentCategory",
    "EquipmentCategoryLink",
    "EquipmentFeishuApp",
    "EquipmentHealthSnapshot",
    "EquipmentLedgerArchive",
    "EquipmentMonthlyReport",
    "EquipmentPersonnel",
    "EquipmentPersonnelCategory",
    "EquipmentPersonnelRole",
    "EquipmentRole",
    "EquipmentInspectionFeishuConfig",
    "EquipmentInspectionFeishuDevice",
    "EquipmentInspectionFeishuRecord",
    "EquipmentInspectionFeishuSyncState",
    "FailureAction",
    "FailureCause",
    "FailureSymptom",
    "InspectionPhoto",
    "InspectionRecord",
    "RepairFeishuConfig",
    "RepairRecord",
    "RepairSyncState",
    "InspectionTask",
    "InspectionTemplate",
    "InspectionTemplateItem",
    "Location",
    "MaintenancePlan",
    "EquipmentSparePart",
    "EquipmentWorkshop",
    "RepairKnowledgeCase",
    "RepairProfile",
    "SparePart",
    "SparePartStock",
    "SparePartTransaction",
    "MaintenanceConfig",
    "MaintenanceLaborRate",
    "SparePartPurchaseSuggestion",
    "WorkOrder",
    "WorkOrderEvent",
    "WorkOrderImage",
]
