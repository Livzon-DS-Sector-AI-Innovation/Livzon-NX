"""Bind mobile actions and outgoing messages to the selected Feishu application."""

import asyncio
import json
import logging
from datetime import UTC, datetime
from io import BytesIO
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid4

import httpx
from PIL import Image, ImageOps
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.core.exceptions import AppException, ForbiddenException
from app.modules.safety.feishu.event_client import on_event
from app.modules.safety.feishu.runtime_config import (
    require_safety_feishu_runtime_config,
)
from app.modules.safety.models import HazardCase, HazardDispatch
from app.platform.identity.public_api import (
    BoundEmployee,
    active_feishu_recipient,
    bound_employee_options,
    user_display_names,
)
from app.platform.integrations.feishu.auth import FeishuAuth
from app.platform.integrations.feishu.client import FeishuClient
from app.platform.integrations.feishu.im import (
    get_feishu_message_resource,
    send_feishu_message,
    upload_image_to_feishu,
)

from .applications import ReportingApp, resolve_app, sender_id
from .cards import MODULE, build_card, photos
from .repository import ReportingRepository
from .schemas import HazardFlowConfig, HazardState
from .workflow import Workflow

logger = logging.getLogger(__name__)
_jobs: set[asyncio.Task[None]] = set()


async def credentials(app: ReportingApp | None) -> ReportingApp:
    if app is not None:
        return app
    legacy = await require_safety_feishu_runtime_config()
    return ReportingApp(app_id=legacy.app_id, app_secret=legacy.app_secret)


def matches_app(flow: HazardFlowConfig, node: str, app: ReportingApp | None) -> bool:
    expected = sender_id(flow, node)
    if app is None:
        return not expected
    return bool(expected and app.app_id == expected and app.app_secret)


def _identity_value(value: object) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or value != value.strip():
        raise ForbiddenException("无法识别飞书身份")
    return value


async def _contact_ids(open_id: str, app: ReportingApp) -> tuple[str, str | None]:
    """Resolve both identifiers in the application that issued the card."""
    client = FeishuClient(app_id=app.app_id, app_secret=app.app_secret)
    try:
        payload = await client.request(
            "GET",
            f"/contact/v3/users/{quote(open_id, safe='')}",
            params={
                "user_id_type": "open_id",
                "department_id_type": "open_department_id",
            },
            retry=False,
        )
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise AppException(504, "查询飞书人员超时") from exc
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        raise AppException(502, "查询飞书人员失败") from exc
    user = payload.get("user")
    if not isinstance(user, dict) or user.get("open_id", open_id) != open_id:
        raise ForbiddenException("无法识别飞书身份")
    user_id = _identity_value(user.get("user_id"))
    if not user_id:
        raise ForbiddenException("无法识别飞书身份")
    return user_id, _identity_value(user.get("union_id"))


async def employee(
    db: AsyncSession, ids: object, app: ReportingApp | None = None
) -> BoundEmployee:
    if not isinstance(ids, dict):
        raise ForbiddenException("无法识别飞书身份")
    user_id = _identity_value(ids.get("user_id"))
    union_id = _identity_value(ids.get("union_id"))
    if not user_id:
        open_id = _identity_value(ids.get("open_id"))
        if not open_id or not open_id.startswith("ou_"):
            raise ForbiddenException("无法识别飞书身份")
        user_id, resolved_union = await _contact_ids(open_id, await credentials(app))
        if union_id and resolved_union != union_id:
            raise ForbiddenException("飞书身份不一致")
        union_id = resolved_union
    matches = await bound_employee_options(
        db, union_id=union_id, user_id=user_id, allow_missing_union=bool(union_id)
    )
    if len(matches) != 1:
        raise ForbiddenException("未匹配唯一在职员工")
    return matches[0]


def allowed(flow: HazardFlowConfig, uid: UUID) -> bool:
    return flow.mode == "正式" or flow.mode == "测试" and uid in flow.testers


