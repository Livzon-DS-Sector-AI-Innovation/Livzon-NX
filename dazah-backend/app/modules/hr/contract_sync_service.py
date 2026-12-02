"""合同管理飞书多维表格双向同步 Service"""

import json
import logging
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.hr.feishu.bitable import feishu_record_key
from app.modules.hr.feishu_settings_service import get_hr_feishu_app_credentials
from app.modules.hr.models import ContractManagement, HrFeishuEntitySetting
from app.platform.integrations.feishu.bitable import BitableClient, _to_ms_timestamp
from app.platform.integrations.feishu.client import FeishuApiError

# 飞书日期字段为用户时区（东八区）语义；按系统本地时区解析会在
# UTC 运行环境（CI/生产容器）把跨零点的时刻少算一天
_CHINA_TIMEZONE = ZoneInfo("Asia/Shanghai")

logger = logging.getLogger(__name__)

ENTITY_CODE = "contract_management"


def _is_feishu_managed_contract(record: ContractManagement) -> bool:
    """Follow Feishu only while the contract has no local workflow history."""
    return (
        record.approval_status == "synced"
        and record.signed_status == "待签署"
        and not any(
            (
                record.contract_opinion,
                record.dept_leader_name,
                record.supervisor_name,
                record.supervisor_open_id,
                record.dept_approved_at,
                record.supervisor_approved_at,
                record.signed_at,
                record.sign_reminded_at,
            )
        )
    )


def _employee_key(value: object) -> str | None:
    if type(value) is int or (type(value) is float and value.is_integer()):
        return str(int(value))
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    try:
        return str(int(value))
    except ValueError:
        return value


