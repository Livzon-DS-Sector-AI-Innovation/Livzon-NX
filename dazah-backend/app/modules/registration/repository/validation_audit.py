"""Validation Audit database queries."""

from typing import Any, cast
from uuid import UUID

from sqlalchemy import Table, asc, desc, func, select, update
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import CTE, ScalarSelect, Select, Subquery

from app.modules.registration.models.validation_audit import (
    ValidationAuditFile,
    ValidationAuditIssue,
    ValidationAuditKnowledgeBase,
    ValidationAuditReport,
    ValidationAuditTask,
)

_LATEST_REPORT_ORDER = (
    ValidationAuditReport.version.desc(),
    ValidationAuditReport.created_at.desc(),
    ValidationAuditReport.id.desc(),
)


def _live_reports(task_id: UUID) -> Select[tuple[ValidationAuditReport]]:
    return select(ValidationAuditReport).where(
        ValidationAuditReport.task_id == task_id,
        ValidationAuditReport.is_deleted.is_(False),
    )


def _latest_report(task_id: UUID) -> Select[tuple[ValidationAuditReport]]:
    return _live_reports(task_id).order_by(*_LATEST_REPORT_ORDER).limit(1)


def _recorded_report_id(latest: CTE | Subquery) -> ScalarSelect[Any]:
    return select(latest.c.id).where(latest.c.issues_recorded).scalar_subquery()


type AuditDetailRow = tuple[
    ValidationAuditTask,
    list[dict[str, Any]] | None,
    list[dict[str, Any]] | None,
    dict[str, Any] | None,
]


class ValidationAuditTaskRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(
        self, task_id: UUID, *, for_update: bool = False
    ) -> ValidationAuditTask | None:
        statement = select(ValidationAuditTask).where(
            ValidationAuditTask.id == task_id,
            ValidationAuditTask.is_deleted.is_(False),
        )
        if for_update:
            statement = statement.with_for_update().execution_options(
                populate_existing=True
            )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def get_detail(self, task_id: UUID) -> AuditDetailRow | None:
        # One PostgreSQL statement sees one committed snapshot without locking the task.
        file_table = cast(Table, ValidationAuditFile.__table__)
        issue_table = cast(Table, ValidationAuditIssue.__table__)
        latest = _latest_report(task_id).cte()
        files = (
            select(
                func.jsonb_agg(
                    aggregate_order_by(
                        file_table.table_valued(),
                        ValidationAuditFile.created_at,
                        ValidationAuditFile.id,
                    )
                )
            )
            .select_from(ValidationAuditFile)
            .where(
                ValidationAuditFile.task_id == task_id,
                ValidationAuditFile.is_deleted.is_(False),
            )
            .scalar_subquery()
        )
        issues = (
            select(
                func.jsonb_agg(
                    aggregate_order_by(
                        issue_table.table_valued(),
                        ValidationAuditIssue.issue_no,
                    )
                )
            )
            .select_from(ValidationAuditIssue)
            .where(
                ValidationAuditIssue.task_id == task_id,
                ValidationAuditIssue.is_deleted.is_(False),
                ValidationAuditIssue.report_id.is_not_distinct_from(
                    _recorded_report_id(latest)
                ),
            )
            .scalar_subquery()
        )
        report = (
            select(func.to_jsonb(latest.table_valued()))
            .select_from(latest)
            .scalar_subquery()
        )
        result = await self.session.execute(
            select(ValidationAuditTask, files, issues, report).where(
                ValidationAuditTask.id == task_id,
                ValidationAuditTask.is_deleted.is_(False),
            )
        )
        return result.tuples().one_or_none()

    async def list_tasks(
        self,
        *,
        product_name: str | None = None,
        source_company: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
        sort_by: str = "created_at",
        sort_order: str = "desc",
    ) -> tuple[list[ValidationAuditTask], int]:
        stmt = select(ValidationAuditTask).where(
            ValidationAuditTask.is_deleted.is_(False)
        )

        if product_name:
            stmt = stmt.where(
                ValidationAuditTask.product_name.ilike(f"%{product_name}%")
            )
        if source_company:
            stmt = stmt.where(
                ValidationAuditTask.source_company.ilike(f"%{source_company}%")
            )
        if status:
            stmt = stmt.where(ValidationAuditTask.status == status)

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_result = await self.session.execute(count_stmt)
        total = total_result.scalar() or 0

        default_sort = ValidationAuditTask.created_at
        sort_column = getattr(ValidationAuditTask, sort_by, default_sort)
        order_func = desc if sort_order == "desc" else asc
        stmt = stmt.order_by(order_func(sort_column))
        stmt = stmt.offset((page - 1) * page_size).limit(page_size)

        result = await self.session.execute(stmt)
        return list(result.scalars().all()), total

    async def create(self, task: ValidationAuditTask) -> ValidationAuditTask:
        self.session.add(task)
        await self.session.flush()
        # Re-fetch with select (no db.refresh)
        result = await self.session.execute(
            select(ValidationAuditTask).where(
                ValidationAuditTask.id == task.id,
            )
        )
        return result.scalar_one()

    async def update(
        self, task: ValidationAuditTask, **kwargs: Any
    ) -> ValidationAuditTask:
        for key, value in kwargs.items():
            if hasattr(task, key):
                setattr(task, key, value)
        await self.session.flush()
        # Re-fetch with select (no db.refresh)
        result = await self.session.execute(
            select(ValidationAuditTask).where(
                ValidationAuditTask.id == task.id,
            )
        )
        return result.scalar_one()

    async def soft_delete(self, task: ValidationAuditTask) -> None:
        """级联软删除：任务 + 关联文件 + 问题 + 报告"""
        task.is_deleted = True
        for model in (ValidationAuditFile, ValidationAuditIssue, ValidationAuditReport):
            await self.session.execute(
                update(model)
                .where(model.task_id == task.id, model.is_deleted.is_(False))
                .values(is_deleted=True)
                .execution_options(synchronize_session="evaluate")
            )
        await self.session.flush()


class ValidationAuditFileRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, file_id: UUID) -> ValidationAuditFile | None:
        result = await self.session.execute(
            select(ValidationAuditFile).where(
                ValidationAuditFile.id == file_id,
                ValidationAuditFile.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def list_by_task_id(self, task_id: UUID) -> list[ValidationAuditFile]:
        result = await self.session.execute(
            select(ValidationAuditFile)
            .where(
                ValidationAuditFile.task_id == task_id,
                ValidationAuditFile.is_deleted.is_(False),
            )
            .order_by(ValidationAuditFile.created_at, ValidationAuditFile.id)
        )
        return list(result.scalars().all())

    async def create(self, file: ValidationAuditFile) -> ValidationAuditFile:
        # Separate uploads within one batch even though now() is transaction-scoped.
        file.created_at = func.clock_timestamp()
        self.session.add(file)
        await self.session.flush()
        result = await self.session.execute(
            select(ValidationAuditFile).where(
                ValidationAuditFile.id == file.id,
            )
        )
        return result.scalar_one()

    async def update_parse_result(
        self,
        file: ValidationAuditFile,
        *,
        parse_status: str,
        parsed_text: str | None = None,
    ) -> ValidationAuditFile:
        file.parse_status = parse_status
        if parsed_text is not None:
            file.parsed_text = parsed_text
        await self.session.flush()
        result = await self.session.execute(
            select(ValidationAuditFile).where(
                ValidationAuditFile.id == file.id,
            )
        )
        return result.scalar_one()


class ValidationAuditIssueRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_by_task_id(
        self,
        task_id: UUID,
        *,
        issue_type: str | None = None,
        report_id: UUID | None = None,
    ) -> list[ValidationAuditIssue]:
        stmt = select(ValidationAuditIssue).where(
            ValidationAuditIssue.task_id == task_id,
            ValidationAuditIssue.is_deleted.is_(False),
        )
        if report_id is None:
            latest = _latest_report(task_id).subquery()
            stmt = stmt.where(
                ValidationAuditIssue.report_id.is_not_distinct_from(
                    _recorded_report_id(latest)
                )
            )
        else:
            stmt = stmt.where(ValidationAuditIssue.report_id == report_id)
        if issue_type:
            stmt = stmt.where(ValidationAuditIssue.issue_type == issue_type)
        stmt = stmt.order_by(ValidationAuditIssue.issue_no)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def create_batch(self, issues: list[ValidationAuditIssue]) -> None:
        self.session.add_all(issues)
        await self.session.flush()


class ValidationAuditReportRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_task_id(
        self, task_id: UUID, *, report_id: UUID | None = None
    ) -> ValidationAuditReport | None:
        if report_id is not None:
            statement = _live_reports(task_id).where(
                ValidationAuditReport.id == report_id
            )
        else:
            statement = _latest_report(task_id)
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def create(self, report: ValidationAuditReport) -> ValidationAuditReport:
        self.session.add(report)
        await self.session.flush()
        result = await self.session.execute(
            select(ValidationAuditReport).where(
                ValidationAuditReport.id == report.id,
            )
        )
        return result.scalar_one()


class ValidationAuditKnowledgeBaseRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_all(self) -> list[ValidationAuditKnowledgeBase]:
        result = await self.session.execute(
            select(ValidationAuditKnowledgeBase)
            .where(
                ValidationAuditKnowledgeBase.is_deleted.is_(False),
            )
            .order_by(ValidationAuditKnowledgeBase.frequency.desc())
        )
        return list(result.scalars().all())

    async def create(
        self, entry: ValidationAuditKnowledgeBase
    ) -> ValidationAuditKnowledgeBase:
        self.session.add(entry)
        await self.session.flush()
        result = await self.session.execute(
            select(ValidationAuditKnowledgeBase).where(
                ValidationAuditKnowledgeBase.id == entry.id,
            )
        )
        return result.scalar_one()