async def start(
    repo: ReportingRepository, actor: BoundEmployee, source: str, flow: HazardFlowConfig
) -> None:
    if not allowed(flow, actor.id):
        return
    ids = {p for people in flow.assignments() for p in people}
    names = await user_display_names(repo.db, ids)
    names[actor.id] = actor.name
    state = HazardState(
        reporter=actor.id,
        reporter_department=actor.department,
        reporter_position=actor.position,
        names=names,
    )
    row = HazardCase(
        id=uuid4(),
        source=source,
        created_by=actor.id,
        version=flow.version,
        phase="草稿",
        mode=flow.mode,
        workshop="",
        state=state.model_dump(mode="json"),
    )
    w = Workflow(row, flow)
    w.assign("草稿", "start", [actor.id])
    w.save()
    if await repo.create_once(row):
        repo.db.add_all(w.outbox)


def normalize_photo(data: bytes) -> bytes:
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as im:
            if im.width * im.height > 24000000 or getattr(im, "is_animated", False):
                raise AppException(422, "请上传 2400 万像素以内的静态照片")
            im.thumbnail((2200, 2200))
            output = BytesIO()
            ImageOps.exif_transpose(im).convert("RGB").save(output, "JPEG", quality=88)
            return output.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise AppException(422, "仅支持有效 JPG、PNG 或 WebP 照片") from exc


async def reply(
    db: AsyncSession, uid: UUID, text: str, app: ReportingApp | None = None
) -> None:
    person = await active_feishu_recipient(db, uid)
    if not person or not person.feishu_user_id:
        return
    config = await credentials(app)
    result = await send_feishu_message(
        tenant_access_token=await FeishuAuth.get_tenant_access_token(
            config.app_id, config.app_secret
        ),
        receive_id=person.feishu_user_id,
        receive_id_type="user_id",
        msg_type="text",
        content=json.dumps({"text": text}, ensure_ascii=False),
    )
    if not result.ok:
        logger.warning("隐患台账办理回执未发送")


async def incoming(
    repo: ReportingRepository, message_id: str, app: ReportingApp | None
) -> HazardDispatch:
    # Check the original card before resolving any app-scoped user or image IDs.
    delivery = await repo.by_message(message_id)
    row = await repo.get(delivery.case_id)
    if not delivery.task or not matches_app(
        await repo.config(row.version), delivery.node, app
    ):
        raise ForbiddenException()
    return delivery


async def current(
    repo: ReportingRepository,
    d: HazardDispatch,
    actor: BoundEmployee,
    app: ReportingApp | None = None,
) -> Workflow:
    if actor.id != d.recipient:
        raise ForbiddenException()
    row = await repo.get(d.case_id, lock=True)
    live = await repo.config()
    if row.mode != live.mode or not allowed(live, actor.id):
        raise AppException(409, "当前模式下该卡片已暂停")
    flow = await repo.config(row.version)
    if not matches_app(flow, d.node, app):
        raise ForbiddenException()
    return Workflow(row, flow)


async def on_message(event: dict[str, Any], app: ReportingApp | None = None) -> None:
    msg = event.get("message") or {}
    sender = event.get("sender") or {}
    if (
        msg.get("chat_type") != "p2p"
        or sender.get("sender_type") != "user"
        or not msg.get("message_id")
    ):
        return
    kind = msg.get("message_type")
    if kind not in ("image", "text"):
        return
    data = json.loads(msg.get("content") or "{}")
    if kind == "text" and str(data.get("text", "")).strip() not in {
        "隐患上报",
        "隐患台账上报",
    }:
        return
    if kind == "image" and not (msg.get("parent_id") and data.get("image_key")):
        return
    async with async_session_factory() as db:
        repo = ReportingRepository(db)
        try:
            flow = await repo.config()
            if flow.mode == "停用":
                return
            if kind == "text" and not matches_app(flow, "start", app):
                return
            if kind == "image":
                d = await incoming(repo, msg["parent_id"], app)
            actor = await employee(db, sender.get("sender_id"), app)
            if not allowed(flow, actor.id):
                return
            if kind == "text":
                await start(repo, actor, msg["message_id"], flow)
                await db.commit()
                return
            if d.recipient != actor.id or d.node not in {
                "start",
                "03.06",
                "05.07",
                "05.11",
            }:
                return
        except AppException:
            return
        try:
            config = await credentials(app)
            image = await get_feishu_message_resource(
                tenant_access_token=await FeishuAuth.get_tenant_access_token(
                    config.app_id, config.app_secret
                ),
                message_id=msg["message_id"],
                resource_key=data["image_key"],
                resource_type="image",
                use_feishu_proxy=True,
                max_bytes=10 * 1024 * 1024,
            )
            clean = await asyncio.to_thread(normalize_photo, image)
            w = await current(repo, d, actor, app)
            w.check(d, actor.id)
            if not await repo.add_image(d, msg["message_id"], clean):
                return
            await db.commit()
            text = f"已收到照片 · {str(w.row.id)[:8]}，请回到原卡片提交。"
        except AppException as exc:
            text = (
                exc.message if exc.status_code < 500 else "读取图片失败，请重新发送。"
            )
            await db.rollback()
        except Exception:
            await db.rollback()
            text = "照片未保存，请重试。"
        await reply(db, actor.id, text, app)


