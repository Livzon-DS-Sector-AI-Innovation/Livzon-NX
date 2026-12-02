"""Validation Audit business logic."""

import asyncio
import logging
import uuid
from collections import Counter
from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path
from uuid import UUID
from zipfile import BadZipFile

from docx.opc.exceptions import PackageNotFoundError
from fastapi import UploadFile
from pydantic import BaseModel, ValidationError
from pypdf.errors import PdfReadError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppException, NotFoundException
from app.core.llm import LLMConfigError, LLMOutputError, LLMProviderError, llm_client
from app.core.upload_security import MAX_UPLOAD_FILES, read_upload_secure
from app.modules.registration.models.validation_audit import (
    ValidationAuditFile,
    ValidationAuditIssue,
    ValidationAuditReport,
    ValidationAuditTask,
)
from app.modules.registration.prompts.validation_audit import (
    AUDIT_CROSS_SYSTEM,
    AUDIT_CROSS_USER_TEMPLATE,
    AUDIT_PROTOCOL_SYSTEM,
    AUDIT_PROTOCOL_USER_TEMPLATE,
    AUDIT_REPORT_SYSTEM,
    AUDIT_REPORT_USER_TEMPLATE,
    GOLDEN_STANDARD_SYSTEM,
    GOLDEN_STANDARD_USER_TEMPLATE,
    REPORT_GENERATION_SYSTEM,
    REPORT_GENERATION_USER_TEMPLATE,
)
from app.modules.registration.repository.validation_audit import (
    ValidationAuditFileRepository,
    ValidationAuditIssueRepository,
    ValidationAuditKnowledgeBaseRepository,
    ValidationAuditReportRepository,
    ValidationAuditTaskRepository,
)
from app.modules.registration.schemas.validation_audit import (
    AuditGoldenStandardResult,
    AuditMode,
    AuditResult,
    FileType,
    IssueType,
    ParseStatus,
    TaskStatus,
    ValidationAuditDetailResponse,
    ValidationAuditErrorCode,
    ValidationAuditFileListItem,
    ValidationAuditFileResponse,
    ValidationAuditIssueResponse,
    ValidationAuditReportResponse,
    ValidationAuditReportSourceFile,
    ValidationAuditTaskCreate,
    ValidationAuditTaskResponse,
    ValidationAuditTaskUpdate,
    ValidationAuditUploadFailure,
    ValidationAuditUploadSuccess,
)
from app.modules.registration.service.document_files import store_document_files
from app.platform.integrations.ai.document_parser import DocumentParser

logger = logging.getLogger(__name__)

# 存储根目录
STORAGE_SUBDIR = "registration/validation-audit"
_REQUIRED_AUDIT_FILE_TYPES: dict[str, tuple[FileType, ...]] = {
    AuditMode.PROTOCOL: (FileType.PROTOCOL,),
    AuditMode.REPORT: (FileType.REPORT,),
    AuditMode.PROTOCOL_REPORT: (FileType.PROTOCOL, FileType.REPORT),
}


class _AuditFileSnapshot(ValidationAuditFileResponse):
    parsed_text: str | None


def _selected_audit_files[File: ValidationAuditFile | _AuditFileSnapshot](
    files: Sequence[File], required_types: tuple[FileType, ...]
) -> dict[FileType, File]:
    """Pick the latest file of each required type in repository order."""
    selected: dict[FileType, File] = {}
    for file_type in required_types:
        latest = next(
            (file for file in reversed(files) if file.file_type == file_type), None
        )
        if latest is not None:
            selected[file_type] = latest
    return selected


def _parse_status(file: ValidationAuditFile | _AuditFileSnapshot) -> str:
    if (
        file.parse_status == ParseStatus.COMPLETED
        and not (file.parsed_text or "").strip()
    ):
        return ParseStatus.FAILED.value
    return file.parse_status


def _format_files(
    files: Sequence[ValidationAuditFile | _AuditFileSnapshot], audit_mode: str
) -> list[ValidationAuditFileListItem]:
    selected = _selected_audit_files(
        files, _REQUIRED_AUDIT_FILE_TYPES.get(audit_mode, ())
    )
    selected_ids = {file.id for file in selected.values()}
    return [
        ValidationAuditFileListItem(
            id=file.id,
            file_type=file.file_type,
            original_filename=file.original_filename,
            file_size=file.file_size,
            parse_status=_parse_status(file),
            created_at=file.created_at,
            selected_for_audit=file.id in selected_ids,
        )
        for file in files
    ]


