import { registrationCertificateSheets } from "./registration-certificate"
import reviewedPageRouteAliases from "./page-route-aliases.json"
import { registrationDeclarationProgressSheets } from "./registration-declaration-progress"
import { registrationProjectLedgerSheets } from "./registration-project-ledger"
import { warehouseHardwarePages } from "./warehouse-hardware-pages"
import { formatLoginTarget, parseBusinessLoginTarget } from "./login-target"
import { canViewInsights, canViewWorkshopFermentation, INSIGHTS_PAGE_KEY, WORKSHOP_STATINS } from "./production-workbench"
import type { StatinProduct } from "./statin-batches"
import { PRODUCTION_OVERVIEW_SECTIONS } from "./production-overview-sections"

const productLabels = new Map(PRODUCTION_OVERVIEW_SECTIONS.map(item => [item.key, item.label]))

export const syncPages = {
  production: {
    "production:overview": "他汀发酵与氟苯尼考看板",
    "production:batches:workshop-103:ws103-phenylalanine": "苯丙氨酸发酵",
    "production:batches:workshop-201-2": "霉酚酸台账",
    "production:batches:workshop-201-3": "多拉菌素台账",
    "production:batches:workshop-203": "苯丙氨酸台账",
    "production:plan:scheduling": "排产计划",
    "production:plan:sales-plan": "产销计划",
    "production:batches:workshop-101-1": "菌种培养",
    "production:shift-log:shift-log-quality": "中间体质控",
  },
  equipment: {
    "equipment:inspection": "设备巡检",
    "equipment:maintenance": "设备检修",
  },
} as const

export interface SubMenuItem {
  key: string
  label: string
  path: string
  activePaths?: string[]       // 同一工作区的兼容操作路径，仅用于导航高亮
  children?: SubMenuItem[]   // 嵌套子菜单 → Ant Design SubMenu
  dashboard?: boolean         // 当前菜单路径直接打开仪表盘
  disabled?: boolean         // 灰显占位，功能未开发
  placement?: "bottom"       // 置底显示，例如模块设置入口
  adminOnly?: boolean         // 仅系统管理员可见
  permission?: string         // 细粒度权限（仍由后端负责最终鉴权）
  feishuPageKey?: string      // 可绑定飞书只读数据表的稳定页面标识
  /** 聚合入口：所列页面 key 任一有 access 授权即显示（如设备统一工作台） */
  anyOfPageKeys?: readonly string[]
  /** 切换到本入口时沿用当前地址里的这些查询参数（如设备工作台各功能入口沿用 ?workshop=） */
  carryQuery?: readonly string[]
  /** localStorage key 读取激活产品集合，用于动态菜单标签 */
  labelStorageKey?: string
  /** 产品 key → 显示名 映射，配合 labelStorageKey 使用 */
  labelProducts?: { key: string; name: string }[]
  statinProduct?: StatinProduct
}

export interface ModuleMenu {
  key: string
  moduleCode: string
  label: string
  icon: string
  path: string
  children: SubMenuItem[]
}

/** Permission screens use the same Chinese module labels as navigation. */
export function getPermissionModuleName(moduleCode: string): string {
  return moduleMenus.find((module) => module.moduleCode === moduleCode || module.key === moduleCode)?.label
    || ({ system: "系统管理", identity: "用户与权限管理", product: "产品管理",
      environment: "环保管理", regulatory_tracker: "法规追踪", dossier_writer: "申报资料撰写",
    } as Record<string, string>)[moduleCode]
    || "未命名模块"
}

/** 设备统一工作台聚合的功能模块授权 key（无 ?module= 进入时的深链校验用） */
const EQUIPMENT_CONSOLE_MODULE_KEYS = [
  "equipment:summary",
  "equipment:assets",
  "equipment:maintenance",
  "equipment:inspection",
] as const

