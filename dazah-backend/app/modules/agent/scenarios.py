"""Acceptance examples. Only the live registry authorizes execution."""

from .schemas import AgentCoverageToolOut, AgentScenarioOut
from .tools import AgentToolSpec

PREREQUISITES = {
    "product": "P1 · 缺少有效产品档案页面授权，先登记页面和查询权限",
    "environment": "P1 · 缺少环保台账和监测数据源，先建设业务数据接口",
}
QUESTIONS = {
    "production": {
        "production.get_plan_trend": "近六个月各车间生产达成率如何变化？",
        "production.list_missing_actuals": "本月哪些计划还没填实际产量？",
        "production.get_plan_statistics": "上季度各车间按单位汇总的产量是多少？",
    },
    "equipment": {
        "equipment.list_assets": "按设备编号能查到哪条设备档案？",
        "equipment.get_inspection_progress": "201-1 车间今天已巡多少台设备？",
        "equipment.list_repair_records": "201-1 车间本月有哪些检修记录？",
        "equipment.get_repeat_repairs": "201-1 车间哪些设备名称重复报修？",
    },
    "safety": {
        "safety.get_hazard_stats": "当前有多少逾期未整改隐患？",
        "safety.list_checks": "有哪些安全检查记录？",
        "safety.list_work_permit_status": "按作业票号查询当前状态。",
    },
    "energy": {
        "energy.get_monthly_report": "本月全厂已用多少电？",
        "energy.get_electricity_trend": "最近十二个月用电趋势如何，哪些日期缺数？",
        "energy.get_electricity_forecast": "预计下月用电多少，上次预测误差多大？",
    },
    "warehouse": {
        "warehouse.get_inventory_summary": "库存缺货预警情况如何？",
        "warehouse.get_trend_summary": "物料周趋势有哪些异常？",
    },
    "procurement": {
        "procurement.list_suppliers": "有哪些供应商？",
        "analytics.aggregate": "按生产商统计供应商记录数。",
        "procurement.list_purchase_requests": "有哪些采购申请？",
        "procurement.list_purchase_orders": "有哪些采购订单？",
        "procurement.list_contract_records": "采购合同台账中有哪些合同？",
    },
    "administration": {
        "administration.list_notices": "查找最近发布的行政公告。",
        "administration.get_dormitory_stats": "宿舍入住率和空房数是多少？",
    },
    "hr": {
        "hr.list_training_plans": "本部门年度培训计划有哪些？",
        "hr.review_monthly_training": "本月培训执行跟踪缺哪些记录？",
        "hr.list_contact_departments": "各部门的工作联系人有多少？",
    },
    "research": {"research.list_projects": "处于验证阶段且进行中的研发项目有哪些？"},
    "registration": {
        "registration.list_declaration_progress": "申报进度台账有哪些记录？",
        "registration.list_certificates": "有哪些注册证书？",
        "registration.list_authorization_letters": "查询注册授权书记录。",
        "registration.list_knowledge_articles": "注册知识库有哪些已发布文章？",
    },
    "regulatory_tracker": {
        "registration.list_regulatory_documents": "上月发布了哪些法规文档？"
    },
    "quality": {
        "quality.get_deviation_statistics": "质量偏差统计情况如何？",
        "quality.get_capa_statistics": "CAPA 处理进度如何？",
        "quality.get_change_statistics": "质量变更台账统计情况如何？",
    },
    "dossier_writer": {
        "registration.list_dossiers": "哪些品种的资料还在解析？",
        "registration.list_dossier_chapters": "该品种有哪些章节尚未填写？",
    },
}


EXAMPLES = {
    op: question for group in QUESTIONS.values() for op, question in group.items()
}


def scenarios(
    module: str,
    inventory: dict[str, AgentCoverageToolOut],
    live: dict[str, AgentToolSpec],
    pages: set[str],
) -> list[AgentScenarioOut]:
    results = []
    for operation, question in QUESTIONS.get(module, {}).items():
        tool = inventory.get(operation)
        spec = live.get(operation)
        sources = sorted(set(spec.page_keys) & pages) if spec else []
        reason = None
        if not tool or not spec:
            reason = "P1 · 尚未接入只读工具"
        elif not sources:
            reason = "P1 · 缺少有效来源页面"
        elif tool.state != "enabled":
            reason = "P1 · 工具已停用"
        elif tool.web_mode != "query":
            reason = "P1 · 对话不支持此查询"
        results.append(
            AgentScenarioOut(
                question=question,
                operation=operation,
                available=reason is None,
                source_pages=sources,
                filters=[
                    k
                    for k in spec.input_model.model_fields
                    if k not in ("page", "page_size")
                ]
                if spec
                else [],
                statistics=bool(spec and spec.result_kind == "statistics"),
                limitation=reason or (spec.output_hint if spec else None) or None,
            )
        )
    return results
