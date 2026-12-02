"""Feishu Bitable (多维表格) CRUD operations."""

import json
import logging
from datetime import UTC, date, datetime
from hashlib import sha256
from typing import Any, cast

from app.core.exceptions import AppException
from app.modules.hr.feishu.client import FeishuClient
from app.platform.integrations.feishu.client import FeishuApiError

logger = logging.getLogger(__name__)


def feishu_record_key(app_token: str | None, table_id: str, record_id: str) -> str:
    return sha256(json.dumps([app_token, table_id, record_id]).encode()).hexdigest()


def feishu_table_key(app_token: str | None, table_id: str) -> str:
    return sha256(json.dumps([app_token, table_id]).encode()).hexdigest()


def feishu_scoped_record_key(source_key: str, record_id: str) -> str:
    return sha256(json.dumps([source_key, record_id]).encode()).hexdigest()


async def confirm_bitable_delete(
    client: "BitableClient", table_id: str, record_id: str,
) -> None:
    try:
        receipt = await client.delete_record(table_id, record_id)
    except FeishuApiError as exc:
        if exc.code == 1254043:
            return
        logger.warning("Feishu Bitable delete unconfirmed: code=%s", exc.code)
    except Exception as exc:
        logger.warning("Feishu Bitable delete unconfirmed: %s", type(exc).__name__)
    else:
        if (
            isinstance(receipt, dict)
            and receipt.get("record_id") == record_id
            and receipt.get("deleted") is True
        ):
            return
        logger.warning("Feishu Bitable delete returned an invalid receipt")
    raise AppException(status_code=502, message="飞书记录删除结果待核对")


def _to_ms_timestamp(value: date | datetime | str | None) -> int | str:
    """Convert date/datetime to Feishu Bitable millisecond timestamp (UTC)."""
    if value is None:
        return ""
    if isinstance(value, str):
        text_value = value
        # Try multiple date formats
        for fmt in ["%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"]:
            try:
                value = datetime.strptime(text_value, fmt).date()
                break
            except ValueError:
                continue
        else:
            # If it's a numeric string (timestamp), convert to int
            try:
                return int(text_value)
            except (ValueError, TypeError):
                return text_value
    if isinstance(value, (date, datetime)):
        if isinstance(value, date) and not isinstance(value, datetime):
            dt = datetime(value.year, value.month, value.day, tzinfo=UTC)
        else:
            dt = value if value.tzinfo else value.replace(tzinfo=UTC)
        return int(dt.timestamp() * 1000)
    return str(value)


