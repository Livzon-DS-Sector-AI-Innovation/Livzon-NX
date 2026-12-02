"""Validation Audit schemas."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# ── 枚举 ──────────────────────────────────────────────────


class AuditMode(StrEnum):
    PROTOCOL = "protocol"
    REPORT = "report"
    PROTOCOL_REPORT = "protocol_report"


class TaskStatus(StrEnum):
    DRAFT = "draft"
    UPLOADED = "uploaded"
    PARSING = "parsing"
    AUDITING = "auditing"
    COMPLETED = "completed"
    FAILED = "failed"


class TaskConclusion(StrEnum):
    PASS = "pass"
    CONDITIONAL_PASS = "conditional_pass"
    FAIL = "fail"


class FileType(StrEnum):
    PROTOCOL = "protocol"
    REPORT = "report"
    ATTACHMENT = "attachment"


class ParseStatus(StrEnum):
    PENDING = "pending"
    PARSING = "parsing"
    COMPLETED = "completed"
    FAILED = "failed"


class IssueType(StrEnum):
    SERIOUS = "serious"
    GENERAL = "general"
    SUGGESTION = "suggestion"


class ValidationAuditErrorCode(StrEnum):
    FILE_LIMIT = "VALIDATION_AUDIT_FILE_LIMIT"
    NO_FILES = "VALIDATION_AUDIT_NO_FILES"
    FILE_UNREADABLE = "VALIDATION_AUDIT_FILE_UNREADABLE"
    NO_PARSED_FILES = "VALIDATION_AUDIT_NO_PARSED_FILES"
    REQUIRED_FILES = "VALIDATION_AUDIT_REQUIRED_FILES"
    CROSS_FILES_REQUIRED = "VALIDATION_AUDIT_CROSS_FILES_REQUIRED"


class ValidationAuditErrorDetail(BaseModel):
    error_code: ValidationAuditErrorCode


class ValidationAuditErrorResponse(BaseModel):
    code: int
    message: str
    detail: ValidationAuditErrorDetail | str | None = None


class ValidationAuditUploadSuccess(BaseModel):
    status: Literal["success"]
    filename: str
    file_id: UUID
    file_size: int


class ValidationAuditUploadFailure(BaseModel):
    status: Literal["failed"]
    filename: str
    status_code: int
    error: str


# ── Task ──────────────────────────────────────────────────


class ValidationAuditTaskCreate(BaseModel):
    """创建审核任务"""

    task_name: str = Field(..., max_length=300, description="任务名称")
    product_name: str = Field(..., max_length=200, description="品种名称")
    method_name: str = Field(..., max_length=300, description="方法名称")
    source_company: str = Field(..., max_length=300, description="来源公司")
    audit_mode: AuditMode = Field(..., description="审核模式")


class ValidationAuditTaskUpdate(BaseModel):
    """更新审核任务"""

    task_name: str | None = Field(None, max_length=300, description="任务名称")
    product_name: str | None = Field(None, max_length=200, description="品种名称")
    method_name: str | None = Field(None, max_length=300, description="方法名称")
    source_company: str | None = Field(None, max_length=300, description="来源公司")
    audit_mode: AuditMode | None = Field(None, description="审核模式")


class ValidationAuditTaskResponse(BaseModel):
    """审核任务详情"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_name: str
    product_name: str
    method_name: str
    source_company: str
    audit_mode: str
    status: str
    conclusion: str | None = None
    risk_level: str | None = None
    serious_count: int = 0
    general_count: int = 0
    suggestion_count: int = 0
    compliant_count: int = 0
    non_compliant_count: int = 0
    created_at: datetime
    updated_at: datetime


class ValidationAuditTaskListItem(BaseModel):
    """审核任务列表项"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_name: str
    product_name: str
    source_company: str
    audit_mode: str
    status: str
    conclusion: str | None = None
    serious_count: int = 0
    general_count: int = 0
    suggestion_count: int = 0
    created_at: datetime


# ── File ──────────────────────────────────────────────────


class ValidationAuditFileResponse(BaseModel):
    """审核文件详情"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_id: UUID
    file_type: str
    original_filename: str
    file_size: int
    parse_status: str
    created_at: datetime


