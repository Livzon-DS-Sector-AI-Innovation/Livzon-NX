"""合同编号：LZNX + 签订日期 + 人员字母 + 全组共用的四位流水。"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import date

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.procurement.models import ContractRecord
from app.platform.integrations.feishu.auth import open_feishu_client
from app.platform.integrations.feishu.utils import OPEN_API_BASE_URL

CONTRACT_NUMBER_CHAT_ID = "oc_964c1cabbc01c64ce95b8057c9152c69"
AUTHOR_LETTERS = {
    "张起智": "Q",
    "甄宁宁": "Z",
    "张方方": "F",
    "苗逸飞": "M",
    "李磊": "L",
}
# 系统管理员账号做合同时，合同号字母按张起智。
AUTHOR_ALIASES = {
    "系统管理员": "张起智",
}
_NUMBER_RE = re.compile(r"LZNX(\d{8})-([A-Z])(\d{4,})")
_GROUP_SEQUENCE_RE = re.compile(r"(?:合同|招标)\s*(\d{3,})(?:\s*/\s*(\d{3,}))?")
_MAX_MESSAGE_PAGES = 30


class UnknownContractAuthorError(ValueError):
    def __init__(self, name: str) -> None:
        shown = name.strip() or "未登录"
        letters = "、".join(
            f"{person}（{letter}）" for person, letter in AUTHOR_LETTERS.items()
        )
        super().__init__(f"当前登录人「{shown}」没有合同编号缩写。可用人员：{letters}")


class ContractNumberSourceError(ValueError):
    def __init__(self, message: str) -> None:
        super().__init__(message)


def letter_for_author(name: str) -> str:
    canonical = AUTHOR_ALIASES.get(name.strip(), name.strip())
    letter = AUTHOR_LETTERS.get(canonical)
    if letter is None:
        raise UnknownContractAuthorError(name)
    return letter


def contract_label_numbers(text: str) -> list[int]:
    """只取「合同」后面的流水，招标号不参加合同流水。"""
    numbers: list[int] = []
    for match in re.finditer(r"合同\s*([0-9][0-9/\s、，,.-]*[0-9])", text):
        numbers.extend(int(piece) for piece in re.findall(r"\d{3,}", match.group(1)))
    return numbers


def sequence_from_group_pages(
    pages: Iterable[str], local_numbers: Iterable[str]
) -> int:
    """下一号接群里最近一条「合同」消息。更早的高号段不参加。"""
    for page in pages:
        try:
            items = json.loads(page)
        except json.JSONDecodeError:
            items = []
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            numbers = contract_label_numbers(_message_text(item))
            if numbers:
                return max(numbers)
    local_sequences = [
        int(match.group(3))
        for number in local_numbers
        for match in _NUMBER_RE.finditer(number)
    ]
    return max(local_sequences, default=0)


def max_contract_sequence(texts: Iterable[str]) -> int:
    highest = 0
    for text in texts:
        for match in _NUMBER_RE.finditer(text):
            highest = max(highest, int(match.group(3)))
        for match in _GROUP_SEQUENCE_RE.finditer(text):
            highest = max(highest, int(match.group(1)))
            if match.group(2):
                highest = max(highest, int(match.group(2)))
    return highest


def sequence_text(contract_number: str) -> str:
    match = _NUMBER_RE.search(contract_number)
    if match is None:
        raise ValueError("合同号里没有流水号")
    return str(int(match.group(3)))


def format_contract_number(contract_date: date, letter: str, sequence: int) -> str:
    return f"LZNX{contract_date:%Y%m%d}-{letter}{sequence:04d}"


def next_contract_number(
    contract_date: date,
    author_name: str,
    existing_texts: Iterable[str],
) -> str:
    letter = letter_for_author(author_name)
    sequence = max_contract_sequence(existing_texts) + 1
    return format_contract_number(contract_date, letter, sequence)


async def local_contract_numbers(db: AsyncSession) -> list[str]:
    result = await db.execute(
        select(ContractRecord.contract_number).where(
            ContractRecord.is_deleted.is_(False)
        )
    )
    return [str(value) for value in result.scalars().all() if value]


async def group_contract_texts(db: AsyncSession) -> list[str]:
    from app.modules.warehouse.public_api import get_active_feishu_credentials
    from app.platform.integrations.feishu.auth import FeishuAuth

    credentials = await get_active_feishu_credentials(db)
    if credentials is None:
        raise ContractNumberSourceError("未配置飞书应用，无法读取合同号群")
    token = await FeishuAuth.get_tenant_access_token(
        credentials.app_id,
        credentials.app_secret,
    )
    texts: list[str] = []
    page_token = ""
    async with open_feishu_client(timeout=20.0) as client:
        for _ in range(_MAX_MESSAGE_PAGES):
            params: dict[str, str | int] = {
                "container_id_type": "chat",
                "container_id": CONTRACT_NUMBER_CHAT_ID,
                "page_size": 50,
                "sort_type": "ByCreateTimeDesc",
            }
            if page_token:
                params["page_token"] = page_token
            response = await client.get(
                f"{OPEN_API_BASE_URL}/im/v1/messages",
                headers={"Authorization": f"Bearer {token}"},
                params=params,
            )
            payload = response.json()
            if payload.get("code") != 0:
                raise ContractNumberSourceError(
                    "读取合同号群失败："
                    + str(payload.get("msg") or "飞书未返回合同消息")
                )
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            items = data.get("items") if isinstance(data, dict) else None
            if isinstance(items, list):
                texts.append(json.dumps(items, ensure_ascii=False))
            if not isinstance(data, dict) or not data.get("has_more"):
                break
            page_token = str(data.get("page_token") or "")
            if not page_token:
                break
    return texts


async def allocate_contract_number(
    db: AsyncSession,
    *,
    contract_date: date,
    author_name: str,
) -> str:
    letter_for_author(author_name)
    try:
        remote = await group_contract_texts(db)
    except ContractNumberSourceError:
        raise
    except httpx.HTTPError as exc:
        raise ContractNumberSourceError("读取合同号群失败，请稍后重试") from exc
    local = await local_contract_numbers(db)
    sequence = sequence_from_group_pages(remote, local)
    if sequence <= 0:
        sequence = max_contract_sequence([*local, *remote])
    letter = letter_for_author(author_name)
    return format_contract_number(contract_date, letter, sequence + 1)


async def publish_contract_number(
    db: AsyncSession,
    contract_number: str,
    seller_name: str,
) -> str:
    from app.modules.warehouse.public_api import get_active_feishu_credentials
    from app.platform.integrations.feishu.auth import FeishuAuth
    from app.platform.integrations.feishu.im import FeishuIM

    del seller_name
    credentials = await get_active_feishu_credentials(db)
    if credentials is None:
        raise ContractNumberSourceError("未配置飞书应用，合同号未发到群里")
    text = sequence_text(contract_number)
    client = FeishuIM(FeishuAuth(credentials.app_id, credentials.app_secret))
    try:
        return await client.send_text_message(
            CONTRACT_NUMBER_CHAT_ID,
            text,
            receive_id_type="chat_id",
        )
    except (RuntimeError, httpx.HTTPError) as exc:
        raise ContractNumberSourceError("合同号未发到群里，请手动发送 " + text) from exc


def _message_text(item: dict[str, object]) -> str:
    body = item.get("body")
    content = body.get("content") if isinstance(body, dict) else ""
    if not isinstance(content, str):
        return ""
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return content
    if isinstance(parsed, dict):
        text = parsed.get("text")
        return text if isinstance(text, str) else content
    return content


def _is_sequence_message(text: str) -> bool:
    stripped = text.strip()
    if _NUMBER_RE.search(stripped) or _GROUP_SEQUENCE_RE.search(stripped):
        return True
    return bool(re.fullmatch(r"\d{3,}", stripped))


async def latest_contract_message_id(db: AsyncSession) -> str:
    pages = await group_contract_texts(db)
    for page in pages:
        items = json.loads(page)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            sender = item.get("sender")
            sender_type = sender.get("sender_type") if isinstance(sender, dict) else ""
            if sender_type != "app":
                continue
            if not _is_sequence_message(_message_text(item)):
                continue
            message_id = item.get("message_id")
            if isinstance(message_id, str) and message_id:
                return message_id
    return ""


async def recall_contract_group_message(db: AsyncSession, message_id: str = "") -> None:
    from app.modules.warehouse.public_api import get_active_feishu_credentials
    from app.platform.integrations.feishu.auth import FeishuAuth, open_feishu_client

    target = message_id.strip() or await latest_contract_message_id(db)
    if not target:
        raise ContractNumberSourceError("群里没有可撤回的流水消息")
    credentials = await get_active_feishu_credentials(db)
    if credentials is None:
        raise ContractNumberSourceError("未配置飞书应用，无法撤回群消息")
    token = await FeishuAuth.get_tenant_access_token(
        credentials.app_id,
        credentials.app_secret,
    )
    try:
        async with open_feishu_client(timeout=20.0) as client:
            response = await client.delete(
                f"{OPEN_API_BASE_URL}/im/v1/messages/{target}",
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.HTTPError as exc:
        raise ContractNumberSourceError("撤回群消息失败，请稍后重试") from exc
    payload = response.json()
    if payload.get("code") != 0:
        raise ContractNumberSourceError(
            "撤回群消息失败：" + str(payload.get("msg") or "飞书未撤回该消息")
        )