class BitableClient:
    def __init__(
        self,
        app_token: str | None = None,
        *,
        app_id: str | None = None,
        app_secret: str | None = None,
    ) -> None:
        self.client = FeishuClient(app_id=app_id, app_secret=app_secret)
        # app_token 只认调用方显式传入的 DB 配置解析值，不回退环境变量；
        # 缺失时各方法的 _is_enabled/守卫会按"未配置"处理
        self.app_token = app_token

    def _path(self, table_id: str, suffix: str = "") -> str:
        base = f"/bitable/v1/apps/{self.app_token}/tables/{table_id}"
        return f"{base}{suffix}"

    async def create_record(
        self, table_id: str, fields: dict[str, Any], *, client_token: str | None = None
    ) -> dict[str, Any]:
        """Create a single record with one transport attempt."""
        if not self.app_token or not table_id:
            raise RuntimeError("Bitable app_token or table_id not configured")
        data = await self.client.request(
            "POST",
            self._path(table_id, "/records"),
            json={"fields": fields},
            params={"client_token": client_token} if client_token else None,
        )
        record = data.get("record", {})
        return cast(dict[str, Any], record if isinstance(record, dict) else {})

    async def update_record(
        self, table_id: str, record_id: str, fields: dict[str, Any]
    ) -> dict[str, Any]:
        """Update a single record."""
        if not self.app_token or not table_id:
            raise RuntimeError("Bitable app_token or table_id not configured")
        data = await self.client.request(
            "PUT",
            self._path(table_id, f"/records/{record_id}"),
            json={"fields": fields},
        )
        record = data.get("record", {})
        return cast(dict[str, Any], record if isinstance(record, dict) else {})

    async def delete_record(self, table_id: str, record_id: str) -> dict[str, Any]:
        """Delete a single record."""
        if not self.app_token or not table_id:
            raise RuntimeError("Bitable app_token or table_id not configured")
        return await self.client.request(
            "DELETE",
            self._path(table_id, f"/records/{record_id}"),
        )

    async def get_record(self, table_id: str, record_id: str) -> dict[str, Any] | None:
        """Read the exact record, distinguishing explicit absence from a bad reply."""
        if not self.app_token or not table_id or not record_id:
            raise RuntimeError(
                "Bitable app_token, table_id or record_id not configured"
            )
        try:
            data = await self.client.request(
                "GET",
                self._path(table_id, f"/records/{record_id}"),
            )
        except FeishuApiError as exc:
            if exc.code == 1254043:
                return None
            logger.warning("Feishu Bitable record read unconfirmed: code=%s", exc.code)
        except Exception as exc:
            logger.warning(
                "Feishu Bitable record read unconfirmed: %s", type(exc).__name__
            )
        else:
            record = data.get("record") if isinstance(data, dict) else None
            if (
                isinstance(record, dict)
                and record.get("record_id") == record_id
                and isinstance(record.get("fields"), dict)
            ):
                return record
            logger.warning("Feishu Bitable record read returned an invalid receipt")
        raise AppException(status_code=502, message="飞书记录读取结果待核对")

    async def upload_file(
        self,
        file_bytes: bytes,
        filename: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Upload a file to Feishu Drive via the underlying client."""
        return await self.client.upload_file(file_bytes, filename, **kwargs)

    async def upload_attachment(
        self, file_name: str, file_bytes: bytes, *, content_type: str | None = None
    ) -> str | None:
        """上传文件到多维表格，返回 file_token（写入附件字段用）。

        附件字段写入格式：[{"file_token": "<token>"}]。
        飞书附件上限 20MB，超限返回 None 并记日志。
        """
        if not self.app_token:
            raise RuntimeError("Bitable app_token not configured")

        max_size = 20 * 1024 * 1024
        if len(file_bytes) > max_size:
            logger.warning(
                "附件超过飞书 20MB 上限，跳过上传",
                extra={"component": "hr", "file": file_name, "size": len(file_bytes)},
            )
            return None

        data = await self.client.upload_file(
            file_bytes,
            file_name,
            parent_type="bitable_file",
            parent_node=self.app_token,
        )
        raw_file_token = data.get("file_token", "")
        file_token = str(raw_file_token) if raw_file_token else ""
        if not file_token:
            logger.warning(
                "飞书附件上传未返回 file_token",
                extra={"component": "hr", "file": file_name},
            )
            return None
        return file_token

    async def search_records(
        self,
        table_id: str,
        *,
        filter_str: str | None = None,
        filter_obj: dict[str, Any] | None = None,
        page_size: int = 500,
    ) -> list[dict[str, Any]]:
        """Search and validate all pages of matching records."""
        if filter_obj:
            return await self._read_record_pages(
                table_id, page_size=page_size, filter_obj=filter_obj
            )
        if filter_str:
            return await self._read_record_pages(
                table_id, page_size=page_size, query={"filter": filter_str}
            )
        return await self.list_all_records(table_id, page_size=page_size)

    async def list_all_records(
        self,
        table_id: str,
        *,
        page_size: int = 500,
        field_names: list[str] | None = None,
        automatic_fields: bool | None = None,
    ) -> list[dict[str, Any]]:
        """Use the GET list endpoint for an unfiltered snapshot."""
        query: dict[str, Any] = {}
        if field_names:
            query["field_names"] = field_names
        if automatic_fields is not None:
            query["automatic_fields"] = automatic_fields
        return await self._read_record_pages(table_id, page_size=page_size, query=query)

    async def _read_record_pages(
        self,
        table_id: str,
        *,
        page_size: int,
        query: dict[str, Any] | None = None,
        filter_obj: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        if not self.app_token or not table_id:
            raise RuntimeError("Bitable app_token or table_id not configured")
        method = "POST" if filter_obj is not None else "GET"
        path = self._path(
            table_id, "/records/search" if filter_obj is not None else "/records"
        )
        body = {"filter": filter_obj} if filter_obj is not None else None
        all_items: list[dict[str, Any]] = []
        page_token: str | None = None
        seen_record_ids: set[str] = set()
        seen_tokens: set[str] = set()
        expected_total: int | None = None
        while True:
            params = {**(query or {}), "page_size": min(page_size, 500)}
            if page_token:
                params["page_token"] = page_token
            data = await self.client.request(method, path, params=params, json=body)
            total = data.get("total")
            if (
                type(total) is not int
                or total < 0
                or (expected_total is not None and total != expected_total)
            ):
                raise AppException(
                    status_code=502, message="飞书记录分页总数无效或发生变化"
                )
            expected_total = total
            items = data.get("items")
            if items is None and total == 0:
                items = []
            if not isinstance(items, list):
                raise AppException(status_code=502, message="飞书记录分页缺少记录列表")
            for item in items:
                record_id = item.get("record_id") if isinstance(item, dict) else None
                if not isinstance(record_id, str) or not record_id.strip():
                    raise AppException(
                        status_code=502, message="飞书分页记录缺少有效标识"
                    )
                if record_id in seen_record_ids:
                    raise AppException(status_code=502, message="飞书分页返回重复记录")
                seen_record_ids.add(record_id)
                all_items.append(item)
            has_more = data.get("has_more")
            if has_more is False and len(all_items) == total:
                return all_items
            next_token = data.get("page_token")
            if (
                has_more is not True
                or not isinstance(next_token, str)
                or not next_token.strip()
                or next_token in seen_tokens
                or len(all_items) >= total
                or not items
            ):
                raise AppException(status_code=502, message="飞书记录分页不完整")
            seen_tokens.add(next_token)
            page_token = next_token
