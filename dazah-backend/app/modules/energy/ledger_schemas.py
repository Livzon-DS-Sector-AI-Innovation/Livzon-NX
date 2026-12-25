"""Validated contracts for native metering, entry, reporting and notifications."""

import re
from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AliasChoices,
    AliasPath,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    PrivateAttr,
    model_validator,
)

from app.modules.energy.ledger_source_policy import manual_input_allowed

EnergyCategory = Literal[
    "drinking_water",
    "chilled_water",
    "steam",
    "circulating_water",
    "air",
    "electricity",
]
EntryDataset = Literal["饮用水码", "冰水码", "蒸汽码", "循环水码", "空气码", "电量"]
ReportScope = Literal["source", "detail", "plant", "check"]
Amount = Annotated[Decimal, Field(max_digits=28, decimal_places=8, allow_inf_nan=False)]
PositiveAmount = Annotated[Amount, Field(ge=0)]
Clock = Annotated[str, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]


class LedgerSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MeterDefinition(LedgerSchema):
    code: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=160)
    category: EnergyCategory
    area: str = Field(min_length=1, max_length=100)
    workshop: str = Field(default="", max_length=100)
    # Retained as descriptive metadata for historical rows. Energy no longer
    # applies department data scopes; new imports leave this blank.
    department: str = Field(default="", max_length=100)
    unit: str = Field(min_length=1, max_length=24)
    reading_type: Literal["counter", "direct"] = "counter"
    frequency: Literal["daily", "monthly"] = "daily"
    multiplier: Amount = Field(default=Decimal(1), gt=0)
    precision: int = Field(default=3, ge=0, le=8)
    report_scope: ReportScope = "source"
    active_from: date
    active_to: date | None = None
    enabled: bool = False
    temperature: str = Field(default="", max_length=40)
    quantity_kind: Literal["volume", "heat", "mass", "electricity"] = "volume"
    warning_limit: PositiveAmount | None = None
    source_sheet: str = Field(default="", max_length=100)
    source_column: int | None = Field(default=None, ge=2, le=16384)
    source_label_repeated: bool = False
    notes: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def validate_period(self) -> "MeterDefinition":
        if self.active_to is not None and self.active_to < self.active_from:
            raise ValueError("结束日期不能早于启用日期")
        if self.category == "electricity" and self.reading_type != "direct":
            raise ValueError("电量按每日直接用量录入")
        if self.reading_type == "direct" and self.frequency != "daily":
            raise ValueError("直接用量按日填写；月底抄表请配置累计表码")
        return self


class MeterWrite(LedgerSchema):
    definition: MeterDefinition
    version: int = Field(default=0, ge=0)
    reason: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def validate_input_boundary(self) -> "MeterWrite":
        if self.definition.enabled and not manual_input_allowed(
            self.definition.source_sheet,
            self.definition.name,
            self.definition.reading_type,
            self.definition.category,
        ):
            raise ValueError(
                "人工计量点只接受五类累计表码和当日电量；汇总及差额须自动计算"
            )
        return self


class MeterResponse(LedgerSchema):
    id: UUID
    version: int
    definition: MeterDefinition


class RuleTerm(LedgerSchema):
    metric_key: str = Field(
        min_length=1, max_length=100, pattern=r"^(point|rule):[a-zA-Z0-9_-]+$"
    )
    coefficient: Amount = Decimal(1)


