"""Contracts for the production workspaces."""

from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.core.llm import ProductionModelStatus

Source = Literal["production", "equipment", "anomaly"]
State = Literal["open", "pending", "review", "closed", "accepted"]
Outcome = Literal["确认异常", "数据填报错误", "正常生产波动", "暂时无法确认", "误报"]
Digest = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
Text = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Observation(Strict):
    batch: str
    day: date
    kg: float = Field(allow_inf_nan=False)


class Signal(Strict):
    source: Source = "production"
    kind: Literal[
        "产量波动",
        "数据核对",
        "重复排产",
        "计划风险",
        "检修记录",
        "异常登记",
        "产量漏报",
        "问数核查",
    ]
    target: str
    day: date
    title: str
    evidence: list[str]
    points: list[Observation] = Field(default_factory=list)
    baseline: float | None = None


class Finding(Strict):
    assessment: Text
    check: Text
    citations: list[Annotated[int, Field(strict=True, ge=1)]] = Field(
        min_length=1, max_length=8
    )


class Review(Strict):
    outcome: Outcome
    reason: Text
    action: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def needs_action(self) -> "Review":
        if self.outcome != "暂时无法确认" and not self.action:
            raise ValueError("请填写处理措施及结果")
        return self


class ReviewLog(Review):
    author: str
    at: datetime


class Snapshot(Strict):
    signal: Signal
    analysis: Finding | None = None
    analyzed_at: datetime | None = None
    reviews: list[ReviewLog] = Field(default_factory=list)
    approver: str | None = None
    approved_at: datetime | None = None


class Reference(Strict):
    digest: Digest
    revision: int = Field(ge=0, strict=True)


class ReviewRequest(Reference):
    review: Review


MAX_QUESTION_LENGTH = 2000


class AnalyzeRequest(Reference):
    question: str = Field(default="", max_length=MAX_QUESTION_LENGTH)


class Insight(Reference, Snapshot):
    state: State


class ExtractionOverview(Strict):
    start: date
    end: date
    planned: float | None
    reported: float | None
    inbound: float | None
    completion: float | None
    gap: float | None
    pending: int | None
    last_inbound: date | None
    ledger_synced: datetime | None
    detail_synced: datetime | None
    notices: list[str]


class Workbench(Strict):
    product: Literal["FA", "MC", "LN", "DR", "LV", "MV", "TY", "FL"]
    workshop: str
    stage: Literal["fermentation", "extraction", "premix"]
    as_of: date
    current: list[Insight]
    history: list[Insight]
    library: list[Insight]
    total: int
    current_total: int
    library_total: int
    model_status: ProductionModelStatus
    source_access: list[Source]
    can_operate: bool
    can_approve: bool
    can_export: bool
    can_delete: bool = False
    plan_available: bool
    output_count: int
    extraction: ExtractionOverview | None = None


class AnalysisResult(Strict):
    finding: Finding
    revision: int