async def handle(
    event: dict[str, Any], value: dict[str, Any], app: ReportingApp | None = None
) -> None:
    async with async_session_factory() as db:
        repo = ReportingRepository(db)
        try:
            mid = (event.get("context") or {}).get("open_message_id", "")
            if not mid:
                return
            d = await incoming(repo, mid, app)
            if str(d.id) != value.get("dispatch"):
                return
            live = await repo.config()
            actor = await employee(db, event.get("operator") or {}, app)
            if actor.id != d.recipient or not allowed(live, actor.id):
                return
        except AppException:
            return
        try:
            raw = event["action"].get("form_value") or {}
            workers: dict[UUID, str] = {}
            if d.node == "02.06":
                selected = raw.get("workers") or []
                if not isinstance(selected, list) or len(selected) > 50:
                    raise AppException(422, "请从通讯录选择 1 至 50 名人员")
                for item in selected:
                    oid = item.get("open_id") if isinstance(item, dict) else item
                    if not isinstance(oid, str) or not oid.startswith("ou_"):
                        raise AppException(422, "无法识别整改人员")
                    worker = await employee(db, {"open_id": oid}, app)
                    workers[worker.id] = worker.name
            w = await current(repo, d, actor, app)
            if value.get("action") == "progress" and actor.id in w.state.workers:
                text = (
                    f"{w.row.workshop} · {w.state.place}  "
                    f"第 {w.state.round_no} 轮 · {w.row.phase}"
                )
            elif value.get("action") == "submit":
                w.state.names.update(workers)
                w.state.names[actor.id] = actor.name
                if d.node == "start" and actor.id == w.state.reporter:
                    w.state.reporter_department = actor.department
                    w.state.reporter_position = actor.position
                try:
                    w.submit(
                        d,
                        actor.id,
                        {k: v for k, v in raw.items() if isinstance(v, str)},
                        await repo.images(d.id),
                        list(workers),
                    )
                except AppException as exc:
                    if exc.status_code >= 500:
                        raise
                    w = Workflow(w.row, w.flow)
                    w.reject(d, actor.id, exc.message)
                    text = exc.message
                else:
                    text = f"提交成功 · {str(w.row.id)[:8]} · {w.row.phase}"
                db.add_all(w.outbox)
                await db.commit()
            else:
                return
        except AppException as exc:
            text = exc.message if exc.status_code < 500 else "办理失败，请重试。"
            await db.rollback()
        except Exception:
            await db.rollback()
            text = "暂时无法确认办理结果，请先查看进度。"
        await reply(db, actor.id, text, app)


async def safe_handle(
    event: dict[str, Any], value: dict[str, Any], app: ReportingApp | None = None
) -> None:
    try:
        await handle(event, value, app)
    except Exception:
        logger.warning("隐患台账飞书回执处理失败")


