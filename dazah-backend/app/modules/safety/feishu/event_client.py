"""安全模块专属飞书事件订阅客户端（WebSocket 长连接模式）。

使用安全模块独立的飞书应用凭证，与全局飞书事件订阅完全隔离。
基于原生 WebSocket + protobuf 协议，参照设备模块成熟实现。
"""

import asyncio
import json
import logging
import os
import ssl
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

import websockets

from app.core import feishu_worker
from app.modules.safety.feishu.runtime_config import (
    SafetyFeishuConfigError,
    require_safety_feishu_runtime_config,
)
from app.platform.integrations.feishu.auth import open_feishu_client
from app.platform.integrations.feishu.sdk import load_feishu_sdk

logger = logging.getLogger(__name__)

# 事件类型 → 处理器列表
EventHandler = Callable[[dict[str, Any]], Awaitable[Any]]
_handlers: dict[str, list[EventHandler]] = {}
_stop: asyncio.Event | None = None
_ws_task: asyncio.Task[Any] | None = None
_reporting_task: asyncio.Task[None] | None = None

# 长连接重试上限
_MAX_RECONNECT_ATTEMPTS = 3

# 飞书 endpoint
FEISHU_DOMAIN = "https://open.feishu.cn"
WS_ENDPOINT_URL = f"{FEISHU_DOMAIN}/callback/ws/endpoint"

# protobuf PING 间隔（秒），由服务端下发 ClientConfig.PingInterval 覆盖
_ping_interval: int = 120


def _feishu_proxy() -> str | None:
    """容器访问飞书时走 FEISHU_HTTPS_PROXY；未配置则直连。"""
    proxy = os.getenv("FEISHU_HTTPS_PROXY", "").strip()
    return proxy or None


def on_event(event_type: str) -> Callable[[EventHandler], EventHandler]:
    """装饰器：注册安全模块事件处理器。"""

    def decorator(func: EventHandler) -> EventHandler:
        _handlers.setdefault(event_type, []).append(func)
        logger.info("注册安全飞书事件: type=%s handler=%s", event_type, func.__name__)
        return func

    return decorator


async def _dispatch(event_type: str, event_data: dict[str, Any]) -> Any:
    """分发事件给所有注册的处理器，返回第一个非 None 的返回值。

    card.action.trigger 场景下各处理器按 value.module 认领事件、其余返回
    None；若采用最后一个处理器的返回值，后注册处理器返回的 None 会覆盖
    前面已认领处理器的卡片响应（表现为按钮点击后卡片不更新），故保留
    首个非 None 结果。
    """
    handlers = _handlers.get(event_type, [])
    if handlers:
        logger.info("分发安全飞书事件: type=%s", event_type)
        result: Any = None
        for handler in handlers:
            try:
                handler_result = await handler(event_data)
            except Exception:
                logger.exception("事件处理器异常: %s", handler.__name__)
                continue
            if result is None and handler_result is not None:
                result = handler_result
        return result
    logger.warning(
        (
            "安全飞书未注册的 event_type=%s (data_keys=%s)，请检查是否已添加 "
            "@on_event 处理器"
        ),
        event_type,
        list(event_data.keys())[:10],
    )
    return None


async def _get_ws_url_and_config() -> tuple[str | None, int]:
    """获取 WebSocket URL 并解析 service_id + PingInterval。

    返回 (url, service_id)。
    """
    try:
        config = await require_safety_feishu_runtime_config()
    except SafetyFeishuConfigError as exc:
        logger.error("安全模块飞书配置不可用，无法获取 WebSocket URL: %s", exc)
        return None, 0

    async with open_feishu_client(timeout=15) as client:
        resp = await client.post(
            WS_ENDPOINT_URL,
            json={"AppID": config.app_id, "AppSecret": config.app_secret},
        )
        if resp.status_code == 200:
            data = resp.json()
            if data.get("code") == 0:
                url = data.get("data", {}).get("URL", "")
                # 从 URL 参数中提取 service_id
                q = parse_qs(urlparse(url).query)
                service_id_str = q.get("service_id", ["0"])[0]
                service_id = int(service_id_str) if service_id_str else 0
                # 读取服务端下发的 ping 间隔配置
                global _ping_interval
                client_config = data.get("data", {}).get("ClientConfig", {})
                if isinstance(client_config, dict):
                    interval = client_config.get("PingInterval", 0)
                    if interval > 0:
                        _ping_interval = interval
                logger.info(
                    "安全飞书 WS URL 获取成功, service_id=%s, ping_interval=%s",
                    service_id,
                    _ping_interval,
                )
                return url, service_id
            logger.error(
                "安全飞书获取 WS URL 失败: code=%s msg=%s",
                data.get("code"),
                data.get("msg"),
            )
        else:
            logger.error("安全飞书获取 WS URL HTTP 错误: %s", resp.status_code)
    return None, 0


