"""HR queries preserve the same department scope as the business API."""

from datetime import date
from typing import Any, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.agent.tools import BusinessPreviewChanged, ToolContext, agent_tool
from app.modules.hr.agent_query_service import HrAgentQueryService
from app.modules.hr.contract_schemas import ContractManagementResponse
from app.modules.hr.new_employee_training_service import NewEmployeeTrainingService
from app.modules.hr.plan_tracking_service import (
    MAX_TRACKING_ADDITIONS,
    PlanTrackingService,
    TrainingTrackingBackfill,
    TrainingTrackingBasisChanged,
    TrainingTrackingPeriod,
)
from app.modules.hr.position_training_service import PositionTrainingListService
from app.modules.hr.recruitment_service import OnboardingService, RecruitmentService
from app.modules.hr.schemas import (
    AnnualTrainingPlanCreate,
    AnnualTrainingPlanResponse,
    DepartmentResponse,
    EmployeeResponse,
    OffboardingRecordCreate,
    PlanTrackingRecordResponse,
    PositionTrainingListResponse,
    PositionTransferRecordResponse,
    TrainerResponse,
    TrainingLedgerResponse,
)
from app.modules.hr.service import (
    AnnualTrainingPlanService,
    EmployeeService,
    EmployeeTrainingListService,
    OffboardingRecordService,
    PositionTransferRecordService,
    TrainingLedgerService,
)
from app.modules.hr.trainer_service import TrainerService
from app.modules.hr.training_dept_resolver import resolve_training_department
from app.platform.identity.data_scope import (
    DepartmentScope,
    resolve_user_department_scope,
)


class PageInput(BaseModel):
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


class EmployeeListInput(PageInput):
    department: str | None = None
    status: str | None = None
    keyword: str | None = Field(default=None, max_length=100)


class TrainingListInput(PageInput):
    employee_number: str | None = None
    date_from: date | None = None
    date_to: date | None = None


class PlanListInput(PageInput):
    year: int | None = Field(default=None, ge=2000, le=2100)
    department: str | None = None


class AnnualPlanIdInput(BaseModel):
    plan_id: UUID


class DepartmentTrainingPlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    year: int = Field(ge=2000, le=2100)
    department: str = Field(min_length=1, max_length=64)
    version: str | None = Field(default=None, max_length=16)
    remarks: str | None = Field(default=None, max_length=500)


@agent_tool(
    name="hr.get_training_plan",
    summary="查看年度培训计划详情",
    input_model=AnnualPlanIdInput,
    method="GET", path="/hr/annual-training-plans/{plan_id}",
    page_keys=("hr:training:annual-plan",),
)
async def get_training_plan(
    context: ToolContext, data: AnnualPlanIdInput,
) -> dict[str, Any]:
    plan = await AnnualTrainingPlanService(context.db).get_plan(data.plan_id)
    await _department_scope(context, plan.department)
    return AnnualTrainingPlanResponse.model_validate(plan).model_dump(mode="json")


@agent_tool(
    name="hr.create_department_training_plan",
    runtime_editable=("year", "department", "remarks"),
    summary="创建部门年度培训计划",
    input_model=DepartmentTrainingPlanInput,
    write=True, runtime_write="transaction", workflow_allowed=False,
    method="POST", path="/hr/annual-training-plans",
    page_keys=("hr:training:annual-plan",),
)
async def create_department_training_plan(
    context: ToolContext, data: DepartmentTrainingPlanInput,
) -> dict[str, str]:
    await _department_scope(context, data.department)
    plan = await AnnualTrainingPlanService(context.db).create_plan(
        AnnualTrainingPlanCreate(**data.model_dump(), plan_level="部门级")
    )
    await _department_scope(context, plan.department)
    return {"id": str(plan.id)}


class KeywordInput(PageInput):
    keyword: str | None = Field(default=None, max_length=100)


class DepartmentInput(KeywordInput):
    department: str | None = Field(default=None, max_length=100)