def _task_storage_path(task_id: UUID) -> Path:
    """Return the storage directory for the task's uploaded files."""
    settings = get_settings()
    base = (
        Path(settings.STORAGE_ROOT) / STORAGE_SUBDIR / "tasks" / str(task_id) / "files"
    )
    base.mkdir(parents=True, exist_ok=True)
    return base


async def _request_audit_output[Result: BaseModel](
    schema: type[Result], system_prompt: str, user_prompt: str, *, max_tokens: int
) -> Result:
    # Validate the complete JSON document while retaining each stage's output limit.
    raw = await llm_client.chat(
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        response_format="json_object",
        temperature=0.1,
        max_tokens=max_tokens,
    )
    try:
        return schema.model_validate_json(raw, strict=True)
    except ValidationError:
        logger.warning("Validation audit output rejected for %s", schema.__name__)
        raise LLMOutputError("验证审核模型输出不符合数据结构") from None


class ValidationAuditService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.task_repo = ValidationAuditTaskRepository(session)
        self.file_repo = ValidationAuditFileRepository(session)
        self.issue_repo = ValidationAuditIssueRepository(session)
        self.report_repo = ValidationAuditReportRepository(session)
        self.kb_repo = ValidationAuditKnowledgeBaseRepository(session)

    # ── 任务 CRUD ─────────────────────────────────────────

    async def create_task(
        self, data: ValidationAuditTaskCreate, *, created_by: UUID | None = None
    ) -> ValidationAuditTask:
        task = ValidationAuditTask(
            task_name=data.task_name,
            product_name=data.product_name,
            method_name=data.method_name,
            source_company=data.source_company,
            audit_mode=data.audit_mode.value,
            status=TaskStatus.DRAFT.value,
            created_by=created_by,
        )
        return await self.task_repo.create(task)

    async def get_task(
        self, task_id: UUID, *, for_update: bool = False
    ) -> ValidationAuditTask | None:
        return await self.task_repo.get_by_id(task_id, for_update=for_update)

    async def get_detail(self, task_id: UUID) -> ValidationAuditDetailResponse | None:
        row = await self.task_repo.get_detail(task_id)
        if row is None:
            return None
        task, files, issues, report = row
        return ValidationAuditDetailResponse(
            task=ValidationAuditTaskResponse.model_validate(task),
            files=_format_files(
                [_AuditFileSnapshot.model_validate(file) for file in files or []],
                task.audit_mode,
            ),
            issues=[
                ValidationAuditIssueResponse.model_validate(issue)
                for issue in issues or []
            ],
            report=ValidationAuditReportResponse.model_validate(report)
            if report is not None
            else None,
        )

    async def list_tasks(
        self,
        *,
        product_name: str | None = None,
        source_company: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ValidationAuditTask], int]:
        return await self.task_repo.list_tasks(
            product_name=product_name,
            source_company=source_company,
            status=status,
            page=page,
            page_size=page_size,
        )

    async def update_task(
        self, task: ValidationAuditTask, data: ValidationAuditTaskUpdate
    ) -> ValidationAuditTask:
        updates = data.model_dump(exclude_unset=True)
        if "audit_mode" in updates and updates["audit_mode"]:
            updates["audit_mode"] = updates["audit_mode"].value
        return await self.task_repo.update(task, **updates)

    async def delete_task(self, task: ValidationAuditTask) -> None:
        """级联软删除任务及其关联文件、问题、报告"""
        await self.task_repo.soft_delete(task)

    # ── 文件管理 ──────────────────────────────────────────

    async def upload_files(
        self,
        task: ValidationAuditTask,
        files: list[UploadFile],
        file_type: FileType,
    ) -> list[ValidationAuditUploadSuccess | ValidationAuditUploadFailure]:
        if len(files) > MAX_UPLOAD_FILES:
            raise AppException(
                status_code=400,
                message=f"单次最多上传 {MAX_UPLOAD_FILES} 个文件",
                detail={"error_code": ValidationAuditErrorCode.FILE_LIMIT.value},
            )

        results: list[ValidationAuditUploadSuccess | ValidationAuditUploadFailure] = []
        allowed_extensions = {".docx", ".pdf"}
        max_bytes = get_settings().MAX_UPLOAD_SIZE_MB * 1024 * 1024
        async with store_document_files(self.session) as write_file:
            for upload in files:
                filename = upload.filename or "未命名文件"
                extension = Path(filename).suffix.lower()
                try:
                    if extension not in allowed_extensions:
                        raise AppException(status_code=415, message="文件格式不受支持")
                    filename, content = await read_upload_secure(
                        upload,
                        max_bytes=max_bytes,
                        allowed_extensions=allowed_extensions,
                        what="验证审核文件",
                    )
                except AppException as exc:
                    results.append(
                        ValidationAuditUploadFailure(
                            status="failed",
                            filename=filename,
                            status_code=exc.status_code,
                            error=exc.message,
                        )
                    )
                    continue

                file_path = (
                    _task_storage_path(task.id)
                    / f"{uuid.uuid4().hex}{extension}"
                )
                write_file(file_path, content)
                saved = await self.file_repo.create(
                    ValidationAuditFile(
                        task_id=str(task.id),
                        file_type=file_type.value,
                        original_filename=filename,
                        file_path=str(file_path),
                        file_size=len(content),
                    )
                )
                results.append(
                    ValidationAuditUploadSuccess(
                        status="success",
                        file_id=saved.id,
                        filename=saved.original_filename,
                        file_size=saved.file_size,
                    )
                )
        return results

    async def list_files(
        self, task: ValidationAuditTask
    ) -> list[ValidationAuditFileListItem]:
        files = await self.file_repo.list_by_task_id(task.id)
        return _format_files(files, task.audit_mode)

    # ── 文件解析 ──────────────────────────────────────────

    async def parse_files(self, task: ValidationAuditTask) -> bool:
        """Persist each attempted parse and report whether every file was readable."""
        files = await self.file_repo.list_by_task_id(task.id)
        if not files:
            raise AppException(
                status_code=409,
                message="请先上传审核文件",
                detail={"error_code": ValidationAuditErrorCode.NO_FILES.value},
            )
        pending_files = [
            f
            for f in files
            if _parse_status(f) in (ParseStatus.PENDING, ParseStatus.FAILED)
        ]

        if not pending_files:
            return True

        all_readable = True
        for audit_file in pending_files:
            try:
                text = await asyncio.to_thread(
                    DocumentParser.extract_text, audit_file.file_path, max_chars=80000
                )
                if not text.strip():
                    raise ValueError("审核文件没有可解析文本")
            except (
                BadZipFile,
                FileNotFoundError,
                KeyError,
                PackageNotFoundError,
                PdfReadError,
                SyntaxError,
                ValueError,
            ):
                logger.warning("审核文件解析失败: %s", audit_file.id)
                await self.file_repo.update_parse_result(
                    audit_file, parse_status=ParseStatus.FAILED.value
                )
                all_readable = False
                continue
            await self.file_repo.update_parse_result(
                audit_file, parse_status=ParseStatus.COMPLETED.value, parsed_text=text
            )

        if task.status != TaskStatus.COMPLETED:
            status = TaskStatus.UPLOADED if all_readable else TaskStatus.FAILED
            if task.status != status:
                await self.task_repo.update(task, status=status.value)
        return all_readable

    # ── 黄金标准提取 ──────────────────────────────────────

    async def _build_golden_standard(self, document_text: str, file_type: str) -> str:
        """从文件中提取黄金标准"""
        user_prompt = GOLDEN_STANDARD_USER_TEMPLATE.format(
            file_type=file_type,
            document_text=document_text,
        )
        golden = await _request_audit_output(
            AuditGoldenStandardResult,
            GOLDEN_STANDARD_SYSTEM,
            user_prompt,
            max_tokens=16384,
        )
        return golden.model_dump_json(exclude_none=True)

    # ── 执行审核 ──────────────────────────────────────────

    async def execute_audit(self, task: ValidationAuditTask) -> None:
        """Publish a complete audit revision within the locked task's transaction."""
        documents = await self._load_audit_documents(task)
        previous_report = await self.report_repo.get_by_task_id(task.id)
        try:
            result = await self._review_documents(task, documents)
            counts = Counter(issue.issue_type for issue in result.issues)
            markdown = await self._render_report(task, result, counts)
        except (LLMConfigError, LLMOutputError, LLMProviderError):
            if previous_report is None:
                await self.task_repo.update(task, status=TaskStatus.FAILED.value)
            raise

        version = previous_report.version + 1 if previous_report else 1
        report = ValidationAuditReport(
            task_id=str(task.id),
            report_title=f"{task.task_name} - 审核报告 V{version}",
            report_markdown=markdown,
            source_files=[
                ValidationAuditReportSourceFile(
                    file_id=file.id,
                    file_type=file_type,
                    original_filename=file.original_filename,
                    parsed_text_sha256=sha256(
                        (file.parsed_text or "").encode("utf-8")
                    ).hexdigest(),
                ).model_dump(mode="json")
                for file_type, file in documents.items()
            ],
            version=version,
            issues_recorded=True,
        )
        saved_report = await self.report_repo.create(report)
        await self._save_report_issues(saved_report, result)
        await self.task_repo.update(
            task,
            status=TaskStatus.COMPLETED.value,
            conclusion=result.conclusion.value,
            risk_level=result.risk_level,
            serious_count=counts[IssueType.SERIOUS],
            general_count=counts[IssueType.GENERAL],
            suggestion_count=counts[IssueType.SUGGESTION],
            compliant_count=result.compliant_count,
            non_compliant_count=result.non_compliant_count,
            report_path=None,
        )

    async def _load_audit_documents(
        self, task: ValidationAuditTask
    ) -> dict[FileType, ValidationAuditFile]:
        files = await self.file_repo.list_by_task_id(task.id)
        if not files:
            raise AppException(
                status_code=409,
                message="请先上传审核文件",
                detail={"error_code": ValidationAuditErrorCode.NO_FILES.value},
            )
        required_types = _REQUIRED_AUDIT_FILE_TYPES.get(task.audit_mode)
        if required_types is None:
            raise AppException(status_code=400, message="未知审核模式")
        selected = _selected_audit_files(files, required_types)
        if len(selected) < len(required_types):
            if task.audit_mode == AuditMode.PROTOCOL_REPORT:
                code = ValidationAuditErrorCode.CROSS_FILES_REQUIRED
                message = "联合审核需要方案和报告文件"
            else:
                code = ValidationAuditErrorCode.REQUIRED_FILES
                message = "请上传与审核模式匹配的文件"
            raise AppException(
                status_code=409,
                message=message,
                detail={"error_code": code.value},
            )

        if any(
            _parse_status(file) != ParseStatus.COMPLETED for file in selected.values()
        ):
            raise AppException(
                status_code=409,
                message="请先解析本次审核所需的文件",
                detail={"error_code": ValidationAuditErrorCode.NO_PARSED_FILES.value},
            )
        return selected

    async def _review_documents(
        self, task: ValidationAuditTask, selected: dict[FileType, ValidationAuditFile]
    ) -> AuditResult:
        if task.audit_mode == AuditMode.PROTOCOL:
            return await self._audit_protocol(task, selected[FileType.PROTOCOL])
        if task.audit_mode == AuditMode.REPORT:
            return await self._audit_report(task, selected[FileType.REPORT])
        return await self._audit_cross(
            task, selected[FileType.PROTOCOL], selected[FileType.REPORT]
        )

    async def _audit_protocol(
        self, task: ValidationAuditTask, protocol_file: ValidationAuditFile
    ) -> AuditResult:
        golden = await self._build_golden_standard(
            protocol_file.parsed_text or "", "验证方案"
        )

        user_prompt = AUDIT_PROTOCOL_USER_TEMPLATE.format(
            product_name=task.product_name,
            method_name=task.method_name,
            golden_standard=golden,
            document_text=protocol_file.parsed_text or "",
        )
        return await _request_audit_output(
            AuditResult, AUDIT_PROTOCOL_SYSTEM, user_prompt, max_tokens=32768
        )

    async def _audit_report(
        self, task: ValidationAuditTask, report_file: ValidationAuditFile
    ) -> AuditResult:
        golden = await self._build_golden_standard(
            report_file.parsed_text or "", "验证报告"
        )

        user_prompt = AUDIT_REPORT_USER_TEMPLATE.format(
            product_name=task.product_name,
            method_name=task.method_name,
            golden_standard=golden,
            document_text=report_file.parsed_text or "",
        )
        return await _request_audit_output(
            AuditResult, AUDIT_REPORT_SYSTEM, user_prompt, max_tokens=32768
        )

    async def _audit_cross(
        self,
        task: ValidationAuditTask,
        protocol_file: ValidationAuditFile,
        report_file: ValidationAuditFile,
    ) -> AuditResult:
        golden_protocol = await self._build_golden_standard(
            protocol_file.parsed_text or "", "验证方案"
        )
        golden_report = await self._build_golden_standard(
            report_file.parsed_text or "", "验证报告"
        )

        user_prompt = AUDIT_CROSS_USER_TEMPLATE.format(
            product_name=task.product_name,
            method_name=task.method_name,
            golden_standard_protocol=golden_protocol,
            golden_standard_report=golden_report,
            protocol_text=protocol_file.parsed_text or "",
            report_text=report_file.parsed_text or "",
        )
        return await _request_audit_output(
            AuditResult, AUDIT_CROSS_SYSTEM, user_prompt, max_tokens=32768
        )

    # ── 保存审核结果 ──────────────────────────────────────

    async def _save_report_issues(
        self, report: ValidationAuditReport, result: AuditResult
    ) -> None:
        issue_models = [
            ValidationAuditIssue(
                task_id=report.task_id,
                report_id=report.id,
                issue_no=issue.issue_no,
                dimension=issue.dimension,
                check_item=issue.check_item,
                description=issue.description,
                suggestion=issue.suggestion,
                issue_type=issue.issue_type.value,
                page_no=issue.page_no,
                evidence_text=issue.evidence_text,
            )
            for issue in result.issues
        ]

        await self.issue_repo.create_batch(issue_models)

    # ── 生成审核报告 ──────────────────────────────────────

    async def _render_report(
        self, task: ValidationAuditTask, result: AuditResult, counts: Counter[IssueType]
    ) -> str:
        """生成 Markdown 审核报告"""
        issues_detail_lines = []
        for issue in sorted(result.issues, key=lambda issue: issue.issue_no):
            issues_detail_lines.append(
                f"### {issue.issue_no} [{issue.issue_type}] "
                f"{issue.dimension} - {issue.check_item}\n"
                f"- **描述**: {issue.description}\n"
                f"- **建议**: {issue.suggestion or '无'}\n"
                f"- **页码**: {issue.page_no or '未知'}\n"
                f"- **证据**: {issue.evidence_text or '无'}\n"
            )
        issues_detail = "\n".join(issues_detail_lines)

        audit_mode_labels = {
            "protocol": "模式 A - 验证方案审核",
            "report": "模式 B - 验证报告审核",
            "protocol_report": "模式 C - 方案+报告联合审核",
        }

        user_prompt = REPORT_GENERATION_USER_TEMPLATE.format(
            task_name=task.task_name,
            product_name=task.product_name,
            method_name=task.method_name,
            source_company=task.source_company,
            audit_mode=audit_mode_labels.get(task.audit_mode, task.audit_mode),
            conclusion=result.conclusion.value,
            risk_level=result.risk_level,
            serious_count=counts[IssueType.SERIOUS],
            general_count=counts[IssueType.GENERAL],
            suggestion_count=counts[IssueType.SUGGESTION],
            compliant_count=result.compliant_count,
            non_compliant_count=result.non_compliant_count,
            summary=result.summary,
            issues_detail=issues_detail,
        )
        messages = [
            {"role": "system", "content": REPORT_GENERATION_SYSTEM},
            {"role": "user", "content": user_prompt},
        ]
        # 报告是自然语言 Markdown：必须显式关闭 JSON 输出模式，
        # 否则 llm_client 默认的 json_object 会把报告内容损坏。
        markdown = await llm_client.chat(
            messages, response_format=None, temperature=0.2, max_tokens=32768
        )
        if not markdown.strip() or "\x00" in markdown:
            raise LLMOutputError("验证审核报告内容无效")
        return markdown

    # ── 查询问题列表 ──────────────────────────────────────

    async def list_issues(
        self,
        task_id: UUID,
        *,
        issue_type: str | None = None,
        report_id: UUID | None = None,
    ) -> tuple[list[ValidationAuditIssue], bool | None]:
        if report_id is not None:
            report = await self.get_report(task_id, report_id=report_id)
            if report is None:
                raise NotFoundException("报告版本")
            if not report.issues_recorded:
                return [], False
        issues = await self.issue_repo.list_by_task_id(
            task_id, issue_type=issue_type, report_id=report_id
        )
        return issues, True if report_id is not None else None

    # ── 查询审核报告 ──────────────────────────────────────

    async def get_report(
        self, task_id: UUID, *, report_id: UUID | None = None
    ) -> ValidationAuditReport | None:
        return await self.report_repo.get_by_task_id(task_id, report_id=report_id)