# ── protobuf 帧构建 ──


def _build_ping_frame(service_id: int) -> bytes:
    """构建 protobuf PING 帧（携带 service_id，飞书据此路由事件）。"""
    from lark_oapi.ws.const import HEADER_TYPE  # type: ignore[import-untyped]
    from lark_oapi.ws.enum import FrameType, MessageType  # type: ignore[import-untyped]
    from lark_oapi.ws.pb.pbbp2_pb2 import Frame  # type: ignore[import-untyped]

    frame = Frame()
    header = frame.headers.add()
    header.key = HEADER_TYPE
    header.value = MessageType.PING.value
    frame.service = service_id
    frame.method = FrameType.CONTROL.value
    frame.SeqID = 0
    frame.LogID = 0
    return bytes(frame.SerializeToString())


def _build_ack_frame(frame: Any, biz_rt: int) -> bytes:
    """构建 DATA 帧的 ACK 回复（飞书协议要求收到事件后必须回复 ACK）。

    注意：不覆盖 frame.payload —— 调用方（如 card.action.trigger 处理）可能
    已经将卡片更新内容写入 payload，覆盖会导致按钮状态无法变更。
    """
    from lark_oapi.ws.const import HEADER_BIZ_RT

    header = frame.headers.add()
    header.key = HEADER_BIZ_RT
    header.value = str(biz_rt)

    return bytes(frame.SerializeToString())


async def _ping_loop(ws: Any, service_id: int) -> None:
    """定期发送 protobuf PING 帧保持连接和事件路由。"""
    stop_event = _stop
    if stop_event is None:
        return
    while not stop_event.is_set():
        try:
            ping_data = _build_ping_frame(service_id)
            await ws.send(ping_data)
            logger.debug("安全飞书 PING 已发送 (service_id=%s)", service_id)
        except Exception as e:
            logger.warning("安全飞书 PING 失败: %s", e)
            return
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=_ping_interval)
            return
        except TimeoutError:
            pass


# ── 消息处理 ──


# 帧活动计数器（用于诊断连接是否存活）
_frame_count: dict[str, int] = {
    "received": 0,
    "control": 0,
    "data": 0,
    "event": 0,
    "error": 0,
}


def _get_frame_stats() -> dict[str, int]:
    """返回帧活动统计。"""
    return dict(_frame_count)


async def _handle_binary_message(ws: Any, message: bytes) -> None:
    """处理 protobuf 帧（区分 CONTROL 和 DATA）。"""
    _frame_count["received"] += 1
    try:
        from lark_oapi.ws.client import _get_by_key  # type: ignore[import-untyped]
        from lark_oapi.ws.const import HEADER_TYPE
        from lark_oapi.ws.enum import FrameType, MessageType
        from lark_oapi.ws.pb.pbbp2_pb2 import Frame

        frame = Frame()
        frame.ParseFromString(message)

        ft = FrameType(frame.method)

        if ft == FrameType.CONTROL:
            _frame_count["control"] += 1
            try:
                type_val = _get_by_key(frame.headers, HEADER_TYPE)
                msg_type = MessageType(type_val)
                if msg_type == MessageType.PONG:
                    logger.info(
                        "安全飞书 ← PONG (连接存活, 共收到 %d 帧)",
                        _frame_count["received"],
                    )
                else:
                    logger.info(
                        "安全飞书 CONTROL 帧: %s (共 %d 帧)",
                        msg_type,
                        _frame_count["received"],
                    )
            except Exception:
                logger.info(
                    "安全飞书 CONTROL 帧(无 type header, 共 %d 帧)",
                    _frame_count["received"],
                )
            return

        if ft == FrameType.DATA:
            _frame_count["data"] += 1
            start_ms = int(round(time.time() * 1000))
            type_val = _get_by_key(frame.headers, HEADER_TYPE)
            msg_type = MessageType(type_val)

            if msg_type == MessageType.EVENT:
                _frame_count["event"] += 1
                event = json.loads(frame.payload.decode("utf-8"))
                # ── card.action.trigger 必须同步返回卡片更新 ──
                event_type = event.get("header", {}).get("event_type", "")
                logger.info("安全飞书收到事件: %s", event_type)
                if event_type == "card.action.trigger":
                    try:
                        card_resp = await asyncio.wait_for(
                            _dispatch_event(event),
                            timeout=2.9,
                        )
                    except TimeoutError:
                        logger.warning("卡片操作超时，返回通用 ACK")
                        card_resp = None
                    # ── 构建飞书 WS 协议要求的 Response 信封 ──
                    # lark_oapi 格式：{"code": 200, "data":
                    # "<base64 编码的卡片更新 JSON>"}
                    # 卡片内容必须 base64 编码后放在 data 字段，不能直接作为 payload
                    if card_resp and isinstance(card_resp, dict):
                        import base64 as _b64

                        card_json = json.dumps(card_resp, ensure_ascii=False)
                        resp = {
                            "code": 200,
                            "data": _b64.b64encode(card_json.encode("utf-8")).decode(
                                "ascii"
                            ),
                        }
                    else:
                        resp = {"code": 200}
                else:
                    # 异步分发事件，不阻塞 ACK（飞书要求 3 秒内回复）
                    # Bitable 同步等耗时业务在后台执行
                    asyncio.create_task(_dispatch_event(event))
                    resp = {"code": 200}
                frame.payload = json.dumps(resp, ensure_ascii=False).encode("utf-8")
            else:
                logger.info(
                    "安全飞书 DATA 帧: type=%s (共 %d 帧)",
                    msg_type,
                    _frame_count["received"],
                )

            # 发送 ACK（飞书要求 3 秒内回复，现在立即发送）
            end_ms = int(round(time.time() * 1000))
            ack_data = _build_ack_frame(frame, end_ms - start_ms)
            await ws.send(ack_data)

    except Exception as e:
        _frame_count["error"] += 1
        logger.warning("安全飞书帧处理失败 (%d bytes): %s", len(message), e)


