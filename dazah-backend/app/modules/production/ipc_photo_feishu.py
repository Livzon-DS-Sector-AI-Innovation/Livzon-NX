"""Accept explicitly submitted photos from the production Feishu pilot group."""

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any, Literal, get_args
from uuid import NAMESPACE_URL, uuid5

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.core.database import async_session_factory
from app.core.exceptions import AppException
from app.modules.production.ipc_photo_schemas import IpcPhotoStage, IpcProduct
from app.modules.production.ipc_photo_service import (
    MAX_ORIGINAL_BYTES,
    IpcPhotoService,
    read_received_original,
)
from app.modules.production.production_stage_access import can_use_product_photo
from app.platform.identity.page_permissions import PagePermissionService
from app.platform.identity.page_policy import IPC_PHOTO_PAGE_KEY as _PAGE
from app.platform.identity.public_api import active_feishu_user_with_page_permission
from app.platform.integrations.feishu.auth import FeishuAuth
from app.platform.integrations.feishu.client import FeishuClient
from app.platform.integrations.feishu.im import (
    build_text_message_content,
    get_feishu_bot_info,
    get_feishu_message_resource,
    reply_feishu_message,
)

logger = logging.getLogger(__name__)
_EXAMPLE = (
    "请发一张照片并 @机器人，也可以回复照片，"
    "例如：FA 26324 新建、FA 26324 新增一页、FA 26324 更新第1页"
)
_PRODUCTS = frozenset(get_args(IpcProduct))
_UPDATE = re.compile(r"更新第\s*([1-9][0-9]{0,8})\s*页")
_MENTION = re.compile(r"@_user_[0-9]+")
_STAGES: dict[str, IpcPhotoStage] = {
    "种子": "seed",
    "发酵": "fermentation",
    "种子+发酵": "both",
    "种子＋发酵": "both",
}


class _Identity(BaseModel):
    open_id: str | None = None
    user_id: str | None = None
    union_id: str | None = None


class _Mention(BaseModel):
    id: _Identity
    key: str = Field(pattern=r"^@_user_[0-9]+$")


class _Message(BaseModel):
    message_id: str = Field(pattern=r"^om_[a-zA-Z0-9_]+$", max_length=128)
    parent_id: str | None = Field(default=None, pattern=r"^(?:om_[a-zA-Z0-9_]+)?$")
    chat_type: Literal["group"]
    chat_id: str
    message_type: Literal["text", "post"]
    mentions: list[_Mention] | None = Field(default=None, max_length=100)
    content: str = Field(max_length=32_768)


class _Sender(BaseModel):
    sender_type: Literal["user"]
    sender_id: _Identity


class _Event(BaseModel):
    message: _Message
    sender: _Sender


class _TextBody(BaseModel):
    text: str


class _PostElement(BaseModel):
    tag: str
    text: str | None = None
    image_key: str | None = None
    user_id: str | None = None


class _PostBody(BaseModel):
    content: list[list[_PostElement]]


class _ResourceBody(BaseModel):
    image_key: str | None = None
    file_key: str | None = None
    file_name: str | None = None


class _MessageBody(BaseModel):
    content: str


class _Parent(BaseModel):
    message_id: str
    msg_type: str
    chat_id: str
    body: _MessageBody


class _MessageResult(BaseModel):
    items: list[_Parent]


class _Command(BaseModel):
    product: IpcProduct
    batch_no: str = Field(min_length=1, max_length=64)
    operation: Literal["新建", "新增一页", "更新"]
    stage: IpcPhotoStage = "both"
    sheet_number: int | None = None


