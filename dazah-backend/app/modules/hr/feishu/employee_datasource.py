"""Employee roster Bitable datasource adapter.

Adapts Feishu Bitable API quirks:
- Text fields read as [{"text": ..., "type": "text"}] but write as plain strings
- Formula fields (age, tenure, etc.) are read-only
- Phone fields use type=13
- Date fields require millisecond timestamps
"""

import json
import logging
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from hashlib import sha256
from typing import Any
from uuid import UUID

from app.core.exceptions import AppException
from app.modules.hr.feishu.bitable import (
    BitableClient,
    _to_ms_timestamp,
    confirm_bitable_delete,
)
from app.platform.integrations.feishu.fields import (
    extract_multi_select,
    extract_number,
)

logger = logging.getLogger(__name__)

# ─── Field type constants ───
TEXT = 1
NUMBER = 2
SINGLE_SELECT = 3
MULTI_SELECT = 4
DATE = 5
FORMULA = 20
PHONE = 13
AUTO_NUMBER = 1005
LINK = 18

# ─── Read-only formula fields ───
FORMULA_FIELDS = {"年龄", "工作年限", "厂龄", "司龄", "入职月份", "字段 1"}


def _employee_delete_unconfirmed() -> AppException:
    return AppException(
        status_code=502,
        message="飞书员工删除结果待核对",
        detail={"error_code": "employee_delete_unconfirmed"},
    )


def _extract_text(value: Any) -> str:
    """Extract plain text from Feishu text-field array format."""
    if isinstance(value, list) and len(value) > 0 and isinstance(value[0], dict):
        return str(value[0].get("text", ""))
    if isinstance(value, dict) and "text" in value:
        return str(value.get("text", ""))
    if isinstance(value, str):
        return value
    return str(value) if value is not None else ""