class ContactInput(DepartmentInput):
    status: Literal["1", "2", "3", "4"] | None = None


class CandidateInput(KeywordInput):
    fit_level: str | None = Field(default=None, max_length=100)
    interview_status: str | None = Field(default=None, max_length=100)
    job_id: str | None = Field(default=None, max_length=100)


class EmployeeRecordInput(KeywordInput):
    employee_id: UUID | None = None


class OffboardingDraftInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    employee_id: UUID = Field(description="当前任职的员工档案 ID")
    offboarding_date: date = Field(description="最后工作日")
    offboarding_type: str = Field(min_length=1, max_length=16, description="离职类型")
    reason: str = Field(min_length=1, max_length=512, description="离职原因")
    notes: str | None = Field(default=None, description="备注")


class TransferInput(EmployeeRecordInput):
    approval_status: str | None = Field(default=None, max_length=100)


class ContractInput(DepartmentInput):
    contract_sequence: str | None = Field(default=None, max_length=100)


class ApprovalResultInput(PageInput):
    department: str | None = Field(default=None, max_length=100)
    result: Literal["approved", "rejected"] | None = None
    start_date: date | None = None
    end_date: date | None = None


class NewTrainingInput(DepartmentInput):
    status: str | None = Field(default=None, max_length=100)


class EmployeeTrainingInput(PageInput):
    department: str = Field(min_length=1, max_length=100)
    name: str | None = Field(default=None, max_length=100)
    date_from: date | None = None
    date_to: date | None = None


class PositionTrainingInput(PageInput):
    department: str | None = Field(default=None, max_length=100)


class TrackingInput(PageInput):
    plan_id: UUID | None = None


def _page_result(
    rows: list[Any],
    total: int,
    data: PageInput,
    output_model: type[BaseModel] | None = None,
) -> dict[str, Any]:
    if output_model:
        items = [
            output_model.model_validate(row).model_dump(mode="json") for row in rows
        ]
    else:
        items = TypeAdapter(list[Any]).dump_python(rows, mode="json")
    return {
        "data": items,
        "meta": {"page": data.page, "page_size": data.page_size, "total": total},
    }


async def _department_scope(
    context: ToolContext,
    department: str | None = None,
) -> set[str] | None:
    if context.user is None:
        raise HTTPException(403, "缺少可信人事查询身份")
    scope = await resolve_user_department_scope(context.db, context.user)
    if not scope.is_all and department and not scope.allows(department):
        raise HTTPException(403, "无权查询指定部门的人事数据")
    return None if scope.is_all else scope.department_names


@agent_tool(
    name="hr.list_employees",
    summary="查询授权部门员工档案",
    input_model=EmployeeListInput,
    method="GET",
    path="/hr/employees",
    page_keys=("hr:employee-management:profile",),
    sensitivity="restricted",
    output_hint="数据源为人事员工档案。飞书联系人由 hr.list_contacts 单独查询。",
)
async def list_employees(
    context: ToolContext, data: EmployeeListInput
) -> dict[str, Any]:
    scope = await _department_scope(context, data.department)
    rows, total = await EmployeeService(context.db).list_employees(
        **data.model_dump(),
        dept_alias_set=scope,
    )
    return {
        "data": [
            EmployeeResponse.model_validate(row).model_dump(mode="json") for row in rows
        ],
        "meta": {"page": data.page, "page_size": data.page_size, "total": total},
    }


@agent_tool(
    name="hr.list_training_records",
    summary="查询授权部门培训台账",
    input_model=TrainingListInput,
    method="GET",
    path="/hr/training-ledger",
    page_keys=("hr:training:training-ledger",),
    sensitivity="sensitive",
)
async def list_training_records(
    context: ToolContext,
    data: TrainingListInput,
) -> dict[str, Any]:
    scope = await _department_scope(context)
    rows, total = await TrainingLedgerService(context.db).list_records(
        **data.model_dump(),
        dept_alias_set=scope,
    )
    return {
        "data": [
            TrainingLedgerResponse.model_validate(row).model_dump(mode="json")
            for row in rows
        ],
        "meta": {"page": data.page, "page_size": data.page_size, "total": total},
    }


