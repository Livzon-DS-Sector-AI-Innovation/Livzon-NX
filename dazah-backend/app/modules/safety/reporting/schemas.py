from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from .catalog import NODES, HazardNode

People = Annotated[list[UUID], Field(max_length=50)]
Name = Annotated[str, Field(min_length=1, max_length=80)]
Mode = Literal["停用", "测试", "正式"]
Level = Literal["一般", "重大"]
Sheet = Literal[
    "reports",
    "rectifications",
    "rewards",
    "dispatch",
    "submissions",
    "reviews",
    "awards",
]
Phase = Literal[
    "草稿",
    "待配置核查",
    "待核查",
    "待分配",
    "待派单",
    "待整改",
    "待复核",
    "待核奖",
    "待通知",
    "未通过",
    "已闭环",
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class HazardPerson(Strict):
    id: UUID
    name: str
    department: str
    employee_no: str


class HazardDirectory(Strict):
    people: list[HazardPerson]
    visible: int
    importable: int
    can_import: bool
    revision: str


class HazardDirectoryImport(Strict):
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class HazardWorkshop(Strict):
    name: Name
    checkers: People
    leaders: People


class HazardNodeSetting(Strict):
    title: Name
    message: str = Field(max_length=400)
    copy_to: People


class HazardInsertion(HazardNodeSetting):
    id: UUID
    after: str
    when: Literal["全部", "一般", "重大"]


class HazardBot(Strict):
    app_id: str = Field(pattern=r"^cli_[A-Za-z0-9_-]{1,96}$")
    name: Name


class HazardFlowConfig(Strict):
    version: int = Field(ge=0)
    mode: Mode
    notify_on_rejection: bool = Field(default=False, strict=True)
    apps: list[HazardBot] = Field(default_factory=list, max_length=1)
    rejection_message: str = Field(default="", max_length=400)
    testers: People
    workshops: list[HazardWorkshop] = Field(max_length=100)
    alerts: People
    exceptions: People
    general: People
    major: People
    settings: dict[str, HazardNodeSetting]
    additions: list[HazardInsertion] = Field(max_length=150)

    @classmethod
    def empty(cls) -> Self:
        return cls(
            version=0,
            mode="停用",
            testers=[],
            workshops=[],
            alerts=[],
            exceptions=[],
            general=[],
            major=[],
            settings={},
            additions=[],
        )

    def assignments(self) -> list[list[UUID]]:
        return [
            self.testers,
            self.alerts,
            self.exceptions,
            self.general,
            self.major,
            *(w.checkers for w in self.workshops),
            *(w.leaders for w in self.workshops),
            *(s.copy_to for s in self.settings.values()),
            *(s.copy_to for s in self.additions),
        ]

    @model_validator(mode="after")
    def valid(self) -> Self:
        if len(set(w.name for w in self.workshops)) != len(self.workshops):
            raise ValueError("同一车间只能配置一次")
        if any(len(set(ids)) != len(ids) for ids in self.assignments()):
            raise ValueError("人员重复")
        if self.mode != "停用" and not self.workshops:
            raise ValueError("请先配置车间")
        if self.mode == "测试" and not self.testers:
            raise ValueError("测试模式须指定测试人")
        if self.mode == "正式" and not all(
            (self.general, self.major, self.exceptions, self.alerts)
        ):
            raise ValueError("请配置核定人、提醒人和异常接收人")
        if self.settings.keys() - NODES.keys() or len(
            {a.id for a in self.additions}
        ) != len(self.additions):
            raise ValueError("无效节点")
        if any(
            a.after not in NODES or not a.copy_to or not a.message
            for a in self.additions
        ):
            raise ValueError("通知须指定有效的前置节点、内容和接收人")
        return self


class HazardFlowUpdate(HazardFlowConfig):
    # Only the credential service sees secrets. They never enter flow snapshots.
    app_secret: SecretStr | None = Field(default=None, exclude=True, repr=False)

    @model_validator(mode="after")
    def validate_secret(self) -> Self:
        if self.app_secret is not None and (
            not self.apps
            or not 1 <= len(self.app_secret.get_secret_value().strip()) <= 512
        ):
            raise ValueError("请核对自建应用凭证")
        return self


class HazardDesigner(Strict):
    flow: HazardFlowConfig
    bot_connected: bool = False
    people: list[HazardPerson]
    stages: list[str]
    nodes: list[HazardNode]


class HazardActivity(Strict):
    at: datetime
    actor: str
    action: str
    round_no: int
    steps: list[str]
    remark: str = ""
    measures: str = ""
    control: str = ""
    photos: list[UUID] = Field(default_factory=list)
    receipt: UUID | None = None
    task_id: UUID | None = None
    receipt_id: UUID | None = None


class HazardState(Strict):
    level: Level = "一般"
    place: str = ""
    description: str = ""
    reporter: UUID
    reporter_department: str = ""
    reporter_position: str = ""
    initial_code: UUID | None = None
    names: dict[UUID, str]
    before: list[UUID] = Field(default_factory=list)
    initial: list[UUID] = Field(default_factory=list)
    checker: UUID | None = None
    leaders: list[UUID] = Field(default_factory=list)
    workers: list[UUID] = Field(default_factory=list)
    assignees: list[UUID] = Field(default_factory=list)
    order: UUID | None = None
    due: date | None = None
    round_no: int = 0
    task: UUID | None = None
    receipt: UUID | None = None
    award: UUID | None = None
    amount: str | None = None
    activity: list[HazardActivity] = Field(default_factory=list)


class HazardSummary(Strict):
    id: UUID
    created_at: datetime
    workshop: str
    phase: Phase
    mode: Mode
    level: Level
    place: str
    description: str
    reporter: str
    pending: list[str]
    round_no: int
    due: date | None
    amount: str | None
    failed: int
    reported_at: datetime
    reporter_department: str
    reporter_position: str
    before: list[UUID]
    initial: list[str]
    checker: str
    initial_code: UUID | None
    checker_id: UUID | None
    initial_result: Literal["符合要求", "不符合要求"] | None
    check_reason: str
    leaders: list[str]
    workers: list[str]
    dispatched_at: datetime | None
    submission: HazardActivity | None
    reviewed_at: datetime | None
    review_result: Literal["符合要求", "不符合要求", "退回补充"] | None
    return_reason: str
    closed_at: datetime | None
    award: UUID | None
    awarded_at: datetime | None
    awarded_by: str
    award_receipt: UUID | None
    notified_at: datetime | None
    receipt_index: int | None
    receipt_row: HazardActivity | None


class HazardDelivery(Strict):
    title: str
    recipient: str
    status: str
    sent_at: datetime | None
    error: str


class HazardDetail(HazardSummary):
    order: UUID | None
    activity: list[HazardActivity]
    deliveries: list[HazardDelivery]


class HazardPage(Strict):
    items: list[HazardSummary]
    total: int
    can_manage: bool