class RuleDefinition(LedgerSchema):
    code: str = Field(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")
    name: str = Field(min_length=1, max_length=160)
    category: EnergyCategory
    unit: str = Field(min_length=1, max_length=24)
    workshop: str = Field(default="", max_length=100)
    department: str = Field(default="", max_length=100)
    report_scope: ReportScope = "detail"
    quantity_kind: Literal["volume", "heat", "mass", "electricity", "ratio"] = "volume"
    temperature: str = Field(default="", max_length=40)
    operation: Literal["sum", "ratio"] = "sum"
    frequency: Literal["daily", "monthly"] = "daily"
    terms: list[RuleTerm] = Field(min_length=1, max_length=100)
    active_from: date
    active_to: date | None = None
    enabled: bool = False
    notes: str = Field(default="", max_length=2000)
    source_sheet: str = Field(default="", max_length=100)
    source_column: int | None = Field(default=None, ge=2, le=16384)

    @model_validator(mode="after")
    def validate_operation(self) -> "RuleDefinition":
        if self.source_sheet == "电量" and self.name.split("·")[-1].strip() in {
            "其他",
            "差额",
            "差值",
        }:
            self.report_scope = "check"
        if self.operation == "ratio" and (
            len(self.terms) != 2 or self.quantity_kind != "ratio"
        ):
            raise ValueError("占比必须配置分子、分母两个来源，指标类型选择占比")
        if self.operation == "sum" and self.quantity_kind == "ratio":
            raise ValueError("占比指标须使用占比计算")
        if self.active_to is not None and self.active_to < self.active_from:
            raise ValueError("结束日期不能早于启用日期")
        return self


class RuleWrite(LedgerSchema):
    definition: RuleDefinition
    version: int = Field(default=0, ge=0)
    reason: str = Field(default="", max_length=1000)


class RuleResponse(LedgerSchema):
    id: UUID
    version: int
    definition: RuleDefinition


class ReadingException(LedgerSchema):
    kind: Literal["replacement", "reset", "rollover"]
    previous_final: PositiveAmount
    new_initial: PositiveAmount
    reason: str = Field(min_length=1, max_length=1000)


class UsageRow(LedgerSchema):
    id: UUID
    metric_key: str
    usage_date: date
    name: str
    category: EnergyCategory
    unit: str
    workshop: str
    department: str
    report_scope: ReportScope
    quantity_kind: str
    temperature: str
    calculated_value: Decimal | None
    effective_value: Decimal | None
    status: str
    provenance: dict[str, JsonValue]


class UsageReviewPeriod(LedgerSchema):
    start_date: date
    end_date: date
    reason: str = Field(min_length=1, max_length=2000)
    source: str = Field(min_length=1, max_length=2000)
    reported_values: dict[date, Decimal] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_period(self) -> "UsageReviewPeriod":
        if (
            self.end_date < self.start_date
            or (self.end_date - self.start_date).days > 365
        ):
            raise ValueError("待确认区间须按先后顺序且最多覆盖一年")
        if any(
            not self.start_date <= day <= self.end_date for day in self.reported_values
        ):
            raise ValueError("原表结果日期必须在待确认区间内")
        if any(
            not value.is_finite() or abs(value) >= Decimal("1e20")
            for value in self.reported_values.values()
        ):
            raise ValueError("原表结果超出计量范围")
        return self


class UsageReview(LedgerSchema):
    dataset: str = Field(min_length=1, max_length=100)
    column: int = Field(ge=2, le=16384)
    periods: list[UsageReviewPeriod] = Field(default_factory=list, max_length=100)

    def evidence_on(self, day: date) -> list[dict[str, JsonValue]]:
        return [
            {
                "reason": period.reason,
                "source": period.source,
                "dataset": self.dataset,
                "column": self.column,
                "reported_value": str(period.reported_values[day])
                if day in period.reported_values
                else None,
            }
            for period in self.periods
            if period.start_date <= day <= period.end_date
        ]


class ReportBasisNode(LedgerSchema):
    node_id: str
    parent_id: str | None = None
    name: str
    source_sheet: str = ""
    source_column: str = ""
    reading_type: str = ""
    operation: str = ""
    coefficient: Decimal = Decimal(1)
    value: Decimal | None = None
    calculated_value: Decimal | None = None
    status: str
    reading_dates: list[str] = Field(default_factory=list)
    reading_values: list[str | None] = Field(default_factory=list)
    multiplier: str = "1"
    note: str = ""


class ReportBasis(LedgerSchema):
    usage_date: date
    nodes: list[ReportBasisNode]


class ReportTotal(LedgerSchema):
    category: EnergyCategory
    unit: str
    quantity_kind: str
    temperature: str
    value: Decimal | None
    expected_count: int
    available_count: int
    basis: ReportBasis | None = None


class ReportTrend(ReportTotal):
    usage_date: date


class ReportDistribution(ReportTotal):
    workshop: str


class PeriodMetric(LedgerSchema):
    metric_key: str
    name: str
    unit: str
    value: Decimal | None
    status: str
    quantity_kind: str = "volume"


class ReportResponse(LedgerSchema):
    start_date: date
    end_date: date
    status: Literal["complete", "partial", "pending"]
    rows: list[UsageRow]
    totals: list[ReportTotal]
    trend: list[ReportTrend] = Field(default_factory=list)
    distribution: list[ReportDistribution] = Field(default_factory=list)
    period_metrics: list[PeriodMetric] = Field(default_factory=list)
    total_count: int
    latest_complete_date: date | None = None
    entry_total: int = 0
    entry_completed: int = 0
    quality_counts: dict[str, int] = Field(default_factory=dict)


class WorkbookDataset(LedgerSchema):
    name: str
    kind: Literal["reading", "usage", "mixed"]
    custom: bool | None = None
    feishu_configured: bool | None = None


class DirectReadingItem(LedgerSchema):
    point_id: UUID
    reading_id: UUID | None = None
    name: str
    unit: str
    precision: int
    value: Decimal | None = None
    draft_value: Decimal | None = None
    version: int = 0


class DirectReadingResponse(LedgerSchema):
    reading_date: date
    dataset: str
    items: list[DirectReadingItem]


class DirectReadingValue(LedgerSchema):
    point_id: UUID
    value: PositiveAmount
    version: int = Field(ge=0)


class DirectReadingWrite(LedgerSchema):
    reading_date: date
    dataset: str = Field(min_length=1, max_length=100)
    values: list[DirectReadingValue] = Field(min_length=1, max_length=200)
    draft: bool = False
    reason: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def unique_fields(self) -> "DirectReadingWrite":
        if len({item.point_id for item in self.values}) != len(self.values):
            raise ValueError("同一原始字段不能重复提交")
        return self


class EnergyApiResponse[ResponseData](BaseModel):
    code: int = 200
    message: str = "success"
    data: ResponseData
    meta: dict[str, object] | None = None


class WorkbookColumn(LedgerSchema):
    key: str
    label: str
    unit: str
    value_kind: Literal["reading", "usage"]
    quantity_kind: str
    feishu_input: bool | None = None


class WorkbookCell(LedgerSchema):
    value: Decimal | None = None
    calculated_value: Decimal | None = None
    status: str
    trace_id: UUID | None = None
    reading_id: UUID | None = None
    provenance: dict[str, JsonValue] = Field(default_factory=dict)
    edit_input: "WorkbookInput | None" = None


class WorkbookDay(LedgerSchema):
    date: date
    cells: dict[str, WorkbookCell]


class WorkbookReport(LedgerSchema):
    year: int
    month: int
    dataset: str
    columns: list[WorkbookColumn]
    rows: list[WorkbookDay]
    available_count: int
    expected_count: int
    numbers_only: bool = False
    custom: bool | None = None
    edit_version: int | None = None
    _template_headers: list[str] = PrivateAttr(default_factory=list)
    _source_headers: list[str] = PrivateAttr(default_factory=list)


class WorkbookPeriod(LedgerSchema):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)