@agent_tool(
    name="hr.list_training_plans",
    summary="查询授权部门年度培训计划",
    input_model=PlanListInput,
    method="GET",
    path="/hr/annual-training-plans",
    page_keys=("hr:training:annual-plan",),
    sensitivity="sensitive",
)
async def list_training_plans(
    context: ToolContext,
    data: PlanListInput,
) -> dict[str, Any]:
    scope = await _department_scope(context, data.department)
    rows, total = await AnnualTrainingPlanService(context.db).list_plans(
        **data.model_dump(),
        dept_alias_set=scope,
    )
    return {
        "data": [
            AnnualTrainingPlanResponse.model_validate(row).model_dump(mode="json")
            for row in rows
        ],
        "meta": {"page": data.page, "page_size": data.page_size, "total": total},
    }


@agent_tool(
    name="hr.list_departments",
    summary="查询授权范围部门目录",
    input_model=KeywordInput,
    method="GET",
    path="/hr/departments",
    page_keys=("hr:departments",),
    risk_level="low",
    output_hint=(
        "仅查人事系统的部门目录。统计飞书联系人中出现的部门使用 "
        "hr.list_contact_departments。"
    ),
)
async def list_departments(context: ToolContext, data: KeywordInput) -> dict[str, Any]:
    scope = await _department_scope(context)
    rows, total = await HrAgentQueryService(context.db).list_departments(
        **data.model_dump(), dept_alias_set=scope
    )
    return _page_result(rows, total, data, DepartmentResponse)


@agent_tool(
    name="hr.list_contacts",
    summary="查询授权部门飞书联系人工作信息",
    input_model=ContactInput,
    page_keys=("hr:employee-management:feishu-contacts",),
    risk_level="low",
    sensitivity="restricted",
    output_hint=(
        "查询本地飞书联系人缓存，返回姓名、原始部门、工号、岗位和状态。"
        "统计部门数量或列出部门使用 hr.list_contact_departments。"
    ),
)
async def list_contacts(context: ToolContext, data: ContactInput) -> dict[str, Any]:
    scope = await _department_scope(context, data.department)
    rows, total = await HrAgentQueryService(context.db).list_contacts(
        **data.model_dump(), dept_alias_set=scope
    )
    return _page_result(rows, total, data)


@agent_tool(
    name="hr.list_contact_departments",
    summary="统计飞书联系人中的部门总数并列出各部门联系人数量",
    input_model=ContactInput,
    result_kind="statistics",
    page_keys=("hr:employee-management:feishu-contacts",),
    risk_level="low",
    sensitivity="restricted",
    output_hint=(
        "与 hr.list_contacts 使用相同的飞书联系人数据源和数据权限。"
        "在完整可见范围内按非空原始部门名称去重，meta.total 是部门总数。"
        "data 是本页部门及联系人数；同一人可归属多个部门。"
        "追问飞书联系人一共有多少个部门时使用此工具。"
    ),
)
async def list_contact_departments(
    context: ToolContext, data: ContactInput
) -> dict[str, Any]:
    scope = await _department_scope(context, data.department)
    rows, total = await HrAgentQueryService(context.db).list_contact_departments(
        **data.model_dump(), dept_alias_set=scope
    )
    return _page_result(rows, total, data)


@agent_tool(
    name="hr.list_candidates",
    summary="查询招聘候选人",
    input_model=CandidateInput,
    method="GET",
    path="/hr/candidates",
    page_keys=("hr:recruitment",),
    risk_level="low",
    sensitivity="restricted",
)
async def list_candidates(context: ToolContext, data: CandidateInput) -> dict[str, Any]:
    rows, total = await RecruitmentService().list_candidates(**data.model_dump())
    return _page_result(rows, total, data)