def _parse_command(text: str) -> _Command:
    parts = text.strip().split(maxsplit=2)
    if len(parts) != 3:
        raise AppException(422, _EXAMPLE)
    product, batch_no, action = parts
    update = _UPDATE.fullmatch(action)
    try:
        if update:
            return _Command.model_validate(
                dict(
                    product=product.upper(),
                    batch_no=batch_no,
                    operation="更新",
                    sheet_number=int(update[1]),
                )
            )
        operation, *stage_names = action.split()
        stage = _STAGES[stage_names[0]] if len(stage_names) == 1 else "both"
        if len(stage_names) > 1 or operation not in ("新建", "新增一页"):
            raise ValueError("unrecognized operation")
        return _Command.model_validate(
            dict(
                product=product.upper(),
                batch_no=batch_no,
                operation=operation,
                stage=stage,
            )
        )
    except (ValidationError, ValueError, KeyError) as exc:
        raise AppException(422, _EXAMPLE) from exc


@dataclass(frozen=True)
class _Attachment:
    kind: Literal["image", "file"]
    key: str
    name: str | None


@dataclass(frozen=True)
class _Submission:
    text: str
    mentioned_ids: set[str]
    image_keys: tuple[str, ...] = ()


def _submission_from_message(message: _Message) -> _Submission:
    mentioned = {
        mention.id.open_id for mention in message.mentions or [] if mention.id.open_id
    }
    if message.message_type == "text":
        text = _TextBody.model_validate_json(message.content).text
        return _Submission(_MENTION.sub("", text).strip(), mentioned)

    paragraphs = _PostBody.model_validate_json(message.content).content
    fragments = [
        "".join(node.text or "" for node in paragraph if node.tag == "text")
        for paragraph in paragraphs
    ]
    image_keys = []
    for paragraph in paragraphs:
        for node in paragraph:
            if node.tag == "img" and node.image_key:
                image_keys.append(node.image_key)
            if node.tag == "at" and node.user_id:
                mentioned.add(node.user_id)
    return _Submission(" ".join(fragments).strip(), mentioned, tuple(image_keys))