export const moduleMenus: ModuleMenu[] = [
  {
    key: "production",
    moduleCode: "production",
    label: "生产管理",
    icon: "factory",
    path: "/production",
    children: [
      {
        key: "overview",
        label: "生产管理概览",
        path: "/production",
      },
      { key: "insights", label: "智能分析", path: "/production/insights" },
      {
        key: "batches",
        label: "车间管理",
        path: "",
        children: [
          { key: "workshop-101-1", label: "101一车间（菌种）", path: "/production/batches/workshop/101-1" },
          { key: "workshop-101-2", label: "101二车间（开发中）", path: "/production/batches/workshop/101-2" },
          { key: "workshop-102-1", label: "102一车间（开发中）", path: "/production/batches/workshop/102-1" },
          { key: "workshop-102-2", label: "102二车间", path: "/production/batches/workshop/102-2" },
          {
            key: "workshop-103",
            label: "103车间（开发中）",
            path: "",
            children: [
              { key: "ws103-phenylalanine", label: "苯丙氨酸", path: "/production/batches/workshop/103/phenylalanine" },
              {
                key: "ws103-lovastatin",
                label: "洛伐他汀/美伐他汀",
                path: "/production/batches/workshop/103/lovastatin",
                activePaths: ["/production/batches/data/lovastatin"],
                statinProduct: "LV",
              },
              {
                key: "ws103-mevastatin",
                label: "美伐他汀",
                path: "/production/batches/workshop/103/lovastatin?product=MV",
                activePaths: ["/production/batches/data/mevastatin"],
                anyOfPageKeys: [WORKSHOP_STATINS],
                statinProduct: "MV",
              },
            ],
          },
          { key: "workshop-201-1", label: "201一车间", path: "/production/batches/workshop/201-1" },
          { key: "workshop-201-2", label: "201二车间（MC）", path: "/production/batches/workshop/201-2" },
          { key: "workshop-201-3", label: "201二车间（DR）", path: "/production/batches/workshop/201-3" },
          { key: "workshop-202", label: "202车间（开发中）", path: "/production/batches/workshop/202" },
          { key: "workshop-203", label: "203车间（开发中）", path: "/production/batches/workshop/203" },
          { key: "workshop-203-3", label: "203三车间", path: "/production/batches/workshop/203-3" },
        ],
      },
      {
        key: "plan",
        label: "生产计划",
        path: "",
        children: [
          { key: "sales-plan", label: "产销计划", path: "/production/plan" },
          { key: "scheduling", label: "排产计划", path: "/production/scheduling" },
          { key: "auto-scheduling", label: "自动排产", path: "/production/auto-scheduling" },
        ],
      },
      {
        key: "anomalies",
        label: "历史记录",
        path: "/production/anomalies",
      },
      {
        key: "daily-report",
        label: "生产日报",
        path: "/production/daily-report",
        anyOfPageKeys: ["production:anomalies"],
      },
      {
        key: "shift-log",
        label: "生产日志（开发中）",
        path: "",
        children: [
          { key: "shift-log-deviation", label: "非密事件与运行偏差", path: "/production/shift-log/deviation" },
          { key: "shift-log-quality", label: "中间体质控数据台账", path: "/production/shift-log/quality" },
          { key: "shift-log-summary", label: "班次运行摘要", path: "/production/shift-log/summary" },
          { key: "shift-log-handover", label: "班组交接确认", path: "/production/shift-log/handover" },
        ],
      },
      { key: "label-verification", label: "标签复核（开发中）", path: "/production/label-verification" },
      { key: "pressure", label: "压差统计（开发中）", path: "/production/pressure" },
      {
        key: "feishu-sync",
        label: "飞书同步管理",
        path: "/production/feishu-sync",
        anyOfPageKeys: Object.keys(syncPages.production),
      },
    ],
  },
  {
    key: "equipment",
    moduleCode: "equipment",
    label: "设备管理",
    icon: "cog",
    path: "/equipment",
    // 统一工作台：车间块 + 功能模块（/equipment?workshop=&module=），左侧菜单
    // 每个功能模块各占一项；模块授权 key（equipment:inspection 等）仍是权限实体，
    // 模块入口按任一模块授权显示；旧 /equipment/<功能>[/<车间>] 路径重定向到统一工作台
    children: [
      // 顺序与 lib/equipment-page-permissions 的 EQUIPMENT_MODULES 一致；
      // 切换功能入口时沿用当前车间（carryQuery）
      {
        key: "summary",
        label: "检修汇总",
        path: "/equipment?module=summary",
      },
      {
        key: "inspection",
        label: "设备巡检",
        path: "/equipment?module=inspection",
        carryQuery: ["workshop"],
      },
      {
        key: "maintenance",
        label: "设备检修",
        path: "/equipment?module=maintenance",
        carryQuery: ["workshop"],
      },
      {
        key: "assets",
        label: "设备台账",
        path: "/equipment?module=assets",
        carryQuery: ["workshop"],
      },
      {
        key: "feishu-sync",
        label: "飞书同步管理",
        path: "/equipment/feishu-sync",
        anyOfPageKeys: Object.keys(syncPages.equipment),
      },
    ],
  },
  {
    key: "energy",
    moduleCode: "energy",
    label: "能源管理",
    icon: "bolt",
    path: "/energy",
    children: [
      { key: "ledger-overview", label: "能源仪表盘", path: "/energy", feishuPageKey: "" },
      { key: "reports", label: "能源报表", path: "/energy/reports", feishuPageKey: "" },
      { key: "settings", label: "配置管理", path: "/energy/settings", placement: "bottom", feishuPageKey: "" },
    ],
  },
  {
    key: "environment",
    moduleCode: "environment",
    label: "环保管理",
    icon: "beaker",
    path: "/environment",
    children: [
      { key: "home", label: "环保管理首页", path: "/environment" },
      { key: "monitoring", label: "污染源自动监控", path: "/environment/monitoring" },
      { key: "hazards", label: "环保隐患", path: "/environment/hazards" },
      { key: "inspections", label: "设施巡查", path: "/environment/inspections" },
      { key: "settings", label: "环保设置", path: "/environment/settings", placement: "bottom" },
    ],
  },

  // ═══════════════════════════════════════════════════════
  // 安全管理模块 — 按化工安全生产管理体系分级
  // ═══════════════════════════════════════════════════════
  {
    key: "safety",
    moduleCode: "safety",
    label: "安全管理",
    icon: "shield",
    path: "/safety",
    children: [
      // ── 安全总览（首页驾驶舱） ──
      { key: "overview", label: "安全总览", path: "/safety" },
      // ── 安全承诺（应急〔2018〕74号 承诺公告制度） ──
      { key: "safety-commitment", label: "安全承诺", path: "/safety/safety-commitment" },
      // ── 作业安全 ──
      {
        key: "ops-safety",
        label: "作业安全",
        path: "",
        children: [
          { key: "special-ops-mgmt", label: "特殊作业管理", path: "/safety/special-ops" },
          { key: "work-permits", label: "作业票台账", path: "/safety/work-permits" },
          { key: "work-certificates", label: "特种作业证件", path: "/safety/work-certificates" },
          { key: "guardian-roster", label: "监护人名单", path: "/safety/guardian-roster" },
          { key: "daily-risk-report", label: "关键风险作业报备", path: "/safety/risk-reporting" },
          { key: "special-danger-work", label: "次日特殊危险作业审批", path: "/safety/special-danger-work" },
          { key: "risk-work-registration", label: "关键风险作业报备表", path: "/safety/risk-work-registration" },
          { key: "feeding-inspection", label: "投料巡查表", path: "/safety/feeding-inspection" },
          { key: "hazchem-unloading-inspection", label: "危险化学品卸车巡查表", path: "/safety/hazchem-unloading-inspection" },
          { key: "centrifuge-discharge-inspection", label: "离心出料风险巡查表", path: "/safety/centrifuge-discharge-inspection" },
        ],
      },
      // ── 风险与隐患 ──
      {
        key: "risk-hazard",
        label: "风险与隐患",
        path: "",
        children: [
          {
            key: "risk-grading",
            label: "风险分级管控",
            path: "",
            children: [
              { key: "hazard-identification", label: "危险源辨识工作流", path: "/safety/hazard-identification" },
              { key: "hazard-ledger", label: "危险源辨识台账", path: "/safety/hazard-identification/ledger" },
            ],
          },
          {
            key: "hazard-inspection",
            label: "隐患排查治理",
            path: "",
            children: [
              { key: "hazard-inspection-ledger", label: "隐患随手拍", path: "/safety/hazard-ledger" },
              { key: "hazard-duty", label: "24小时值班隐患", path: "/safety/hazard-duty" },
              { key: "hazard-quick-report", label: "隐患台账", path: "/safety/hazard-quick-report" },
              { key: "hazard-reporting", label: "隐患台账上报", path: "/safety/hazard-reporting" },
            ],
          },
          {
            key: "regulation",
            label: "安全操规管理",
            path: "",
            children: [
              { key: "regulation-list", label: "安全操规台账", path: "/safety/regulation" },
              { key: "regulation-generator", label: "标准化生成", path: "/safety/regulation/generator" },
            ],
          },
          {
            key: "ehs-change",
            label: "EHS变更管理",
            path: "",
            children: [
              { key: "ehs-change-review", label: "EHS变更审批", path: "/safety/ehs-change" },
              { key: "ehs-change-acceptance", label: "变更验收审批", path: "/safety/ehs-change/acceptance" },
            ],
          },
        ],
      },
      // ── 应急与事故 ──
      {
        key: "emergency-accident",
        label: "应急与事故",
        path: "",
        children: [
          { key: "accident-ledger", label: "事故台账", path: "/safety/accident" },
          { key: "emergency-card", label: "应急处置卡", path: "/safety/emergency-card" },
          { key: "fire-equipment-inspection", label: "灭火器及消防栓点检", path: "/safety/fire-inspection" },
          { key: "emergency-mgmt", label: "应急管理", path: "/safety/emergency-mgmt" },
        ],
      },
      // ── 体系治理 ──
      {
        key: "governance",
        label: "体系治理",
        path: "",
        children: [
          { key: "target-performance", label: "目标责任与绩效", path: "/safety/target-performance" },
        ],
      },
      // ── 现场管理 ──
      {
        key: "site-mgmt",
        label: "现场管理",
        path: "",
        children: [
          { key: "safety-facilities", label: "安全设施台账", path: "/safety/facilities" },
          { key: "hazchem-msds", label: "危化品与MSDS管理", path: "/safety/hazchem" },
        ],
      },
      // ── 安全培训与检查 ──
      {
        key: "training-check",
        label: "安全培训与检查",
        path: "",
        children: [
          { key: "safety-check", label: "安全检查", path: "/safety/check" },
          { key: "safety-training", label: "安全培训", path: "/safety/training" },
          { key: "contractor", label: "相关方管理", path: "/safety/contractor" },
        ],
      },
      // ── 职业健康 ──
      {
        key: "occupational-health-group",
        label: "职业健康",
        path: "",
        children: [
          { key: "oh-monitor", label: "职业危害因素监测", path: "/safety/occupational-health" },
        ],
      },
      // ── 法规与安全信息 ──
      {
        key: "regulation-info",
        label: "法规与安全信息",
        path: "",
        children: [
          { key: "knowledge-base", label: "安全知识库", path: "/safety/knowledge-base" },
        ],
      },
      // ── 系统配置 ──
      {
        key: "system-config",
        label: "系统配置",
        path: "",
        children: [
          { key: "ai-workflow", label: "AI工作流配置", path: "/safety/ai-workflow-config" },
          { key: "scheduled-tasks", label: "定时任务", path: "/safety/scheduled-tasks" },
          { key: "safety-feishu-settings", label: "飞书设置", path: "/safety/settings/feishu" },
        ],
      },
    ],
  },

  {
    key: "rd",
    moduleCode: "research",
    label: "研发管理",
    icon: "beaker",
    path: "/rd",
    children: [
      { key: "project-initiation", label: "立项（开发中）", path: "/rd/project-initiation", disabled: true },
      { key: "route-development", label: "打通路线", path: "/rd/route-development" },
      { key: "process-optimization", label: "工艺优化", path: "/rd/process-optimization" },
      { key: "pilot-workflow", label: "中试研究", path: "/rd/pilot-workflow" },
      { key: "process-validation", label: "工艺验证（开发中）", path: "/rd/process-validation", disabled: true },
      { key: "registration-filing", label: "申报资料（开发中）", path: "/rd/registration-filing", disabled: true },
      { key: "projects", label: "研发项目", path: "/rd/projects" },
      { key: "experiments", label: "实验记录（开发中）", path: "/rd/experiments", disabled: true },
      { key: "reports", label: "研发报告（开发中）", path: "/rd/reports", disabled: true },
      { key: "ich-analysis", label: "ICH Q3C/Q3D 杂质识别", path: "/rd/ich-analysis" },
    ],
  },
  {
    key: "registration",
    moduleCode: "registration",
    label: "注册管理",
    icon: "document",
    path: "/registration",
    children: [
      {
        key: "project",
        label: "申报项目",
        path: "/registration/project",
        dashboard: true,
        children: [
          {
            key: "project-ledger",
            label: "申报台账",
            path: "/registration/project-ledger",
            children: registrationProjectLedgerSheets.map((item) => ({
              key: item.key,
              label: item.name,
              path: item.path,
            })),
          },
          {
            key: "declaration-progress",
            label: "申报进度",
            path: "/registration/declaration-progress",
            children: registrationDeclarationProgressSheets.map((item) => ({
              key: item.key,
              label: item.name,
              path: item.path,
            })),
          },
        ],
      },
      { key: "authorization-letter", label: "授权书管理", path: "/registration/authorization-letter" },
      {
        key: "certificate-management",
        label: "证书管理",
        path: "/registration/certificate-management",
        dashboard: true,
        children: registrationCertificateSheets.map((item) => ({
          key: item.key,
          label: item.name,
          path: item.path,
        })),
      },
      { key: "regulation", label: "法规跟踪", path: "/registration/regulation" },
      {
        key: "fees",
        label: "注册费用",
        path: "/registration/fees",
        dashboard: true,
        children: [
          { key: "fee-ledger", label: "费用台账", path: "/registration/fees/ledger" },
          { key: "inspection-contacts", label: "外检联系", path: "/registration/fees/contacts" },
        ],
      },
      { key: "knowledge", label: "注册知识库", path: "/registration/knowledge" },
      { key: "dossier-writer", label: "申报资料撰写", path: "/registration/dossier-writer" },
      { key: "registration-settings", label: "注册设置", path: "/registration/settings" },
    ],
  },
  {
    key: "quality",
    moduleCode: "quality",
    label: "质量管理",
    icon: "check-circle",
    path: "/quality",
    children: [
      { key: "documents", label: "文件管理", path: "/quality/documents" },
      {
        key: "deviations",
        label: "偏差管理",
        path: "/quality/deviations",
        dashboard: true,
        children: [
          { key: "deviation-records", label: "报告记录", path: "/quality/deviations/records" },
          { key: "deviation-investigations", label: "调查推送", path: "/quality/deviations/investigations" },
          { key: "deviation-ledger", label: "偏差台账", path: "/quality/deviations/ledger" },
          { key: "deviation-history", label: "历史偏差", path: "/quality/deviations/history" },
          { key: "deviation-workbench", label: "偏差工作台", path: "/quality/deviations/workbench" },
        ],
      },
      {
        key: "capas",
        label: "CAPA管理",
        path: "/quality/capas",
        dashboard: true,
        children: [
          { key: "capa-ledger", label: "CAPA台账", path: "/quality/capas/ledger" },
          { key: "capa-plans", label: "计划跟踪", path: "/quality/capas/plans" },
        ],
      },
      {
        key: "complaints",
        label: "投诉管理",
        path: "/quality/complaints",
        children: [
          { key: "complaint-ledger", label: "投诉台账", path: "/quality/complaints/ledger" },
        ],
      },
      {
        key: "inspection",
        label: "质量检验",
        path: "/quality/inspection",
        children: [
          {
            key: "inspection-items",
            label: "物品管理",
            path: "/quality/inspection/items",
            children: [
              { key: "inspection-items-inventory", label: "库存台账", path: "/quality/inspection/items/inventory" },
              { key: "inspection-items-inbound", label: "入库记录", path: "/quality/inspection/items/inbound" },
              { key: "inspection-items-outbound", label: "出库记录", path: "/quality/inspection/items/outbound" },
            ],
          },
          {
            key: "inspection-instruments",
            label: "仪器管理",
            path: "/quality/inspection/instruments",
            children: [
              { key: "inspection-instruments-equipment", label: "仪器台账", path: "/quality/inspection/instruments/equipment" },
              { key: "inspection-instruments-maintenance", label: "维护保养记录", path: "/quality/inspection/instruments/maintenance" },
              { key: "inspection-instruments-repair", label: "维修记录", path: "/quality/inspection/instruments/repair" },
              { key: "inspection-instruments-contracts", label: "维保合同", path: "/quality/inspection/instruments/contracts" },
              { key: "inspection-instruments-plans", label: "维保周期表", path: "/quality/inspection/instruments/plans" },
              { key: "inspection-instruments-calibration", label: "内校汇总", path: "/quality/inspection/instruments/calibration" },
              { key: "inspection-instruments-cal-plan", label: "内部校验计划", path: "/quality/inspection/instruments/cal-plan" },
              { key: "inspection-instruments-cal-external", label: "外部校准检定", path: "/quality/inspection/instruments/cal-external" },
            ],
          },
          {
            key: "inspection-finished",
            label: "成品检验",
            path: "/quality/inspection/finished",
            children: [
              { key: "inspection-finished-mpa", label: "霉酚酸", path: "/quality/inspection/finished/mpa" },
              { key: "inspection-finished-mvt", label: "美伐他汀", path: "/quality/inspection/finished/mvt" },
              { key: "inspection-finished-lft", label: "洛伐他汀", path: "/quality/inspection/finished/lft" },
              { key: "inspection-finished-dls", label: "多拉菌素", path: "/quality/inspection/finished/dls" },
              { key: "inspection-finished-lkms", label: "林可霉素", path: "/quality/inspection/finished/lkms" },
              { key: "inspection-finished-bbas", label: "L-苯丙氨酸", path: "/quality/inspection/finished/bbas" },
              { key: "inspection-finished-formulations", label: "预混剂", path: "/quality/inspection/finished/formulations" },
              { key: "inspection-finished-tryptophan", label: "色氨酸", path: "/quality/inspection/finished/tryptophan" },
              { key: "inspection-finished-water", label: "纯化水", path: "/quality/inspection/finished/water" },
              { key: "inspection-finished-pf", label: "PF", path: "/quality/inspection/finished/pf" },
            ],
          },
          {
            key: "inspection-solid",
            label: "固体物料检验",
            path: "/quality/inspection/solid",
          },
          {
            key: "inspection-liquid",
            label: "液体物料检验",
            path: "/quality/inspection/liquid",
          },
        ],
      },
      {
        key: "oos-oot",
        label: "OOS/OOT管理",
        path: "/quality/oos-oot",
        children: [
          { key: "oos-oot-report-records", label: "报告记录", path: "/quality/oos-oot/report-records" },
          { key: "oos-oot-investigation-push", label: "调查推送", path: "/quality/oos-oot/investigation-push" },
          { key: "oos-ledger", label: "OOS台账", path: "/quality/oos-oot/oos-ledger" },
          { key: "oot-ledger", label: "OOT台账", path: "/quality/oos-oot/oot-ledger" },
          { key: "oot-limits", label: "各产品OOT限度", path: "/quality/oos-oot/oot-limits" },
          { key: "product-departments", label: "产品涉及部门", path: "/quality/oos-oot/product-departments" },
        ],
      },
      {
        key: "product-quality",
        label: "产品质量",
        path: "/quality/product-quality",
        children: [
          { key: "product-quality-mfn", label: "霉酚酸", path: "/quality/product-quality/mfn" },
          { key: "product-quality-dljs", label: "多拉菌素", path: "/quality/product-quality/dljs" },
          { key: "product-quality-lftt", label: "洛伐他汀", path: "/quality/product-quality/lftt" },
          { key: "product-quality-mftt", label: "美伐他汀", path: "/quality/product-quality/mftt" },
          { key: "product-quality-yslkms", label: "盐酸林可霉素", path: "/quality/product-quality/yslkms" },
          { key: "product-quality-bbas", label: "L-苯丙氨酸", path: "/quality/product-quality/bbas" },
          { key: "product-quality-sas", label: "L-色氨酸", path: "/quality/product-quality/sas" },
        ],
      },
      {
        key: "anomaly-report",
        label: "成品异常报告",
        path: "/quality/anomaly-report",
        dashboard: true,
        children: [
          { key: "anomaly-report-ledger", label: "异常台账", path: "/quality/anomaly-report/ledger" },
        ],
      },
      {
        key: "return-recalls",
        label: "退货召回",
        path: "/quality/return-recalls",
        children: [
          { key: "return-application", label: "退货申请", path: "/quality/return-recalls/return-application" },
          { key: "return-ledger", label: "退货台账", path: "/quality/return-recalls/return-ledger" },
        ],
      },
      {
        key: "suppliers",
        label: "供应商管理",
        path: "/quality/suppliers",
        dashboard: true,
        children: [
          { key: "supplier-qualification", label: "供应商资质台账", path: "/quality/suppliers/qualification" },
        ],
      },
      {
        key: "change",
        label: "变更控制",
        path: "/quality/change",
        dashboard: true,
        children: [
          { key: "change-ledger", label: "技术变更台账", path: "/quality/change/ledger" },
          { key: "file-change-ledger", label: "文件变更台账", path: "/quality/file-change/ledger" },
          { key: "change-action-plans", label: "变更计划", path: "/quality/change/action-plans" },
        ],
      },
      {
        key: "validation",
        label: "验证与确认",
        path: "/quality/validation",
        dashboard: true,
        children: [
          { key: "validation-plans", label: "验证主计划", path: "/quality/validation/plans" },
          { key: "equipment-qualification", label: "设备确认", path: "/quality/validation/equipment-qualification" },
          { key: "process-validation", label: "工艺验证", path: "/quality/validation/process-validation" },
          { key: "cleaning-validation", label: "清洁验证", path: "/quality/validation/cleaning-validation" },
          { key: "other-validations", label: "其他验证", path: "/quality/validation/other-validations" },
          { key: "qc-validation", label: "QC验证", path: "/quality/validation/qc-validation" },
          { key: "validation-ai-review", label: "验证AI审核", path: "/quality/validation/ai-review" },
        ],
      },
      { key: "quality-settings", label: "质量设置", path: "/quality/settings" },
    ],
  },
  {
    key: "admin",
    moduleCode: "administration",
    label: "行政管理",
    icon: "building",
    path: "/admin",
    children: [
      {
        key: "tobacco-gift",
        label: "烟酒礼品管理",
        path: "/admin/tobacco-gift",
        dashboard: true,
        feishuPageKey: "",
        children: [
          { key: "dashboard", label: "仪表台", path: "/admin/tobacco-gift", feishuPageKey: "" },
          {
            key: "items",
            label: "物品清单",
            path: "/admin/tobacco-gift/items",
            feishuPageKey: "admin:tobacco-gift:items",
          },
          {
            key: "records",
            label: "领用记录",
            path: "/admin/tobacco-gift/records",
            feishuPageKey: "admin:tobacco-gift:records",
          },
        ],
      },
      {
        key: "seals",
        label: "印章管理",
        path: "/admin/seals",
        feishuPageKey: "admin:seals",
      },
      {
        key: "scrap-materials",
        label: "废旧物资",
        path: "/admin/scrap-materials",
        feishuPageKey: "admin:scrap-materials",
      },
      {
        key: "dormitory",
        label: "宿舍管理",
        path: "/admin/dormitory",
        feishuPageKey: "admin:dormitory",
      },
      // 公告通知为平台原生台账（非飞书镜像），显式空 feishuPageKey 不进映射下拉
      { key: "notice", label: "公告通知", path: "/admin/notice", feishuPageKey: "" },
      { key: "meeting", label: "会议管理（开发中）", path: "/admin/meeting", disabled: true },
      { key: "approval", label: "文件审批（开发中）", path: "/admin/approval", disabled: true },
      {
        key: "feishu-settings",
        label: "飞书设置",
        path: "/admin/settings/feishu",
        placement: "bottom",
        feishuPageKey: "",
      },
    ],
  },
  {
    key: "hr",
    moduleCode: "hr",
    label: "人事管理",
    icon: "users",
    path: "/hr",
    children: [
      { key: "departments", label: "部门管理", path: "/hr/departments" },
      {
        key: "employee-management",
        label: "员工管理",
        path: "/hr/employee-management",
        dashboard: true,
        children: [
          { key: "profile", label: "员工档案", path: "/hr/profile" },
          { key: "feishu-contacts", label: "飞书联系人", path: "/hr/feishu-contacts" },
        ],
      },
      { key: "recruitment", label: "招聘管理", path: "/hr/recruitment" },
      { key: "onboarding", label: "入职台账", path: "/hr/onboarding" },
      { key: "offboarding", label: "离职管理", path: "/hr/offboarding" },
      { key: "position-transfer", label: "岗位调动管理", path: "/hr/position-transfer" },
      {
        key: "contracts",
        label: "合同管理",
        path: "/hr/contracts",
        children: [
          { key: "contracts-ledger", label: "合同台账", path: "/hr/contracts" },
          { key: "contract-approval-results", label: "合同到期审批结果", path: "/hr/contracts/approval-results" },
        ],
      },
      {
        key: "training",
        label: "培训管理",
        path: "/hr/training",
        children: [
          { key: "annual-plan", label: "年度培训计划", path: "/hr/training/annual-plan" },
          { key: "sign-in-sheet", label: "培训资料", path: "/hr/training/sign-in" },
          { key: "new-employee-training", label: "新员工培训", path: "/hr/training/new-employee" },
          { key: "training-ledger", label: "培训台账", path: "/hr/training/ledger" },
          { key: "employee-training-list", label: "员工培训清单", path: "/hr/training/employee-training-list" },
          { key: "trainer", label: "培训师管理", path: "/hr/training/trainer" },
          { key: "position-training", label: "岗位培训清单", path: "/hr/training/position-training" },
          { key: "plan-tracking", label: "培训计划跟踪", path: "/hr/training/plan-tracking" },
        ],
      },
      {
        key: "hr-settings",
        label: "HR设置",
        path: "/hr/settings/feishu",
        children: [
          { key: "hr-settings-feishu", label: "飞书设置", path: "/hr/settings/feishu" },
          { key: "hr-settings-reminder", label: "提醒设置", path: "/hr/settings/reminder" },
          { key: "hr-settings-approval", label: "审批流程设置", path: "/hr/settings/approval" },
          { key: "hr-settings-dept-mapping", label: "培训部门映射", path: "/hr/settings/dept-mapping", permission: "hr:write" },
          { key: "hr-settings-dept-scopes", label: "部门权限配置", path: "/hr/settings/dept-scopes", permission: "hr:write" },
        ],
      },
    ],
  },
  {
    key: "warehouse",
    moduleCode: "warehouse",
    label: "仓储管理",
    icon: "archive",
    path: "/warehouse",
    children: [
      // feishuPageKey 与后端 FEISHU_WAREHOUSE_MATERIAL_PAGES 的裸 key 一致，
      // 供页面数据映射门（MappedMenuPageGate）定位绑定；空串 = 显式不映射
      { key: "ai-analysis", label: "AI分析", path: "/warehouse/ai-analysis", feishuPageKey: "" },
      {
        key: "materials",
        label: "原辅料及包材",
        path: "/warehouse/materials/dashboard",
        dashboard: true,
        feishuPageKey: "",
        children: [
          { key: "raw-summary", label: "原辅料库存总表", path: "/warehouse/materials/raw-summary", feishuPageKey: "raw-summary" },
          { key: "raw-detail", label: "原辅料库存明细表", path: "/warehouse/materials/raw-detail", feishuPageKey: "raw-detail" },
          { key: "raw-ledger", label: "原辅料出库总账", path: "/warehouse/materials/raw-ledger", feishuPageKey: "raw-ledger" },
          { key: "packaging-summary", label: "包材库存总表", path: "/warehouse/materials/packaging-summary", feishuPageKey: "packaging-summary" },
          { key: "packaging-detail", label: "包材库存明细表", path: "/warehouse/materials/packaging-detail", feishuPageKey: "packaging-detail" },
          { key: "packaging-ledger", label: "包材出库总账", path: "/warehouse/materials/packaging-ledger", feishuPageKey: "packaging-ledger" },
          { key: "inbound-ledger", label: "入库总账", path: "/warehouse/materials/inbound-ledger", feishuPageKey: "inbound-ledger" },
          { key: "liquid-raw-inbound", label: "液体原辅料入库", path: "/warehouse/materials/liquid-raw-inbound", feishuPageKey: "liquid-raw-inbound" },
          { key: "liquid-sugar-inbound", label: "液糖入库", path: "/warehouse/materials/liquid-sugar-inbound", feishuPageKey: "liquid-sugar-inbound" },
          { key: "qualified-suppliers", label: "原辅材料合格供应商一览表", path: "/warehouse/materials/qualified-suppliers", feishuPageKey: "qualified-suppliers" },
          { key: "material-name-code-map", label: "物料名称及代码对应表", path: "/warehouse/materials/material-name-code-map", feishuPageKey: "material-name-code-map" },
        ],
      },
      {
        key: "hardware",
        label: "五金",
        path: "/warehouse/hardware/dashboard",
        dashboard: true,
        feishuPageKey: "",
        children: warehouseHardwarePages.map((item) => ({
          key: `hardware-${item.pageKey}`,
          label: item.label,
          path: item.path,
          feishuPageKey: item.pageKey,
        })),
      },
      {
        key: "product-inventory",
        label: "成品库存",
        path: "/warehouse/product/dashboard",
        dashboard: true,
        feishuPageKey: "",
        children: [
          { key: "product-summary", label: "产品汇总", path: "/warehouse/product/summary", feishuPageKey: "product-summary" },
          {
            key: "product-details",
            label: "产品明细",
            path: "",
            children: [
              { key: "product-detail-l-phenylalanine", label: "L-苯丙氨酸库存明细", path: "/warehouse/product/details/l-phenylalanine", feishuPageKey: "product-detail-l-phenylalanine" },
              { key: "product-detail-fumaric-acid", label: "霉酚酸库存明细", path: "/warehouse/product/details/fumaric-acid", feishuPageKey: "product-detail-fumaric-acid" },
              { key: "product-detail-l-tryptophan", label: "L-色氨酸库存明细", path: "/warehouse/product/details/l-tryptophan", feishuPageKey: "product-detail-l-tryptophan" },
              { key: "product-detail-mevastatin", label: "美伐他汀库存明细", path: "/warehouse/product/details/mevastatin", feishuPageKey: "product-detail-mevastatin" },
              { key: "product-detail-kitasamycin-hcl", label: "盐酸林可霉素库存明细", path: "/warehouse/product/details/kitasamycin-hcl", feishuPageKey: "product-detail-kitasamycin-hcl" },
              { key: "product-detail-doramectin", label: "多拉菌素库存明细", path: "/warehouse/product/details/doramectin", feishuPageKey: "product-detail-doramectin" },
              { key: "product-detail-lovastatin", label: "洛伐他汀库存明细", path: "/warehouse/product/details/lovastatin", feishuPageKey: "product-detail-lovastatin" },
              { key: "product-detail-florfenicol-premix", label: "氟苯尼考预混剂库存明细", path: "/warehouse/product/details/florfenicol-premix", feishuPageKey: "product-detail-florfenicol-premix" },
              { key: "product-detail-demeclocycline-hcl", label: "盐酸去甲金霉素库存明细", path: "/warehouse/product/details/demeclocycline-hcl", feishuPageKey: "product-detail-demeclocycline-hcl" },
              { key: "product-detail-fenbendazole-powder", label: "芬苯达唑粉剂库存明细", path: "/warehouse/product/details/fenbendazole-powder", feishuPageKey: "product-detail-fenbendazole-powder" },
            ],
          },
          { key: "product-inbound-detail", label: "成品入库明细", path: "/warehouse/product/inbound-detail", feishuPageKey: "product-inbound-detail" },
          { key: "product-inbound-ledger", label: "入库总账", path: "/warehouse/product/inbound-ledger", feishuPageKey: "product-inbound-ledger" },
          { key: "product-outbound-ledger", label: "出库台账", path: "/warehouse/product/outbound-ledger", feishuPageKey: "product-outbound-ledger" },
          { key: "product-shipping", label: "发货情况", path: "/warehouse/product/shipping", feishuPageKey: "product-shipping" },
        ],
      },
      { key: "warehouse-settings", label: "仓储设置", path: "/warehouse/settings", placement: "bottom", feishuPageKey: "" },
    ],
  },
  {
    key: "purchasing",
    moduleCode: "procurement",
    label: "采购管理",
    icon: "cart",
    path: "/purchasing",
    children: [
      {
        key: "request",
        label: "采购申请",
        path: "",
        children: [
          { key: "request-hardware", label: "五金材料", path: "/purchasing/request/hardware" },
          { key: "request-computer", label: "电脑材料", path: "/purchasing/request/computer" },
          { key: "request-office", label: "办公用品", path: "/purchasing/request/office" },
          { key: "request-raw-auxiliary", label: "原辅料", path: "/purchasing/request/raw-auxiliary" },
          { key: "request-chemical-glass", label: "化玻", path: "/purchasing/request/chemical-glass" },
          { key: "request-electrical", label: "电气", path: "/purchasing/request/electrical" },
          { key: "request-advertising-printing", label: "广告/印刷", path: "/purchasing/request/advertising-printing" },
          { key: "request-fire", label: "消防", path: "/purchasing/request/fire" },
          { key: "request-packaging", label: "包材", path: "/purchasing/request/packaging" },
          {
            key: "request-labor",
            label: "劳保",
            path: "",
            children: [
              { key: "request-labor-special", label: "特防", path: "/purchasing/request/labor-special" },
              { key: "request-labor-miscellaneous", label: "杂品", path: "/purchasing/request/labor-miscellaneous" },
            ],
          },
          { key: "request-urgent", label: "加急单", path: "/purchasing/request/urgent" },
        ],
      },
      { key: "material-library", label: "物料编码库", path: "/purchasing/material-library" },
      { key: "material-price", label: "物料价格计划查询", path: "/purchasing/material-price" },
      {
        key: "approval",
        label: "采购审批",
        path: "",
        children: [
          {
            key: "approval-hardware",
            label: "五金材料",
            path: "",
            children: [
              { key: "approval-hardware-hardware-warehouse", label: "五金库", path: "/purchasing/approval/hardware/hardware-warehouse" },
              { key: "approval-hardware-department-head", label: "部门负责人", path: "/purchasing/approval/hardware/department-head" },
              { key: "approval-hardware-responsible-leader", label: "分管领导", path: "/purchasing/approval/hardware/responsible-leader" },
              { key: "approval-hardware-supervising-leader", label: "主管领导", path: "/purchasing/approval/hardware/supervising-leader" },
              { key: "approval-hardware-general-manager", label: "总经理", path: "/purchasing/approval/hardware/general-manager" },
            ],
          },
          {
            key: "approval-computer",
            label: "电脑材料",
            path: "",
            children: [
              { key: "approval-computer-department-head", label: "部门负责人", path: "/purchasing/approval/computer/department-head" },
              { key: "approval-computer-responsible-leader", label: "分管领导", path: "/purchasing/approval/computer/responsible-leader" },
              { key: "approval-computer-supervising-leader", label: "主管领导", path: "/purchasing/approval/computer/supervising-leader" },
            ],
          },
          {
            key: "approval-office",
            label: "办公用品",
            path: "",
            children: [
              { key: "approval-office-department-head", label: "部门负责人", path: "/purchasing/approval/office/department-head" },
              { key: "approval-office-responsible-leader", label: "分管领导", path: "/purchasing/approval/office/responsible-leader" },
              { key: "approval-office-supervising-leader", label: "主管领导", path: "/purchasing/approval/office/supervising-leader" },
            ],
          },
          {
            key: "approval-raw-auxiliary",
            label: "原辅料",
            path: "",
            children: [
              { key: "approval-raw-auxiliary-department-head", label: "部门负责人", path: "/purchasing/approval/raw-auxiliary/department-head" },
              { key: "approval-raw-auxiliary-responsible-leader", label: "分管领导", path: "/purchasing/approval/raw-auxiliary/responsible-leader" },
              { key: "approval-raw-auxiliary-supervising-leader", label: "主管领导", path: "/purchasing/approval/raw-auxiliary/supervising-leader" },
            ],
          },
          {
            key: "approval-chemical-glass",
            label: "化玻",
            path: "",
            children: [
              { key: "approval-chemical-glass-department-head", label: "部门负责人", path: "/purchasing/approval/chemical-glass/department-head" },
              { key: "approval-chemical-glass-responsible-leader", label: "分管领导", path: "/purchasing/approval/chemical-glass/responsible-leader" },
              { key: "approval-chemical-glass-supervising-leader", label: "主管领导", path: "/purchasing/approval/chemical-glass/supervising-leader" },
            ],
          },
          {
            key: "approval-electrical",
            label: "电气",
            path: "",
            children: [
              { key: "approval-electrical-hardware-warehouse", label: "五金库", path: "/purchasing/approval/electrical/hardware-warehouse" },
              { key: "approval-electrical-equipment-power", label: "设备动力部会签", path: "/purchasing/approval/electrical/equipment-power" },
              { key: "approval-electrical-department-head", label: "部门负责人", path: "/purchasing/approval/electrical/department-head" },
              { key: "approval-electrical-responsible-leader", label: "分管领导", path: "/purchasing/approval/electrical/responsible-leader" },
              { key: "approval-electrical-supervising-leader", label: "主管领导", path: "/purchasing/approval/electrical/supervising-leader" },
            ],
          },
          {
            key: "approval-advertising-printing",
            label: "广告/印刷",
            path: "",
            children: [
              { key: "approval-advertising-printing-department-head", label: "部门负责人", path: "/purchasing/approval/advertising-printing/department-head" },
              { key: "approval-advertising-printing-responsible-leader", label: "分管领导", path: "/purchasing/approval/advertising-printing/responsible-leader" },
              { key: "approval-advertising-printing-supervising-leader", label: "主管领导", path: "/purchasing/approval/advertising-printing/supervising-leader" },
            ],
          },
          {
            key: "approval-fire",
            label: "消防",
            path: "",
            children: [
              { key: "approval-fire-department-head", label: "部门负责人", path: "/purchasing/approval/fire/department-head" },
              { key: "approval-fire-responsible-leader", label: "分管领导", path: "/purchasing/approval/fire/responsible-leader" },
              { key: "approval-fire-supervising-leader", label: "主管领导", path: "/purchasing/approval/fire/supervising-leader" },
            ],
          },
          {
            key: "approval-packaging",
            label: "包材",
            path: "",
            children: [
              { key: "approval-packaging-department-head", label: "部门负责人", path: "/purchasing/approval/packaging/department-head" },
              { key: "approval-packaging-responsible-leader", label: "分管领导", path: "/purchasing/approval/packaging/responsible-leader" },
              { key: "approval-packaging-supervising-leader", label: "主管领导", path: "/purchasing/approval/packaging/supervising-leader" },
            ],
          },
          {
            key: "approval-labor",
            label: "劳保",
            path: "",
            children: [
              {
                key: "approval-labor-special",
                label: "特防",
                path: "",
                children: [
                  { key: "approval-labor-special-safety-officer", label: "安全员", path: "/purchasing/approval/labor-special/safety-officer" },
                  { key: "approval-labor-special-department-head", label: "部门负责人", path: "/purchasing/approval/labor-special/department-head" },
                  { key: "approval-labor-special-responsible-leader", label: "分管领导", path: "/purchasing/approval/labor-special/responsible-leader" },
                ],
              },
              {
                key: "approval-labor-miscellaneous",
                label: "杂品",
                path: "",
                children: [
                  { key: "approval-labor-miscellaneous-department-head", label: "部门负责人", path: "/purchasing/approval/labor-miscellaneous/department-head" },
                  { key: "approval-labor-miscellaneous-responsible-leader", label: "分管领导", path: "/purchasing/approval/labor-miscellaneous/responsible-leader" },
                  { key: "approval-labor-miscellaneous-supervising-leader", label: "主管领导", path: "/purchasing/approval/labor-miscellaneous/supervising-leader" },
                ],
              },
            ],
          },
          {
            key: "approval-urgent",
            label: "加急单",
            path: "",
            children: [
              { key: "approval-urgent-hardware-warehouse", label: "五金库", path: "/purchasing/approval/urgent/hardware-warehouse" },
              { key: "approval-urgent-department-head", label: "部门负责人", path: "/purchasing/approval/urgent/department-head" },
              { key: "approval-urgent-responsible-leader", label: "分管领导", path: "/purchasing/approval/urgent/responsible-leader" },
              { key: "approval-urgent-supervising-leader", label: "主管领导", path: "/purchasing/approval/urgent/supervising-leader" },
              { key: "approval-urgent-finance-director", label: "财务总监", path: "/purchasing/approval/urgent/finance-director" },
              { key: "approval-urgent-general-manager", label: "总经理", path: "/purchasing/approval/urgent/general-manager" },
            ],
          },
        ],
      },
      { key: "supplier", label: "供应商管理", path: "/purchasing/supplier" },
      { key: "order", label: "采购订单", path: "/purchasing/order" },
      { key: "invoice-recognition", label: "发票识别", path: "/purchasing/invoice-recognition" },
      { key: "contract-summary", label: "合同汇总", path: "/purchasing/contract-summary" },
      {
        key: "contract-generation",
        label: "合同生成",
        path: "",
        children: [
          { key: "contract-generation-fixed-assets", label: "固定资产", path: "/purchasing/contract-generation/fixed-assets" },
          { key: "contract-generation-consumables", label: "耗材", path: "/purchasing/contract-generation/consumables" },
          { key: "contract-generation-hardware", label: "五金", path: "/purchasing/contract-generation/hardware" },
          { key: "contract-generation-raw-materials", label: "原材料", path: "/purchasing/contract-generation/raw-materials" },
        ],
      },
      { key: "settings", label: "采购设置", path: "/purchasing/settings", placement: "bottom", adminOnly: true },
    ],
  },
]