@agent_tool(
    name="hr.list_onboarding",
    summary="查询授权部门入职记录",
    input_model=KeywordInput,
    method="GET",
    path="/hr/onboarding",
    page_keys=("hr:onboarding",),
    risk_level="low",
    sensitivity="restricted",
)
async def list_onboarding(context: ToolContext, data: KeywordInput) -> dict[str, Any]:
    scope = await _department_scope(context)
    rows, total = await OnboardingService().list_onboarding(
        **data.model_dump(), dept_alias_set=scope
    )
    return _page_result(rows, total, data)


@agent_tool(
    name="hr.list_offboarding",
    summary="查询授权部门离职记录",
    input_model=EmployeeRecordInput,
    method="GET",
    path="/hr/offboarding-records",
    page_keys=("hr:offboarding",),
    risk_level="low",
    sensitivity="restricted",
)
async def list_offboarding(
    context: ToolContext, data: EmployeeRecordInput
) -> dict[str, Any]:
    service = await _offboarding_service(context)
    rows, total = await service.list_records(**data.model_dump())
    return _page_result(
        [service.record_payload(record) for record in rows], total, data
    )


async def _offboarding_service(context: ToolContext) -> OffboardingRecordService:
    aliases = await _department_scope(context)
    scope = DepartmentScope(department_names=aliases) if aliases is not None else None
    return OffboardingRecordService(context.db, department_scope=scope)


@agent_tool(
    name="hr.create_offboarding_record",
    summary="登记离职待办并安排离职材料通知",
    input_model=OffboardingDraftInput,
    write=True,
    confirmation_required=True,
    runtime_write="transaction",
    workflow_allowed=False,
    method="POST",
    path="/hr/offboarding-records",
    page_keys=("hr:offboarding",),
    risk_level="medium",
    sensitivity="restricted",
    output_hint="按员工档案 ID 登记离职待办。保留员工在职状态，材料通知由后台处理。",
)
async def create_offboarding_record(
    context: ToolContext, data: OffboardingDraftInput,
) -> dict[str, str]:
    if context.confirmation_id is None:
        raise HTTPException(403, "登记离职待办需要确认")
    service = await _offboarding_service(context)
    record = await service.create_record(
        OffboardingRecordCreate(**data.model_dump(), status="在职")
    )
    return {"id": str(record.id), "status": record.status}


@agent_tool(
    name="hr.list_position_transfers",
    summary="查询授权部门岗位调动记录",
    input_model=TransferInput,
    method="GET",
    path="/hr/position-transfers",
    page_keys=("hr:position-transfer",),
    risk_level="low",
    sensitivity="restricted",
)
async def list_position_transfers(
    context: ToolContext, data: TransferInput
) -> dict[str, Any]:
    scope = await _department_scope(context)
    rows, total = await PositionTransferRecordService(context.db).list_records(
        **data.model_dump(), dept_alias_set=scope
    )
    return _page_result(rows, total, data, PositionTransferRecordResponse)


@agent_tool(
    name="hr.list_contracts",
    summary="查询授权部门已通过与已同步合同台账",
    input_model=ContractInput,
    method="GET",
    path="/hr/contracts",
    page_keys=("hr:contracts:contracts-ledger",),
    risk_level="low",
    sensitivity="restricted",
)
async def list_contracts(context: ToolContext, data: ContractInput) -> dict[str, Any]:
    scope = await _department_scope(context, data.department)
    rows, total = await HrAgentQueryService(context.db).list_contracts(
        **data.model_dump(), dept_alias_set=scope
    )
    return _page_result(rows, total, data, ContractManagementResponse)