class IpcPhotoFeishuIntake:
    def __init__(self, app_id: str, app_secret: str, chat_id: str) -> None:
        self._auth = FeishuAuth(app_id, app_secret)
        self._client = FeishuClient(app_id, app_secret)
        self._chat_id = chat_id
        self._bot_id: str | None = None
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def route_message(self, payload: dict[str, Any]) -> bool:
        message = payload.get("message")
        if (
            not isinstance(message, dict)
            or message.get("chat_type") != "group"
            or message.get("chat_id") != self._chat_id
        ):
            return False
        self.enqueue(payload)
        return True

    def enqueue(self, payload: Any) -> None:
        try:
            event = _Event.model_validate(payload)
        except ValidationError:
            return
        message = event.message
        if message.chat_id != self._chat_id or message.message_id in self._tasks:
            return
        if len(self._tasks) >= 16:
            raise RuntimeError("IPC photo intake has reached its concurrent limit")
        task = asyncio.create_task(self._process(event))
        self._tasks[message.message_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(message.message_id, None))

    async def close(self) -> None:
        tasks = tuple(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _attachment(self, message_id: str) -> _Attachment:
        try:
            payload = await self._client.request(
                "GET", f"/im/v1/messages/{message_id}", retry=False, timeout=10
            )
            items = _MessageResult.model_validate(payload).items
            if len(items) != 1:
                raise AppException(422, "请直接回复一张照片或原图文件")
            parent = items[0]
            if parent.chat_id != self._chat_id or parent.message_id != message_id:
                raise AppException(422, "请回复本群里的照片或原图文件")
            if parent.msg_type == "post":
                post = _PostBody.model_validate_json(parent.body.content)
                image_keys = [
                    node.image_key
                    for paragraph in post.content
                    for node in paragraph
                    if node.tag == "img" and node.image_key
                ]
                if len(image_keys) == 1:
                    return _Attachment("image", image_keys[0], None)
            resource = _ResourceBody.model_validate_json(parent.body.content)
            if parent.msg_type == "image" and resource.image_key:
                return _Attachment("image", resource.image_key, None)
            if parent.msg_type == "file" and resource.file_key and resource.file_name:
                return _Attachment("file", resource.file_key, resource.file_name)
        except ValidationError as exc:
            raise AppException(422, "请直接回复一张照片或原图文件") from exc
        raise AppException(422, "请直接回复一张照片或原图文件")

    async def _save(
        self, token: str, event: _Event, command: _Command, image_keys: tuple[str, ...]
    ) -> tuple[int, int]:
        sender = event.sender.sender_id
        parent_id = event.message.parent_id
        if len(image_keys) > 1:
            raise AppException(422, "每次请提交一张照片")
        if not image_keys and not parent_id:
            raise AppException(422, "请先发照片，再回复这张照片并 @机器人")
        async with async_session_factory() as db:
            actor = await active_feishu_user_with_page_permission(
                db,
                union_id=sender.union_id,
                user_id=sender.user_id,
                page_key=_PAGE,
                permission="operate",
                required_section=command.product,
            )
            if actor is None:
                raise AppException(403, "该飞书账号没有此产品的台账操作权限")
            if actor.role != "admin" and command.product != "FL":
                grants = await PagePermissionService().effective_grants(db, user=actor)
                if not can_use_product_photo(grants, command.product, "operate"):
                    raise AppException(403, "该飞书账号没有此产品的发酵操作权限")
            actor_id = actor.id
        if image_keys:
            photo_message_id = event.message.message_id
            attachment = _Attachment("image", image_keys[0], None)
        else:
            assert parent_id is not None
            photo_message_id = parent_id
            attachment = await self._attachment(parent_id)
        content = await get_feishu_message_resource(
            tenant_access_token=token,
            message_id=photo_message_id,
            resource_key=attachment.key,
            resource_type=attachment.kind,
            max_bytes=MAX_ORIGINAL_BYTES,
        )
        original = await read_received_original(attachment.name, content)
        async with async_session_factory() as db:
            service = IpcPhotoService(db, allowed_products=frozenset({command.product}))
            if command.operation == "新建":
                await service.create_batch(
                    command.product,
                    command.batch_no,
                    command.stage,
                    original,
                    actor_id,
                    allow_same_original=True,
                )
                receipt = (1, 1)
            else:
                batch_id = await service.batch_id_by_number(
                    command.product, command.batch_no
                )
                photo = await service.add_photo(
                    batch_id,
                    sheet_number=command.sheet_number,
                    stage=command.stage,
                    original=original,
                    actor_id=actor_id,
                )
                receipt = (photo.sheet_number, photo.version)
            await db.commit()
        return receipt

    async def _process(self, event: _Event) -> None:
        try:
            message = event.message
            submission = _submission_from_message(message)
            text = submission.text
            words = text.split(maxsplit=1)
            if not words or words[0].upper() not in _PRODUCTS | {"质控"}:
                return
            token = await self._auth.get_token()
            if self._bot_id is None:
                self._bot_id = (
                    await get_feishu_bot_info(tenant_access_token=token)
                ).open_id
            if self._bot_id not in submission.mentioned_ids:
                return
            text = text.removeprefix("质控").strip()
            try:
                command = _parse_command(text)
                from app.shared import sync_control as control

                async with control.executing(
                    "production:ipc:ipc", control.EVENT
                ) as log:
                    if log is None:
                        return
                    async with asyncio.timeout(35):
                        sheet, version = await self._save(
                            token, event, command, submission.image_keys
                        )
                        log.rows = 1
                reply = (
                    f"已保存：{command.product} {command.batch_no.upper()} · "
                    f"第{sheet}页 · 第{version}版"
                )
            except AppException as exc:
                reply = exc.message
            except (httpx.HTTPError, RuntimeError, TimeoutError) as exc:
                logger.warning("质控飞书附件处理失败：%s", type(exc).__name__)
                reply = "暂时无法读取并保存照片，请重试或通过网页上传"
            result = await reply_feishu_message(
                tenant_access_token=token,
                message_id=message.message_id,
                msg_type="text",
                content=build_text_message_content(reply),
                uuid=str(uuid5(NAMESPACE_URL, f"production-ipc:{message.message_id}")),
            )
            if not result.ok:
                logger.warning("质控飞书回执发送失败，错误码：%s", result.code)
        except Exception as exc:
            logger.warning("质控飞书消息处理失败：%s", type(exc).__name__)
