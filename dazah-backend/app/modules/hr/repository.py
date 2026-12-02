"""HR database queries live here."""

from collections.abc import Collection, Sequence
from datetime import date
from datetime import datetime as dt
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import UUID

from sqlalchemy import (
    and_,
    asc,
    desc,
    func,
    literal_column,
    or_,
    select,
    union_all,
    update,
)
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, selectinload
from sqlalchemy.sql import Select
from sqlalchemy.sql.elements import ColumnElement

from app.modules.hr.legacy_models import DepartureRecord, OnboardingRecord
from app.modules.hr.models import (
    AnnualTrainingPlan,
    AnnualTrainingPlanItem,
    ContractManagement,
    Employee,
    EmployeeTrainingListMember,
    HrDepartment,
    OffboardingRecord,
    PlanAttachment,
    PlanAttachmentSection,
    PositionTransferRecord,
    Team,
    TrainingImportMapping,
    TrainingLedger,
    TrainingLedgerPage,
    TrainingPersonnelConfig,
    TrainingSession,
)
from app.modules.hr.page_access import (
    assert_employee_filter,
    department_owner_expression,
    employee_department_expression,
    employee_page_scope,
)
from app.platform.identity.data_scope import DepartmentScope, department_in_clause

if TYPE_CHECKING:
    from app.modules.hr.models import HrCustomTrainingDepartment, TrainingDeptMapping

# 员工状态存在两套取值：本地创建默认“在职”，飞书同步写入“正式/试用期/实习生”。
# 在职判断统一按“非离职且非待审批”，两套取值都能命中。
_INACTIVE_EMPLOYEE_STATUSES: tuple[str, ...] = ("离职", "待审批")
_ROSTER_ACTIVE_STATUSES: tuple[str, ...] = (
    "在职",
    "正式",
    "试用期",
    "实习生",
    "转正实习生",
)
_CONTRACT_DATE_FORMATS: tuple[str, ...] = ("%Y/%m/%d", "%Y-%m-%d", "%Y%m%d")
_EMPLOYEE_CONTRACT_ROUNDS: tuple[tuple[str, str], ...] = (
    ("contract_start_date", "contract_end_date"),
    ("contract_start_2", "contract_end_2"),
    ("contract_start_3", "contract_end_3"),
    ("contract_start_4", "contract_end_4"),
    ("contract_start_5", "contract_end_5"),
    ("contract_start_6", "contract_end_6"),
)


def active_employee_status_filter() -> ColumnElement[bool]:
    """在职员工状态过滤（不含离职、待审批）。"""
    return or_(
        Employee.status.is_(None),
        Employee.status.notin_(_INACTIVE_EMPLOYEE_STATUSES),
    )


def parse_contract_date(value: object) -> date | None:
    """合同起止字段解析：Date 字段直接返回，字符串字段按常见格式解析。

    “无固定期限”等无法解析的文本返回 None。
    """
    if isinstance(value, dt):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        for fmt in _CONTRACT_DATE_FORMATS:
            try:
                return dt.strptime(value.strip(), fmt).date()
            except ValueError:
                continue
    return None


def resolve_current_contract_end(
    end_values: Sequence[object], start_values: Sequence[object]
) -> date | None:
    """当前合同到期日：6 期合同取最晚到期日；已续签返回 None。

    最晚到期日之后又出现更晚的签订日期（新一轮合同已签，到期为
    “无固定期限”或尚未填写）视为已续签，不再计入到期提醒。
    """
    end_dates = [d for d in map(parse_contract_date, end_values) if d is not None]
    if not end_dates:
        return None
    latest_end = max(end_dates)
    for raw_start in start_values:
        start = parse_contract_date(raw_start)
        if start is not None and start > latest_end:
            return None
    return latest_end


def employee_current_contract_end(employee: Employee) -> date | None:
    """按员工档案 6 期合同字段解析当前合同到期日（已续签返回 None）。"""
    starts: list[object] = []
    ends: list[object] = []
    for start_attr, end_attr in _EMPLOYEE_CONTRACT_ROUNDS:
        starts.append(getattr(employee, start_attr, None))
        ends.append(getattr(employee, end_attr, None))
    return resolve_current_contract_end(ends, starts)


def employee_contract_round(
    employee: Employee, end_date: date
) -> tuple[int, date | None]:
    """定位到期日对应的合同期次与签订日期。"""
    pairs = [
        (1, getattr(employee, "contract_end_date", None),
         getattr(employee, "contract_start_date", None)),
        (2, getattr(employee, "contract_end_2", None),
         getattr(employee, "contract_start_2", None)),
        (3, getattr(employee, "contract_end_3", None),
         getattr(employee, "contract_start_3", None)),
        (4, getattr(employee, "contract_end_4", None),
         getattr(employee, "contract_start_4", None)),
    ]
    for seq, end_dt, sign_dt in pairs:
        if isinstance(end_dt, date) and end_dt == end_date:
            return seq, sign_dt if isinstance(sign_dt, date) else None
    # 字符串期次（第 5、6 次合同）
    for seq, attr_name, sign_attr in [
        (5, "contract_end_5", "contract_start_5"),
        (6, "contract_end_6", "contract_start_6"),
    ]:
        val = getattr(employee, attr_name, None)
        if isinstance(val, str) and val.strip():
            for fmt in _CONTRACT_DATE_FORMATS:
                try:
                    d = dt.strptime(val.strip(), fmt).date()
                except ValueError:
                    continue
                if d == end_date:
                    sign_val = getattr(employee, sign_attr, None)
                    sign_d = parse_contract_date(sign_val)
                    return seq, sign_d
                break
    return 1, None


class EmployeeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def find_training_employees(
        self,
        names: Collection[str],
        scope: DepartmentScope,
        *,
        employee_id: UUID | None = None,
        limit: int | None = None,
    ) -> list[Employee]:
        if not names or (not scope.is_all and not scope.department_names):
            return []
        stmt = select(Employee).where(
            Employee.name.in_(names), Employee.is_deleted.is_(False)
        )
        dept_filter = department_in_clause(employee_department_expression(), scope)
        if dept_filter is not None:
            stmt = stmt.where(dept_filter)
        if employee_id is not None:
            stmt = stmt.where(Employee.id == employee_id)
        stmt = stmt.order_by(Employee.created_at.desc(), Employee.id).limit(limit)
        return list((await self.session.scalars(stmt)).all())

    async def list_training_sign_in_employees(
        self, scope: DepartmentScope, *, page: int, page_size: int
    ) -> tuple[list[Employee], int]:
        conditions = [Employee.is_deleted.is_(False)]
        dept_filter = department_in_clause(employee_department_expression(), scope)
        if dept_filter is not None:
            conditions.append(dept_filter)
        total = await self.session.scalar(
            select(func.count()).select_from(Employee).where(*conditions)
        )
        stmt = (
            select(Employee)
            .options(
                load_only(Employee.name, Employee.department, Employee.sub_department)
            )
            .where(*conditions)
            .order_by(Employee.name, Employee.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list((await self.session.scalars(stmt)).all()), total or 0

    async def get_by_id(
        self, employee_id: UUID, *, for_update: bool = False
    ) -> Employee | None:
        stmt = select(Employee).where(
            Employee.id == employee_id, Employee.is_deleted.is_(False)
        )
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_id_include_deleted(
        self, employee_id: UUID, *, for_update: bool = False
    ) -> Employee | None:
        """按 ID 查员工，不区分是否软删（离职台账转抄员工档案时需要）。"""
        statement = select(Employee).where(Employee.id == employee_id)
        if for_update:
            statement = statement.with_for_update().execution_options(
                populate_existing=True
            )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def get_by_employee_number(
        self, employee_number: str, *, for_update: bool = False
    ) -> Employee | None:
        statement = select(Employee).where(
            Employee.employee_number == employee_number,
            Employee.is_deleted.is_(False),
        )
        if for_update:
            statement = statement.with_for_update().execution_options(
                populate_existing=True
            )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def get_employee_for_departure(
        self, employee_number: str, name: str, offboarding_date: date,
        hire_date: date | None,
        *,
        for_update: bool = False,
    ) -> Employee | None:
        """Resolve an unlinked departure only when the employment is unambiguous."""
        statement = select(Employee).where(
            Employee.employee_number == employee_number,
            Employee.name == name,
            Employee.hire_date <= offboarding_date,
        )
        if hire_date is not None:
            statement = statement.where(Employee.hire_date == hire_date)
        if for_update:
            statement = statement.with_for_update().execution_options(
                populate_existing=True
            )
        matches = (await self.session.scalars(statement.limit(2))).all()
        return matches[0] if len(matches) == 1 else None

    async def get_by_name(self, name: str) -> Employee | None:
        result = await self.session.execute(
            select(Employee).where(
                Employee.name == name,
                Employee.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def get_employee_number_map(self) -> dict[str, Employee]:
        """Return {employee_number: Employee} for all non-deleted employees.

        Used by Feishu sync to avoid N+1 SELECT queries.
        """
        result = await self.session.execute(
            select(Employee).where(Employee.is_deleted.is_(False))
        )
        return {
            emp.employee_number: emp
            for emp in result.scalars().all()
            if emp.employee_number
        }

    async def get_max_seq_number(self) -> int:
        """Get the maximum seq_number across all employees."""
        result = await self.session.execute(
            select(func.max(Employee.seq_number)).where(Employee.is_deleted.is_(False))
        )
        max_val = result.scalar()
        return max_val if max_val is not None else 0

    async def list_by_department_for_auto(
        self, department: str
    ) -> list[tuple[str, str | None]]:
        """在职员工（含软删除前档案）中，部门解析后 == 目标培训部门的 (姓名, 工号) 列表.

        供员工培训清单"新员工自动合并"：解析规则与培训模块其他页面一致。
        """
        from sqlalchemy import or_

        from app.modules.hr.training_dept_resolver import resolve_training_department

        result = await self.session.execute(
            select(
                Employee.name,
                Employee.employee_number,
                Employee.department,
                Employee.sub_department,
            ).where(
                Employee.is_deleted.is_(False),
                or_(Employee.status.is_(None), Employee.status == "在职"),
            )
        )
        matched: list[tuple[str, str | None]] = []
        for name, emp_no, dept, sub in result.all():
            resolved = await resolve_training_department(self.session, dept, sub)
            if resolved == department:
                matched.append((name, emp_no))
        return matched

    async def list_employees(
        self,
        *,
        department: str | None = None,
        sub_department: str | None = None,
        first_department: str | None = None,
        second_department: str | None = None,
        status: str | None = None,
        keyword: str | None = None,
        team: str | None = None,
        position: str | None = None,
        job_category: str | None = None,
        level: str | None = None,
        gender: str | None = None,
        education: str | None = None,
        political_status: str | None = None,
        marital_status: str | None = None,
        status_category: str | None = None,
        age_min: int | None = None,
        age_max: int | None = None,
        birth_year_min: int | None = None,
        birth_year_max: int | None = None,
        hire_date_after: date | None = None,
        hire_date_before: date | None = None,
        factory_entry_date_after: date | None = None,
        factory_entry_date_before: date | None = None,
        work_start_date_after: date | None = None,
        work_start_date_before: date | None = None,
        page: int = 1,
        page_size: int = 20,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        dept_alias_set: set[str] | None = None,
    ) -> tuple[list[Employee], int]:
        stmt = select(Employee).where(Employee.is_deleted.is_(False))

        page_scope = await employee_page_scope(self.session)
        if page_scope is not None:
            assert_employee_filter(page_scope, department)
            assert_employee_filter(page_scope, sub_department)
            owner = employee_department_expression()
            if not page_scope.is_all:
                stmt = stmt.where(owner.in_(page_scope.department_names))
            if department is not None:
                stmt = stmt.where(owner == department.strip())
        elif dept_alias_set is not None:
            # 部门级数据隔离：可见部门别名集合（含档案名与培训规范名），
            # department/sub_department 任一命中即可见
            stmt = stmt.where(
                (Employee.department.in_(dept_alias_set))
                | (Employee.sub_department.in_(dept_alias_set))
            )
        elif department:
            # 培训部门名与员工档案部门是两套叫法：先归一为培训规范名再展开全部别名，
            # department 或 sub_department 任一命中即选中（与培训列表页规则一致）；
            # 档案部门名（如 201车间）非规范名，展开后为自身，行为不变
            from app.modules.hr.training_dept_resolver import (
                resolve_training_department,
                training_dept_aliases_of,
            )

            norm = await resolve_training_department(self.session, department)
            dept_values = await training_dept_aliases_of(
                self.session, norm or department
            )
            stmt = stmt.where(
                (Employee.department.in_(dept_values))
                | (Employee.sub_department.in_(dept_values))
            )
        if sub_department:
            stmt = stmt.where(Employee.sub_department.ilike(f"{sub_department}%"))
        if first_department:
            stmt = stmt.where(func.trim(Employee.department) == first_department)
        if second_department:
            stmt = stmt.where(func.trim(Employee.sub_department) == second_department)
        if status == "在职":
            # “在职”映射为非离职/待审批：兼容飞书同步的“正式/试用期/实习生”取值
            stmt = stmt.where(active_employee_status_filter())
        elif status:
            stmt = stmt.where(Employee.status == status)
        else:
            # 默认排除待审批员工，只有显式筛选时才显示
            stmt = stmt.where(Employee.status != "待审批")
        if keyword:
            stmt = stmt.where(
                Employee.name.ilike(f"{keyword}%")
                | Employee.employee_number.ilike(f"{keyword}%")
            )
        if team:
            stmt = stmt.where(Employee.team == team)
        if position:
            stmt = stmt.where(Employee.position.ilike(f"{position}%"))
        if job_category:
            stmt = stmt.where(Employee.job_category == job_category)
        if level:
            stmt = stmt.where(func.trim(Employee.level) == level)
        if gender:
            stmt = stmt.where(Employee.gender == gender)
        if education:
            stmt = stmt.where(func.trim(Employee.education) == education)
        if political_status:
            stmt = stmt.where(Employee.political_status == political_status)
        if marital_status:
            stmt = stmt.where(Employee.marital_status == marital_status)
        if status_category:
            stmt = stmt.where(Employee.status_category == status_category)
        if age_min is not None:
            stmt = stmt.where(Employee.age >= age_min)
        if age_max is not None:
            stmt = stmt.where(Employee.age <= age_max)
        if birth_year_min is not None:
            stmt = stmt.where(Employee.birth_year >= birth_year_min)
        if birth_year_max is not None:
            stmt = stmt.where(Employee.birth_year <= birth_year_max)
        if hire_date_after:
            stmt = stmt.where(Employee.hire_date >= hire_date_after)
        if hire_date_before:
            stmt = stmt.where(Employee.hire_date <= hire_date_before)
        if factory_entry_date_after:
            stmt = stmt.where(Employee.factory_entry_date >= factory_entry_date_after)
        if factory_entry_date_before:
            stmt = stmt.where(Employee.factory_entry_date <= factory_entry_date_before)
        if work_start_date_after:
            stmt = stmt.where(Employee.work_start_date >= work_start_date_after)
        if work_start_date_before:
            stmt = stmt.where(Employee.work_start_date <= work_start_date_before)

        # 并行执行 COUNT 和数据查询，减少 TTFB
        count_stmt = select(func.count()).select_from(stmt.subquery())
        sort_column = getattr(Employee, sort_by, Employee.created_at)
        order_func = desc if sort_order == "desc" else asc
        data_stmt = (
            stmt.order_by(order_func(sort_column))
            .offset((page - 1) * page_size)
            .limit(page_size)
        )

        # NOTE: asyncio.gather 在共享 AsyncSession 下可能无法真正并行，
        # 且小数据量时顺序执行更稳定。保留顺序执行。
        total_result = await self.session.execute(count_stmt)
        total = total_result.scalar() or 0

        data_result = await self.session.execute(data_stmt)
        return list(data_result.scalars().all()), total

    async def list_recent_entries(
        self,
        *,
        start_date: date,
        end_date: date,
        dept_alias_set: set[str] | None = None,
    ) -> list[Employee]:
        """查询 factory_entry_date 在 [start_date, end_date] 范围内的员工"""
        stmt = (
            select(Employee)
            .where(
                Employee.is_deleted.is_(False),
                Employee.factory_entry_date.is_not(None),
                Employee.factory_entry_date >= start_date,
                Employee.factory_entry_date <= end_date,
            )
            .order_by(asc(Employee.factory_entry_date))
        )
        if dept_alias_set is not None:
            # 部门级数据隔离：可见部门别名集合
            stmt = stmt.where(
                (Employee.department.in_(dept_alias_set))
                | (Employee.sub_department.in_(dept_alias_set))
            )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def create(self, employee: Employee) -> Employee:
        self.session.add(employee)
        await self.session.flush()
        await self.session.refresh(employee)
        return employee

    async def update(self, employee: Employee) -> Employee:
        await self.session.flush()
        await self.session.refresh(employee)
        return employee

    async def lock_feishu_snapshot(self) -> None:
        await self.session.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended("hr.employee.snapshot", 0)
                )
            )
        )

    async def lock_feishu_record(self, scoped_record_key: str) -> None:
        await self.session.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended(f"hr.employee.record:{scoped_record_key}", 0)
                )
            )
        )

    async def feishu_record_has_other_owner(
        self, employee_id: UUID, source_key: str, record_id: str
    ) -> bool:
        owner = await self.session.scalar(
            select(Employee.id)
            .where(
                Employee.id != employee_id,
                Employee.is_deleted.is_(False),
                Employee.feishu_record_id == record_id,
                or_(
                    Employee.feishu_source_key == source_key,
                    Employee.feishu_source_key.is_(None),
                ),
            )
            .limit(1)
        )
        return owner is not None

    async def pending_feishu_retirement_ids(self) -> list[UUID]:
        ids = await self.session.scalars(
            select(Employee.id)
            .where(Employee.is_deleted, Employee.feishu_retirement_pending)
            .order_by(Employee.id)
        )
        return list(ids)

    async def unresolved_feishu_retirement_numbers(
        self, source_key: str, employee_number: str | None = None
    ) -> set[str]:
        statement = select(Employee.employee_number).where(
            Employee.is_deleted,
            Employee.feishu_retirement_pending,
            Employee.feishu_retirement_source_key == source_key,
            Employee.feishu_retired_record_key.is_(None),
        )
        if employee_number is not None:
            statement = statement.where(Employee.employee_number == employee_number)
        numbers = await self.session.scalars(statement)
        return {number for number in numbers if number}

    async def upsert_by_employee_number(
        self, data: dict[str, Any]
    ) -> Literal["created", "updated", "skipped"]:
        """Apply roster data while protecting local approval and departure."""
        roster_status = data.get("status")
        if roster_status in _INACTIVE_EMPLOYEE_STATUSES:
            return "skipped"
        has_active_status = roster_status in _ROSTER_ACTIVE_STATUSES

        statement = (
            select(Employee)
            .where(Employee.employee_number == data["employee_number"])
            .order_by(Employee.is_deleted)
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        emp = (await self.session.execute(statement)).scalar_one_or_none()
        if emp is None:
            if not has_active_status:
                return "skipped"
            new_emp = Employee(
                **{k: v for k, v in data.items() if v is not None and v != ""}
            )
            self.session.add(new_emp)
            await self.session.flush()
            return "created"
        if emp.is_deleted or emp.status in _INACTIVE_EMPLOYEE_STATUSES:
            return "skipped"
        for key, value in data.items():
            if key != "id" and (key != "status" or has_active_status):
                setattr(emp, key, value)
        await self.session.flush()
        return "updated"

    async def retired_feishu_records(
        self, keys: set[str]
    ) -> list[tuple[str, str | None]]:
        if not keys:
            return []
        column = Employee.feishu_retired_record_key
        rows = await self.session.execute(
            select(column, Employee.employee_number).where(
                Employee.is_deleted.is_(True), column.in_(keys)
            )
        )
        return [(key, number) for key, number in rows if key is not None]

    async def delete_not_in_feishu(
        self,
        feishu_record_ids: set[str],
        *,
        source_key: str,
        protected_employee_numbers: frozenset[str] = frozenset(),
    ) -> int:
        """Archive absent linked employees while retaining local workflow history."""
        if not feishu_record_ids:
            return 0
        statement = update(Employee).where(
            Employee.is_deleted.is_(False),
            active_employee_status_filter(),
            Employee.feishu_source_key == source_key,
            Employee.feishu_record_id.isnot(None),
            Employee.feishu_record_id != "",
            ~Employee.feishu_record_id.in_(feishu_record_ids),
        )
        if protected_employee_numbers:
            statement = statement.where(
                or_(
                    Employee.employee_number.is_(None),
                    ~Employee.employee_number.in_(protected_employee_numbers),
                )
            )
        result = cast(
            CursorResult[Any],
            await self.session.execute(statement.values(is_deleted=True)),
        )
        return result.rowcount

    async def count_total(self) -> int:
        result = await self.session.execute(
            select(func.count()).where(Employee.is_deleted.is_(False))
        )
        return result.scalar() or 0

    async def _visible_department_filter(
        self, dept_alias_set: set[str] | None
    ) -> ColumnElement[bool] | None:
        page_scope = await employee_page_scope(self.session)
        if page_scope is not None:
            if not page_scope.is_all:
                return employee_department_expression().in_(
                    page_scope.department_names
                )
        elif dept_alias_set is not None:
            return (Employee.department.in_(dept_alias_set)) | (
                Employee.sub_department.in_(dept_alias_set)
            )
        return None

    async def get_filter_options(
        self, dept_alias_set: set[str] | None
    ) -> tuple[list[tuple[str, str | None]], list[str], list[str]]:
        department = func.trim(Employee.department)
        sub_department = func.nullif(func.trim(Employee.sub_department), "")
        level = func.trim(Employee.level)
        education = func.trim(Employee.education)
        dept_scope = await self._visible_department_filter(dept_alias_set)
        conditions: list[ColumnElement[bool]] = [Employee.is_deleted.is_(False)]
        if dept_scope is not None:
            conditions.append(dept_scope)

        departments = await self.session.execute(
            select(department, sub_department)
            .where(*conditions)
            .distinct()
            .order_by(department, sub_department)
        )
        levels = await self.session.scalars(
            select(level).where(*conditions, level != "").distinct().order_by(level)
        )
        educations = await self.session.scalars(
            select(education)
            .where(*conditions, education != "")
            .distinct()
            .order_by(education)
        )
        return list(departments.tuples()), list(levels), list(educations)

    async def get_stats(self, dept_alias_set: set[str] | None = None) -> dict[str, Any]:
        """Return employee statistics for dashboard."""
        dept_scope = await self._visible_department_filter(dept_alias_set)
        base = select(Employee).where(Employee.is_deleted.is_(False))
        if dept_scope is not None:
            base = base.where(dept_scope)

        # Total count
        total_result = await self.session.execute(
            select(func.count()).select_from(base.subquery())
        )
        total = total_result.scalar() or 0

        # Status distribution
        status_stmt = select(Employee.status, func.count()).where(
            Employee.is_deleted.is_(False)
        )
        if dept_scope is not None:
            status_stmt = status_stmt.where(dept_scope)
        status_result = await self.session.execute(
            status_stmt.group_by(Employee.status)
        )
        status_distribution = {row[0]: row[1] for row in status_result.all()}

        # Department distribution - 直接按员工一级部门（department 字段）分组统计。
        # 不依赖部门表名字匹配（部门表用"XX一车间"、员工用"XX车间"，名字不一致）。
        dept_stmt = select(Employee.department, func.count()).where(
            Employee.is_deleted.is_(False),
            Employee.department.isnot(None),
            Employee.department != "",
        )
        if dept_scope is not None:
            dept_stmt = dept_stmt.where(dept_scope)
        dept_result = await self.session.execute(
            dept_stmt.group_by(Employee.department).order_by(func.count().desc())
        )
        department_distribution = [
            {"department": row[0], "count": row[1]} for row in dept_result.all()
        ]

        # Education distribution
        edu_stmt = select(Employee.education, func.count()).where(
            Employee.is_deleted.is_(False),
            Employee.education.isnot(None),
            Employee.education != "",
        )
        if dept_scope is not None:
            edu_stmt = edu_stmt.where(dept_scope)
        edu_result = await self.session.execute(edu_stmt.group_by(Employee.education))
        education_distribution = {row[0]: row[1] for row in edu_result.all()}

        # ─── 提醒与流动指标 ───
        # 提醒类指标（合同到期/试用期转正/证书复审）基于在职员工全集计算，
        # 按当前用户数据范围过滤，与员工档案页「合同到期」横幅口径一致；
        # 当前合同到期日取 6 期合同最晚到期日，已续签（更晚一期已签订、
        # 到期为“无固定期限”或尚未填写）不统计
        from datetime import date as _date
        from datetime import timedelta as _timedelta

        today = _date.today()
        q_start_month = ((today.month - 1) // 3) * 3 + 1
        q_start = _date(today.year, q_start_month, 1)
        if q_start_month == 10:
            q_end = _date(today.year, 12, 31)
        else:
            # 下季度首月 1 日减一天 = 本季度最后一天（如 7 月季度 → 9-30）
            q_end = _date(today.year, q_start_month + 3, 1) + _timedelta(days=-1)
        window_30d_end = today + _timedelta(days=30)
        window_90d_end = today + _timedelta(days=90)
        month_start = today.replace(day=1)

        emp_query = select(Employee).where(
            Employee.is_deleted.is_(False),
            active_employee_status_filter(),
        )
        if dept_scope is not None:
            emp_query = emp_query.where(dept_scope)
        all_emps = (await self.session.execute(emp_query)).scalars().all()

        def _in_window(value: object, start: _date, end: _date) -> bool:
            return isinstance(value, _date) and start <= value <= end

        expiring: list[dict[str, Any]] = []
        expiring_90d: list[dict[str, Any]] = []
        probation_due: list[dict[str, Any]] = []
        certificate_due: list[dict[str, Any]] = []
        hires_this_month = 0
        for emp in all_emps:
            current_end = employee_current_contract_end(emp)
            if current_end is not None:
                seq, sign_date = employee_contract_round(emp, current_end)
                item = {
                    "employee_number": emp.employee_number,
                    "name": emp.name,
                    "department": emp.department,
                    "position": emp.position,
                    "contract_end_date": current_end.isoformat(),
                    "contract_sequence": seq,
                    "contract_sign_date": sign_date.isoformat()
                    if sign_date
                    else None,
                }
                if q_start <= current_end <= q_end:
                    expiring.append(item)
                if today <= current_end <= window_90d_end:
                    expiring_90d.append(item)
            planned = getattr(emp, "planned_probation_date", None)
            if (
                emp.status == "试用期"
                and isinstance(planned, _date)
                and _in_window(planned, today, window_30d_end)
            ):
                probation_due.append(
                    {
                        "employee_number": emp.employee_number,
                        "name": emp.name,
                        "department": emp.department,
                        "position": emp.position,
                        "planned_probation_date": planned.isoformat(),
                    }
                )
            review = getattr(emp, "certificate_review_date", None)
            if isinstance(review, _date) and _in_window(review, today, window_90d_end):
                certificate_due.append(
                    {
                        "employee_number": emp.employee_number,
                        "name": emp.name,
                        "department": emp.department,
                        "position": emp.position,
                        "qualification_type": getattr(
                            emp, "qualification_type", None
                        ),
                        "certificate_review_date": review.isoformat(),
                    }
                )
            if getattr(emp, "hire_date", None) and emp.hire_date >= month_start:
                hires_this_month += 1

        expiring.sort(key=lambda item: item["contract_end_date"])
        expiring_90d.sort(key=lambda item: item["contract_end_date"])
        probation_due.sort(key=lambda item: item["planned_probation_date"])
        certificate_due.sort(key=lambda item: item["certificate_review_date"])

        # 本月离职：离职员工转为软删，需绕过 is_deleted 按最后工作日统计
        departures_result = await self.session.execute(
            select(func.count()).select_from(Employee).where(
                Employee.status == "离职",
                Employee.last_working_day >= month_start,
            )
        )
        departures_this_month = departures_result.scalar() or 0

        return {
            "total": total,
            "status_distribution": status_distribution,
            "department_distribution": department_distribution,
            "education_distribution": education_distribution,
            "contract_expiring_count": len(expiring),
            "contract_expiring_list": expiring,
            "contract_expiring_90d_count": len(expiring_90d),
            "contract_expiring_90d_list": expiring_90d,
            "probation_due_count": len(probation_due),
            "probation_due_list": probation_due,
            "certificate_due_count": len(certificate_due),
            "certificate_due_list": certificate_due,
            "hires_this_month": hires_this_month,
            "departures_this_month": departures_this_month,
        }

    def _apply_filters(self, stmt: Any, **filters: Any) -> Any:
        """Apply common filters to a select statement."""
        if filters.get("department"):
            stmt = stmt.where(Employee.department.ilike(f"{filters['department']}%"))
        if filters.get("status"):
            stmt = stmt.where(Employee.status == filters["status"])
        else:
            stmt = stmt.where(Employee.status != "待审批")
        if filters.get("keyword"):
            stmt = stmt.where(
                Employee.name.ilike(f"{filters['keyword']}%")
                | Employee.employee_number.ilike(f"{filters['keyword']}%")
            )
        if filters.get("team"):
            stmt = stmt.where(Employee.team == filters["team"])
        if filters.get("position"):
            stmt = stmt.where(Employee.position.ilike(f"{filters['position']}%"))
        if filters.get("job_category"):
            stmt = stmt.where(Employee.job_category == filters["job_category"])
        if filters.get("level"):
            stmt = stmt.where(Employee.level == filters["level"])
        if filters.get("gender"):
            stmt = stmt.where(Employee.gender == filters["gender"])
        if filters.get("education"):
            stmt = stmt.where(Employee.education == filters["education"])
        if filters.get("political_status"):
            stmt = stmt.where(Employee.political_status == filters["political_status"])
        if filters.get("marital_status"):
            stmt = stmt.where(Employee.marital_status == filters["marital_status"])
        if filters.get("status_category"):
            stmt = stmt.where(Employee.status_category == filters["status_category"])
        if filters.get("age_min") is not None:
            stmt = stmt.where(Employee.age >= filters["age_min"])
        if filters.get("age_max") is not None:
            stmt = stmt.where(Employee.age <= filters["age_max"])
        if filters.get("birth_year_min") is not None:
            stmt = stmt.where(Employee.birth_year >= filters["birth_year_min"])
        if filters.get("birth_year_max") is not None:
            stmt = stmt.where(Employee.birth_year <= filters["birth_year_max"])
        if filters.get("hire_date_after"):
            stmt = stmt.where(Employee.hire_date >= filters["hire_date_after"])
        if filters.get("hire_date_before"):
            stmt = stmt.where(Employee.hire_date <= filters["hire_date_before"])
        if filters.get("factory_entry_date_after"):
            stmt = stmt.where(
                Employee.factory_entry_date >= filters["factory_entry_date_after"]
            )
        if filters.get("factory_entry_date_before"):
            stmt = stmt.where(
                Employee.factory_entry_date <= filters["factory_entry_date_before"]
            )
        if filters.get("work_start_date_after"):
            stmt = stmt.where(
                Employee.work_start_date >= filters["work_start_date_after"]
            )
        if filters.get("work_start_date_before"):
            stmt = stmt.where(
                Employee.work_start_date <= filters["work_start_date_before"]
            )
        return stmt

    async def group_count(
        self, field_name: str, **filters: Any
    ) -> list[dict[str, Any]]:
        """Group employees by a field and count occurrences.

        Returns:
            List of {"value": field_value, "count": int} sorted by count descending.
        """
        field = getattr(Employee, field_name, None)
        if field is None:
            return []

        stmt = select(field, func.count().label("count")).where(
            Employee.is_deleted.is_(False)
        )
        stmt = self._apply_filters(stmt, **filters)
        stmt = stmt.group_by(field).order_by(desc("count"))
        result = cast(CursorResult[Any], await self.session.execute(stmt))
        rows = result.all()
        return [
            {"value": row[0], "count": row[1]} for row in rows if row[0] is not None
        ]

    async def get_distinct_values(self, field_name: str, **filters: Any) -> list[str]:
        """Get distinct non-null values for a field.

        Returns:
            List of distinct values.
        """
        field = getattr(Employee, field_name, None)
        if field is None:
            return []

        stmt = select(field).where(Employee.is_deleted.is_(False)).distinct()
        stmt = self._apply_filters(stmt, **filters)
        result = await self.session.execute(stmt)
        rows = result.all()
        return [row[0] for row in rows if row[0] is not None]

    async def count_synced(self, source_key: str) -> int:
        result = await self.session.execute(
            select(func.count()).where(
                Employee.is_deleted.is_(False),
                Employee.feishu_record_id.isnot(None),
                Employee.feishu_source_key == source_key,
            )
        )
        return result.scalar() or 0

    async def soft_delete(self, employee: Employee) -> None:
        employee.is_deleted = True
        await self.session.flush()

    async def list_contract_expiring(
        self,
        start_date: date,
        end_date: date,
        department: str | None = None,
        page: int = 1,
        page_size: int = 20,
        dept_alias_set: set[str] | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """筛选合同到期人员。取6个合同字段中最晚的非空日期；已续签不返回。"""

        # Ensure date objects (defensive)
        if isinstance(start_date, str):
            start_date = dt.strptime(start_date, "%Y-%m-%d").date()
        if isinstance(end_date, str):
            end_date = dt.strptime(end_date, "%Y-%m-%d").date()

        stmt = select(Employee).where(
            Employee.is_deleted.is_(False),
            active_employee_status_filter(),
        )
        if dept_alias_set is not None:
            # 部门级数据隔离：可见部门别名集合
            stmt = stmt.where(
                (Employee.department.in_(dept_alias_set))
                | (Employee.sub_department.in_(dept_alias_set))
            )
        elif department:
            stmt = stmt.where(Employee.department.ilike(f"{department}%"))

        result = await self.session.execute(stmt)
        all_employees = result.scalars().all()

        expiring: list[dict[str, Any]] = []
        for emp in all_employees:
            max_date = employee_current_contract_end(emp)
            if max_date is None:
                continue
            if start_date <= max_date <= end_date:
                seq, sign_date = employee_contract_round(emp, max_date)
                expiring.append(
                    {
                        "employee_id": str(emp.id),
                        "employee_number": emp.employee_number,
                        "name": emp.name,
                        "department": emp.department,
                        "sub_department": getattr(emp, "sub_department", None),
                        "position": emp.position,
                        "contract_sign_date": sign_date.isoformat()
                        if sign_date
                        else None,
                        "contract_end_date": max_date.isoformat(),
                        "contract_sequence": seq,
                    }
                )

        # Sort by contract_end_date ascending
        expiring.sort(key=lambda x: x["contract_end_date"])
        total = len(expiring)
        offset = (page - 1) * page_size
        return expiring[offset : offset + page_size], total


class DepartmentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, department_id: UUID) -> HrDepartment | None:
        result = await self.session.execute(
            select(HrDepartment).where(
                HrDepartment.id == department_id, HrDepartment.is_deleted.is_(False)
            )
        )
        return result.scalar_one_or_none()

    async def get_by_code(self, code: str) -> HrDepartment | None:
        # 包含已删除记录，确保唯一性检查覆盖软删除数据
        result = await self.session.execute(
            select(HrDepartment).where(HrDepartment.code == code)
        )
        return result.scalar_one_or_none()

    async def list_departments(
        self,
        *,
        keyword: str | None = None,
        parent_id: UUID | None = None,
        leader_name: str | None = None,
        page: int = 1,
        page_size: int = 20,
        dept_alias_set: set[str] | None = None,
    ) -> tuple[list[HrDepartment], int]:
        stmt = select(HrDepartment).where(HrDepartment.is_deleted.is_(False))
        if dept_alias_set is not None:
            stmt = stmt.where(HrDepartment.name.in_(dept_alias_set))

        if keyword:
            stmt = stmt.where(
                HrDepartment.name.ilike(f"%{keyword}%")
                | HrDepartment.code.ilike(f"%{keyword}%")
            )

        if parent_id is not None:
            stmt = stmt.where(HrDepartment.parent_id == parent_id)

        if leader_name:
            stmt = stmt.where(HrDepartment.leader_name.ilike(f"%{leader_name}%"))

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_result = await self.session.execute(count_stmt)
        total = total_result.scalar() or 0

        stmt = stmt.order_by(asc(HrDepartment.sort_order), asc(HrDepartment.name))
        stmt = stmt.offset((page - 1) * page_size).limit(page_size)

        result = await self.session.execute(stmt)
        return list(result.scalars().all()), total

    async def list_all_departments(self) -> list[HrDepartment]:
        """获取所有未删除的部门，用于构建组织机构树。"""
        stmt: Select[Any] = (
            select(HrDepartment)
            .where(HrDepartment.is_deleted.is_(False))
            .order_by(asc(HrDepartment.sort_order), asc(HrDepartment.name))
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_feishu_open_department_id(
        self, open_id: str
    ) -> HrDepartment | None:
        result = await self.session.execute(
            select(HrDepartment).where(
                HrDepartment.feishu_open_department_id == open_id,
                HrDepartment.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def create(self, department: HrDepartment) -> HrDepartment:
        self.session.add(department)
        await self.session.flush()
        await self.session.refresh(department)
        return department

    async def update(self, department: HrDepartment) -> HrDepartment:
        await self.session.flush()
        await self.session.refresh(department)
        return department

    async def soft_delete(self, department: HrDepartment) -> None:
        department.is_deleted = True
        await self.session.flush()


class TeamRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, team_id: UUID) -> Team | None:
        result = await self.session.execute(
            select(Team)
            .where(Team.id == team_id, Team.is_deleted.is_(False))
            .options(selectinload(Team.department))
        )
        return result.scalar_one_or_none()

    async def list_teams(
        self,
        *,
        department_id: UUID | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[Team], int]:
        stmt = (
            select(Team)
            .where(Team.is_deleted.is_(False))
            .options(selectinload(Team.department))
        )

        if department_id:
            stmt = stmt.where(Team.department_id == department_id)
        if keyword:
            stmt = stmt.where(
                Team.name.ilike(f"%{keyword}%") | Team.code.ilike(f"%{keyword}%")
            )

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_result = await self.session.execute(count_stmt)
        total = total_result.scalar() or 0

        stmt = stmt.order_by(asc(Team.created_at))
        stmt = stmt.offset((page - 1) * page_size).limit(page_size)

        result = cast(CursorResult[Any], await self.session.execute(stmt))
        return list(result.scalars().all()), total

    async def create(self, team: Team) -> Team:
        self.session.add(team)
        await self.session.flush()
        await self.session.refresh(team)
        return team

    async def update(self, team: Team) -> Team:
        await self.session.flush()
        await self.session.refresh(team)
        return team

    async def soft_delete(self, team: Team) -> None:
        team.is_deleted = True
        await self.session.flush()


class OffboardingRecordRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(
        self, record_id: UUID, *, for_update: bool = False
    ) -> OffboardingRecord | None:
        statement = (
            select(OffboardingRecord)
            .where(
                OffboardingRecord.id == record_id,
                OffboardingRecord.is_deleted.is_(False),
            )
            .options(selectinload(OffboardingRecord.employee))
        )
        if for_update:
            statement = statement.with_for_update().execution_options(
                populate_existing=True
            )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def lock_feishu_sync(self) -> None:
        await self.session.execute(
            select(
                func.pg_advisory_xact_lock(
                    func.hashtextextended("hr.offboarding.feishu", 0)
                )
            )
        )

    async def pending_feishu_ids(self) -> list[UUID]:
        result = await self.session.scalars(
            select(OffboardingRecord.id)
            .where(
                OffboardingRecord.feishu_write_pending,
                or_(
                    OffboardingRecord.feishu_record_id.is_(None),
                    OffboardingRecord.feishu_update_fields.is_not(None),
                ),
                OffboardingRecord.feishu_delete_pending.is_(False),
                OffboardingRecord.is_deleted.is_(False),
            )
            .order_by(OffboardingRecord.id)
        )
        return list(result)

    async def pending_feishu_delete_ids(self) -> list[UUID]:
        result = await self.session.scalars(
            select(OffboardingRecord.id)
            .where(OffboardingRecord.feishu_delete_pending)
            .order_by(OffboardingRecord.id)
        )
        return list(result)

    async def pending_materials_ids(self) -> list[UUID]:
        result = await self.session.scalars(
            select(OffboardingRecord.id)
            .where(
                OffboardingRecord.materials_delivery_pending,
                OffboardingRecord.feishu_delete_pending.is_(False),
                OffboardingRecord.is_deleted.is_(False),
            )
            .order_by(OffboardingRecord.id)
        )
        return list(result)

    async def list_records(
        self,
        *,
        employee_id: UUID | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
        dept_alias_set: set[str] | None = None,
    ) -> tuple[list[OffboardingRecord], int]:
        stmt = (
            select(OffboardingRecord)
            .where(OffboardingRecord.is_deleted.is_(False))
            .options(selectinload(OffboardingRecord.employee))
        )

        if dept_alias_set is not None:
            stmt = stmt.where(
                department_owner_expression(
                    OffboardingRecord.department, OffboardingRecord.sub_department
                ).in_(dept_alias_set)
            )
        if employee_id:
            stmt = stmt.where(OffboardingRecord.employee_id == employee_id)
        if keyword:
            stmt = stmt.where(
                OffboardingRecord.name.ilike(f"%{keyword}%")
                | OffboardingRecord.employee_number.ilike(f"%{keyword}%")
            )

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_result = await self.session.execute(count_stmt)
        total = total_result.scalar() or 0

        stmt = stmt.order_by(desc(OffboardingRecord.created_at))
        stmt = stmt.offset((page - 1) * page_size).limit(page_size)

        result = await self.session.execute(stmt)
        return list(result.scalars().all()), total

    async def create(self, record: OffboardingRecord) -> OffboardingRecord:
        self.session.add(record)
        await self.session.flush()
        return record

    async def update(self, record: OffboardingRecord) -> OffboardingRecord:
        await self.session.flush()
        await self.session.refresh(record)
        return record

    async def soft_delete(self, record: OffboardingRecord) -> None:
        record.is_deleted = True
        await self.session.flush()

    async def get_by_feishu_record_id(
        self,
        feishu_record_id: str,
        *,
        source_key: str | None,
        include_confirmed_deletes: bool = False,
        for_update: bool = False,
    ) -> OffboardingRecord | None:
        active = OffboardingRecord.is_deleted.is_(False)
        statement = select(OffboardingRecord).where(
            OffboardingRecord.feishu_record_id == feishu_record_id,
            OffboardingRecord.feishu_write_source_key == source_key,
            or_(active, OffboardingRecord.feishu_delete_confirmed.is_(True))
            if include_confirmed_deletes
            else active,
        )
        if for_update:
            statement = statement.with_for_update().execution_options(
                populate_existing=True
            )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def feishu_record_has_other_owner(self, record: OffboardingRecord) -> bool:
        """Check that no peer claims the same already resolved table row."""
        other = await self.session.scalar(
            select(OffboardingRecord.id)
            .where(
                OffboardingRecord.id != record.id,
                OffboardingRecord.feishu_record_id == record.feishu_record_id,
                OffboardingRecord.feishu_write_source_key
                == record.feishu_write_source_key,
                or_(
                    OffboardingRecord.is_deleted.is_(False),
                    OffboardingRecord.feishu_delete_confirmed,
                ),
            )
            .limit(1)
        )
        return other is not None

    async def get_existing_employee_departure(
        self, employee: Employee
    ) -> OffboardingRecord | None:
        """Reuse a departure belonging to this employment, including a legacy match."""
        record = OffboardingRecord
        result = await self.session.execute(
            select(record)
            .where(
                record.is_deleted.is_(False),
                or_(
                    record.employee_id == employee.id,
                    and_(
                        record.employee_id.is_(None),
                        record.employee_number == employee.employee_number,
                        record.name == employee.name,
                        record.offboarding_date >= employee.hire_date,
                    ),
                ),
            )
            .order_by(record.employee_id.is_(None), record.created_at)
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()

    async def list_all(self, *, for_update: bool = False) -> list[OffboardingRecord]:
        """获取飞书对账所需的全部离职记录，包括已确认删除的记录。"""
        statement = select(OffboardingRecord)
        if for_update:
            statement = (
                statement.order_by(OffboardingRecord.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        result = await self.session.execute(statement)
        return list(result.scalars().all())


class PositionTransferRecordRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, record_id: UUID) -> PositionTransferRecord | None:
        result = await self.session.execute(
            select(PositionTransferRecord)
            .where(
                PositionTransferRecord.id == record_id,
                PositionTransferRecord.is_deleted.is_(False),
            )
            .options(selectinload(PositionTransferRecord.employee))
        )
        return result.scalar_one_or_none()

    async def list_records(
        self,
        *,
        employee_id: UUID | None = None,
        approval_status: str | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
        dept_alias_set: set[str] | None = None,
    ) -> tuple[list[PositionTransferRecord], int]:
        stmt = (
            select(PositionTransferRecord)
            .where(PositionTransferRecord.is_deleted.is_(False))
            .options(selectinload(PositionTransferRecord.employee))
        )

        if dept_alias_set is not None:
            # 部门级数据隔离：可见部门别名集合（原部门/申请部门任一命中）
            stmt = stmt.where(
                (PositionTransferRecord.department_before.in_(dept_alias_set))
                | (PositionTransferRecord.apply_department.in_(dept_alias_set))
            )
        if employee_id:
            stmt = stmt.where(PositionTransferRecord.employee_id == employee_id)
        if approval_status:
            stmt = stmt.where(PositionTransferRecord.approval_status == approval_status)
        if keyword:
            stmt = stmt.where(
                PositionTransferRecord.employee_name.ilike(f"%{keyword}%")
                | PositionTransferRecord.employee_number.ilike(f"%{keyword}%")
            )

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_result = await self.session.execute(count_stmt)
        total = total_result.scalar() or 0

        stmt = stmt.order_by(desc(PositionTransferRecord.effective_date))
        stmt = stmt.offset((page - 1) * page_size).limit(page_size)

        result = await self.session.execute(stmt)
        return list(result.scalars().all()), total

    async def create(self, record: PositionTransferRecord) -> PositionTransferRecord:
        self.session.add(record)
        await self.session.flush()
        await self.session.refresh(record)
        return record

    async def update(self, record: PositionTransferRecord) -> PositionTransferRecord:
        await self.session.flush()
        await self.session.refresh(record)
        return record

    async def soft_delete(self, record: PositionTransferRecord) -> None:
        record.is_deleted = True
        await self.session.flush()

    async def get_by_feishu_record_id(
        self, feishu_record_id: str
    ) -> PositionTransferRecord | None:
        result = await self.session.execute(
            select(PositionTransferRecord).where(
                PositionTransferRecord.feishu_record_id == feishu_record_id,
                PositionTransferRecord.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def list_all_with_feishu_id(self) -> list[PositionTransferRecord]:
        "查所有有 feishu_record_id 的记录（含已软删"
        "残留，用于飞书主源同步对比后物理清理）。"
        result = await self.session.execute(
            select(PositionTransferRecord).where(
                PositionTransferRecord.feishu_record_id.isnot(None),
                PositionTransferRecord.feishu_record_id != "",
            )
        )
        return list(result.scalars().all())


class _LegacyFeishuRecordRepository:
    model: type[OnboardingRecord] | type[DepartureRecord]

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(
        self, record_id: UUID, *, for_update: bool = False,
    ) -> Any | None:
        statement = select(self.model).where(
            self.model.id == record_id,
            self.model.is_deleted.is_(False),
        )
        if for_update:
            statement = statement.with_for_update().execution_options(
                populate_existing=True
            )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    async def get_by_feishu_record_id(self, feishu_record_id: str) -> Any | None:
        result = await self.session.execute(
            select(self.model).where(
                self.model.feishu_record_id == feishu_record_id,
                self.model.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def create(self, record: Any) -> Any:
        self.session.add(record)
        await self.session.flush()
        await self.session.refresh(record)
        return record

    async def update(self, record: Any) -> Any:
        await self.session.flush()
        await self.session.refresh(record)
        return record

    async def upsert_by_feishu_record_id(self, data: dict[str, Any]) -> Any:
        record_id = data.get("feishu_record_id")
        if not record_id:
            raise ValueError("feishu_record_id is required for upsert")
        record = await self.get_by_feishu_record_id(record_id)
        if record:
            for key, value in data.items():
                if key != "id" and value is not None:
                    setattr(record, key, value)
            return await self.update(record)
        return await self.create(
            self.model(
                **{key: value for key, value in data.items() if value is not None}
            )
        )

    async def count_total(self) -> int:
        result = await self.session.execute(
            select(func.count()).where(self.model.is_deleted.is_(False))
        )
        return result.scalar() or 0

    async def count_synced(self) -> int:
        result = await self.session.execute(
            select(func.count()).where(
                self.model.is_deleted.is_(False),
                self.model.feishu_record_id.isnot(None),
            )
        )
        return result.scalar() or 0

    async def soft_delete(self, record: Any) -> None:
        record.is_deleted = True
        await self.session.flush()


class OnboardingRecordRepository(_LegacyFeishuRecordRepository):
    model = OnboardingRecord

    async def list_records(
        self,
        *,
        department: str | None = None,
        position: str | None = None,
        is_employed: str | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        dept_alias_set: set[str] | None = None,
    ) -> tuple[list[OnboardingRecord], int]:
        stmt = select(OnboardingRecord).where(OnboardingRecord.is_deleted.is_(False))
        if dept_alias_set is not None:
            stmt = stmt.where(OnboardingRecord.department.in_(dept_alias_set))
        if department:
            stmt = stmt.where(OnboardingRecord.department == department)
        if position:
            stmt = stmt.where(OnboardingRecord.position.ilike(f"%{position}%"))
        if is_employed:
            stmt = stmt.where(OnboardingRecord.is_employed == is_employed)
        if keyword:
            stmt = stmt.where(
                OnboardingRecord.name.ilike(f"%{keyword}%")
                | OnboardingRecord.employee_number.ilike(f"%{keyword}%")
            )
        return await self._paginate(stmt, sort_by, sort_order, page, page_size)

    async def _paginate(
        self,
        stmt: Any,
        sort_by: str,
        sort_order: str,
        page: int,
        page_size: int,
    ) -> tuple[list[OnboardingRecord], int]:
        total_result = await self.session.execute(
            select(func.count()).select_from(stmt.subquery())
        )
        sort_column = getattr(OnboardingRecord, sort_by, OnboardingRecord.created_at)
        result = await self.session.execute(
            stmt.order_by((desc if sort_order == "desc" else asc)(sort_column))
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(result.scalars().all()), total_result.scalar() or 0


class DepartureRecordRepository(_LegacyFeishuRecordRepository):
    model = DepartureRecord

    async def list_records(
        self,
        *,
        department: str | None = None,
        offboarding_type: str | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
        sort_by: str = "offboarding_date",
        sort_order: str = "desc",
        dept_alias_set: set[str] | None = None,
    ) -> tuple[list[DepartureRecord], int]:
        stmt = select(DepartureRecord).where(DepartureRecord.is_deleted.is_(False))
        if dept_alias_set is not None:
            stmt = stmt.where(func.trim(DepartureRecord.department).in_(dept_alias_set))
        if department:
            stmt = stmt.where(DepartureRecord.department == department)
        if offboarding_type:
            stmt = stmt.where(DepartureRecord.offboarding_type == offboarding_type)
        if keyword:
            stmt = stmt.where(
                DepartureRecord.name.ilike(f"%{keyword}%")
                | DepartureRecord.department.ilike(f"%{keyword}%")
                | DepartureRecord.position.ilike(f"%{keyword}%")
            )
        total_result = await self.session.execute(
            select(func.count()).select_from(stmt.subquery())
        )
        sort_column = getattr(
            DepartureRecord, sort_by, DepartureRecord.offboarding_date
        )
        result = await self.session.execute(
            stmt.order_by((desc if sort_order == "desc" else asc)(sort_column))
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(result.scalars().all()), total_result.scalar() or 0


class TrainingLedgerRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, record_id: UUID) -> TrainingLedger | None:
        result = await self.session.execute(
            select(TrainingLedger).where(
                TrainingLedger.id == record_id,
                TrainingLedger.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def list_records(
        self,
        *,
        employee_number: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        session_id: UUID | None = None,
        page: int = 1,
        page_size: int = 20,
        sort_by: str = "training_date",
        sort_order: str = "desc",
        dept_alias_set: set[str] | None = None,
    ) -> tuple[list[TrainingLedger], int]:
        stmt = select(TrainingLedger).where(TrainingLedger.is_deleted.is_(False))

        if dept_alias_set is not None:
            # 部门级数据隔离：可见部门别名集合（兼容存量空值回退授课部门）
            stmt = stmt.where(
                or_(
                    TrainingLedger.ledger_department.in_(dept_alias_set),
                    and_(
                        TrainingLedger.ledger_department.is_(None),
                        TrainingLedger.teaching_dept.in_(dept_alias_set),
                    ),
                )
            )
        if employee_number:
            stmt = stmt.where(TrainingLedger.employee_number == employee_number)
        if session_id:
            stmt = stmt.where(TrainingLedger.session_id == session_id)
        if date_from:
            stmt = stmt.where(TrainingLedger.training_date >= date_from)
        if date_to:
            stmt = stmt.where(TrainingLedger.training_date <= date_to)

        count_stmt = select(func.count()).select_from(stmt.subquery())
        sort_column = getattr(TrainingLedger, sort_by, TrainingLedger.training_date)
        order_func = desc if sort_order == "desc" else asc
        data_stmt = (
            stmt.order_by(order_func(sort_column))
            .offset((page - 1) * page_size)
            .limit(page_size)
        )

        total_result = await self.session.execute(count_stmt)
        total = total_result.scalar() or 0

        data_result = await self.session.execute(data_stmt)
        return list(data_result.scalars().all()), total

    async def list_all_for_employee_list(self) -> list[TrainingLedger]:
        """全部未删除且呈现中的台账，按培训日期/时间升序（员工培训清单按姓名全量匹配用）."""
        result = await self.session.execute(
            select(TrainingLedger)
            .where(
                TrainingLedger.is_deleted.is_(False),
                TrainingLedger.is_presented.is_(True),
            )
            .order_by(
                TrainingLedger.training_date.asc(),
                TrainingLedger.training_datetime.asc(),
            )
        )
        return list(result.scalars().all())

    async def list_by_date(
        self, training_date: date, *, dept_alias_set: set[str] | None = None
    ) -> list[TrainingLedger]:
        """查询指定日期的所有未删除台账记录."""
        stmt = select(TrainingLedger).where(
            TrainingLedger.training_date == training_date,
            TrainingLedger.is_deleted.is_(False),
        )
        if dept_alias_set is not None:
            stmt = stmt.where(
                func.coalesce(
                    TrainingLedger.ledger_department, TrainingLedger.teaching_dept
                ).in_(dept_alias_set)
            )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def create(self, record: TrainingLedger) -> TrainingLedger:
        self.session.add(record)
        await self.session.flush()
        # INSERT 后 PostgreSQL RETURNING 自动回填 id/created_at/updated_at
        return record

    async def add_all(self, records: list[TrainingLedger]) -> None:
        """批量新增并一次 flush（导入大批量记录时避免逐行 DB 往返）。"""
        if not records:
            return
        self.session.add_all(records)
        await self.session.flush()

    async def update(self, record: TrainingLedger) -> TrainingLedger:
        await self.session.flush()
        # UPDATE 后必须 select re-fetch 获取 onupdate 回填值
        result = await self.session.execute(
            select(TrainingLedger).where(
                TrainingLedger.id == record.id,
                TrainingLedger.is_deleted.is_(False),
            )
        )
        return result.scalar_one()

    async def soft_delete(self, record: TrainingLedger) -> None:
        record.is_deleted = True
        await self.session.flush()

    @staticmethod
    def bare201_hidden_when_split() -> Any:
        """裸名「201二车间」总副本隐藏条件：同会话已存在规范(MC/DR)拆分副本时.

        返回 SQLAlchemy 条件表达式，作为附加 where 使用；
        无拆分副本的老培训（如 ICH Q7）裸名副本保持可见。
        """
        from sqlalchemy import exists, not_
        from sqlalchemy.orm import aliased

        sibling = aliased(TrainingLedger)
        has_split = exists(
            select(sibling.id).where(
                sibling.session_id == TrainingLedger.session_id,
                sibling.ledger_department.in_(("201二车间（MC）", "201二车间（DR）")),
                sibling.is_deleted.is_(False),
            )
        )
        return not_(
            and_(
                TrainingLedger.ledger_department == "201二车间",
                TrainingLedger.session_id.is_not(None),
                has_split,
            )
        )

    async def list_by_department(
        self,
        department: str,
        page: int = 1,
        page_size: int = 200,
    ) -> tuple[list[TrainingLedger], int]:
        # 按归属部门（ledger_department）筛选；兼容存量空值回退授课部门
        # 201二车间 家族读端集合见 ledger_dept_read_family（MC/DR 不互见）
        from app.modules.hr.training_dept_resolver import ledger_dept_read_family

        dept_values = await ledger_dept_read_family(self.session, department)
        is_201_family = department in ("201二车间（MC）", "201二车间（DR）")
        # 201 家族裸名「201二车间」不能通过 ledger_department/teaching_dept 直接匹配，
        # 否则裸名记录会无条件落入 MC/DR；只能按 trainees 的飞书部门归属判断
        # （见下方裸名条件）。
        if is_201_family:
            dept_values = [v for v in dept_values if v != "201二车间"]
        conditions = [
            TrainingLedger.ledger_department.in_(dept_values),
            and_(
                TrainingLedger.ledger_department.is_(None),
                TrainingLedger.teaching_dept.in_(dept_values),
            ),
        ]
        # 201 家族裸名「201二车间」记录（归属部门或授课部门为裸名）：
        # 按 trainees 姓名在飞书联系人中的部门判断归属
        # MC 匹配飞书部门 "201二车间"，
        # DR 匹配 "201二车间（多拉）"/"201二车间（多拉菌素）"
        # 仅 201 家族生效；其他部门保持原逻辑（不受影响）
        if is_201_family:
            from sqlalchemy import exists

            from app.modules.hr.models import HrFeishuMember
            from app.modules.hr.training_dept_resolver import training_dept_aliases_of

            feishu_depts = await training_dept_aliases_of(self.session, department)
            if feishu_depts:
                # trainees 是顿号/换行分隔的姓名字符串，
                # 用正则边界匹配飞书联系人姓名 → 检查其 department 是否在目标集合
                has_matching_trainee = exists(
                    select(HrFeishuMember.id).where(
                        HrFeishuMember.is_deleted.is_(False),
                        HrFeishuMember.department.in_(feishu_depts),
                        TrainingLedger.trainees.regexp_match(
                            func.concat(
                                "(^|[、\\s\\n\\r])",
                                HrFeishuMember.name,
                                "([、\\s\\n\\r]|$)",
                            )
                        ),
                    )
                )
                bare_ledger = or_(
                    TrainingLedger.ledger_department == "201二车间",
                    and_(
                        TrainingLedger.ledger_department.is_(None),
                        TrainingLedger.teaching_dept == "201二车间",
                    ),
                )
                conditions.append(
                    and_(
                        bare_ledger,
                        has_matching_trainee,
                    )
                )
        stmt = select(TrainingLedger).where(
            or_(*conditions),
            TrainingLedger.is_deleted.is_(False),
        )
        if is_201_family:
            # 有拆分副本时隐藏裸名总副本（列表与 ESG 同步同口径）
            stmt = stmt.where(self.bare201_hidden_when_split())
        stmt = stmt.order_by(TrainingLedger.training_datetime.desc())

        count_stmt = select(func.count()).select_from(stmt.subquery())
        data_stmt = stmt.offset((page - 1) * page_size).limit(page_size)

        total_result = await self.session.execute(count_stmt)
        total = total_result.scalar() or 0
        data_result = await self.session.execute(data_stmt)
        return list(data_result.scalars().all()), total

    async def mark_owner_deleted(self, session_id: UUID, exclude_id: UUID) -> None:
        """主办方删除后，同 session 其他未删除副本标记 owner_deleted（变红提示）."""
        await self.session.execute(
            update(TrainingLedger)
            .where(
                TrainingLedger.session_id == session_id,
                TrainingLedger.id != exclude_id,
                TrainingLedger.is_deleted.is_(False),
            )
            .values(owner_deleted=True)
        )

    async def delete_all_by_department(self, department: str) -> int:
        """批量软删除部门全部台账记录，返回删除条数.

        主办方（落款部门）记录被清空时，同培训其他部门副本标记
        owner_deleted（变红提示）。
        """
        rows = (
            (
                await self.session.execute(
                    select(TrainingLedger).where(
                        or_(
                            TrainingLedger.ledger_department == department,
                            and_(
                                TrainingLedger.ledger_department.is_(None),
                                TrainingLedger.teaching_dept == department,
                            ),
                        ),
                        TrainingLedger.is_deleted.is_(False),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            return 0
        # 主办方记录被清空 → 同培训其他部门副本标记 owner_deleted
        for record in rows:
            if record.session_id:
                session = await self.session.get(TrainingSession, record.session_id)
                if (
                    session
                    and session.department
                    and record.ledger_department == session.department
                ):
                    await self.mark_owner_deleted(
                        session_id=record.session_id, exclude_id=record.id
                    )
        for record in rows:
            record.is_deleted = True
        await self.session.flush()
        return len(rows)

    async def get_by_source(
        self, source_type: str, source_id: str
    ) -> TrainingLedger | None:
        result = await self.session.execute(
            select(TrainingLedger).where(
                TrainingLedger.source_type == source_type,
                TrainingLedger.source_id == source_id,
                TrainingLedger.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def list_all_training_departments(
        self, *, include_custom: bool = True
    ) -> list[str]:
        """培训模块所有有数据的部门：台账/ESG/年度计划/岗位清单/培训师/培训会话
        并集，叠加人员配置部门与自定义部门，再按映射配置归一/排除/强制补入.

        include_custom=False 时不叠加自定义部门：删除守卫据此判断某部门是否
        "另有数据来源"（只看自定义行之外是否仍会出现该名字）。
        """

        from app.modules.hr.models import (
            EsgTrainingRecord,
            PositionTrainingList,
            Trainer,
            TrainingSession,
        )

        def _dept_stmt(column: Any, model: Any) -> Any:
            return select(column.label("dept")).where(
                model.is_deleted.is_(False),
                column.is_not(None),
                column != "",
            )

        stmts = [
            _dept_stmt(TrainingLedger.teaching_dept, TrainingLedger),
            _dept_stmt(EsgTrainingRecord.department, EsgTrainingRecord),
            _dept_stmt(AnnualTrainingPlan.department, AnnualTrainingPlan),
            _dept_stmt(PositionTrainingList.department, PositionTrainingList),
            _dept_stmt(Trainer.department, Trainer),
            _dept_stmt(TrainingSession.department, TrainingSession),
        ]
        union_subq = union_all(*stmts).subquery()
        # 排除公司级伪部门：培训会话存"公司级"，公司级年度计划存"公司"
        stmt: Select[Any] = (
            select(literal_column("dept"))
            .select_from(union_subq)
            .where(literal_column("dept").not_in(["公司级", "公司"]))
            .distinct()
            .order_by(literal_column("dept"))
        )
        result = await self.session.execute(stmt)
        depts = [row[0] for row in result.all()]

        # 叠加“呈现部门”底：人员配置的部门 +
        # 配置内人员真实部门（稳定，不随培训数据删除而消失）
        from app.modules.hr.models import TrainingPersonnelConfig

        cfg_rows = (
            await self.session.execute(
                select(
                    TrainingPersonnelConfig.department,
                    TrainingPersonnelConfig.personnel,
                ).where(TrainingPersonnelConfig.is_deleted.is_(False))
            )
        ).all()
        for cfg_dept, personnel in cfg_rows:
            if cfg_dept:
                depts.append(cfg_dept)
            if personnel:
                for item in personnel:
                    if isinstance(item, dict) and item.get("department"):
                        depts.append(item["department"])

        # 叠加手动添加的自定义部门（补充数据驱动部门）
        if include_custom:
            from app.modules.hr.models import HrCustomTrainingDepartment

            custom_rows = (
                await self.session.execute(
                    select(HrCustomTrainingDepartment.name).where(
                        HrCustomTrainingDepartment.is_deleted.is_(False)
                    )
                )
            ).all()
            for row in custom_rows:
                depts.append(row[0])

        # 后处理：按配置表归一/排除/强制补入（替代原硬编码 201 变体字典）
        # 一次查询，本地分拆为 norm_map / exclude / force_show
        all_mappings = await self.list_dept_mappings()
        norm_map = {
            m.source_name: m.target_name
            for m in all_mappings
            if m.mapping_type in ("special", "alias") and m.target_name
        }
        exclude = {m.source_name for m in all_mappings if m.mapping_type == "exclude"}
        force_show = {
            m.source_name for m in all_mappings if m.mapping_type == "force_show"
        }
        depts = [norm_map.get(d, d) for d in depts]
        depts = [d for d in depts if d not in exclude]
        for sub in sorted(force_show):
            if sub not in depts:
                depts.append(sub)
        return sorted(set(depts))

    async def list_custom_training_departments(self) -> list[str]:
        """获取手动添加的自定义部门列表"""
        from app.modules.hr.models import HrCustomTrainingDepartment

        stmt = (
            select(HrCustomTrainingDepartment.name)
            .where(HrCustomTrainingDepartment.is_deleted.is_(False))
            .order_by(HrCustomTrainingDepartment.name)
        )
        result = await self.session.execute(stmt)
        return [row[0] for row in result.all()]

    async def add_custom_training_department(
        self, name: str
    ) -> "HrCustomTrainingDepartment":
        """新增自定义部门；同名软删除行存在时恢复该行.

        唯一索引只对未删除记录生效（部分唯一索引），恢复软删除行可避免
        同名记录新旧并存。
        """
        from app.modules.hr.models import HrCustomTrainingDepartment

        existing = (
            (
                await self.session.execute(
                    select(HrCustomTrainingDepartment)
                    .where(HrCustomTrainingDepartment.name == name)
                    .limit(1)
                )
            )
            .scalars()
            .first()
        )
        if existing is not None:
            existing.is_deleted = False
            await self.session.flush()
            return existing
        dept = HrCustomTrainingDepartment(name=name)
        self.session.add(dept)
        await self.session.flush()
        return dept

    async def delete_custom_training_department(self, name: str) -> bool:
        """软删除自定义部门，返回是否找到并删除"""
        from app.modules.hr.models import HrCustomTrainingDepartment

        stmt = select(HrCustomTrainingDepartment).where(
            HrCustomTrainingDepartment.name == name,
            HrCustomTrainingDepartment.is_deleted.is_(False),
        )
        result = await self.session.execute(stmt)
        dept = result.scalar_one_or_none()
        if not dept:
            return False
        dept.is_deleted = True
        await self.session.flush()
        return True

    # ─── 培训部门映射配置（HR 设置维护）───

    async def list_dept_mappings(self) -> list["TrainingDeptMapping"]:
        """全部未删除的映射配置（解析层与前端共用，按优先级排序）"""
        from app.modules.hr.models import TrainingDeptMapping

        stmt = (
            select(TrainingDeptMapping)
            .where(TrainingDeptMapping.is_deleted.is_(False))
            .order_by(TrainingDeptMapping.priority, TrainingDeptMapping.created_at)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_dept_mapping(self, mapping_id: UUID) -> "TrainingDeptMapping | None":
        """按 ID 查询未删除的映射配置"""
        from app.modules.hr.models import TrainingDeptMapping

        stmt = select(TrainingDeptMapping).where(
            TrainingDeptMapping.id == mapping_id,
            TrainingDeptMapping.is_deleted.is_(False),
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def create_dept_mapping(self, data: dict[str, Any]) -> "TrainingDeptMapping":
        """新增映射配置"""
        from app.modules.hr.models import TrainingDeptMapping

        mapping = TrainingDeptMapping(**data)
        self.session.add(mapping)
        await self.session.flush()
        return mapping

    async def delete_dept_mapping(self, mapping: Any) -> None:
        """软删除映射配置"""
        mapping.is_deleted = True
        await self.session.flush()

    async def sync_by_session_id(
        self,
        *,
        session_id: UUID,
        exclude_id: UUID,
        update_data: dict[str, Any],
    ) -> int:
        """通过 session_id 批量同步核心字段到同会话的其他台账记录.

        排除当前记录自身，只更新未软删除的记录。
        返回实际更新的行数。
        """
        if not update_data:
            return 0
        stmt = (
            update(TrainingLedger)
            .where(
                TrainingLedger.session_id == session_id,
                TrainingLedger.id != exclude_id,
                TrainingLedger.is_deleted.is_(False),
            )
            .values(**update_data)
        )
        result = cast(CursorResult[Any], await self.session.execute(stmt))
        await self.session.flush()
        return result.rowcount or 0


class TrainingImportMappingRepository:
    """部门培训统计导入格式记忆."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_dept_fingerprint(
        self, department: str, fingerprint: str
    ) -> TrainingImportMapping | None:
        result = await self.session.execute(
            select(TrainingImportMapping).where(
                TrainingImportMapping.department == department,
                TrainingImportMapping.header_fingerprint == fingerprint,
                TrainingImportMapping.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def create(self, record: TrainingImportMapping) -> TrainingImportMapping:
        self.session.add(record)
        await self.session.flush()
        # INSERT 后 PostgreSQL RETURNING 自动回填 id/created_at/updated_at
        return record

    async def update(self, record: TrainingImportMapping) -> TrainingImportMapping:
        await self.session.flush()
        # UPDATE 后必须 select re-fetch 获取 onupdate 回填值
        result = await self.session.execute(
            select(TrainingImportMapping).where(
                TrainingImportMapping.id == record.id,
                TrainingImportMapping.is_deleted.is_(False),
            )
        )
        return result.scalar_one()


class TrainingLedgerPageRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_pages(self) -> list[TrainingLedgerPage]:
        result = await self.session.execute(
            select(TrainingLedgerPage).where(TrainingLedgerPage.is_deleted.is_(False))
        )
        return list(result.scalars().all())

    async def get_by_employee_number(
        self, employee_number: str
    ) -> TrainingLedgerPage | None:
        result = await self.session.execute(
            select(TrainingLedgerPage).where(
                TrainingLedgerPage.employee_number == employee_number,
                TrainingLedgerPage.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def list_pages_with_department(
        self,
    ) -> list[tuple[TrainingLedgerPage, str | None]]:
        """List all training ledger pages joined with employee department."""
        result = await self.session.execute(
            select(TrainingLedgerPage, Employee.department)
            .outerjoin(
                Employee, TrainingLedgerPage.employee_number == Employee.employee_number
            )
            .where(TrainingLedgerPage.is_deleted.is_(False))
        )
        return [(row[0], row[1]) for row in result.all()]

    async def create(self, page: TrainingLedgerPage) -> TrainingLedgerPage:
        self.session.add(page)
        await self.session.flush()
        await self.session.refresh(page)
        return page


class AnnualTrainingPlanRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, plan_id: UUID) -> AnnualTrainingPlan | None:
        result = await self.session.execute(
            select(AnnualTrainingPlan)
            .where(
                AnnualTrainingPlan.id == plan_id,
                AnnualTrainingPlan.is_deleted.is_(False),
            )
            .options(selectinload(AnnualTrainingPlan.items))
        )
        return result.scalar_one_or_none()

    async def get_by_year_and_department(
        self, year: int, department: str
    ) -> AnnualTrainingPlan | None:
        result = await self.session.execute(
            select(AnnualTrainingPlan).where(
                AnnualTrainingPlan.year == year,
                AnnualTrainingPlan.department == department,
                AnnualTrainingPlan.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def list_plans(
        self,
        *,
        year: int | None = None,
        department: str | None = None,
        page: int = 1,
        page_size: int = 20,
        dept_alias_set: set[str] | None = None,
    ) -> tuple[list[AnnualTrainingPlan], int]:
        stmt = select(AnnualTrainingPlan).where(
            AnnualTrainingPlan.is_deleted.is_(False)
        )

        if year is not None:
            stmt = stmt.where(AnnualTrainingPlan.year == year)
        if dept_alias_set is not None:
            # 部门级数据隔离：可见部门别名集合
            stmt = stmt.where(AnnualTrainingPlan.department.in_(dept_alias_set))
        elif department:
            stmt = stmt.where(AnnualTrainingPlan.department.ilike(f"%{department}%"))

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_result = await self.session.execute(count_stmt)
        total = total_result.scalar() or 0

        stmt = stmt.order_by(
            desc(AnnualTrainingPlan.year), asc(AnnualTrainingPlan.department)
        )
        stmt = stmt.offset((page - 1) * page_size).limit(page_size)

        result = await self.session.execute(stmt)
        return list(result.scalars().all()), total

    async def create(self, plan: AnnualTrainingPlan) -> AnnualTrainingPlan:
        self.session.add(plan)
        await self.session.flush()
        await self.session.refresh(plan)
        return plan

    async def update(self, plan: AnnualTrainingPlan) -> AnnualTrainingPlan:
        await self.session.flush()
        await self.session.refresh(plan)
        return plan

    async def soft_delete(self, plan: AnnualTrainingPlan) -> None:
        plan.is_deleted = True
        await self.session.flush()


class AnnualTrainingPlanItemRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_items(self, plan_id: UUID) -> list[AnnualTrainingPlanItem]:
        result = await self.session.execute(
            select(AnnualTrainingPlanItem)
            .where(
                AnnualTrainingPlanItem.plan_id == plan_id,
                AnnualTrainingPlanItem.is_deleted.is_(False),
            )
            .order_by(
                asc(AnnualTrainingPlanItem.sort_order),
                asc(AnnualTrainingPlanItem.created_at),
            )
        )
        return list(result.scalars().all())

    async def get_by_id(self, item_id: UUID) -> AnnualTrainingPlanItem | None:
        result = await self.session.execute(
            select(AnnualTrainingPlanItem).where(
                AnnualTrainingPlanItem.id == item_id,
                AnnualTrainingPlanItem.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def create(self, item: AnnualTrainingPlanItem) -> AnnualTrainingPlanItem:
        self.session.add(item)
        await self.session.flush()
        await self.session.refresh(item)
        return item

    async def update(self, item: AnnualTrainingPlanItem) -> AnnualTrainingPlanItem:
        await self.session.flush()
        await self.session.refresh(item)
        return item

    async def delete(self, item: AnnualTrainingPlanItem) -> None:
        item.is_deleted = True
        await self.session.flush()

    async def delete_by_plan_id(self, plan_id: UUID) -> None:
        await self.session.execute(
            update(AnnualTrainingPlanItem)
            .where(AnnualTrainingPlanItem.plan_id == plan_id)
            .values(is_deleted=True)
        )
        await self.session.flush()


class TrainingPersonnelConfigRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_configs(
        self,
        *,
        level: str | None = None,
        department: str | None = None,
        owner_id: str | None = None,
    ) -> list[TrainingPersonnelConfig]:
        """列出该级别+部门下配置（如 201车间→A班/B班/C班）。

        owner_id 非空时按创建人隔离（只返回该用户创建的配置）；
        为空（超管）返回全部（含 created_by 为空的历史公共配置）。
        """
        stmt = select(TrainingPersonnelConfig).where(
            TrainingPersonnelConfig.is_deleted.is_(False)
        )
        if level:
            stmt = stmt.where(TrainingPersonnelConfig.level == level)
        if department:
            stmt = stmt.where(TrainingPersonnelConfig.department == department)
        if owner_id:
            stmt = stmt.where(TrainingPersonnelConfig.created_by == owner_id)
        stmt = stmt.order_by(TrainingPersonnelConfig.updated_at.desc())
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_key(
        self,
        level: str,
        department: str | None,
        config_name: str,
        owner_id: str | None = None,
    ) -> TrainingPersonnelConfig | None:
        """按 (level, department, config_name, created_by) 查找。

        owner_id 非空时限定创建人（同人同名才复用，不同人可各自建同名）；
        为空需显式 created_by IS NULL（历史公共配置），避免误命中他人配置。
        """
        stmt = select(TrainingPersonnelConfig).where(
            TrainingPersonnelConfig.level == level,
            TrainingPersonnelConfig.config_name == config_name,
            TrainingPersonnelConfig.is_deleted.is_(False),
        )
        if department is None:
            stmt = stmt.where(TrainingPersonnelConfig.department.is_(None))
        else:
            stmt = stmt.where(TrainingPersonnelConfig.department == department)
        if owner_id:
            stmt = stmt.where(TrainingPersonnelConfig.created_by == owner_id)
        else:
            stmt = stmt.where(TrainingPersonnelConfig.created_by.is_(None))
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def get_by_id(self, config_id: UUID) -> TrainingPersonnelConfig | None:
        stmt = select(TrainingPersonnelConfig).where(
            TrainingPersonnelConfig.id == config_id,
            TrainingPersonnelConfig.is_deleted.is_(False),
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(self, record: TrainingPersonnelConfig) -> TrainingPersonnelConfig:
        self.session.add(record)
        await self.session.flush()
        return record

    async def update_fields(
        self,
        record: TrainingPersonnelConfig,
        *,
        personnel: list[Any],
        remarks: str | None,
        config_name: str | None = None,
    ) -> TrainingPersonnelConfig:
        record.personnel = personnel
        if remarks is not None:
            record.remarks = remarks
        if config_name is not None:
            record.config_name = config_name
        await self.session.flush()
        result = await self.session.execute(
            select(TrainingPersonnelConfig)
            .where(TrainingPersonnelConfig.id == record.id)
            .execution_options(populate_existing=True)
        )
        return result.scalar_one()

    async def soft_delete(self, record: TrainingPersonnelConfig) -> None:
        record.is_deleted = True
        await self.session.flush()


class ContractManagementRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_new_hires(
        self, *, start_date: date, end_date: date
    ) -> list[ContractManagement]:
        """查询首次签订合同日期在 [start_date, end_date] 范围内的合同记录"""
        stmt = (
            select(ContractManagement)
            .where(
                ContractManagement.is_deleted.is_(False),
                ContractManagement.contract_start_1.is_not(None),
                ContractManagement.contract_start_1 >= start_date,
                ContractManagement.contract_start_1 <= end_date,
            )
            .order_by(asc(ContractManagement.contract_start_1))
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())


class PlanAttachmentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_by_plan(self, plan_id: UUID) -> list[PlanAttachment]:
        result = await self.session.execute(
            select(PlanAttachment)
            .where(
                PlanAttachment.plan_id == plan_id,
                PlanAttachment.is_deleted.is_(False),
            )
            .order_by(asc(PlanAttachment.created_at))
        )
        return list(result.scalars().all())

    async def get_by_id(self, attachment_id: UUID) -> PlanAttachment | None:
        result = await self.session.execute(
            select(PlanAttachment).where(
                PlanAttachment.id == attachment_id,
                PlanAttachment.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def create(self, attachment: PlanAttachment) -> PlanAttachment:
        self.session.add(attachment)
        await self.session.flush()
        await self.session.refresh(attachment)
        return attachment

    async def soft_delete(self, attachment: PlanAttachment) -> None:
        attachment.is_deleted = True
        await self.session.flush()


class PlanAttachmentSectionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_by_plan(self, plan_id: UUID) -> list[PlanAttachmentSection]:
        result = await self.session.execute(
            select(PlanAttachmentSection)
            .where(
                PlanAttachmentSection.plan_id == plan_id,
                PlanAttachmentSection.is_deleted.is_(False),
            )
            .order_by(asc(PlanAttachmentSection.created_at))
        )
        return list(result.scalars().all())

    async def list_by_attachment(
        self, attachment_id: UUID
    ) -> list[PlanAttachmentSection]:
        result = await self.session.execute(
            select(PlanAttachmentSection).where(
                PlanAttachmentSection.attachment_id == attachment_id,
                PlanAttachmentSection.is_deleted.is_(False),
            )
        )
        return list(result.scalars().all())

    async def get_by_id(self, section_id: UUID) -> PlanAttachmentSection | None:
        result = await self.session.execute(
            select(PlanAttachmentSection).where(
                PlanAttachmentSection.id == section_id,
                PlanAttachmentSection.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def create(self, section: PlanAttachmentSection) -> PlanAttachmentSection:
        self.session.add(section)
        await self.session.flush()
        await self.session.refresh(section)
        return section

    async def soft_delete_by_attachment(self, attachment_id: UUID) -> None:
        await self.session.execute(
            update(PlanAttachmentSection)
            .where(PlanAttachmentSection.attachment_id == attachment_id)
            .values(is_deleted=True)
        )
        await self.session.flush()


class EmployeeTrainingListRepository:
    """员工培训清单人员配置（部门→人员；一键导入/手动添加/自动合并）."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_by_department(
        self, department: str
    ) -> list[EmployeeTrainingListMember]:
        result = await self.session.execute(
            select(EmployeeTrainingListMember)
            .where(
                EmployeeTrainingListMember.department == department,
                EmployeeTrainingListMember.is_deleted.is_(False),
            )
            .order_by(EmployeeTrainingListMember.name.asc())
        )
        return list(result.scalars().all())

    async def list_all(self) -> list[EmployeeTrainingListMember]:
        result = await self.session.execute(
            select(EmployeeTrainingListMember).where(
                EmployeeTrainingListMember.is_deleted.is_(False)
            )
        )
        return list(result.scalars().all())

    async def get_by_department_name(
        self, department: str, name: str
    ) -> EmployeeTrainingListMember | None:
        result = await self.session.execute(
            select(EmployeeTrainingListMember).where(
                EmployeeTrainingListMember.department == department,
                EmployeeTrainingListMember.name == name,
                EmployeeTrainingListMember.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def get_any_by_department_name(
        self, department: str, name: str
    ) -> EmployeeTrainingListMember | None:
        """按 (department, name) 查询（不过滤软删，供幂等写入时激活历史记录）."""
        result = await self.session.execute(
            select(EmployeeTrainingListMember).where(
                EmployeeTrainingListMember.department == department,
                EmployeeTrainingListMember.name == name,
            )
        )
        return result.scalar_one_or_none()

    async def get_by_id(self, member_id: UUID) -> EmployeeTrainingListMember | None:
        result = await self.session.execute(
            select(EmployeeTrainingListMember).where(
                EmployeeTrainingListMember.id == member_id,
                EmployeeTrainingListMember.is_deleted.is_(False),
            )
        )
        return result.scalar_one_or_none()

    async def upsert_member(
        self,
        department: str,
        name: str,
        employee_number: str | None,
        source: str,
    ) -> EmployeeTrainingListMember:
        """按 (department, name) 幂等插入：已存在则激活/更新工号来源，否则新建.

        历史软删记录（如清除后重新导入）会被重新激活，避免唯一约束冲突。
        """
        existing = await self.get_any_by_department_name(department, name)
        if existing:
            if existing.is_deleted:
                existing.is_deleted = False
            if employee_number and not existing.employee_number:
                existing.employee_number = employee_number
            if existing.source != source and source == "manual":
                existing.source = source
            await self.session.flush()
            return existing
        member = EmployeeTrainingListMember(
            department=department,
            name=name,
            employee_number=employee_number,
            source=source,
        )
        self.session.add(member)
        await self.session.flush()
        return member

    async def soft_delete(self, member: EmployeeTrainingListMember) -> None:
        member.is_deleted = True
        await self.session.flush()