@agent_tool(
    name="hr.list_contract_approval_results",
    summary="查询授权部门合同审批结果",
    input_model=ApprovalResultInput,
    method="GET",
    path="/hr/contracts/approval-results",
    page_keys=("hr:contracts:contract-approval-results",),
    risk_level="low",
    sensitivity="restricted",
    output_hint="只查询已经完成的通过或拒绝结果，不执行合同审批。",
)
async def list_contract_approval_results(
    context: ToolContext, data: ApprovalResultInput
) -> dict[str, Any]:
    scope = await _department_scope(context, data.department)
    rows, total = await HrAgentQueryService(context.db).list_contract_approval_results(
        **data.model_dump(), dept_alias_set=scope
    )
    return _page_result(rows, total, data)


@agent_tool(
    name="hr.list_new_employee_training",
    summary="查询授权部门已生成的新员工培训计划",
    input_model=NewTrainingInput,
    method="GET",
    path="/hr/new-employee-training/plans",
    page_keys=("hr:training:new-employee-training",),
    risk_level="low",
    sensitivity="sensitive",
    output_hint="只返回已有计划，不生成新计划，不包含未生成计划的待培训员工。",
)
async def list_new_employee_training(
    context: ToolContext, data: NewTrainingInput
) -> dict[str, Any]:
    scope = await _department_scope(context, data.department)
    rows, total = await NewEmployeeTrainingService(context.db).list_plans(
        **data.model_dump(), dept_alias_set=scope
    )
    return _page_result(rows, total, data)


@agent_tool(
    name="hr.list_employee_training_summary",
    summary="查询授权部门员工培训清单汇总",
    input_model=EmployeeTrainingInput,
    method="GET",
    path="/hr/training/employee-training-list",
    page_keys=("hr:training:employee-training-list",),
    risk_level="low",
    sensitivity="sensitive",
)
async def list_employee_training_summary(
    context: ToolContext, data: EmployeeTrainingInput
) -> dict[str, Any]:
    await _department_scope(context, data.department)
    rows = await EmployeeTrainingListService(context.db).list_employee_training_summary(
        **data.model_dump(exclude={"page", "page_size"})
    )
    start = (data.page - 1) * data.page_size
    return _page_result(rows[start : start + data.page_size], len(rows), data)


@agent_tool(
    name="hr.list_trainers",
    summary="查询授权部门培训师及签到表培训师候选",
    input_model=DepartmentInput,
    method="GET",
    path="/hr/trainers",
    page_keys=("hr:training:trainer", "hr:training:sign-in-sheet"),
    risk_level="low",
    sensitivity="sensitive",
)
async def list_trainers(context: ToolContext, data: DepartmentInput) -> dict[str, Any]:
    scope = await _department_scope(context, data.department)
    rows, total = await TrainerService(context.db).list_trainers(
        **data.model_dump(), dept_alias_set=scope
    )
    return _page_result(rows, total, data, TrainerResponse)


@agent_tool(
    name="hr.list_position_training",
    summary="查询授权部门岗位培训清单",
    input_model=PositionTrainingInput,
    method="GET",
    path="/hr/position-training-lists",
    page_keys=("hr:training:position-training",),
    risk_level="low",
    sensitivity="sensitive",
)
async def list_position_training(
    context: ToolContext, data: PositionTrainingInput
) -> dict[str, Any]:
    scope = await _department_scope(context, data.department)
    rows, total = await PositionTrainingListService(context.db).list_lists(
        **data.model_dump(), dept_alias_set=scope
    )
    return _page_result(rows, total, data, PositionTrainingListResponse)


@agent_tool(
    name="hr.list_training_plan_tracking",
    summary="查询授权部门培训计划实施跟踪记录",
    input_model=TrackingInput,
    method="GET",
    path="/hr/plan-tracking",
    page_keys=("hr:training:plan-tracking",),
    risk_level="low",
    sensitivity="sensitive",
    output_hint="只查询已有实施跟踪记录，不执行按月同步或修改完成状态。",
)
async def list_training_plan_tracking(
    context: ToolContext, data: TrackingInput
) -> dict[str, Any]:
    scope = await _department_scope(context)
    rows, total = await PlanTrackingService(context.db).list_records(
        **data.model_dump(), dept_alias_set=scope
    )
    return _page_result(rows, total, data, PlanTrackingRecordResponse)