export function getModuleByKey(key: string): ModuleMenu | undefined {
  return moduleMenus.find((m) => m.key === key)
}

export function getAuthorizedModuleMenus(moduleCodes: string[] | undefined): ModuleMenu[] {
  const allowedCodes = new Set(moduleCodes || [])
  return moduleMenus.filter((module) => allowedCodes.has(module.moduleCode))
}

export type PageAccessSummary = {
  source?: string
  data_scope?: { scope_type: string }
  role_sources?: ReadonlyArray<{
    permissions?: ReadonlyArray<string>
    visible_sections?: ReadonlyArray<string> | null
    data_scope: { scope_type: string }
  }>
  page_key: string
  module_code: string
  permissions?: Array<"access" | "query" | "operate">
  sensitive_actions?: ReadonlyArray<string>
  /** 设备模块收敛后承载车间可见性；null/缺省 = 全部可见 */
  visible_sections?: ReadonlyArray<string> | null
}

/**
 * 设备模块权限收敛映射：旧「车间 × 功能」叶授权
 * （equipment:workshop-<车间>:<功能>-<车间>）投影为功能页授权
 * （equipment:<功能>），授权车间并入 visible_sections；
 * 旧式无车间维度的全量功能授权保持原样（visible_sections 空 = 全部车间）。
 */
