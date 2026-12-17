"""Livzon read access to the native energy ledger."""

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.modules.agent.tools import ToolContext, agent_tool
from app.modules.energy.ledger_service import EnergyLedgerService
from app.modules.energy.ledger_source_policy import DAILY_USAGE_SHEET
from app.modules.energy.ledger_workbook import (
    EnergyWorkbookService,
    MonthlyWorkbookSummary,
)
from app.modules.energy.metrics import (
    DEFINITIONS,
    FORECAST,
    ElectricityAnalysis,
    ForecastQuery,
)
from app.shared.metric_history import MetricReport, PeriodQuery


class MonthlyEnergyReportInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)
    dataset: str = Field(
        default=DAILY_USAGE_SHEET,
        min_length=1,
        max_length=100,
        description=(
            "全厂能耗使用日用量，键 6 为全厂电量。电量表为分项，车间明细用车间表名。"
        ),
    )
    column_key: str | None = Field(
        default=None,
        pattern=r"^[1-9][0-9]{0,4}$",
        description="可选。填写报表列键查询单列，未知时留空。",
    )
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=10)


@agent_tool(
    name="energy.get_monthly_report",
    summary="查询原生能源台账月报，含全厂月用电量、能源用量、车间明细和表码",
    input_model=MonthlyEnergyReportInput,
    method="GET",
    path="/energy/reporting/workbook",
    page_keys=("energy:reports",),
    write=False,
    risk_level="low",
    result_kind="statistics",
    output_schema=MonthlyWorkbookSummary.model_json_schema(),
    output_hint=(
        "默认日用量。全厂月用电量取日用量表电量列（键 6），不要加总电量分表的各列。"
        "subtotal 仅汇总本列有效日期。partial 只能称为已取得天数小计，"
        "no_data 或空列不得报成零。表码和占比不求和。"
    ),
)
async def get_monthly_report(
    context: ToolContext,
    data: MonthlyEnergyReportInput,
) -> dict[str, JsonValue]:
    workbook = EnergyWorkbookService(EnergyLedgerService(context.db, context.user))
    result = await workbook.monthly_summary(
        data.year,
        data.month,
        data.dataset,
        column_key=data.column_key,
        page=data.page,
        page_size=data.page_size,
    )
    if any(column.key == "6" for column in result.columns):
        analysis = ElectricityAnalysis(context.db, context.user)
        analysis.workbook = workbook
        await analysis.record_report(result)
    return result.model_dump(mode="json")


@agent_tool(
    name="energy.get_electricity_trend",
    summary="全厂用电量、月度趋势、环比增长、日均用电、缺失日期和历史指标版本",
    input_model=PeriodQuery, method="TOOL", path="/energy/reporting/workbook",
    page_keys=("energy:reports",), write=False, risk_level="low",
    workflow_allowed=False, result_kind="statistics",
    output_schema={
        **MetricReport.model_json_schema(),
        "x-metrics": DEFINITIONS,
        "x-metric-scope": "not_applicable",
    },
    output_hint=(
        "只使用日用量第6列，缺日仅报告小计。单位为空时保留原表数值，"
        "禁止换算。history 查询历史版本。"
    ),
)
async def get_electricity_trend(
    context: ToolContext, data: PeriodQuery,
) -> dict[str, JsonValue]:
    result = await ElectricityAnalysis(context.db, context.user).trend(data)
    return result.model_dump(mode="json")


@agent_tool(
    name="energy.get_electricity_forecast",
    summary="统计估算全厂下月用电量，回测、历史预测版本及预测与实际用电误差",
    input_model=ForecastQuery, method="TOOL", path="/energy/reporting/workbook",
    page_keys=("energy:reports",), write=False, risk_level="low",
    workflow_allowed=False, result_kind="statistics",
    output_schema={
        **MetricReport.model_json_schema(),
        "x-metrics": FORECAST,
        "x-metric-scope": "not_applicable",
    },
    output_hint=(
        "next 为下月统计估算，versions 为历史预测，errors 为已核对误差。"
        "不可用时列明原因，禁止自行预测或调整计划。"
    ),
)
async def get_electricity_forecast(
    context: ToolContext, data: ForecastQuery,
) -> dict[str, JsonValue]:
    result = await ElectricityAnalysis(context.db, context.user).forecast(data)
    return result.model_dump(mode="json")
