from dataclasses import dataclass


@dataclass(frozen=True)
class ModuleDefinition:
    code: str
    name: str
    path: str
    db_schema: str
    owner_hint: str
    description: str
    agent_tools_module: str | None = None

    def as_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "name": self.name,
            "path": self.path,
            "db_schema": self.db_schema,
            "owner_hint": self.owner_hint,
            "description": self.description,
            "agent_tools_module": self.agent_tools_module or "",
        }


BUSINESS_MODULES: tuple[ModuleDefinition, ...] = (
    ModuleDefinition(
        code="production",
        name="生产管理",
        path="/production",
        db_schema="production",
        owner_hint="生产技术/车间工艺负责人",
        description="批次、工序、产量、生产过程记录等生产侧数据入口。",
        agent_tools_module="app.modules.production.agent_tools",
    ),
    ModuleDefinition(
        code="equipment",
        name="设备管理",
        path="/equipment",
        db_schema="equipment",
        agent_tools_module="app.modules.equipment.agent_tools",
        owner_hint="设备工程/维修负责人",
        description="设备台账、保养、维修、巡检和备件关联数据入口。",
    ),
    ModuleDefinition(
        code="safety",
        name="安全管理",
        path="/safety",
        db_schema="safety",
        owner_hint="安全管理负责人",
        description="隐患、作业票、风险点、培训和安全检查数据入口。",
        agent_tools_module="app.modules.safety.agent_tools",
    ),
    ModuleDefinition(
        code="environment",
        name="环保管理",
        path="/environment",
        db_schema="environment",
        owner_hint="环保管理负责人",
        description="三废、监测、排放、环保设施运行和台账数据入口。",
    ),
    ModuleDefinition(
        code="energy",
        name="能源管理",
        path="/energy",
        db_schema="energy",
        owner_hint="能源/动力负责人",
        description="水、电、汽、冷量、能耗统计和能源指标数据入口。",
        agent_tools_module="app.modules.energy.agent_tools",
    ),
    ModuleDefinition(
        code="warehouse",
        name="仓储管理",
        path="/warehouse",
        db_schema="warehouse",
        owner_hint="仓储/物流负责人",
        description="原辅料、包材、中间体、成品库存和出入库数据入口。",
        agent_tools_module="app.modules.warehouse.agent_tools",
    ),
    ModuleDefinition(
        code="product",
        name="产品管理",
        path="/product",
        db_schema="product",
        owner_hint="产品/生产管理负责人",
        description="产品基础信息、规格、剂型和飞书产品台账同步入口。",
    ),
    ModuleDefinition(
        code="procurement",
        name="采购管理",
        path="/procurement",
        db_schema="procurement",
        owner_hint="采购负责人",
        description="采购需求、供应商、询价、订单和到货协同数据入口。",
        agent_tools_module="app.modules.procurement.agent_tools",
    ),
    ModuleDefinition(
        code="administration",
        name="行政管理",
        path="/administration",
        db_schema="administration",
        owner_hint="行政负责人",
        description="行政事务、资产、后勤和公共服务事项数据入口。",
        agent_tools_module="app.modules.administration.agent_tools",
    ),
    ModuleDefinition(
        code="hr",
        name="人事管理",
        path="/hr",
        db_schema="hr",
        owner_hint="人事负责人",
        description="人员、岗位、培训、考勤等人事业务数据入口。",
        agent_tools_module="app.modules.hr.agent_tools",
    ),
    ModuleDefinition(
        code="research",
        name="研发管理",
        path="/research",
        db_schema="research",
        agent_tools_module="app.modules.research.agent_tools",
        owner_hint="研发负责人",
        description="研发项目、试验批、处方工艺和研发记录数据入口。",
    ),
    ModuleDefinition(
        code="registration",
        name="注册管理",
        path="/registration",
        db_schema="registration",
        owner_hint="注册事务负责人",
        description="注册资料、申报进度、变更事项和法规跟踪数据入口。",
        agent_tools_module="app.modules.registration.agent_tools",
    ),
    ModuleDefinition(
        code="regulatory_tracker",
        name="法规追踪",
        path="/regulatory_tracker",
        db_schema="regulatory_tracker",
        owner_hint="注册事务负责人",
        description="法规自动监控追踪，包括数据源管理、栏目配置、文档同步和采集任务。",
    ),
    ModuleDefinition(
        code="quality",
        name="质量管理",
        path="/quality",
        db_schema="quality",
        owner_hint="QA/QC 负责人",
        description="偏差、CAPA、检验、放行、变更和质量体系数据入口。",
        agent_tools_module="app.modules.quality.agent_tools",
    ),
    ModuleDefinition(
        code="dossier_writer",
        name="资料撰写",
        path="/registration/dossier-writer",
        db_schema="dossier_writer",
        agent_tools_module="app.modules.dossier_writer.agent_tools",
        owner_hint="注册事务负责人",
        description="申报资料撰写工具，包括模板管理、章节编辑、素材管理和AI辅助填充。",
    ),
)

MODULES_BY_CODE = {module.code: module for module in BUSINESS_MODULES}
BUSINESS_SCHEMAS = tuple(module.db_schema for module in BUSINESS_MODULES)

# Platform-level providers are explicit because they do not belong to a business
# module. Business providers are discovered from BUSINESS_MODULES, so adding a
# module capability requires one registry declaration rather than another Agent
# bootstrap edit.
PLATFORM_AGENT_TOOL_MODULES: tuple[str, ...] = (
    "app.modules.agent.agent_tools",
    "app.modules.agent.analytics",
    "app.platform.identity.agent_tools",
)

AGENT_TOOL_PROVIDER_MODULES: tuple[str, ...] = (
    *PLATFORM_AGENT_TOOL_MODULES,
    *(
        module.agent_tools_module
        for module in BUSINESS_MODULES
        if module.agent_tools_module is not None
    ),
)