export function expandEquipmentPagePermissions<T extends PageAccessSummary>(grants: T[] | undefined): T[] {
  const source = grants || []
  const output = [...source]
  const explicit = new Set(output.map((grant) => grant.page_key))
  const leafPattern = /^equipment:workshop-([^:]+):(assets|maintenance|inspection|spare-parts|personnel)-([^:]+)$/
  const derived = new Map<string, {
    template: T
    permissions: Set<'access' | 'query' | 'operate'>
    workshops: Set<string>
  }>()
  for (const grant of source) {
    const match = leafPattern.exec(grant.page_key)
    if (!match) continue
    const [, workshop, leaf] = match
    const functionalKey = `equipment:${leaf}`
    // 已存在全量功能授权时无需投影（全量优先于车间约束）
    if (explicit.has(functionalKey)) continue
    const entry = derived.get(functionalKey)
      ?? { template: grant, permissions: new Set<'access' | 'query' | 'operate'>(), workshops: new Set<string>() }
    for (const permission of grant.permissions ?? []) entry.permissions.add(permission)
    entry.workshops.add(workshop)
    derived.set(functionalKey, entry)
  }
  for (const [pageKey, { template, permissions, workshops }] of derived) {
    output.push({
      ...template,
      page_key: pageKey,
      permissions: [...permissions],
      visible_sections: [...workshops],
    } as T)
  }
  return output
}

