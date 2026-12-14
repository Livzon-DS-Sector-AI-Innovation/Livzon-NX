"""Parse production Feishu links and verify access using the configured app only."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import parse_qs, urlsplit

import httpx

from app.core.exceptions import AppException
from app.platform.integrations.feishu.client import FeishuApiError, FeishuClient
from app.platform.integrations.feishu.utils import (
    extract_wiki_node_token,
    parse_bitable_url,
)

Kind = Literal["wiki", "base", "sheets"]
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


@dataclass(frozen=True)
class Source:
    url: str
    kind: Kind
    token: str
    child: str = ""


def parse_link(value: str) -> Source:
    try:
        url = urlsplit(value.strip())
        host = url.hostname or ""
        match = re.fullmatch(r"/(wiki|sheets|base)/([A-Za-z0-9_-]{1,128})/*", url.path)
        if not (
            url.scheme == "https"
            and re.fullmatch(r"[a-z0-9][a-z0-9-]*\.feishu\.cn", host)
            and url.netloc.lower() == host
            and match
        ):
            raise ValueError
        kind: Kind = (
            "wiki" if match[1] == "wiki" else "base" if match[1] == "base" else "sheets"
        )
        token = match[2]
        query = parse_qs(url.query, max_num_fields=50)
        if kind == "wiki":
            token = extract_wiki_node_token(value) or token
        if kind == "base":
            token = parse_bitable_url(value).app_token or token
        sheet = query.get("sheet", [])
        table = query.get("table", [])
        if (
            (sheet and table)
            or len(sheet + table) > 1
            or (kind == "base" and sheet)
            or (kind == "sheets" and table)
        ):
            raise ValueError
        child = (sheet or table or [""])[0]
        if not _ID.fullmatch(token) or (child and not _ID.fullmatch(child)):
            raise ValueError
        key = "sheet" if sheet else "table"
        suffix = f"?{key}={child}" if child else ""
        return Source(f"https://{host}/{kind}/{token}{suffix}", kind, token, child)
    except ValueError:
        raise ValueError("请粘贴有效的飞书知识库、电子表格或多维表格链接") from None


def rejection(exc: httpx.HTTPStatusError | FeishuApiError, stage: str) -> AppException:
    code: int | None = None
    scopes: list[str] = []
    if isinstance(exc, FeishuApiError):
        code = exc.code
    else:
        try:
            body = exc.response.json()
        except ValueError:
            body = None
        if isinstance(body, dict) and type(body.get("code")) is int:
            code = body["code"]
            error = body.get("error")
            issues = (
                error.get("permission_violations") if isinstance(error, dict) else None
            )
            if isinstance(issues, list):
                for item in issues:
                    scope = item.get("subject") if isinstance(item, dict) else None
                    if (
                        isinstance(scope, str)
                        and re.fullmatch(
                            r"(?:wiki|sheets|bitable|base|drive|docs):[a-z0-9_:.]{2,70}",
                            scope,
                        )
                        and scope.endswith(("read", "readonly"))
                    ):
                        scopes.append(scope)
        if exc.response.status_code == 429:
            return AppException(503, "飞书请求频率受限，请稍后再同步")
        if exc.response.status_code >= 500:
            return AppException(502, "飞书服务暂时不可用，请稍后再同步")
    if code == 99991672:
        if stage == "知识库节点":
            return AppException(
                502,
                "飞书应用缺少知识库节点读取权限（99991672）。"
                "请开通并发布 wiki:node:read，或粘贴原电子表格或多维表格的直链。",
            )
        base = stage.startswith("多维表格")
        label = "多维表格只读权限" if base else "电子表格只读权限"
        scope = (
            sorted(scopes, key=len, reverse=True)[0]
            if scopes
            else ("bitable:app:readonly" if base else "sheets:spreadsheet:readonly")
        )
        return AppException(
            502, f"读取{stage}缺少{label}（99991672）。请为当前应用开通并发布 {scope}。"
        )
    reason = f"飞书错误码 {code}" if code is not None else "飞书拒绝访问"
    return AppException(
        502,
        f"读取{stage}失败（{reason}）。请核对链接，并确认当前应用已获得该文档的查看权限。",
    )


async def read(
    client: FeishuClient, path: str, stage: str, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    try:
        return await client.request(
            "GET", path, params=params, timeout=30.0, retry=False
        )
    except (httpx.HTTPStatusError, FeishuApiError) as exc:
        raise rejection(exc, stage) from None
    except (TimeoutError, httpx.TimeoutException):
        raise AppException(504, f"读取{stage}超时，请稍后重试") from None
    except httpx.RequestError:
        raise AppException(502, "无法连接飞书，请检查服务器网络后重试") from None
    except RuntimeError as exc:
        if str(exc).startswith("Feishu auth"):
            raise AppException(
                502, "飞书应用认证失败，请核对 App ID 和 App Secret 是否属于同一应用。"
            ) from None
        raise AppException(502, f"飞书返回的{stage}响应异常，请稍后重试") from None
    except ValueError:
        raise AppException(502, f"飞书返回的{stage}格式无效") from None


async def resolve(client: FeishuClient, source: Source) -> Source:
    if source.kind != "wiki":
        return source
    data = await read(
        client, "/wiki/v2/spaces/get_node", "知识库节点", {"token": source.token}
    )
    node = data.get("node")
    if not isinstance(node, dict):
        raise AppException(
            502, "无法读取知识库节点，请确认该应用可查看这篇知识库文档。"
        )
    obj = node.get("obj_type")
    if obj not in ("sheet", "bitable"):
        raise AppException(
            422,
            "该知识库节点是普通文档或其他不支持的类型，请打开其中的电子表格或多维表格后复制链接。",
        )
    token = node.get("obj_token")
    if not isinstance(token, str) or not _ID.fullmatch(token):
        raise AppException(502, "飞书未返回有效的表格标识，请检查知识库节点访问权限。")
    kind: Kind = "base" if obj == "bitable" else "sheets"
    if ("?table=" in source.url and kind != "base") or (
        "?sheet=" in source.url and kind != "sheets"
    ):
        raise AppException(422, "链接中的子表与知识库文档类型不符，请重新复制链接。")
    return Source(source.url, kind, token, source.child)


async def pages(client: FeishuClient, path: str, stage: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    params: dict[str, Any] = {"page_size": 100}
    visited: set[str] = set()
    while True:
        data = await read(client, path, stage, params.copy())
        rows = data.get("items")
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise AppException(502, f"飞书返回的{stage}列表无效，未覆盖原有数据。")
        items.extend(rows)
        if not data.get("has_more"):
            return items
        token = data.get("page_token")
        if (
            not isinstance(token, str)
            or not token
            or token in visited
            or len(visited) >= 499
        ):
            raise AppException(502, f"{stage}分页异常或超出读取上限，未覆盖原有数据。")
        visited.add(token)
        params["page_token"] = token


async def discover(client: FeishuClient, source: Source) -> list[tuple[str, str]]:
    if source.kind == "base":
        items = await pages(
            client, f"/bitable/v1/apps/{source.token}/tables", "多维表格数据表"
        )
        id_key, title_key = "table_id", "name"
    else:
        data = await read(
            client, f"/sheets/v3/spreadsheets/{source.token}/sheets/query", "工作表列表"
        )
        items = data.get("sheets", [])
        id_key, title_key = "sheet_id", "title"
    if not isinstance(items, list):
        raise AppException(502, "飞书返回的子表列表无效")
    result = [
        (str(item.get(title_key, "")), str(item[id_key]))
        for item in items
        if isinstance(item, dict)
        and isinstance(item.get(id_key), str)
        and _ID.fullmatch(item[id_key])
    ]
    if not result:
        raise AppException(
            422, "未找到可见的子表，请确认当前应用拥有该文档的查看权限。"
        )
    return result


async def check_source(
    client: FeishuClient, url: str, expected: Kind, *, all_tabs: bool = False
) -> Source:
    try:
        address = parse_link(url)
    except ValueError as exc:
        raise AppException(422, str(exc)) from None
    source = await resolve(client, address)
    if source.kind != expected:
        found, wanted = (
            ("多维表格", "电子表格")
            if source.kind == "base"
            else ("电子表格", "多维表格")
        )
        raise AppException(
            422,
            f"已识别为{found}。当前业务使用{wanted}模板，请粘贴对应的{wanted}链接。",
        )
    tabs = await discover(client, source)
    child = source.child
    if not child and len(tabs) > 1 and not all_tabs:
        raise AppException(
            422, "这份文档包含多个子表，请打开要同步的子表后再复制链接。"
        )
    probe = child or tabs[0][1]
    if not any(sid == probe for _, sid in tabs):
        raise AppException(
            422, "未找到链接指定的子表，请检查子表是否已删除或未授权给应用。"
        )
    if source.kind == "base":
        root = f"/bitable/v1/apps/{source.token}/tables/{probe}"
        await read(client, root + "/fields", "多维表格字段", {"page_size": 1})
        await read(client, root + "/records", "多维表格记录", {"page_size": 1})
    else:
        await read(
            client,
            f"/sheets/v2/spreadsheets/{source.token}/values/{probe}!A1:A1",
            "工作表内容",
        )
    return Source(source.url, source.kind, source.token, child if all_tabs else probe)