def _record_id(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("飞书合同记录缺少标识")
    return value


def _delete_unconfirmed() -> AppException:
    return AppException(
        status_code=502,
        message="飞书删除结果待核对，本地合同已保留",
        detail={"error_code": "contract_delete_unconfirmed"},
    )


def _delete_blocked(message: str) -> AppException:
    return AppException(
        status_code=409,
        message=message,
        detail={"error_code": "contract_delete_blocked"},
    )


def _build_contract_fields(record: ContractManagement) -> dict[str, Any]:
    """将 ContractManagement ORM 对象转换为飞书多维表格字段
    - 工号: Number 类型，需要 int
    - 第几次合同续签: SingleSelect 类型，直接传选项文本
    - 日期字段: DateTime 类型，用毫秒时间戳
    """
    fields: dict[str, Any] = {}

    # 工号：飞书是 Number 类型，需要传 int
    if record.employee_number:
        try:
            fields["工号"] = int(record.employee_number)
        except (ValueError, TypeError):
            fields["工号"] = record.employee_number

    if record.name:
        fields["姓名"] = record.name
    if record.gender:
        fields["性别"] = record.gender
    if record.dept_level1:
        fields["一级部门"] = record.dept_level1
    if record.dept_level2:
        fields["二级部门"] = record.dept_level2
    if record.position:
        fields["职务|岗位"] = record.position
    if record.job_level:
        fields["职级"] = record.job_level
    if record.domain_account:
        fields["域账户"] = record.domain_account
    if record.id_card:
        fields["身份证号"] = record.id_card
    if record.id_card_expiry:
        fields["身份证有效期截止日期"] = record.id_card_expiry
    if record.archive_number:
        fields["档案编号"] = record.archive_number
    if record.contract_sequence:
        fields["第几次合同续签"] = record.contract_sequence

    # 纯日期字段（飞书 DateTime 类型）用毫秒时间戳
    date_only_fields = [
        ("首次签订合同日期", record.contract_start_1),
        ("首次签订合同截止日期", record.contract_end_1),
        ("第二次续签合同日期", record.contract_start_2),
        ("第三次续签合同日期", record.contract_start_3),
        ("第四次续签合同日期", record.contract_start_4),
        ("第五次续签合同日期", record.contract_start_5),
    ]
    for field_name, date_value in date_only_fields:
        ts = _to_ms_timestamp(date_value)
        if ts != "":
            fields[field_name] = ts

    # 合同截止日期 2-5 在飞书是 Text 类型，直接赋值
    str_fields = [
        ("合同截止日期（2）", record.contract_end_2),
        ("合同截止日期（3）", record.contract_end_3),
        ("合同截止日期4", record.contract_end_4),
        ("合同截止日期5", record.contract_end_5),
    ]
    for field_name, str_value in str_fields:
        if str_value:
            fields[field_name] = str_value

    # 第六次合同（飞书是 Text 类型）
    if record.contract_start_6:
        fields["第六次续签合同日期"] = record.contract_start_6
    if record.contract_end_6:
        fields["合同截止日期6"] = record.contract_end_6

    return fields


class ContractSyncService:
    """合同管理与飞书多维表格双向同步"""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _get_bitable(
        self, *, direction: Literal["push", "pull"]
    ) -> tuple[BitableClient, str] | None:
        result = await self.session.execute(
            select(HrFeishuEntitySetting).where(
                HrFeishuEntitySetting.entity_code == ENTITY_CODE
            )
        )
        entity = result.scalar_one_or_none()
        if (
            not entity
            or not entity.is_enabled
            or not entity.app_token
            or not entity.base_table_id
        ):
            return None
        if direction == "push" and not entity.enable_push_to_feishu:
            return None
        if direction == "pull" and not entity.enable_pull_from_feishu:
            return None
        app_id, app_secret = await get_hr_feishu_app_credentials(self.session)
        return (
            BitableClient(
                app_token=entity.app_token,
                app_id=app_id,
                app_secret=app_secret,
            ),
            entity.base_table_id,
        )

    async def push(self, record: ContractManagement) -> None:
        """Link a confirmed match or write a contract without transport replay."""
        source = await self._get_bitable(direction="push")
        if source is None:
            return
        client, table_id = source
        employee_key = _employee_key(record.employee_number)
        if employee_key is None:
            return
        try:
            fields = _build_contract_fields(record)
            record_id = await self._push_record(
                client, table_id, employee_key, fields, record.feishu_record_id
            )
        except FeishuApiError as exc:
            logger.warning("Feishu contract push unconfirmed: code=%s", exc.code)
            return
        except Exception as exc:
            logger.warning("Feishu contract push unconfirmed: %s", type(exc).__name__)
            return
        record.feishu_record_id = record_id
        record.feishu_synced_at = datetime.now(UTC)
        await self.session.flush()

    async def _push_record(
        self,
        client: BitableClient,
        table_id: str,
        employee_key: str,
        fields: dict[str, Any],
        linked_id: str | None,
    ) -> str:
        if linked_id:
            try:
                await self._update_record(client, table_id, linked_id, fields)
            except FeishuApiError as exc:
                if exc.code != 1254043:
                    raise
            else:
                return linked_id

        matched_id = await self._find_feishu_record(client, table_id, employee_key)
        if matched_id:
            if matched_id == linked_id:
                raise ValueError("飞书合同标识的查询结果不一致")
            await self._update_record(client, table_id, matched_id, fields)
            return matched_id

        key = json.dumps([client.app_token, table_id, employee_key, linked_id])
        digest = sha256(key.encode()).digest()
        client_token = str(UUID(bytes=digest[:16], version=4))
        receipt = await client.create_record(
            table_id, fields, client_token=client_token, retry=False
        )
        return _record_id(receipt.get("record_id"))

    @staticmethod
    async def _update_record(
        client: BitableClient, table_id: str, record_id: str, fields: dict[str, Any]
    ) -> None:
        receipt = await client.update_record(table_id, record_id, fields, retry=False)
        returned_id = receipt.get("record_id")
        if returned_id is not None and returned_id != record_id:
            raise ValueError("飞书合同更新回执与目标不符")

    async def push_delete(self, record: ContractManagement) -> str | None:
        """Return the confirmation key when a particular Feishu record is absent."""
        record_id = record.feishu_record_id
        source = await self._get_bitable(direction="push")
        can_delete = source is not None
        if source is None:
            if record_id:
                raise _delete_blocked("飞书合同推送未启用，关联记录未删除")
            source = await self._get_bitable(direction="pull")
            if source is None:
                return None
        client, table_id = source
        employee_key = _employee_key(record.employee_number)
        if not record_id and employee_key:
            try:
                record_id = await self._find_feishu_record(
                    client, table_id, employee_key
                )
            except ValueError:
                raise _delete_blocked("无法唯一确认飞书合同，原记录已保留") from None
            except Exception as exc:
                logger.warning("Feishu contract lookup failed: %s", type(exc).__name__)
                raise _delete_unconfirmed() from None
        if not record_id:
            return None
        if not can_delete:
            raise _delete_blocked("飞书合同推送未启用，对应记录未删除")
        try:
            receipt = await client.delete_record(table_id, record_id, retry=False)
        except FeishuApiError as exc:
            if exc.code == 1254043:
                return feishu_record_key(client.app_token, table_id, record_id)
            logger.warning("Feishu contract delete unconfirmed: code=%s", exc.code)
            raise _delete_unconfirmed() from None
        except Exception as exc:
            logger.warning("Feishu contract delete unconfirmed: %s", type(exc).__name__)
            raise _delete_unconfirmed() from None
        if receipt.get("record_id") != record_id or receipt.get("deleted") is not True:
            raise _delete_unconfirmed()
        return feishu_record_key(client.app_token, table_id, record_id)

    @staticmethod
    async def _find_feishu_record(
        client: BitableClient, table_id: str, employee_key: str
    ) -> str | None:
        page = await client.search_records_page(
            table_id,
            filter_info={
                "conjunction": "and",
                "conditions": [
                    {"field_name": "工号", "operator": "is", "value": [employee_key]}
                ],
            },
            page_size=2,
        )
        records = page["items"]
        if page["has_more"] or page["total"] != len(records) or len(records) > 1:
            raise ValueError("飞书工号匹配不唯一或查询不完整")
        if not records:
            return None
        fields = records[0].get("fields")
        if (
            not isinstance(fields, dict)
            or _employee_key(fields.get("工号")) != employee_key
        ):
            raise ValueError("飞书合同匹配记录的工号不符")
        return _record_id(records[0].get("record_id"))

    async def _read_contract_snapshot(
        self, client: BitableClient, table_id: str
    ) -> tuple[dict[str, dict[str, Any]], int]:
        contracts: dict[str, dict[str, Any]] = {}
        record_ids: set[str] = set()
        seen_tokens: set[str] = set()
        page_token: str | None = None
        expected_total: int | None = None
        while True:
            page = await client.search_records_page(
                table_id, page_size=500, page_token=page_token
            )
            total = page["total"]
            if (
                total is None
                or total < 0
                or (expected_total is not None and total != expected_total)
            ):
                raise ValueError("飞书合同分页总数无效或发生变化")
            expected_total = total
            for record in page["items"]:
                record_id = _record_id(record.get("record_id"))
                if record_id in record_ids:
                    raise ValueError("飞书合同记录在分页中重复")
                record_ids.add(record_id)
                fields = record.get("fields")
                if not isinstance(fields, dict):
                    raise ValueError("飞书合同记录缺少字段")
                if all(value in (None, "", [], {}) for value in fields.values()):
                    continue
                employee_key = _employee_key(fields.get("工号"))
                data = self._convert_feishu_to_local(fields)
                if (
                    employee_key is None
                    or employee_key in contracts
                    or not data.get("name")
                ):
                    raise ValueError("飞书合同记录缺少工号或姓名，或工号重复")
                data["employee_number"] = employee_key
                data["feishu_record_id"] = record_id
                contracts[employee_key] = data
            if not page["has_more"]:
                if len(record_ids) != total:
                    raise ValueError("飞书合同分页未返回全部记录")
                return contracts, total
            page_token = page["page_token"]
            if not page_token or page_token in seen_tokens or len(record_ids) >= total:
                raise ValueError("飞书合同分页游标无效")
            seen_tokens.add(page_token)

    async def pull_from_feishu(self) -> dict[str, Any]:
        """Reconcile local records only after receiving a complete Feishu snapshot."""
        no_changes = {"created": 0, "updated": 0, "deleted": 0, "total": 0}
        source = await self._get_bitable(direction="pull")
        if source is None:
            return {**no_changes, "error": "飞书合同拉取未配置或未启用"}

        try:
            contracts, total = await self._read_contract_snapshot(*source)
        except Exception as exc:
            logger.warning(
                "Feishu contract snapshot unavailable: %s", type(exc).__name__
            )
            return {**no_changes, "error": "无法确认飞书合同快照完整性，未执行对账"}

        created, updated = 0, 0
        synced_at = datetime.now(UTC)
        local_rows = (
            await self.session.scalars(
                select(ContractManagement)
                .where(ContractManagement.is_deleted.is_(False))
                .order_by(ContractManagement.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).all()
        if contracts:
            # Check confirmations after waiting on active-row locks. A deletion
            # could have committed while this transaction held an older snapshot.
            client, table_id = source
            keys = {
                employee_key: feishu_record_key(
                    client.app_token, table_id, data["feishu_record_id"]
                )
                for employee_key, data in contracts.items()
            }
            column = ContractManagement.feishu_deleted_record_key
            deleted_keys = set(
                await self.session.scalars(
                    select(column).where(
                        ContractManagement.is_deleted.is_(True),
                        column.in_(keys.values()),
                    )
                )
            )
            contracts = {
                employee_key: data
                for employee_key, data in contracts.items()
                if keys[employee_key] not in deleted_keys
            }
        matched: dict[str, ContractManagement] = {}
        absent: list[ContractManagement] = []
        for row in local_rows:
            employee_key = _employee_key(row.employee_number)
            if employee_key is None or employee_key not in contracts:
                if _is_feishu_managed_contract(row):
                    absent.append(row)
                continue
            if employee_key in matched:
                return {**no_changes, "error": "本地合同工号重复，未执行对账"}
            matched[employee_key] = row

        for employee_key, data in contracts.items():
            local_record = matched.get(employee_key)
            data["feishu_synced_at"] = synced_at
            if local_record is None:
                self.session.add(ContractManagement(**data, approval_status="synced"))
                created += 1
            elif _is_feishu_managed_contract(local_record):
                data["employee_number"] = local_record.employee_number
                for key, value in data.items():
                    setattr(local_record, key, value)
                updated += 1

        for record in absent:
            record.is_deleted = True
        await self.session.flush()

        result = dict(
            created=created, updated=updated, deleted=len(absent), total=total
        )
        logger.info("Feishu contract reconciliation completed: %s", result)
        return result

    def _convert_feishu_to_local(self, feishu_fields: dict[str, Any]) -> dict[str, Any]:
        """将飞书字段映射为本地 ContractManagement 字段"""
        from datetime import datetime as dt

        mapping = {
            "工号": "employee_number",
            "姓名": "name",
            "性别": "gender",
            "一级部门": "dept_level1",
            "二级部门": "dept_level2",
            "职务|岗位": "position",
            "职级": "job_level",
            "域账户": "domain_account",
            "身份证号": "id_card",
            "身份证有效期截止日期": "id_card_expiry",
            "档案编号": "archive_number",
            "第几次合同续签": "contract_sequence",
            "首次签订合同日期": "contract_start_1",
            "首次签订合同截止日期": "contract_end_1",
            "第二次续签合同日期": "contract_start_2",
            "合同截止日期（2）": "contract_end_2",
            "第三次续签合同日期": "contract_start_3",
            "合同截止日期（3）": "contract_end_3",
            "第四次续签合同日期": "contract_start_4",
            "合同截止日期4": "contract_end_4",
            "第五次续签合同日期": "contract_start_5",
            "合同截止日期5": "contract_end_5",
            "第六次续签合同日期": "contract_start_6",
            "合同截止日期6": "contract_end_6",
        }

        # Date 类型字段（本地是 DATE），飞书返回毫秒时间戳需要转换
        date_fields = {
            "contract_start_1",
            "contract_end_1",
            "contract_start_2",
            "contract_start_3",
            "contract_start_4",
            "contract_start_5",
        }

        result: dict[str, Any] = {}
        for feishu_key, local_key in mapping.items():
            val = feishu_fields.get(feishu_key)
            # 以飞书为主：飞书字段不存在或无值 → 本地显式清空（覆盖旧值）
            if val is None or val == "":
                result[local_key] = None
                continue
            # 飞书文本字段格式：[{'text': '...', 'type': 'text'}]
            if (
                isinstance(val, list)
                and len(val) > 0
                and isinstance(val[0], dict)
                and "text" in val[0]
            ):
                val = val[0]["text"]
            # 工号在飞书是 Number 类型，转 string
            if local_key == "employee_number":
                val = str(val)
            # 飞书日期字段返回毫秒时间戳，需要转成 date 对象
            if local_key in date_fields and isinstance(val, (int, float)):
                val = dt.fromtimestamp(val / 1000, tz=_CHINA_TIMEZONE).date()
            result[local_key] = val

        return result