class WorkbookCreate(WorkbookPeriod):
    name: str = Field(min_length=1, max_length=31)


class WorkbookFieldEdit(LedgerSchema):
    column: int = Field(ge=2, le=200)
    label: str = Field(min_length=1, max_length=120, pattern=r"^[^\x00-\x1f]*$")
    unit: str = Field(default="", max_length=30, pattern=r"^[^\x00-\x1f]*$")
    feishu_input: bool = False
    create: bool = False


class WorkbookInput(LedgerSchema):
    model_config = ConfigDict(str_strip_whitespace=False)

    kind: Literal["number", "text", "formula", "blank"]
    content: str = Field(
        default="", max_length=2048, pattern=r"^[^\x00-\x08\x0b\x0c\x0e-\x1f]*$"
    )

    @model_validator(mode="after")
    def validate_content(self) -> "WorkbookInput":
        if self.kind == "number":
            if not re.fullmatch(
                r"[+-]?(?:\d{1,20}(?:\.\d{0,8})?|\.\d{1,8})", self.content
            ):
                raise ValueError("请输入最多 20 位整数和 8 位小数")
        if self.kind == "formula" and (
            not self.content.startswith("=") or not self.content[1:].strip()
        ):
            raise ValueError("公式必须以 = 开头并包含表达式")
        if self.kind == "blank" and self.content:
            raise ValueError("空白单元格不能包含值")
        return self


class WorkbookCellEdit(LedgerSchema):
    day: int = Field(ge=1, le=31)
    column: int = Field(ge=2, le=200)
    input: WorkbookInput | None


class WorkbookEdit(WorkbookPeriod):
    dataset: str = Field(min_length=1, max_length=100)
    version: int = Field(ge=0)
    fields: list[WorkbookFieldEdit] = Field(default_factory=list, max_length=199)
    cells: list[WorkbookCellEdit] = Field(default_factory=list, max_length=6200)
    reason: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def unique_targets(self) -> "WorkbookEdit":
        if not self.fields and not self.cells:
            raise ValueError("请至少修改一个字段或单元格")
        if len({field.column for field in self.fields}) != len(self.fields):
            raise ValueError("同一字段不能重复修改")
        if len({(cell.day, cell.column) for cell in self.cells}) != len(self.cells):
            raise ValueError("同一单元格不能重复修改")
        return self