def parse_action(action: dict[str, Any]) -> dict[str, Any] | None:
    value = action.get("value")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = None
    if isinstance(value, dict) and value.get("module") == MODULE:
        return value
    name = str(action.get("name") or "")
    if name.startswith("hazard_submit_"):
        try:
            dispatch = UUID(name.removeprefix("hazard_submit_"))
        except ValueError:
            return None
        return {"module": MODULE, "action": "submit", "dispatch": str(dispatch)}
    return None


async def on_card(
    event: dict[str, Any], app: ReportingApp | None = None
) -> dict[str, Any] | None:
    value = parse_action(event.get("action") or {})
    if not value:
        return None
    task = asyncio.create_task(safe_handle(event, value, app))
    _jobs.add(task)
    task.add_done_callback(_jobs.discard)
    return {"toast": {"type": "info", "content": "正在处理，请查看应用回执"}}


# The shared safety connection supplies only the event, never an app override.
on_event("im.message.receive_v1")(on_message)
on_event("card.action.trigger")(on_card)


def png_attachment(data: bytes) -> bytes:
    # The platform uploader uses image/png. Keep the evidence stored as JPEG.
    with Image.open(BytesIO(data), formats=["JPEG"]) as image:
        output = BytesIO()
        image.save(output, "PNG", compress_level=3)
        return output.getvalue()


async def send(repo: ReportingRepository, w: Workflow, d: HazardDispatch) -> str:
    person = await active_feishu_recipient(repo.db, d.recipient)
    if not person or not person.feishu_user_id:
        raise AppException(422, "收件人已停用或未绑定飞书")
    app = await resolve_app(repo, w.flow, d.node)
    if not matches_app(w.flow, d.node, app):
        raise AppException(422, "该节点的飞书应用不可用")
    config = await credentials(app)
    images = {}
    for group in photos(w, d).values():
        for uid in group:
            data = await repo.photo(w.row.id, uid)
            key = await upload_image_to_feishu(
                await asyncio.to_thread(png_attachment, data),
                app_id=config.app_id,
                app_secret=config.app_secret,
                file_name="hazard.png",
                use_feishu_proxy=True,
            )
            if not key:
                raise AppException(502, "照片上传失败")
            images[uid] = key
    result = await send_feishu_message(
        tenant_access_token=await FeishuAuth.get_tenant_access_token(
            config.app_id, config.app_secret
        ),
        receive_id=person.feishu_user_id,
        receive_id_type="user_id",
        msg_type="interactive",
        content=json.dumps(build_card(w, d, images), ensure_ascii=False),
        uuid=str(d.id),
    )
    if not result.ok or not result.message_id:
        raise AppException(502, "飞书未确认发送，请检查应用权限和可见范围")
    return result.message_id


async def deliver_one(db: AsyncSession) -> bool:
    repo = ReportingRepository(db)
    live = await repo.config()
    if live.mode == "停用":
        return False
    row = await repo.next_case(live.mode)
    if row is None:
        return False
    dispatch = await repo.next_delivery(row.id)
    if dispatch is None:
        return False
    w = Workflow(row, await repo.config(row.version))
    if dispatch.task and dispatch.task != w.state.task:
        dispatch.status = "已失效"
    else:
        try:
            if not allowed(live, dispatch.recipient) or not allowed(
                w.flow, dispatch.recipient
            ):
                raise AppException(403, "不在当前测试名单")
            async with asyncio.timeout(60):
                mid = await send(repo, w, dispatch)
        except AppException as exc:
            dispatch.status = "失败"
            dispatch.error = (
                exc.message if exc.status_code in (403, 422, 502) else "飞书发送失败"
            )
        except Exception:
            dispatch.status = "失败"
            dispatch.error = "飞书连接或发送失败，请检查该单的发送应用后重试"
        else:
            dispatch.message_id = mid
            dispatch.status = "已发送"
            dispatch.sent_at = datetime.now(UTC)
            w.delivered(dispatch)
            db.add_all(w.outbox)
    await db.commit()
    return True


async def deliver_pending() -> None:
    while True:
        try:
            async with async_session_factory() as db:
                busy = await deliver_one(db)
            if not busy:
                await asyncio.sleep(3)
        except Exception:
            logger.warning("隐患台账通知队列暂不可用")
            await asyncio.sleep(15)