@agent_tool(
    name="hr.review_monthly_training",
    summary="核对指定部门月度培训执行及缺失跟踪记录",
    input_model=TrainingTrackingPeriod,
    method="GET", path="/hr/plan-tracking",
    page_keys=("hr:training:plan-tracking",),
    sensitivity="sensitive",
    model_result_fields=("missing_count", "finding_counts"),
    output_hint="按部门、年、月核对计划明细、场次和跟踪记录。只读，不隐式补录。",
)
async def review_monthly_training(
    context: ToolContext, data: TrainingTrackingPeriod,
) -> dict[str, Any]:
    await _department_scope(context, data.department)
    canonical = await resolve_training_department(context.db, data.department)
    department = canonical or data.department
    await _department_scope(context, department)
    period = data.model_copy(update={"department": department})
    review = await PlanTrackingService(context.db).review_department_period(period)
    missing = [item for item in review.findings if item.status == "缺跟踪记录"]
    summary = review.summary()
    arguments = None
    display = {
        "部门": department, "年度": period.year, "月份": period.month,
        "需查看": [
            {
                "状态": item.status, "培训内容": item.title,
                "计划明细编号": str(item.plan_item_id),
            }
            for item in review.findings if item.status in {"待核实", "未完成"}
        ][:MAX_TRACKING_ADDITIONS],
    }
    if len(missing) > MAX_TRACKING_ADDITIONS:
        summary += "缺项超过本次补录上限，请在人事页面处理。"
    elif missing:
        arguments = TrainingTrackingBackfill(
            **period.model_dump(), basis=review.basis()
        ).model_dump()
        display["待补录"] = [
            {"培训内容": item.title, "计划明细编号": str(item.plan_item_id)}
            for item in missing
        ]
    elif review.plan_id:
        summary += "无可补录项目。"
    return {
        "summary": summary,
        "confirmation_arguments": arguments,
        "display_arguments": display,
        "plan_id": str(review.plan_id) if review.plan_id else None,
        "missing_count": len(missing),
        "finding_counts": {
            status: sum(item.status == status for item in review.findings)
            for status in ("缺跟踪记录", "未完成", "待核实")
        },
        "data": [item.model_dump(mode="json") for item in review.findings],
    }


def _tracking_pilot_department(_db: AsyncSession, data: BaseModel) -> str | None:
    # The backfill service matches this exact department against the annual plan.
    return data.department if isinstance(data, TrainingTrackingBackfill) else None


@agent_tool(
    name="hr.backfill_monthly_training",
    summary="补录指定部门月度培训跟踪缺项",
    input_model=TrainingTrackingBackfill,
    method="POST", path="/hr/plan-tracking",
    page_keys=("hr:training:plan-tracking",),
    write=True, runtime_write="transaction", workflow_allowed=False,
    runtime_preview="hr.review_monthly_training", sensitivity="sensitive",
    pilot_department=_tracking_pilot_department,
    output_hint=(
        "用户明确要求确认后补录缺失的跟踪行时使用。"
        "只需部门、年、月，平台会核对计划明细并生成确认项。"
        "补建的是待跟踪记录，不填写培训完成情况，无需询问实际日期或签到资料。"
    ),
)
async def backfill_monthly_training(
    context: ToolContext, data: TrainingTrackingBackfill,
) -> dict[str, list[str]]:
    if context.confirmation_id is None:
        raise HTTPException(403, "补录培训跟踪记录需要确认")
    await _department_scope(context, data.department)
    try:
        ids = await PlanTrackingService(context.db).backfill_department_period(data)
    except TrainingTrackingBasisChanged as exc:
        raise BusinessPreviewChanged() from exc
    return {"record_ids": [str(record_id) for record_id in ids]}