function filterPageChildren(
  items: SubMenuItem[],
  parentKey: string,
  allowedPageKeys: Set<string>,
  pagePermissions: PageAccessSummary[],
): SubMenuItem[] {
  return items.flatMap((item): SubMenuItem[] => {
    if (item.statinProduct && !canViewWorkshopFermentation(
      { page_permissions: pagePermissions }, WORKSHOP_STATINS, item.statinProduct,
    )) return []
    const pageKey = `${parentKey}:${item.key}`
    if (pageKey === INSIGHTS_PAGE_KEY && !canViewInsights({ page_permissions: pagePermissions })) return []
    const children = item.children
      ? filterPageChildren(item.children, pageKey, allowedPageKeys, pagePermissions)
      : undefined
    const accessKey = item.children?.length ? pageKey : getPageKeyByPath(item.path) || pageKey
    const anyAllowed = item.anyOfPageKeys?.some((key) => allowedPageKeys.has(key))
    if (!anyAllowed && !allowedPageKeys.has(accessKey) && !children?.length) return []
    return [{ ...item, label: item.statinProduct ? productLabels.get(item.statinProduct) ?? item.label : item.label, children }]
  })
}

/** Keep the existing permission name shared while navigation uses individual product names. */
export function getAdminNavigationMenus(): ModuleMenu[] {
  const labels = (items: SubMenuItem[]): SubMenuItem[] => items.map(item => ({
    ...item,
    label: item.statinProduct ? productLabels.get(item.statinProduct) ?? item.label : item.label,
    children: item.children && labels(item.children),
  }))
  return moduleMenus.map(menu => ({ ...menu, children: labels(menu.children) }))
}