class ValidationAuditFileListItem(BaseModel):
    """审核文件列表项"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    file_type: str
    original_filename: str
    file_size: int
    parse_status: str
    created_at: datetime
    selected_for_audit: bool


# ── Issue ─────────────────────────────────────────────────


class ValidationAuditIssueResponse(BaseModel):
    """审核问题详情"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_id: UUID
    report_id: UUID | None = None
    file_id: UUID | None = None
    issue_no: str
    dimension: str
    check_item: str
    description: str
    suggestion: str | None = None
    issue_type: str
    page_no: int | None = None
    evidence_text: str | None = None
    created_at: datetime


# ── Report ────────────────────────────────────────────────


class ValidationAuditReportSourceFile(BaseModel):
    file_id: UUID
    file_type: FileType
    original_filename: str = Field(min_length=1, max_length=500)
    parsed_text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ValidationAuditReportResponse(BaseModel):
    """审核报告详情"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_id: UUID
    report_title: str
    report_markdown: str | None = None
    source_files: list[ValidationAuditReportSourceFile] | None
    version: int
    issues_recorded: bool
    created_at: datetime


class ValidationAuditDetailResponse(BaseModel):
    task: ValidationAuditTaskResponse
    files: list[ValidationAuditFileListItem]
    issues: list[ValidationAuditIssueResponse]
    report: ValidationAuditReportResponse | None


# ── Knowledge Base ────────────────────────────────────────


class ValidationAuditKnowledgeBaseResponse(BaseModel):
    """知识库条目"""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    dimension: str
    check_item: str
    issue_type: str
    description_template: str | None = None
    suggestion_template: str | None = None
    frequency: int
    related_product: str | None = None
    source_task_id: UUID | None = None
    created_at: datetime


# ── Audit Result (AI 返回结构) ────────────────────────────


class AuditStandardItem(BaseModel):
    dimension: str = Field(min_length=1, max_length=100)
    check_item: str = Field(min_length=1, max_length=200)
    standard: str = Field(min_length=1, max_length=8000)
    conditions: str | None = Field(default=None, max_length=8000)


class AuditGoldenStandard(BaseModel):
    summary: str = Field(max_length=16000)
    method_name: str | None = Field(default=None, max_length=300)
    product_name: str | None = Field(default=None, max_length=200)
    items: list[AuditStandardItem] = Field(max_length=1000)


class AuditGoldenStandardResult(BaseModel):
    golden_standard: AuditGoldenStandard


AuditIssueText = Annotated[str, StringConstraints(pattern=r"^[^\x00]*$")]


class AuditIssueItem(BaseModel):
    """AI 审核返回的单个问题"""

    issue_no: AuditIssueText = Field(
        min_length=1, max_length=20, description="问题编号"
    )
    dimension: AuditIssueText = Field(
        min_length=1, max_length=100, description="所属维度"
    )
    check_item: AuditIssueText = Field(
        min_length=1, max_length=200, description="检查项"
    )
    description: AuditIssueText = Field(
        min_length=1, max_length=16000, description="问题描述"
    )
    suggestion: AuditIssueText | None = Field(
        None, max_length=16000, description="修改建议"
    )
    issue_type: IssueType = Field(..., description="问题类型")
    page_no: int | None = Field(None, ge=1, le=2_147_483_647, description="所在页码")
    evidence_text: AuditIssueText | None = Field(
        None, max_length=16000, description="证据原文"
    )


class AuditResult(BaseModel):
    """AI 审核返回的完整结果"""

    conclusion: TaskConclusion = Field(..., description="审核结论")
    risk_level: Literal["high", "medium", "low"] = Field(description="风险等级")
    compliant_count: int = Field(ge=0, le=2_147_483_647, description="合规项数")
    non_compliant_count: int = Field(ge=0, le=2_147_483_647, description="不合规项数")
    issues: list[AuditIssueItem] = Field(max_length=1000, description="问题列表")
    summary: str = Field(max_length=16000, description="审核总结")
