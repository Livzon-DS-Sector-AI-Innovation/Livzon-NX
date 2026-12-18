"""环保隐患台账：绑定飞书多维表格，并按页签只读展示。

凭证来自安全管理已保存的飞书应用。
浏览器不接收密钥、file_token、人员 open_id 或飞书原文。
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Iterable, Sequence
from datetime import UTC, datetime
from urllib.parse import parse_qs, quote, urlencode, urlparse
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.modules.environment.models import HazardLedgerConfig, HazardLedgerSnapshot
from app.platform.integrations.feishu.attachment_cache import guess_mime, shrink_image
from app.platform.integrations.feishu.bitable import BitableClient
from app.platform.integrations.feishu.utils import resolve_wiki_bitable_app_token
from app.platform.scheduler import ScheduleConfig, ScheduleStrategy, TaskDefinition

UPSTREAM_FAILURE = "飞书多维表格读取失败"
_BASE_LINK = re.compile(r"/base/([A-Za-z0-9_-]+)")
_WIKI_LINK = re.compile(r"/wiki/([A-Za-z0-9_-]+)")
_SHANGHAI = ZoneInfo("Asia/Shanghai")
_DATE_MS_MIN = 1_000_000_000_000
_DATE_MS_MAX = 4_000_000_000_000
_MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024
_EXCHANGE_PREFIX = (
    "https://open.feishu.cn/open-apis/drive/v1/medias/batch_get_tmp_download_url?"
)
_INLINE_IMAGES = {"image/jpeg", "image/png", "image/gif", "image/webp"}


def public_upstream_message(exc: Exception) -> str:
    """飞书失败只返回固定文案，不带回上游正文。"""
    del exc
    return UPSTREAM_FAILURE


def hazard_error(status_code: int, message: str, code: str) -> AppException:
    return AppException(
        status_code=status_code,
        message=message,
        detail={"error_code": code},
    )


def parse_ledger_url(url: str) -> tuple[str, str | None, bool]:
    """返回 app_token 或知识库节点、链接里的 table、以及是否为知识库链接。"""
    raw = (url or "").strip()
    if not raw:
        raise hazard_error(422, "请粘贴多维表格链接", "ENVIRONMENT_HAZARD_LINK")
    parsed = urlparse(raw)
    table_id = next(iter(parse_qs(parsed.query).get("table") or ()), None)
    base = _BASE_LINK.search(parsed.path)
    if base:
        return base.group(1), table_id, False
    wiki = _WIKI_LINK.search(parsed.path)
    if wiki:
        return wiki.group(1), table_id, True
    raise hazard_error(422, "链接中未找到多维表格", "ENVIRONMENT_HAZARD_LINK")


def normalize_tabs(
    app_token: str, tables: list[dict[str, str]]
) -> tuple[str, list[dict[str, str]]]:
    token = app_token.strip()
    if not token:
        raise hazard_error(422, "请先解析多维表格链接", "ENVIRONMENT_HAZARD_TABS")
    cleaned: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in tables:
        table_id = str(item.get("table_id") or "").strip()
        name = str(item.get("tab_name") or "").strip()
        if not table_id or not name:
            raise hazard_error(
                422, "每个页签都要有表格和名称", "ENVIRONMENT_HAZARD_TABS"
            )
        if table_id in seen:
            raise hazard_error(
                422, "同一张表不能重复作为页签", "ENVIRONMENT_HAZARD_TABS"
            )
        seen.add(table_id)
        cleaned.append({"table_id": table_id, "tab_name": name})
    if not cleaned:
        raise hazard_error(422, "请至少选择一张表", "ENVIRONMENT_HAZARD_TABS")
    return token, cleaned


def present_cell(value: object) -> object:
    """照片和人员保留结构，其余收成展示文字。"""
    records = value if isinstance(value, list) else []
    dicts = [item for item in records if isinstance(item, dict)]
    if dicts and len(dicts) == len(records):
        if any(item.get("file_token") for item in dicts):
            photos: list[dict[str, str]] = []
            for item in dicts:
                token = str(item.get("file_token") or "").strip()
                if not token:
                    continue
                photos.append(
                    {
                        "name": str(item.get("name") or ""),
                        "index": str(len(photos)),
                    }
                )
            return photos
        named = [
            item
            for item in dicts
            if item.get("name") and (item.get("id") or item.get("en_name"))
        ]
        if named:
            people: list[dict[str, str]] = []
            for item in dicts:
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                people.append(
                    {
                        "name": name,
                        "avatar_url": str(item.get("avatar_url") or ""),
                    }
                )
            return people
    return display_cell(value)


def display_cell(value: object) -> str:
    """把飞书单元格收成可展示文字。附件只留文件名。"""
    if value is None:
        return ""
    if value is True:
        return "是"
    if value is False:
        return "否"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if _DATE_MS_MIN <= value <= _DATE_MS_MAX:
            moment = datetime.fromtimestamp(value / 1000, _SHANGHAI)
            return moment.strftime("%Y-%m-%d")
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)
    if isinstance(value, str):
        if len(value) >= 10 and value[4] == "-" and value[7] == "-" and "T" in value:
            return value[:10]
        return value
    if isinstance(value, list):
        parts = [_piece(item) for item in value]
        return "、".join(part for part in parts if part)
    if isinstance(value, dict):
        return _piece(value)
    return ""


def _piece(item: object) -> str:
    if isinstance(item, str):
        return item
    if not isinstance(item, dict):
        return ""
    if "file_token" in item:
        return str(item.get("name") or "")
    if "text" in item:
        return str(item.get("text") or "")
    if "name" in item:
        return str(item.get("name") or "")
    return ""


def _stored_tables(model: HazardLedgerConfig | None) -> list[dict[str, str]]:
    if model is None or not isinstance(model.tables, list):
        return []
    tables: list[dict[str, str]] = []
    for item in model.tables:
        if not isinstance(item, dict):
            continue
        table_id = str(item.get("table_id") or "").strip()
        name = str(item.get("tab_name") or "").strip()
        if table_id and name:
            tables.append({"table_id": table_id, "tab_name": name})
    return tables


async def _row(session: AsyncSession) -> HazardLedgerConfig | None:
    return (
        (
            await session.execute(
                select(HazardLedgerConfig).where(
                    HazardLedgerConfig.is_deleted.is_(False)
                )
            )
        )
        .scalars()
        .first()
    )


async def _credentials(session: AsyncSession) -> tuple[str, str]:
    from app.modules.safety.public_api import shared_feishu_credentials

    credentials = await shared_feishu_credentials(session)
    if credentials is None:
        raise hazard_error(
            422,
            "请先在安全管理中保存飞书应用凭证",
            "ENVIRONMENT_HAZARD_CREDENTIALS",
        )
    return credentials


def _client(app_token: str, app_id: str, app_secret: str) -> BitableClient:
    return BitableClient(app_token=app_token, app_id=app_id, app_secret=app_secret)


async def _call[T](awaitable: Awaitable[T]) -> T:
    try:
        return await awaitable
    except AppException as exc:
        if exc.status_code < 500:
            raise
        raise AppException(
            status_code=502,
            message=public_upstream_message(exc),
            detail={"error_code": "ENVIRONMENT_HAZARD_UPSTREAM"},
        ) from exc
    except Exception as exc:
        raise AppException(
            status_code=502,
            message=public_upstream_message(exc),
            detail={"error_code": "ENVIRONMENT_HAZARD_UPSTREAM"},
        ) from exc


def config_payload(model: HazardLedgerConfig | None) -> dict[str, object]:
    tables = _stored_tables(model)
    tested = model.last_tested_at if model is not None else None
    return {
        "app_token": model.app_token if model else "",
        "tables": tables,
        "last_tested_at": tested.isoformat() if tested else None,
        "last_test_status": model.last_test_status if model else "",
        "last_test_error": model.last_test_error if model else "",
    }


async def read_config(session: AsyncSession) -> dict[str, object]:
    return config_payload(await _row(session))


async def save_config(
    session: AsyncSession, *, app_token: str, tables: list[dict[str, str]]
) -> dict[str, object]:
    token, cleaned = normalize_tabs(app_token, tables)
    model = await _row(session)
    if model is None:
        model = HazardLedgerConfig(app_token=token, tables=cleaned)
        session.add(model)
    else:
        model.app_token = token
        model.tables = cleaned
    await session.commit()
    return config_payload(model)


async def resolve_ledger_url(session: AsyncSession, url: str) -> dict[str, object]:
    token, table_id, is_wiki = parse_ledger_url(url)
    app_id, secret = await _credentials(session)
    if is_wiki:
        token = await _call(
            resolve_wiki_bitable_app_token(
                app_id=app_id, app_secret=secret, node_token=token
            )
        )
    client = _client(token, app_id, secret)
    listed = await _call(client.list_tables())
    tables = [
        {
            "table_id": str(item.get("table_id") or ""),
            "table_name": str(item.get("name") or ""),
        }
        for item in listed
        if isinstance(item, dict) and item.get("table_id")
    ]
    return {"app_token": token, "table_id": table_id, "tables": tables}


async def _require_binding(
    session: AsyncSession,
) -> tuple[HazardLedgerConfig, list[dict[str, str]]]:
    model = await _row(session)
    tables = _stored_tables(model)
    if model is None or not model.app_token.strip() or not tables:
        raise hazard_error(422, "尚未绑定环保隐患台账", "ENVIRONMENT_HAZARD_UNBOUND")
    return model, tables


async def test_config(session: AsyncSession) -> dict[str, object]:
    model, tables = await _require_binding(session)
    app_id, secret = await _credentials(session)
    checked = datetime.now(UTC)
    client = _client(model.app_token, app_id, secret)
    try:
        for table in tables:
            fields = await client.list_fields(table["table_id"])
            if not isinstance(fields, list):
                raise RuntimeError("field list")
    except Exception as exc:
        model.last_tested_at = checked
        model.last_test_status = "failed"
        model.last_test_error = public_upstream_message(exc)
        await session.commit()
        return {"success": False, "message": model.last_test_error}
    model.last_tested_at = checked
    model.last_test_status = "success"
    model.last_test_error = ""
    await session.commit()
    return {"success": True, "message": f"绑定正常，已读取 {len(tables)} 张表的字段"}


async def list_tabs(session: AsyncSession) -> list[dict[str, str]]:
    _, tables = await _require_binding(session)
    return tables


def _field_names(fields: Sequence[object]) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for field in fields:
        if not isinstance(field, dict):
            continue
        name = str(field.get("field_name") or field.get("name") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        names.append(name)
    return names


async def fetch_records(session: AsyncSession, table_id: str) -> dict[str, object]:
    model, tables = await _require_binding(session)
    selected = table_id.strip()
    if selected not in {item["table_id"] for item in tables}:
        raise hazard_error(422, "这张表不在已保存的页签里", "ENVIRONMENT_HAZARD_TABLE")
    app_id, secret = await _credentials(session)
    client = _client(model.app_token, app_id, secret)
    fields = await _call(client.list_fields(selected))
    columns = _field_names(fields if isinstance(fields, list) else [])
    rows: list[dict[str, object]] = []
    page_token: str | None = None
    for _ in range(40):
        page = await _call(
            client.search_records_page(
                selected, page_size=200, page_token=page_token, timeout=30
            )
        )
        for item in page["items"]:
            record_fields = item.get("fields") if isinstance(item, dict) else None
            if not isinstance(record_fields, dict):
                record_fields = {}
            rows.append(
                {
                    "record_id": str(item.get("record_id") or ""),
                    "values": {
                        name: present_cell(record_fields.get(name)) for name in columns
                    },
                }
            )
        if not page["has_more"] or not page["page_token"]:
            break
        page_token = page["page_token"]
    await _fill_avatars(session, rows)
    for row in rows:
        record_id = str(row.get("record_id") or "")
        values = row.get("values")
        if not isinstance(values, dict):
            continue
        row["values"] = {
            field: publish_cell(record_id, selected, field, cell)
            for field, cell in values.items()
        }
    return {"columns": columns, "rows": rows}


_HIDDEN_KEYS = {"file_token", "open_id", "tmp_url", "id", "en_name"}


def _without_secrets(value: object) -> object:
    """副本里只留展示字段，不留飞书令牌和人员标识。"""
    if isinstance(value, list):
        return [_without_secrets(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): _without_secrets(item)
            for key, item in value.items()
            if str(key) not in _HIDDEN_KEYS
        }
    return value


async def _snapshot(
    session: AsyncSession, table_id: str
) -> HazardLedgerSnapshot | None:
    return (
        (
            await session.execute(
                select(HazardLedgerSnapshot).where(
                    HazardLedgerSnapshot.table_id == table_id,
                    HazardLedgerSnapshot.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .first()
    )


async def list_records(session: AsyncSession, table_id: str) -> dict[str, object]:
    """页面读本地副本。没有副本时返回空表，不在这次请求里访问飞书。"""
    _, tables = await _require_binding(session)
    selected = table_id.strip()
    if selected not in {item["table_id"] for item in tables}:
        raise hazard_error(422, "这张表不在已保存的页签里", "ENVIRONMENT_HAZARD_TABLE")
    stored = await _snapshot(session, selected)
    if stored is None:
        return {"columns": [], "rows": [], "synced_at": None}
    return {
        "columns": list(stored.columns or []),
        "rows": list(stored.rows or []),
        "synced_at": stored.synced_at.isoformat(),
    }


async def sync_ledger(session: AsyncSession) -> dict[str, object]:
    """从飞书拉已保存的页签，写入本地副本。单张表失败时保留上一份副本。"""
    _, tables = await _require_binding(session)
    synced_at = datetime.now(UTC)
    synced: list[str] = []
    failed: list[str] = []
    for table in tables:
        table_id = table["table_id"]
        try:
            payload = await fetch_records(session, table_id)
        except AppException:
            failed.append(table["tab_name"])
            continue
        columns = payload.get("columns")
        rows = _without_secrets(payload.get("rows"))
        stored = await _snapshot(session, table_id)
        if stored is None:
            stored = HazardLedgerSnapshot(
                table_id=table_id,
                tab_name=table["tab_name"],
                columns=columns if isinstance(columns, list) else [],
                rows=rows if isinstance(rows, list) else [],
                synced_at=synced_at,
            )
            session.add(stored)
        else:
            stored.tab_name = table["tab_name"]
            stored.columns = columns if isinstance(columns, list) else []
            stored.rows = rows if isinstance(rows, list) else []
            stored.synced_at = synced_at
        synced.append(table_id)
    kept = {item["table_id"] for item in tables}
    current = (
        (
            await session.execute(
                select(HazardLedgerSnapshot).where(
                    HazardLedgerSnapshot.is_deleted.is_(False)
                )
            )
        )
        .scalars()
        .all()
    )
    for item in current:
        if item.table_id not in kept:
            item.is_deleted = True
    await session.commit()
    message = f"已同步 {len(synced)} 张表"
    if failed:
        message += "，未更新：" + "、".join(failed)
    return {
        "synced_tables": len(synced),
        "failed": failed,
        "synced_at": synced_at.isoformat(),
        "message": message,
    }


_AUTO_TYPES = {24}
_SKIP_TYPES = {18, 19, 20, 21, 22, 23, 1001, 1002, 1003, 1004, 1006}
_KIND_BY_TYPE = {
    1: "text",
    2: "number",
    3: "select",
    4: "multi",
    5: "date",
    7: "check",
    11: "person",
    13: "text",
    17: "attachment",
}
_OPEN_ID = re.compile(r"^ou_[A-Za-z0-9_-]{4,64}$")
_UNION_ID = re.compile(r"^on_[A-Za-z0-9_-]{4,64}$")
_MAX_UPLOAD_BYTES = 2 * 1024 * 1024


def _field_type(field: dict[str, object]) -> int | None:
    raw = field.get("type")
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str) and raw.isdigit():
        return int(raw)
    return None


def _field_name(field: dict[str, object]) -> str:
    return str(field.get("field_name") or field.get("name") or "").strip()


def _option_names(field: dict[str, object]) -> list[str]:
    prop = field.get("property")
    if not isinstance(prop, dict):
        return []
    names: list[str] = []
    for option in prop.get("options") or []:
        if not isinstance(option, dict):
            continue
        label = str(option.get("name") or "").strip()
        if label:
            names.append(label)
    return names


def describe_fields(fields: Sequence[object]) -> list[dict[str, object]]:
    """编号是自动编号，不交给页面填写。关联和公式字段也不出现在新建表单里。"""
    described: list[dict[str, object]] = []
    for field in fields:
        if not isinstance(field, dict):
            continue
        name = _field_name(field)
        number = _field_type(field)
        ui_type = str(field.get("ui_type") or "")
        if not name or number is None:
            continue
        if number in _AUTO_TYPES or ui_type == "AutoNumber" or name == "编号":
            described.append({"name": name, "kind": "auto", "options": []})
            continue
        if number in _SKIP_TYPES:
            continue
        kind = _KIND_BY_TYPE.get(number)
        if kind is None:
            continue
        described.append({"name": name, "kind": kind, "options": _option_names(field)})
    return described


def _date_millis(value: str) -> int:
    moment = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=_SHANGHAI)
    return int(moment.timestamp() * 1000)


def _person_ids(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    chosen: list[str] = []
    for item in raw:
        text = str(item or "").strip()
        if _OPEN_ID.fullmatch(text) or _UNION_ID.fullmatch(text):
            chosen.append(text)
    return chosen


def build_record_fields(
    schema: Sequence[object],
    values: dict[str, str],
    people: dict[str, list[str]],
    attachments: dict[str, list[str]],
) -> dict[str, object]:
    """按字段类型组装飞书写入值。自动编号一律不写。"""
    payload: dict[str, object] = {}
    for field in schema:
        if not isinstance(field, dict):
            continue
        name = str(field.get("name") or "")
        kind = str(field.get("kind") or "")
        if not name or kind == "auto" or name == "编号":
            continue
        options = field.get("options")
        allowed = options if isinstance(options, list) else []
        if kind in {"text", "number", "select", "date", "check"}:
            raw = values.get(name, "").strip()
            if not raw:
                continue
            if kind == "select" and allowed and raw not in allowed:
                raise hazard_error(
                    422, f"{name}不在可选范围内", "ENVIRONMENT_HAZARD_RECORD"
                )
            if kind == "date":
                try:
                    payload[name] = _date_millis(raw)
                except ValueError as exc:
                    raise hazard_error(
                        422, f"{name}需要选择日期", "ENVIRONMENT_HAZARD_RECORD"
                    ) from exc
                continue
            if kind == "check":
                payload[name] = raw in {"true", "1", "是"}
                continue
            if kind == "number":
                try:
                    payload[name] = float(raw)
                except ValueError as exc:
                    raise hazard_error(
                        422, f"{name}需要填写数字", "ENVIRONMENT_HAZARD_RECORD"
                    ) from exc
                continue
            payload[name] = raw
            continue
        if kind == "multi":
            picked = [
                item.strip() for item in values.get(name, "").split(",") if item.strip()
            ]
            if not picked:
                continue
            if allowed and any(item not in allowed for item in picked):
                raise hazard_error(
                    422, f"{name}不在可选范围内", "ENVIRONMENT_HAZARD_RECORD"
                )
            payload[name] = picked
            continue
        if kind == "person":
            ids = _person_ids(people.get(name))
            if ids:
                payload[name] = [{"id": item} for item in ids]
            continue
        if kind == "attachment":
            tokens = [item for item in attachments.get(name, []) if item]
            if tokens:
                payload[name] = [{"file_token": item} for item in tokens]
    if not payload:
        raise hazard_error(422, "请填写隐患内容", "ENVIRONMENT_HAZARD_RECORD")
    return payload


async def form_fields(session: AsyncSession, table_id: str) -> dict[str, object]:
    model, tables = await _require_binding(session)
    selected = table_id.strip()
    if selected not in {item["table_id"] for item in tables}:
        raise hazard_error(422, "这张表不在已保存的页签里", "ENVIRONMENT_HAZARD_TABLE")
    app_id, secret = await _credentials(session)
    client = _client(model.app_token, app_id, secret)
    listed = await _call(client.list_fields(selected))
    return {"fields": describe_fields(listed if isinstance(listed, list) else [])}


_people_cache: dict[str, tuple[float, list[dict[str, str]]]] = {}


def _people_from_payload(payload: object) -> list[dict[str, str]]:
    if not isinstance(payload, dict) or payload.get("code") != 0:
        return []
    data = payload.get("data")
    raw_items: list[object] = []
    if isinstance(data, dict):
        for key in ("users", "items"):
            value = data.get(key)
            if isinstance(value, list):
                raw_items = value
                break
    people: list[dict[str, str]] = []
    for person in raw_items:
        if not isinstance(person, dict):
            continue
        open_id = str(person.get("open_id") or "").strip()
        name = str(person.get("name") or "").strip()
        if open_id and name:
            people.append({"feishu_open_id": open_id, "display_name": name})
    return people


async def search_people(session: AsyncSession, keyword: str) -> list[dict[str, str]]:
    """和安全模块同一批已绑定飞书的员工。飞书搜索失败时仍返回这批人。"""
    from app.modules.environment.settings_service import (
        _bound_system_users,
        _merge_people,
    )
    from app.platform.integrations.feishu.auth import FeishuAuth, open_feishu_client

    bound = await _bound_system_users(session, keyword) if session is not None else []
    app_id, secret = await _credentials(session)
    token = await _call(FeishuAuth.get_tenant_access_token(app_id, secret))
    needle = keyword.strip()
    headers = {"Authorization": f"Bearer {token}"}
    async with open_feishu_client(timeout=20) as http:
        if needle:
            response = await http.get(
                "https://open.feishu.cn/open-apis/search/v1/user",
                params={"query": needle, "page_size": "20"},
                headers=headers,
            )
        else:
            response = await http.get(
                "https://open.feishu.cn/open-apis/contact/v3/users/find_by_department",
                params={
                    "department_id": "0",
                    "user_id_type": "open_id",
                    "page_size": "20",
                },
                headers=headers,
            )
    try:
        payload = response.json()
    except ValueError as exc:
        if bound:
            return bound[:50]
        raise hazard_error(
            502, UPSTREAM_FAILURE, "ENVIRONMENT_HAZARD_UPSTREAM"
        ) from exc
    people = _people_from_payload(payload)
    if not people:
        people = await _people_on_ledger(session)
        _people_cache[app_id] = (datetime.now(UTC).timestamp(), people)
        if needle:
            people = [person for person in people if needle in person["display_name"]]
    elif not needle:
        _people_cache[app_id] = (datetime.now(UTC).timestamp(), people)
    return _merge_people(bound, people)[:50]


async def _people_on_ledger(session: AsyncSession) -> list[dict[str, str]]:
    """通讯录搜索没有权限时，用这本台账里已经出现过的责任人和复核人。"""
    model, tables = await _require_binding(session)
    app_id, secret = await _credentials(session)
    client = _client(model.app_token, app_id, secret)
    found: dict[str, str] = {}
    for table in tables:
        page_token: str | None = None
        for _ in range(40):
            page = await _call(
                client.search_records_page(
                    table["table_id"],
                    page_size=200,
                    page_token=page_token,
                    timeout=30,
                )
            )
            for item in page["items"]:
                fields = item.get("fields") if isinstance(item, dict) else None
                if not isinstance(fields, dict):
                    continue
                for value in fields.values():
                    if not isinstance(value, list):
                        continue
                    for person in value:
                        if not isinstance(person, dict) or "name" not in person:
                            continue
                        open_id = str(person.get("id") or "").strip()
                        name = str(person.get("name") or "").strip()
                        if open_id and name:
                            found[open_id] = name
            if not page["has_more"] or not page["page_token"]:
                break
            page_token = page["page_token"]
    return [
        {"feishu_open_id": open_id, "display_name": name}
        for open_id, name in sorted(found.items(), key=lambda item: item[1])
    ]


def _decode_upload(name: str, content_base64: str) -> tuple[str, bytes]:
    import base64

    cleaned = re.sub(r"[\x00-\x1f\"\\/]", "", name).strip() or "photo.jpg"
    try:
        content = base64.b64decode(content_base64, validate=True)
    except ValueError as exc:
        raise hazard_error(
            422, "照片内容无法读取", "ENVIRONMENT_HAZARD_RECORD"
        ) from exc
    if not content or len(content) > _MAX_UPLOAD_BYTES:
        raise hazard_error(422, "单张照片不能超过 2MB", "ENVIRONMENT_HAZARD_RECORD")
    if guess_mime(content) not in _INLINE_IMAGES:
        raise hazard_error(
            422, "请上传 jpg、png、gif 或 webp 照片", "ENVIRONMENT_HAZARD_RECORD"
        )
    return cleaned, content


async def _upload_photo(
    app_id: str, secret: str, app_token: str, name: str, content: bytes
) -> str:
    from app.platform.integrations.feishu.auth import FeishuAuth, open_feishu_client

    token = await _call(FeishuAuth.get_tenant_access_token(app_id, secret))
    async with open_feishu_client(timeout=60) as http:
        response = await http.post(
            "https://open.feishu.cn/open-apis/drive/v1/medias/upload_all",
            headers={"Authorization": f"Bearer {token}"},
            data={
                "file_name": name,
                "parent_type": "bitable_file",
                "parent_node": app_token,
                "size": str(len(content)),
            },
            files={"file": (name, content, guess_mime(content))},
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise hazard_error(
            502, UPSTREAM_FAILURE, "ENVIRONMENT_HAZARD_UPSTREAM"
        ) from exc
    if not isinstance(payload, dict) or payload.get("code") != 0:
        raise hazard_error(502, UPSTREAM_FAILURE, "ENVIRONMENT_HAZARD_UPSTREAM")
    data = payload.get("data")
    file_token = data.get("file_token") if isinstance(data, dict) else None
    if not isinstance(file_token, str) or not file_token:
        raise hazard_error(502, UPSTREAM_FAILURE, "ENVIRONMENT_HAZARD_UPSTREAM")
    return file_token


async def _save_snapshot(
    session: AsyncSession,
    *,
    table_id: str,
    tab_name: str,
    payload: dict[str, object],
) -> None:
    synced_at = datetime.now(UTC)
    columns = payload.get("columns")
    rows = _without_secrets(payload.get("rows"))
    stored = await _snapshot(session, table_id)
    if stored is None:
        session.add(
            HazardLedgerSnapshot(
                table_id=table_id,
                tab_name=tab_name,
                columns=columns if isinstance(columns, list) else [],
                rows=rows if isinstance(rows, list) else [],
                synced_at=synced_at,
            )
        )
    else:
        stored.tab_name = tab_name
        stored.columns = columns if isinstance(columns, list) else []
        stored.rows = rows if isinstance(rows, list) else []
        stored.synced_at = synced_at
    await session.commit()


async def create_record(
    session: AsyncSession,
    *,
    table_id: str,
    values: dict[str, str],
    people: dict[str, list[str]],
    files: dict[str, list[dict[str, str]]],
) -> dict[str, object]:
    """新建一行并写入当前子表。编号由飞书按该表的自动编号规则生成。"""
    from app.platform.integrations.feishu.bitable import fields_need_union_user_id

    model, tables = await _require_binding(session)
    selected = table_id.strip()
    matched = next((item for item in tables if item["table_id"] == selected), None)
    if matched is None:
        raise hazard_error(422, "这张表不在已保存的页签里", "ENVIRONMENT_HAZARD_TABLE")
    app_id, secret = await _credentials(session)
    client = _client(model.app_token, app_id, secret)
    listed = await _call(client.list_fields(selected))
    schema = describe_fields(listed if isinstance(listed, list) else [])
    attachments: dict[str, list[str]] = {}
    for field_name, items in files.items():
        tokens: list[str] = []
        for item in items[:4]:
            name, content = _decode_upload(
                item.get("name", ""), item.get("content_base64", "")
            )
            tokens.append(
                await _upload_photo(app_id, secret, model.app_token, name, content)
            )
        if tokens:
            attachments[field_name] = tokens
    payload = build_record_fields(schema, values, people, attachments)
    user_id_type = "union_id" if fields_need_union_user_id(payload) else "open_id"
    try:
        created = await _call(
            client.create_record(selected, payload, user_id_type=user_id_type)
        )
    except AppException:
        raise
    except Exception as exc:
        raise hazard_error(
            502, UPSTREAM_FAILURE, "ENVIRONMENT_HAZARD_UPSTREAM"
        ) from exc
    record_id = str(created.get("record_id") or "") if isinstance(created, dict) else ""
    try:
        refreshed = await fetch_records(session, selected)
        await _save_snapshot(
            session,
            table_id=selected,
            tab_name=matched["tab_name"],
            payload=refreshed,
        )
    except AppException:
        pass
    number = ""
    if isinstance(created, dict):
        raw_fields = created.get("fields")
        if isinstance(raw_fields, dict):
            number = str(raw_fields.get("编号") or "")
    return {"record_id": record_id, "number": number}


async def run_hazard_snapshot_sync() -> None:
    from app.core.database import async_session_factory

    async with async_session_factory() as session:
        try:
            await sync_ledger(session)
        except AppException:
            return
        except Exception:
            await session.rollback()


def publish_cell(record_id: str, table_id: str, field: str, value: object) -> object:
    """浏览器只拿本站附件地址和姓名、头像，不拿飞书令牌或 open_id。"""
    if not isinstance(value, list):
        return value
    published: list[object] = []
    for item in value:
        if not isinstance(item, dict):
            published.append(item)
            continue
        if "index" in item:
            params = urlencode(
                {
                    "table_id": table_id,
                    "field": field,
                    "index": str(item.get("index") or "0"),
                }
            )
            record = quote(record_id, safe="")
            published.append(
                {
                    "name": str(item.get("name") or ""),
                    "content_url": (
                        f"/api/v1/environment/hazards/records/{record}/attachments/content?{params}"
                    ),
                }
            )
            continue
        if "name" in item:
            published.append(
                {
                    "name": str(item.get("name") or ""),
                    "avatar_url": str(item.get("avatar_url") or ""),
                }
            )
            continue
        published.append(item)
    return published


def attachment_at(raw: object, index: int) -> dict[str, str] | None:
    """按页内序号取出属于这条记录的附件，不接受调用方传来的 file_token。"""
    if not isinstance(raw, list) or index < 0:
        return None
    found = 0
    for item in raw:
        if not isinstance(item, dict):
            continue
        token = str(item.get("file_token") or "").strip()
        if not token:
            continue
        if found == index:
            url_value = item.get("url")
            tmp_value = item.get("tmp_url")
            return {
                "file_token": token,
                "name": str(item.get("name") or ""),
                "url": url_value if isinstance(url_value, str) else "",
                "tmp_url": tmp_value if isinstance(tmp_value, str) else "",
            }
        found += 1
    return None


async def _fill_avatars(session: AsyncSession, rows: list[dict[str, object]]) -> None:
    pending: list[dict[str, str]] = []
    for row in rows:
        values = row.get("values")
        if not isinstance(values, dict):
            continue
        for value in values.values():
            if not isinstance(value, list):
                continue
            for person in value:
                if (
                    isinstance(person, dict)
                    and person.get("name")
                    and not person.get("avatar_url")
                    and "index" not in person
                ):
                    pending.append(person)
    if not pending:
        return
    from app.modules.hr.public_api import get_cached_feishu_avatars_by_name

    try:
        avatars = await get_cached_feishu_avatars_by_name(
            session, {str(person["name"]) for person in pending}
        )
    except Exception:
        return
    for person in pending:
        avatar = avatars.get(str(person["name"]))
        if avatar:
            person["avatar_url"] = avatar


def join_capped(chunks: Iterable[bytes], limit: int = _MAX_ATTACHMENT_BYTES) -> bytes:
    """读完之前就停，避免把超大附件整段放进内存。"""
    parts: list[bytes] = []
    total = 0
    for chunk in chunks:
        total += len(chunk)
        if total > limit:
            raise hazard_error(413, "附件过大", "ENVIRONMENT_HAZARD_ATTACHMENT")
        parts.append(chunk)
    return b"".join(parts)


def prepare_attachment(
    content: bytes, filename: str, *, thumbnail: bool
) -> tuple[bytes, str, dict[str, str]]:
    """只内联可识别的图片。网页、SVG 和其他类型一律按附件下载，并禁止浏览器嗅探。"""
    headers = {"X-Content-Type-Options": "nosniff"}
    if thumbnail:
        headers["Cache-Control"] = "private, max-age=300"
        headers["Content-Disposition"] = "inline"
        return content, "image/jpeg", headers
    sniffed = guess_mime(content)
    if sniffed in _INLINE_IMAGES:
        headers["Content-Disposition"] = "inline"
        return content, sniffed, headers
    headers["Content-Disposition"] = _attachment_disposition(filename)
    return content, "application/octet-stream", headers


def _attachment_disposition(filename: str) -> str:
    cleaned = re.sub(r"[\x00-\x1f\"\\]", "", filename).strip() or "attachment"
    encoded = quote(cleaned, safe="")
    return f"attachment; filename=\"attachment\"; filename*=UTF-8''{encoded}"


async def read_attachment(
    session: AsyncSession,
    *,
    table_id: str,
    record_id: str,
    field: str,
    index: int,
    thumbnail: bool,
) -> tuple[bytes, str, dict[str, str]]:
    model, tables = await _require_binding(session)
    selected = table_id.strip()
    if selected not in {item["table_id"] for item in tables}:
        raise hazard_error(422, "这张表不在已保存的页签里", "ENVIRONMENT_HAZARD_TABLE")
    app_id, secret = await _credentials(session)
    client = _client(model.app_token, app_id, secret)
    record = await _call(client.get_record(selected, record_id))
    fields = record.get("fields") if isinstance(record, dict) else None
    raw = fields.get(field) if isinstance(fields, dict) else None
    ref = attachment_at(raw, index)
    if ref is None:
        raise hazard_error(404, "附件不属于这条记录", "ENVIRONMENT_HAZARD_ATTACHMENT")
    try:
        content = await _download_file(app_id, secret, ref["file_token"], ref)
    except AppException:
        raise
    except Exception as exc:
        raise _upstream_failure() from exc
    if thumbnail:
        import asyncio

        thumb = await asyncio.to_thread(shrink_image, content)
        if not thumb:
            raise hazard_error(404, "这张附件不能预览", "ENVIRONMENT_HAZARD_ATTACHMENT")
        return prepare_attachment(thumb, ref["name"], thumbnail=True)
    return prepare_attachment(content, ref["name"], thumbnail=False)


def _upstream_failure() -> AppException:
    return AppException(
        status_code=502,
        message=UPSTREAM_FAILURE,
        detail={"error_code": "ENVIRONMENT_HAZARD_UPSTREAM"},
    )


async def _download_file(
    app_id: str, secret: str, file_token: str, ref: dict[str, str]
) -> bytes:
    from app.platform.integrations.feishu.auth import FeishuAuth, open_feishu_client

    token = await _call(FeishuAuth.get_tenant_access_token(app_id, secret))
    headers = {"Authorization": f"Bearer {token}"}
    download = (
        "https://open.feishu.cn/open-apis/drive/v1/medias/"
        f"{quote(file_token, safe='')}/download"
    )
    async with open_feishu_client(timeout=30) as http:
        status, body = await _get_bytes(
            http, download, headers=headers, follow_redirects=False
        )
        if status == 200 and body:
            return body
        if status in (301, 302, 303, 307, 308, 400, 403):
            return await _download_fallback(http, headers, ref)
    raise _upstream_failure()


async def _download_fallback(
    http: httpx.AsyncClient, headers: dict[str, str], ref: dict[str, str]
) -> bytes:
    """只用开放平台的临时地址换签名直链。令牌不发给签名地址，也不发给记录里的 url。"""
    tmp = ref.get("tmp_url") or ""
    if not tmp.startswith(_EXCHANGE_PREFIX):
        raise _upstream_failure()
    status, body = await _get_bytes(http, tmp, headers=headers, follow_redirects=False)
    if status >= 400:
        raise _upstream_failure()
    try:
        payload = json.loads(body)
    except ValueError as exc:
        raise _upstream_failure() from exc
    data = payload.get("data") if isinstance(payload, dict) else None
    raw_entries = data.get("tmp_download_urls") if isinstance(data, dict) else None
    entries = raw_entries if isinstance(raw_entries, list) else []
    signed = ""
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        candidate = entry.get("tmp_download_url")
        if isinstance(candidate, str):
            signed = candidate
            break
    parsed = urlparse(signed)
    if parsed.scheme != "https" or not parsed.hostname:
        raise _upstream_failure()
    status, body = await _get_bytes(http, signed, follow_redirects=True)
    if status >= 400 or not body:
        raise _upstream_failure()
    return body


async def _get_bytes(
    http: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    follow_redirects: bool,
) -> tuple[int, bytes]:
    async with http.stream(
        "GET", url, headers=headers, follow_redirects=follow_redirects
    ) as response:
        if response.status_code >= 400:
            return response.status_code, b""
        chunks: list[bytes] = []
        total = 0
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > _MAX_ATTACHMENT_BYTES:
                raise hazard_error(413, "附件过大", "ENVIRONMENT_HAZARD_ATTACHMENT")
            chunks.append(chunk)
        return response.status_code, b"".join(chunks)


hazard_snapshot_task = TaskDefinition(
    name="environment.hazard_snapshot",
    schedule=ScheduleConfig(strategy=ScheduleStrategy.CRON, expression="20 * * * *"),
    coro=run_hazard_snapshot_sync,
    timeout_seconds=180,
    module="environment",
)