/** 模块入口与菜单均由有效页面访问权限派生，旧模块授权不再限制入口。 */
export function getAuthorizedPageMenus(
  _moduleCodes: string[] | undefined,
  pagePermissions: PageAccessSummary[] | undefined,
): ModuleMenu[] {
  const effectivePermissions = expandEquipmentPagePermissions(pagePermissions)
  const allowedModules = getAuthorizedModuleMenus(effectivePermissions
    .filter((grant) => grant.permissions?.includes("access"))
    .map((grant) => grant.module_code))
  const allowedPageKeys = new Set(
    effectivePermissions
      .filter((grant) => grant.permissions?.includes("access"))
      .map((grant) => grant.page_key),
  )
  return allowedModules.flatMap((module) => {
    const children = filterPageChildren(module.children, module.key, allowedPageKeys, effectivePermissions)
    return children.length ? [{ ...module, children }] : []
  })
}

interface ModuleLandingAccess {
  role?: string
  module_codes?: string[]
  page_permissions?: PageAccessSummary[]
  page_permission_rollouts?: Record<string, string>
}

export const NO_AUTHORIZED_PAGE_PATH = "/no-access"

export function canManageProcurementImports(grants?: readonly PageAccessSummary[]) {
  return !!grants?.some(grant =>
    grant.page_key === "purchasing:settings" && grant.module_code === "procurement" &&
    grant.permissions?.includes("access") && grant.permissions.includes("operate") &&
    grant.sensitive_actions?.includes("sync_config"),
  )
}