async def start_ws() -> None:
    """启动安全模块飞书 WebSocket 连接。

    3 次连接失败后自动退出。可通过 POST /api/v1/safety/feishu/ws/restart 手动恢复。
    """
    from app.modules.safety.reporting.listener import run_reporting

    global _stop, _ws_task, _reporting_task
    _stop = asyncio.Event()
    _ws_task = asyncio.current_task()
    # The reporting bot must work even when the shared safety app is disabled.
    if _reporting_task is None or _reporting_task.done():
        _reporting_task = asyncio.create_task(run_reporting())

    try:
        config = await require_safety_feishu_runtime_config()
    except SafetyFeishuConfigError as exc:
        logger.warning("安全模块飞书配置不可用，跳过事件订阅: %s", exc)
        return

    logger.info(
        "启动安全模块飞书事件订阅 (app_id=%s, 最大重试=%d)",
        config.app_id,
        _MAX_RECONNECT_ATTEMPTS,
    )

    attempt = 0
    while not _stop.is_set() and attempt < _MAX_RECONNECT_ATTEMPTS:
        try:
            # 1. 获取 WebSocket URL + service_id
            ws_url, service_id = await _get_ws_url_and_config()
            if not ws_url:
                attempt += 1
                logger.error(
                    "安全飞书无法获取 WebSocket URL，%d/%d 次重试",
                    attempt,
                    _MAX_RECONNECT_ATTEMPTS,
                )
                await asyncio.sleep(10)
                continue

            # 2. 连接 WebSocket（禁用库自带 ping，使用 protobuf PING）
            ssl_context = ssl.create_default_context()
            await load_feishu_sdk()
            async with websockets.connect(
                ws_url,
                ssl=ssl_context,
                proxy=_feishu_proxy(),
                max_size=2**23,
                ping_interval=None,  # 禁用 WS 级 ping，使用 protobuf PING
                ping_timeout=None,
                close_timeout=5,
            ) as ws:
                logger.info("安全飞书 WebSocket 已连接 (service_id=%s)", service_id)
                attempt = 0  # 连接成功，重置失败计数

                # 3. 订阅 Bitable 文档事件（持久订阅，每次启动重试无害）
                from app.modules.safety.feishu.bitable_handler import (
                    ensure_bitable_subscribed,
                )

                await ensure_bitable_subscribed()

                # 3.1 注册 8 大作业票卡片回调（导入即完成 @on_event 注册）
                # 3.3 注册安全承诺填报卡片回调（module=commitment）
                import app.modules.environment.inspection_investigation as _insp_handler  # noqa: F401
                import app.modules.environment.monitoring_investigation as _env_handler  # noqa: F401
                import app.modules.safety.feishu.commitment_chat_handler as _cm_handler  # noqa: F401

                logger.info(
                    "监测调查卡片回调已加载: %s",
                    _env_handler.handle_monitoring_investigation.__name__,
                )
                logger.info(
                    "巡查调查卡片回调已加载: %s",
                    _insp_handler.handle_inspection_investigation.__name__,
                )

                # 3.2 注册 8 大作业票聊天消息处理（发起意图 + 表单/操作回调）

                # 4. 启动 protobuf PING 心跳循环
                ping_task = asyncio.create_task(_ping_loop(ws, service_id))

                try:
                    # 5. 接收消息循环
                    while not _stop.is_set():
                        try:
                            message = await asyncio.wait_for(ws.recv(), timeout=180)
                        except TimeoutError:
                            logger.debug("安全飞书 WS recv 超时(180s)，继续等待...")
                            continue

                        if isinstance(message, bytes):
                            await _handle_binary_message(ws, message)
                        else:
                            # 文本消息（ping/pong JSON 等，极少见）
                            try:
                                event = json.loads(message)
                                msg_type = event.get("type", "")
                                if msg_type == "ping":
                                    logger.info("安全飞书收到文本 ping，回复 pong")
                                    await ws.send(json.dumps({"type": "pong"}))
                                else:
                                    logger.info(
                                        "安全飞书收到文本事件: type=%s",
                                        msg_type
                                        or event.get("header", {}).get(
                                            "event_type", "?"
                                        ),
                                    )
                                    await _dispatch_event(event)
                            except json.JSONDecodeError:
                                logger.debug(
                                    "安全飞书收到非 JSON 文本消息: %s",
                                    str(message)[:100],
                                )
                finally:
                    ping_task.cancel()
                    await asyncio.gather(ping_task, return_exceptions=True)

        except asyncio.CancelledError:
            break
        except websockets.exceptions.ConnectionClosed as e:
            attempt += 1
            logger.warning(
                "安全飞书 WebSocket 连接关闭: %s，%d/%d 次重试",
                e,
                attempt,
                _MAX_RECONNECT_ATTEMPTS,
            )
        except Exception:
            attempt += 1
            logger.exception(
                "安全飞书 WebSocket 异常，%d/%d 次重试",
                attempt,
                _MAX_RECONNECT_ATTEMPTS,
            )

        if attempt < _MAX_RECONNECT_ATTEMPTS:
            try:
                await asyncio.wait_for(_stop.wait(), timeout=10)
            except TimeoutError:
                pass

    if attempt >= _MAX_RECONNECT_ATTEMPTS:
        logger.error(
            "安全飞书 WebSocket 重试次数已达上限 (%d/%d)，已停止。"
            "可通过 POST /api/v1/safety/feishu/ws/restart 手动恢复",
            attempt,
            _MAX_RECONNECT_ATTEMPTS,
        )
    else:
        logger.info("安全飞书 WebSocket 客户端已停止")


