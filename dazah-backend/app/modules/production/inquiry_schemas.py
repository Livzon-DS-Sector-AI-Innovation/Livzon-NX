"""Only supported predicates cross the model boundary. No table or column names."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.modules.production.insight_schemas import MAX_QUESTION_LENGTH, Strict

Dataset = Literal[
    "output",
    "ledger",
    "schedule",
    "missing",
    "anomaly",
    "daily",
    "archive",
    "photo",
    "equipment",
    "experience",
    "fa450",
    "changes",
    "receipts",
    "extract_plan",
    "reported",
    "finished",
    "confirmed",
    "unconfirmed",
    "statin",
    "inbound",
    "flow",
]
Batch = Annotated[str, Field(pattern=r"^[A-Z]{2}-?[0-9]{3,10}(/[0-9]{1,10})?$")]
Tank = Annotated[str, Field(pattern=r"^[A-Z0-9-]{1,16}$")]


class InquiryPeriod(Strict):
    start: date | None = None
    end: date | None = None

    @model_validator(mode="after")
    def ordered(self) -> "InquiryPeriod":
        if self.start and self.end and self.start > self.end:
            raise ValueError("日期范围无效")
        return self


class InquiryPlan(InquiryPeriod):
    datasets: list[Dataset] = Field(min_length=1, max_length=12)
    batches: list[
        Annotated[
            str,
            Field(
                pattern=r"^([A-Z]{2}-?([0-9]{3}-)?[0-9]{3,10}(/[0-9]{1,10})?|30[234]A-[0-9]{1,10}|[0-9]{3,16})$"
            ),
        ]
    ] = Field(default_factory=list, max_length=30)
    tanks: list[Tank] = Field(default_factory=list, max_length=20)
    group: Literal["day", "month", "year", "tank", "batch", "type"] = "batch"
    compare: InquiryPeriod | None = None
    latest: int | None = Field(default=None, ge=1, le=500, strict=True)
    stage: Literal["seed", "seed2", "ferment", "turn", "dump"] | None = None
    order: Literal["recent", "highest", "lowest"] = "recent"
    metric: Literal["sum", "average", "count"] = "sum"
    report: bool = Field(default=False, strict=True)
    calendar: Literal["accounting", "natural"] | None = None

    @model_validator(mode="after")
    def coherent(self) -> "InquiryPlan":
        if self.compare and not all(
            (self.start, self.end, self.compare.start, self.compare.end)
        ):
            raise ValueError("对比必须有两个完整区间")
        if len(set(self.datasets)) != len(self.datasets):
            raise ValueError("重复来源")
        return self


class InquiryRow(Strict):
    day: date | None
    batch: str = ""
    tank: str = ""
    kind: str
    kg: float | None = Field(default=None, allow_inf_nan=False)
    detail: str = ""


class InquiryStatistic(Strict):
    label: str
    count: int
    total: float | None
    average: float | None


class InquiryTable(Strict):
    source: Dataset
    name: str
    comparison: bool
    note: str
    stats: InquiryStatistic
    groups: list[InquiryStatistic]
    group_count: int
    rows: list[InquiryRow]


class InquiryAnswer(Strict):
    plan: InquiryPlan
    summary: str
    interpretation: str
    tables: list[InquiryTable]


class InquiryItem(Strict):
    sequence: int
    question: str
    answer: InquiryAnswer
    created_at: datetime


class InquiryHeader(Strict):
    id: UUID
    title: str
    revision: int
    updated_at: datetime


class InquiryHistory(Strict):
    threads: list[InquiryHeader]
    available: list[Dataset]
    more: bool


class InquiryDialogue(Strict):
    thread: InquiryHeader
    turns: list[InquiryItem]
    more: bool


class InquiryAsk(Strict):
    thread_id: UUID | None = None
    revision: int = Field(default=0, ge=0, strict=True)
    question: str = Field(min_length=1, max_length=MAX_QUESTION_LENGTH)


class InquiryEdit(Strict):
    revision: int = Field(ge=1, strict=True)
    title: str = Field(min_length=1, max_length=80)


class InquiryTransfer(Strict):
    sequence: int = Field(ge=1, strict=True)
    batch: Batch