/** 登录后按导航顺序进入首个已授权、可路由的页面。 */
export function getFirstAuthorizedModulePath(user: ModuleLandingAccess): string {
  if (user.role === "admin") return moduleMenus[0].path
  const allowedKeys = new Set(expandEquipmentPagePermissions(user.page_permissions)
    .filter((grant) => grant.permissions?.includes("access"))
    .map((grant) => grant.page_key))
  function firstAuthorizedPage(items: SubMenuItem[]): string | undefined {
    for (const item of items) {
      if (item.disabled) continue
      if (item.adminOnly && !(item.path === "/purchasing/settings" && canManageProcurementImports(user.page_permissions))) continue
      // 带查询参数的入口（如设备工作台 /equipment?module=…）按完整地址解析授权
      const key = item.path && (getPageKeyByPath(item.path) || getPageKeyByPath(item.path.split('?')[0]))
      const anyAllowed = item.anyOfPageKeys?.some((k) => allowedKeys.has(k))
      if ((key && allowedKeys.has(key)) || anyAllowed) return item.path
      const nested = item.children && firstAuthorizedPage(item.children)
      if (nested) return nested
    }
  }
  for (const moduleMenu of getAuthorizedPageMenus(user.module_codes, user.page_permissions)) {
    const path = firstAuthorizedPage(moduleMenu.children)
    if (path) return path
  }
  return NO_AUTHORIZED_PAGE_PATH
}

/** Keep a permitted business deep link through SSO, including its task query. */
export function getPostLoginPath(user: ModuleLandingAccess, nextPath?: string | string[]): string {
  const fallback = getFirstAuthorizedModulePath(user)
  const target = parseBusinessLoginTarget(nextPath)
  if (!target) return fallback
  if (user.role !== 'admin') {
    const grants = expandEquipmentPagePermissions(user.page_permissions)
    const pageKey = getPageKeyByPath(target.pathname, grants)
    if (pageKey === INSIGHTS_PAGE_KEY && !canViewInsights({ page_permissions: grants })) return fallback
    // 设备统一工作台按 ?module= 解析具体功能页授权；无参数时按任一模块授权放行
    const grant = pageKey === 'equipment:console'
      ? (target.searchParams.get('module')
        ? grants.find((item) => item.page_key === `equipment:${target.searchParams.get('module')}`)
        : EQUIPMENT_CONSOLE_MODULE_KEYS
          .map((key) => grants.find((item) => item.page_key === key))
          .find((item) => item?.permissions?.includes('access') && item.permissions.includes('query')))
      : grants.find((item) => item.page_key === pageKey)
    if (!pageKey || !grant?.permissions?.includes('access') || !grant.permissions.includes('query')) return fallback
  }
  return formatLoginTarget(target)
}