def _employee_number_key(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return _extract_text(value).strip()


class EmployeeBitableDataSource:
    """Employee roster datasource backed by Feishu Bitable.

    Usage:
        ds = EmployeeBitableDataSource()

        # Query all employees
        rows = await ds.query()
        for emp in rows:
            print(emp.name, emp.employee_number, emp.department)

        # Find by employee number
        emp = await ds.find_by_employee_number("110000149")

        # Create new employee
        record_id = await ds.create({
            "姓名": "张三",
            "工号": "110000999",
            "部门": "生产部",
            "性别": "男",
            "进厂时间": datetime(2024, 1, 1),
        })
    """

    def __init__(
        self,
        app_token: str | None = None,
        table_id: str | None = None,
        *,
        app_id: str | None = None,
        app_secret: str | None = None,
    ) -> None:
        self.client = BitableClient(
            app_token=app_token, app_id=app_id, app_secret=app_secret
        )
        # table_id 只认调用方传入的 DB 配置解析值，不再回退环境变量
        self.table_id = table_id or ""

    def _is_enabled(self) -> bool:
        return bool(self.client.app_token)

    # ─── Internal raw API ───

    async def _search(
        self,
        *,
        filter_str: str | None = None,
        filter_obj: dict[str, Any] | None = None,
        page_size: int = 500,
    ) -> list[dict[str, Any]]:
        if not self._is_enabled():
            raise RuntimeError("Bitable not configured")
        return await self.client.search_records(
            self.table_id,
            filter_str=filter_str,
            filter_obj=filter_obj,
            page_size=page_size,
        )

    # ─── Public query API ───

    async def query(
        self,
        *,
        department: str | None = None,
        gender: str | None = None,
        status: str | None = None,
        page_size: int = 500,
    ) -> list["EmployeeRecord"]:
        """Query employees with optional filters."""
        filters: list[str] = []
        if department:
            filters.append(f'CurrentValue.[部门] = "{department}"')
        if gender:
            filters.append(f'CurrentValue.[性别] = "{gender}"')
        if status:
            filters.append(f'CurrentValue.[分类] = "{status}"')

        filter_str = " AND ".join(filters) if filters else None
        items = await self._search(filter_str=filter_str, page_size=page_size)
        return [EmployeeRecord.from_api(item) for item in items]

    async def find_by_employee_number(
        self, employee_number: str
    ) -> "EmployeeRecord | None":
        """Find single employee by employee number (工号)."""
        matches = await self.find_records_by_employee_number(employee_number)
        if len(matches) > 1:
            raise AppException(status_code=409, message="飞书工号匹配到多条员工记录")
        return matches[0] if matches else None

    async def find_records_by_employee_number(
        self, employee_number: str
    ) -> list["EmployeeRecord"]:
        employee_number = employee_number.strip()
        if employee_number.isdecimal():
            employee_number = str(int(employee_number))
        items = await self._search(
            filter_obj={
                "conjunction": "and",
                "conditions": [
                    {
                        "field_name": "工号",
                        "operator": "is",
                        "value": [str(employee_number)],
                    }
                ],
            }
        )
        for item in items:
            fields = item.get("fields")
            record_id = item.get("record_id")
            if (
                not isinstance(fields, dict)
                or _employee_number_key(fields.get("工号")) != employee_number
                or not isinstance(record_id, str)
                or not record_id.strip()
                or len(record_id) > 32
            ):
                raise AppException(
                    status_code=409, message="飞书员工记录与目标工号不符"
                )
        return [EmployeeRecord.from_api(item) for item in items]

    async def find_by_name(self, name: str) -> list["EmployeeRecord"]:
        """Find employees by name (may return multiple)."""
        items = await self._search(
            filter_obj={
                "conjunction": "and",
                "conditions": [
                    {"field_name": "姓名", "operator": "is", "value": [name]}
                ],
            }
        )
        return [EmployeeRecord.from_api(item) for item in items]

    async def find_by_domain_account(self, account: str) -> "EmployeeRecord | None":
        """Find by domain account (域账号)."""
        items = await self._search(
            filter_obj={
                "conjunction": "and",
                "conditions": [
                    {"field_name": "域账户", "operator": "is", "value": [account]}
                ],
            }
        )
        if not items:
            return None
        return EmployeeRecord.from_api(items[0])

    # ─── Write API ───

    async def create(
        self, data: dict[str, Any], *, client_token: str | None = None
    ) -> str:
        """Create an employee and require a valid record ID in the result."""
        fields = self._prepare_write_fields(data)
        record = await self.client.create_record(
            self.table_id, fields, client_token=client_token
        )
        record_id = record.get("record_id")
        if (
            not isinstance(record_id, str)
            or not record_id.strip()
            or len(record_id) > 32
        ):
            raise AppException(status_code=502, message="飞书员工新建结果待核对")
        return record_id

    async def update(self, record_id: str, data: dict[str, Any]) -> None:
        """Update employee record by record_id."""
        fields = self._prepare_write_fields(data)
        if fields:
            record = await self.client.update_record(self.table_id, record_id, fields)
            if record.get("record_id") != record_id:
                raise AppException(
                    status_code=502, message="飞书员工更新回执与目标不符"
                )

    async def sync_record(
        self,
        data: dict[str, Any],
        *,
        record_id: str | None = None,
        employee_id: UUID | None = None,
        before_update: Callable[[str], Awaitable[None]] | None = None,
    ) -> tuple[str, bool]:
        """Write to the linked or uniquely located employee; report whether created."""
        employee_number = _employee_number_key(data.get("工号"))
        if not record_id and employee_number:
            existing = await self.find_by_employee_number(employee_number)
            if existing:
                record_id = existing.record_id
        if record_id:
            if before_update is not None:
                await before_update(record_id)
            await self.update(record_id, data)
            return record_id, False
        if employee_id is None and not employee_number:
            raise AppException(status_code=409, message="缺少可确认的员工同步标识")
        identity = (
            ["local_id", str(employee_id)]
            if employee_id is not None
            else ["employee_number", employee_number]
        )
        key = json.dumps([self.client.app_token, self.table_id, *identity])
        digest = sha256(key.encode()).digest()
        token = str(UUID(bytes=digest[:16], version=4))
        return await self.create(data, client_token=token), True

    async def delete(self, record_id: str) -> None:
        try:
            await confirm_bitable_delete(self.client, self.table_id, record_id)
        except AppException:
            raise _employee_delete_unconfirmed() from None

    # ─── Bulk sync ───

    async def sync_from_db(self, employees: list[dict[str, Any]]) -> dict[str, int]:
        """Bulk upsert from local database records.

        Returns:
            {"created": N, "updated": N, "failed": N}
        """
        stats = {"created": 0, "updated": 0, "failed": 0}
        for emp in employees:
            try:
                _, created = await self.sync_record(emp)
                stats["created" if created else "updated"] += 1
            except Exception as exc:
                logger.warning(
                    "Employee Feishu push not confirmed: %s", type(exc).__name__
                )
                stats["failed"] += 1
        return stats

    # ─── Field preparation ───

    def _prepare_write_fields(self, data: dict[str, Any]) -> dict[str, Any]:
        """Convert Python types to Feishu API format and strip read-only fields."""
        prepared: dict[str, Any] = {}
        for key, value in data.items():
            if key in FORMULA_FIELDS:
                # Skip formula fields - they are computed by Bitable
                continue
            if value is None:
                continue
            if key in {
                "参加工作时间",
                "进厂时间",
                "入丽珠时间",
                "毕业时间",
                "第一次合同起点时间",
                "第一次合同终止时间",
                "第二次合同起点时间",
                "第二次合同终止时间",
                "第三次合同起点时间",
                "第三次合同终止时间",
                "第四次合同起点时间",
                "第四次合同终止时间",
            }:
                prepared[key] = _to_ms_timestamp(value)
            else:
                prepared[key] = value
        return prepared


class EmployeeRecord:
    """Parsed employee record from Bitable API."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self.raw = raw
        self.record_id: str = raw.get("record_id", "")
        fields = raw.get("fields", {})

        # Basic info
        self.name: str = _extract_text(fields.get("姓名"))
        self.employee_number: str = _extract_text(fields.get("工号"))
        self.domain_account: str = _extract_text(fields.get("域账号"))
        self.department: str = fields.get("部门", "")
        self.team: str = fields.get("班组", "")
        self.gender: str = fields.get("性别", "")
        self.position: str = _extract_text(fields.get("职位"))
        self.job_category: str = fields.get("职类", "")
        self.level: str = fields.get("级别", "")

        # IDs
        self.id_card: str = _extract_text(fields.get("身份证号"))
        self.id_card_expiry: str = _extract_text(fields.get("身份证到期日"))
        self.phone: str = fields.get("手机", "")
        self.email: str = _extract_text(fields.get("邮箱地址"))

        # Origin / education
        self.native_place: str = _extract_text(fields.get("籍贯"))
        self.political_status: str = fields.get("政治面貌", "")
        self.marital_status: str = fields.get("婚姻状况", "")
        self.household_type: str = fields.get("户籍类型", "")
        self.education: str = fields.get("学历", "")
        self.school: str = _extract_text(fields.get("毕业学校"))
        self.major: str = _extract_text(fields.get("专业"))

        # Career
        self.qualifications: list[str] = extract_multi_select(
            fields.get("职称／职业资格")
        )
        self.qualification_type: str = fields.get("职称类型", "")
        self.classification: str = fields.get("分类", "")
        self.status: str = fields.get("统计类别", "")
        self.contract_type: str = fields.get("合同期限", "")

        # Dates (raw ms timestamps - expose helper properties)
        self._work_start_date = fields.get("参加工作时间")
        self._hire_date = fields.get("入职日期")
        self._factory_entry_date = fields.get("进厂时间")
        self._livo_entry_date = fields.get("入丽珠时间")
        self._graduation_date = fields.get("毕业时间")

        # Banking / emergency
        self.bank_account: str = _extract_text(fields.get("银行卡号"))
        self.emergency_contact_phone: str = fields.get("紧急联系人电话", "")
        self.emergency_contact: str = _extract_text(fields.get("紧急联系人|关系"))

        # Address
        self.id_card_address: str = _extract_text(fields.get("身份证地址|家庭地址"))
        self.current_address: str = _extract_text(fields.get("现住址"))

        # Other
        self.training_id: str = _extract_text(fields.get("培训档案编号"))
        self.transfer_history: str = _extract_text(
            fields.get("异动（含曾经工作部门、岗位)")
        )
        self.remarks: list[str] = extract_multi_select(fields.get("备注"))

        # Formula / computed (read-only)
        self.age = extract_number(fields.get("年龄"))
        self.work_years = extract_number(fields.get("工作年限"))
        self.factory_tenure = _extract_text(fields.get("厂龄"))
        self.company_tenure = _extract_text(fields.get("司龄"))

    @classmethod
    def from_api(cls: type["EmployeeRecord"], raw: dict[str, Any]) -> "EmployeeRecord":
        return cls(raw)

    @property
    def work_start_date(self) -> date | None:
        return self._ms_to_date(self._work_start_date)

    @property
    def factory_entry_date(self) -> date | None:
        return self._ms_to_date(self._factory_entry_date)

    @property
    def hire_date(self) -> date | None:
        return self._ms_to_date(self._hire_date) or self.factory_entry_date

    @property
    def livo_entry_date(self) -> date | None:
        return self._ms_to_date(self._livo_entry_date)

    @property
    def graduation_date(self) -> date | None:
        return self._ms_to_date(self._graduation_date)

    @staticmethod
    def _ms_to_date(value: Any) -> date | None:
        if isinstance(value, (int, float)) and value > 0:
            return datetime.fromtimestamp(value / 1000).date()
        return None

    def to_dict(self) -> dict[str, Any]:
        """Export to plain dict suitable for local DB storage."""
        return {
            "record_id": self.record_id,
            "name": self.name,
            "employee_number": self.employee_number,
            "domain_account": self.domain_account,
            "department": self.department,
            "team": self.team,
            "gender": self.gender,
            "position": self.position,
            "job_category": self.job_category,
            "level": self.level,
            "id_card": self.id_card,
            "id_card_expiry": self.id_card_expiry,
            "phone": self.phone,
            "email": self.email,
            "native_place": self.native_place,
            "political_status": self.political_status,
            "marital_status": self.marital_status,
            "household_type": self.household_type,
            "education": self.education,
            "school": self.school,
            "major": self.major,
            "qualifications": self.qualifications,
            "qualification_type": self.qualification_type,
            "classification": self.classification,
            "status": self.status,
            "contract_type": self.contract_type,
            "work_start_date": self.work_start_date.isoformat()
            if self.work_start_date
            else None,
            "factory_entry_date": self.factory_entry_date.isoformat()
            if self.factory_entry_date
            else None,
            "livo_entry_date": self.livo_entry_date.isoformat()
            if self.livo_entry_date
            else None,
            "graduation_date": self.graduation_date.isoformat()
            if self.graduation_date
            else None,
            "bank_account": self.bank_account,
            "emergency_contact_phone": self.emergency_contact_phone,
            "emergency_contact": self.emergency_contact,
            "id_card_address": self.id_card_address,
            "current_address": self.current_address,
            "training_id": self.training_id,
            "transfer_history": self.transfer_history,
            "remarks": self.remarks,
            "age": self.age,
            "work_years": self.work_years,
            "factory_tenure": self.factory_tenure,
            "company_tenure": self.company_tenure,
        }