class WorkbookChange(LedgerSchema):
    version: int
    source: str
    before: str | None
    after: str | None
    reason: str
    actor: str
    created_at: datetime


class WorkbookHistory(LedgerSchema):
    original: WorkbookCell
    changes: list[WorkbookChange]


class RevisionResponse(LedgerSchema):
    id: UUID
    entity_kind: str
    entity_id: UUID
    version: int
    payload: dict[str, JsonValue]
    reason: str
    created_by: UUID | None
    created_at: datetime


class BotDefinition(LedgerSchema):
    app_id: str = Field(default="", max_length=128)
    base_url: str = Field(
        default="", max_length=500, description="可选的 HTTPS 网页跳转地址"
    )
    enabled: bool = False

    @model_validator(mode="after")
    def validate_url(self) -> "BotDefinition":
        from urllib.parse import urlsplit

        parsed = urlsplit(self.base_url)
        if self.base_url and (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("填写无账号、查询参数的 HTTPS 平台访问地址")
        if self.enabled and not self.app_id:
            raise ValueError("启用机器人前须配置应用 App ID")
        return self


class BotWrite(LedgerSchema):
    definition: BotDefinition
    app_secret: str | None = Field(default=None, max_length=1024)
    version: int = Field(default=0, ge=0)


class BotResponse(LedgerSchema):
    definition: BotDefinition
    secret_configured: bool
    version: int = 0


class NotificationResponse(LedgerSchema):
    failed_values: list[str] | None = None
    id: UUID
    status: str
    attempts: int
    message_id: str | None
    error: str | None
    next_attempt_at: datetime | None
    sent_at: AwareDatetime | None = Field(
        default=None,
        validation_alias=AliasChoices("sent_at", AliasPath("definition", "sent_at")),
    )
    saved_at: AwareDatetime | None = Field(
        default=None,
        validation_alias=AliasChoices("saved_at", AliasPath("definition", "saved_at")),
    )
    dataset: str | None = None
    reading_date: date | None = None
    recipient_name: str | None = None
    is_entry_card: bool = False
    receipt_status: Literal["pending", "failed"] | None = None
    part_number: int | None = Field(default=None, ge=1)
    part_count: int | None = Field(default=None, ge=2)


class EntryCardAssignment(LedgerSchema):
    recipient_id: UUID
    point_ids: list[UUID] = Field(min_length=1)


class EntryCardRouting(LedgerSchema):
    recipient_id: UUID | None = None
    assignments: list[EntryCardAssignment] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_assignments(self) -> "EntryCardRouting":
        if self.recipient_id is not None and self.assignments:
            raise ValueError("请选择整表发送或按字段分配")
        if len({item.recipient_id for item in self.assignments}) != len(
            self.assignments
        ):
            raise ValueError("同一收件人的字段应合并为一组")
        point_ids = [
            point_id for item in self.assignments for point_id in item.point_ids
        ]
        if len(set(point_ids)) != len(point_ids):
            raise ValueError("同一字段只能分配给一位收件人")
        return self


class EntryCardSchedule(EntryCardRouting):
    dataset: EntryDataset
    send_time: Clock | None = None
    previous_day: bool = False


class DatedEntryCardSchedule(EntryCardSchedule):
    send_date: date


TemplateName = Annotated[str, Field(min_length=1, max_length=40)]


class EntryCardTemplate(LedgerSchema):
    name: TemplateName
    field_month: date | None = None
    schedule: EntryCardSchedule
    daily_schedules: list[EntryCardSchedule] = Field(
        default_factory=list, max_length=31
    )


class EntryCardTemplateChange(LedgerSchema):
    name: TemplateName
    action: Literal["save", "delete"]
    field_month: date = Field(ge=date(2000, 1, 1), le=date(2100, 12, 31))


class EntryCardSettingsWrite(LedgerSchema):
    template: EntryCardTemplateChange | None = None
    apply_template: TemplateName | None = None
    send_dates: list[date] = Field(default_factory=list, max_length=31)
    restore_default: bool = Field(default_factory=bool)
    schedules: list[EntryCardSchedule] = Field(max_length=31)
    version: int = Field(ge=0)

    @model_validator(mode="after")
    def unique_datasets(self) -> "EntryCardSettingsWrite":
        if self.template:
            if self.send_dates or self.restore_default or self.apply_template:
                raise ValueError("模板操作不能同时修改排班")
            if self.template.action == "delete":
                if len(self.schedules) != 1:
                    raise ValueError("删除模板必须指定一张表")
            elif (
                len(self.schedules)
                != monthrange(
                    self.template.field_month.year, self.template.field_month.month
                )[1]
            ):
                raise ValueError("排班天数与模板月份不匹配")
            elif len({item.dataset for item in self.schedules}) != 1 or any(
                not item.send_time or not (item.recipient_id or item.assignments)
                for item in self.schedules
            ):
                raise ValueError("请为同一张表完整填写 28 至 31 天的排班")
            return self
        if self.apply_template and (not self.send_dates or self.restore_default):
            raise ValueError("应用模板必须选择目标日期")
        if len(self.schedules) > 6:
            raise ValueError("最多配置六张表")
        if self.send_dates:
            if len(self.schedules) != 1 or len(set(self.send_dates)) != len(
                self.send_dates
            ):
                raise ValueError("按日配置时请选择一张表和不重复的发送日期")
            if len({(day.year, day.month) for day in self.send_dates}) != 1:
                raise ValueError("请在同一个月内选择发送日期")
            plan = self.schedules[0]
            # An explicitly empty override suppresses the daily plan. Missing
            # fields alone must never turn an incomplete request into a stop.
            stopped = (
                {"send_time", "recipient_id", "assignments"} <= plan.model_fields_set
                and plan.send_time is None
                and plan.recipient_id is None
                and not plan.assignments
                and not plan.previous_day
            )
            if (
                not self.apply_template
                and not self.restore_default
                and not stopped
                and (not plan.send_time or not (plan.recipient_id or plan.assignments))
            ):
                raise ValueError("请选择收件人和发送时间")
        elif self.restore_default:
            raise ValueError("请选择要恢复日常计划的发送日期")
        if len({item.dataset for item in self.schedules}) != len(self.schedules):
            raise ValueError("同一原始表只能配置一条发送计划")
        return self


class EntryCardPerson(LedgerSchema):
    id: UUID
    name: str
    department: str


class EntryCardFieldOption(LedgerSchema):
    point_id: UUID
    name: str
    unit: str
    column: int | None = None


class EntryCardDayProgress(LedgerSchema):
    send_date: date
    total: int = Field(ge=1)
    completed: int = Field(ge=0)
    failed: int = Field(ge=0)
    pending: int = Field(ge=0)


class EntryCardSettings(LedgerSchema):
    templates: list[EntryCardTemplate] = Field(default_factory=list)
    version: int = Field(ge=0)
    schedules: list[EntryCardSchedule] = Field(max_length=6)
    dated_schedules: list[DatedEntryCardSchedule] = Field(default_factory=list)
    people: list[EntryCardPerson]
    field_options: dict[str, list[EntryCardFieldOption]] = Field(default_factory=dict)


class NotificationReview(LedgerSchema):
    action: Literal["resend", "dismiss", "save"]
    reason: str = Field(min_length=1, max_length=300)


class EntryCardSend(EntryCardRouting):
    request_id: UUID | None = None
    dataset: str = Field(min_length=1, max_length=100)
    reading_date: date
    recipient_id: UUID | None = Field(
        default=None,
        description="整表发送的收件人。收件人和字段分配均省略时，使用已保存的填报计划",
    )


class EntryCardSendResponse(NotificationResponse):
    queued_count: int = Field(ge=1)


class ImportMapping(LedgerSchema):
    sheet: str = Field(min_length=1, max_length=100)
    column: int = Field(ge=2, le=16384)
    point_id: UUID


class ImportConfirm(LedgerSchema):
    mappings: list[ImportMapping] = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=1000)


class WorkbookNumberWrite(LedgerSchema):
    dataset: str = Field(min_length=1, max_length=100)
    date: date
    column: int = Field(ge=2, le=200)
    version: int = Field(ge=0)
    value: Decimal = Field(
        allow_inf_nan=False, ge=Decimal("-1e308"), le=Decimal("1e308")
    )
    reason: str = Field(default="", max_length=1000)


class NumberImportConfirm(LedgerSchema):
    reason: str = Field(min_length=1, max_length=1000)


class ImportResponse(LedgerSchema):
    id: UUID
    status: str
    payload: dict[str, JsonValue]


class LedgerOptions(LedgerSchema):
    is_manager: bool
    people: list[dict[str, str]]