function collectPageRoutes(
  items: SubMenuItem[],
  parentKey: string,
): Array<{ pageKey: string; path: string }> {
  return items.flatMap((item) => {
    const pageKey = `${parentKey}:${item.key}`
    return [
      ...(!item.children?.length && item.path ? [{ pageKey, path: item.path }] : []),
      ...(item.children ? collectPageRoutes(item.children, pageKey) : []),
    ]
  })
}

// Keep landing and migrated routes aligned with the backend's reviewed page
// aliases. Directory nodes are not permission pages, so their entry route
// must explicitly inherit a stable leaf page identity.
const pageRouteAliases: Record<string, string> = {
  "/production/batches/workshop/103/lovastatin?product=MV": WORKSHOP_STATINS,
  // 设备统一工作台根路径不是权限页：具体功能页授权按 ?module= 解析（见 proxy
  // 与 getPostLoginPath），根路径按任一功能模块授权放行（见 AppShell consoleAccess）
  "/equipment": "equipment:console",
  "/quality/deviations": "quality:deviations:deviation-ledger",
  "/quality/capas": "quality:capas:capa-ledger",
  "/quality/complaints": "quality:complaints:complaint-ledger",
  "/quality/inspection": "quality:inspection:inspection-finished:inspection-finished-mpa",
  "/quality/inspection/items": "quality:inspection:inspection-items:inspection-items-inventory",
  "/quality/inspection/instruments": "quality:inspection:inspection-instruments:inspection-instruments-equipment",
  "/quality/inspection/finished": "quality:inspection:inspection-finished:inspection-finished-mpa",
  "/quality/oos-oot": "quality:oos-oot:oos-ledger",
  "/quality/product-quality": "quality:product-quality:product-quality-mfn",
  "/quality/anomaly-report": "quality:anomaly-report:anomaly-report-ledger",
  "/quality/return-recalls": "quality:return-recalls:return-application",
  "/quality/suppliers": "quality:suppliers:supplier-qualification",
  "/quality/change": "quality:change:change-ledger",
  "/quality/validation": "quality:validation:validation-plans",
  "/hr/employee-management": "hr:employee-management:profile",
  "/hr/contracts": "hr:contracts:contracts-ledger",
  "/hr/training": "hr:training:annual-plan",
  "/hr/settings/feishu": "hr:hr-settings:hr-settings-feishu",
  "/hr/new/profile": "hr:employee-management:profile",
  "/hr/new/onboarding": "hr:onboarding",
  "/hr/new/offboarding": "hr:offboarding",
  "/hr/new/departure": "hr:offboarding",
  "/hr/new/departments": "hr:departments",
  "/warehouse/materials/dashboard": "warehouse:materials:raw-summary",
  "/warehouse/hardware/dashboard": "warehouse:hardware:hardware-hardware-summary",
  "/warehouse/product/dashboard": "warehouse:product-inventory:product-summary",
  "/registration/project": "registration:project:project-ledger:international-associated-review",
  "/registration/project-ledger": "registration:project:project-ledger:international-associated-review",
  "/registration/declaration-progress": "registration:project:declaration-progress:international-planned-in-progress",
  "/registration/certificate-management": "registration:certificate-management:international-registration",
  "/registration/fees": "registration:fees:fee-ledger",
}

const pageRoutePrefixAliases: Record<string, string> = {
  // 设备模块旧功能页路径（含更深的旧车间子路径）重定向到统一工作台，
  // 权限仍按原功能页 key 校验
  "/equipment/assets": "equipment:assets",
  "/equipment/maintenance": "equipment:maintenance",
  "/equipment/inspection": "equipment:inspection",
  "/equipment/spare-parts": "equipment:spare-parts",
  "/equipment/personnel": "equipment:personnel",
}

const reviewedAliases = new Map(Object.entries(reviewedPageRouteAliases))
const dynamicAliases = Array.from(reviewedAliases)
  .filter(([route]) => route.includes('['))
  .map(([route, key]) => ({
    key,
    pattern: new RegExp('^' + route.split('/').map((segment) =>
      /^\[[a-zA-Z][a-zA-Z0-9]*\]$/.test(segment)
        ? '[^/]+'
        : segment.replace(/[.*+?^\${}()|[\]\\]/g, '\\$&'),
    ).join('/') + '$'),
  }))

export function getPageKeyByPath(pathname: string, permissions?: PageAccessSummary[]): string | undefined {
  const normalized = pathname.replace(/\/$/, "") || "/"
  // 汇总入口复用可查询的业务页授权，各来源仍需按自己的页面独立查验。
  if (permissions && (normalized === "/production/feishu-sync" || normalized === "/equipment/feishu-sync")) {
    const keys = Object.keys(normalized === "/production/feishu-sync" ? syncPages.production : syncPages.equipment)
    const grants = expandEquipmentPagePermissions(permissions).filter(grant =>
      keys.includes(grant.page_key) && grant.permissions?.includes("access"),
    )
    return (grants.find(grant => grant.permissions?.includes("query")) ?? grants[0])?.page_key
  }
  if ([
    '/production/process', '/production/records', '/production/balance',
    '/energy/analysis', '/energy/data-quality', '/energy/entry',
    '/energy/sources', '/energy/data', '/energy/sync-runs', '/energy/feishu-config',
  ].some(
    (path) => normalized === path || normalized.startsWith(`${path}/`),
  )) return undefined
  // Only reviewed auxiliary forms inherit the ledger page; sibling pages do not.
  if (/^\/quality\/deviations\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(normalized)) {
    return 'quality:deviations:deviation-ledger'
  }
  const alias = reviewedAliases.get(normalized) ?? pageRouteAliases[normalized]
  if (alias) return alias
  const dynamicAlias = dynamicAliases.find(({ pattern }) => pattern.test(normalized))
  if (dynamicAlias) return dynamicAlias.key
  const prefixAlias = Object.entries(pageRoutePrefixAliases).find(([prefix]) =>
    normalized === prefix || normalized.startsWith(`${prefix}/`),
  )
  if (prefixAlias) return prefixAlias[1]
  const candidates = moduleMenus.flatMap((module) =>
    collectPageRoutes(module.children, module.key),
  ).filter(({ path }) => {
    const pagePath = path.replace(/\/$/, "") || "/"
    return normalized === pagePath || normalized.startsWith(`${pagePath}/`)
  })
  return candidates.sort((left, right) => right.path.length - left.path.length)[0]
    ?.pageKey
}

/** 目录首页使用其数据所属页面权限；部分授权时进入首个可查询的子页面。 */
export function getAuthorizedDirectoryEntryPath(
  pathname: string,
  pagePermissions: PageAccessSummary[] | undefined,
): string | undefined {
  const normalized = pathname.replace(/\/$/, '') || '/'
  const queryable = new Set((pagePermissions || [])
    .filter((grant) => grant.permissions?.includes('access') && grant.permissions.includes('query'))
    .map((grant) => grant.page_key))
  function find(items: SubMenuItem[]): SubMenuItem | undefined {
    for (const item of items) {
      if (item.disabled || item.adminOnly) continue
      if (item.children?.length && item.path === normalized) return item
      const nested = item.children && find(item.children)
      if (nested) return nested
    }
  }
  const directory = find(moduleMenus.flatMap((module) => module.children))
  if (!directory) return undefined
  const primary = getPageKeyByPath(normalized)
  if (primary && queryable.has(primary)) return normalized
  function first(items: SubMenuItem[]): string | undefined {
    for (const item of items) {
      if (item.disabled || item.adminOnly) continue
      if (!item.children?.length && item.path) {
        const key = getPageKeyByPath(item.path) || getPageKeyByPath(item.path.split('?')[0])
        if (key && queryable.has(key)) return item.path
      }
      const nested = item.children && first(item.children)
      if (nested) return nested
    }
  }
  return first(directory.children || [])
}