async def _dispatch_event(event: dict[str, Any]) -> Any:
    """解析并分发单个事件，返回处理器的返回值（用于 card 响应）。"""
    # v2 格式: {"schema": "2.0", "header": {"event_type": "..."}, "event": {...}}
    header = event.get("header", {})
    event_type = header.get("event_type", "")

    if not event_type:
        # v1 格式: {"type": "event", "event": {"type": "...", ...}}
        inner = event.get("event", {})
        event_type = inner.get("type", event.get("type", ""))

    if event_type:
        event_data = event.get("event", event)
        return await _dispatch(event_type, event_data)
    else:
        logger.debug(
            "安全飞书无法确定事件类型: %s", json.dumps(event, ensure_ascii=False)[:200]
        )
        return None


async def stop_ws() -> None:
    """停止安全模块飞书 WebSocket 连接。"""
    global _stop, _reporting_task
    if _stop:
        _stop.set()
    if _reporting_task:
        _reporting_task.cancel()
        await asyncio.gather(_reporting_task, return_exceptions=True)
        _reporting_task = None


async def restart_ws() -> dict[str, Any]:
    """手动恢复 WS 连接（重试次数耗尽后调用）。"""
    if feishu_worker.worker is not None:
        result = await feishu_worker.worker.call("safety.restart")
        return result
    global _stop, _ws_task

    if _stop:
        _stop.set()
    if _ws_task and not _ws_task.done():
        _ws_task.cancel()
        try:
            await _ws_task
        except asyncio.CancelledError:
            pass

    _ws_task = asyncio.create_task(start_ws())
    logger.info("安全飞书 WebSocket 已通过 restart_ws() 手动恢复")

    return {
        "status": "ok",
        "message": "安全飞书 WebSocket 连接已重新启动",
        "registered_events": list(_handlers.keys()),
    }


async def get_ws_status() -> dict[str, Any]:
    """查询当前 WS 连接状态。"""
    if feishu_worker.worker is not None:
        result = await feishu_worker.worker.call("safety.status")
        return result
    task_alive = _ws_task is not None and not _ws_task.done()
    return {
        "connected": task_alive,
        "registered_events": list(_handlers.keys()),
        "max_reconnect_attempts": _MAX_RECONNECT_ATTEMPTS,
        "frame_stats": _get_frame_stats(),
    }
