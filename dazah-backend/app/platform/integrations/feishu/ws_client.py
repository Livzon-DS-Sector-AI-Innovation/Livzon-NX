"""飞书 WebSocket 长连接客户端。

两种实现并存：
- start_ws_client/stop_ws_client：lark-oapi SDK 的 ws.Client（平台事件订阅）。
- FeishuWsClient：原生 WebSocket + protobuf 实现，支持 card.action.trigger
  卡片按钮回调（2.9 秒同步回包）。以类实例为单元管理连接状态，支持一个
  进程内同时维持多个飞书应用的独立长连接（如平台应用 + 人事模块应用）。
"""

import asyncio
import base64
import json
import logging
import os
import ssl
import threading
import time
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import websockets

from app.platform.integrations.feishu.auth import open_feishu_client
from app.platform.integrations.feishu.sdk import load_feishu_sdk

logger = logging.getLogger(__name__)

FEISHU_DOMAIN = "https://open.feishu.cn"
WS_ENDPOINT_URL = f"{FEISHU_DOMAIN}/callback/ws/endpoint"

CardActionHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]
OtherEventDispatcher = Callable[[str, dict[str, Any]], Coroutine[Any, Any, None]]

_ws_threads: dict[str, threading.Thread] = {}
_stop_flags: dict[str, threading.Event] = {}


def start_ws_client(
    app_id: str | None = None,
    app_secret: str | None = None,
    event_handler: Any = None,
    name: str = "feishu-ws",
) -> None:
    """启动飞书 WebSocket 长连接（非阻塞，在后台线程运行）。

    Args:
        app_id: 所属模块显式提供的飞书应用 ID
        app_secret: 所属模块显式提供的飞书应用密钥
        event_handler: 事件处理器，默认使用全局 build_event_handler()
        name: 线程名称，用于区分多个 WS 实例
    """
    resolved_app_id = app_id
    resolved_app_secret = app_secret

    if not resolved_app_id or not resolved_app_secret:
        logger.warning(
            "[%s] 飞书 APP_ID/APP_SECRET 未配置，跳过长连接启动",
            name,
        )
        return

    stop_flag = threading.Event()
    _stop_flags[name] = stop_flag

    thread = threading.Thread(
        target=_run_ws_in_thread,
        args=(resolved_app_id, resolved_app_secret, event_handler, name, stop_flag),
        name=name,
        daemon=True,
    )
    _ws_threads[name] = thread
    thread.start()
    logger.info("[%s] 飞书 WebSocket 长连接线程已启动", name)


def stop_ws_client(name: str | None = None) -> None:
    """停止飞书 WebSocket 长连接。

    Args:
        name: 指定实例名称。为 None 时停止所有实例。
    """
    if name:
        flag = _stop_flags.pop(name, None)
        if flag:
            flag.set()
        _ws_threads.pop(name, None)
        logger.info("[%s] 飞书 WebSocket 长连接已请求停止", name)
    else:
        for n, flag in _stop_flags.items():
            flag.set()
            logger.info("[%s] 飞书 WebSocket 长连接已请求停止", n)
        _stop_flags.clear()
        _ws_threads.clear()


def _run_ws_in_thread(
    app_id: str,
    app_secret: str,
    event_handler: Any,
    name: str,
    stop_flag: threading.Event,
) -> None:
    """在独立线程中创建 event loop 并运行 WS client。"""
    import lark_oapi as lark  # type: ignore[import-untyped]
    import lark_oapi.ws as lark_ws  # type: ignore[import-untyped]

    if event_handler is None:
        from app.platform.integrations.feishu.event_handler import (
            build_event_handler,
        )

        event_handler = build_event_handler()

    # SDK 使用模块级 loop 变量，需替换为本线程的 loop
    thread_loop = asyncio.new_event_loop()
    asyncio.set_event_loop(thread_loop)
    lark_ws.client.loop = thread_loop

    ws = lark_ws.Client(
        app_id=app_id,
        app_secret=app_secret,
        event_handler=event_handler,
        log_level=lark.LogLevel.INFO,
        auto_reconnect=True,
    )

    try:
        logger.info("[%s] 飞书 WebSocket 客户端正在连接...", name)
        ws.start()
    except Exception:
        logger.exception("[%s] 飞书 WebSocket 客户端异常退出", name)
    finally:
        thread_loop.close()


class FeishuWsClient:
    """单个飞书应用的 WebSocket 长连接（card.action.trigger 同步回调）。"""

    def __init__(
        self,
        name: str = "feishu-ws",
        card_action_handler: CardActionHandler | None = None,
        other_event_dispatcher: OtherEventDispatcher | None = None,
        keep_reconnecting: bool = False,
        acknowledge_after_dispatch: bool = False,
        use_feishu_proxy: bool = False,
    ) -> None:
        self.name = name
        self._card_action_handler = card_action_handler
        self._other_event_dispatcher = (
            other_event_dispatcher or _default_other_event_dispatcher
        )
        self._stop: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None
        self._connected = False
        self._keep_reconnecting = keep_reconnecting
        self._acknowledge_after_dispatch = acknowledge_after_dispatch
        self._use_feishu_proxy = use_feishu_proxy
        self.last_error: str | None = None
        self._ping_interval: int = 90

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def connected(self) -> bool:
        return self._connected

    def start(self, app_id: str, app_secret: str) -> None:
        """启动长连接（非阻塞，在当前 event loop 中运行）。"""
        if not app_id or not app_secret:
            logger.warning("[%s] 飞书 APP_ID/APP_SECRET 未配置，跳过", self.name)
            return
        self._stop = asyncio.Event()
        self.last_error = None
        self._task = asyncio.create_task(self._run_ws(app_id, app_secret))
        logger.info("[%s] 飞书 WebSocket 长连接已启动", self.name)

    def stop(self) -> None:
        if self._stop:
            self._stop.set()
        logger.info("[%s] 飞书 WebSocket 长连接已请求停止", self.name)

    async def aclose(self) -> None:
        """Stop the receive loop promptly and wait for connection cleanup."""
        self.stop()
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _get_ws_url(self, app_id: str, app_secret: str) -> tuple[str | None, int]:
        """获取 WebSocket URL + service_id。"""
        open_client = (
            open_feishu_client if self._use_feishu_proxy else httpx.AsyncClient
        )
        async with open_client(timeout=15) as client:
            resp = await client.post(
                WS_ENDPOINT_URL,
                json={"AppID": app_id, "AppSecret": app_secret},
            )
        if resp.status_code != 200:
            return None, 0
        body = resp.json()
        if not isinstance(body, dict) or body.get("code") != 0:
            code = body.get("code") if isinstance(body, dict) else None
            logger.warning(
                "[%s] 飞书 WS 端点请求失败，code=%s",
                self.name,
                code if type(code) is int else None,
            )
            return None, 0
        data = body.get("data")
        if not isinstance(data, dict) or not isinstance(url := data.get("URL"), str):
            return None, 0
        location = urlparse(url)
        if location.scheme != "wss" or not location.hostname:
            return None, 0
        service_id = int(parse_qs(location.query).get("service_id", ["0"])[0])
        client_config = data.get("ClientConfig")
        if isinstance(client_config, dict):
            interval = client_config.get("PingInterval")
            if type(interval) is int and interval > 0:
                self._ping_interval = interval
        return url, service_id

    def _build_ping_frame(self, service_id: int) -> bytes:
        from lark_oapi.ws.const import HEADER_TYPE  # type: ignore[import-untyped]
        from lark_oapi.ws.enum import (  # type: ignore[import-untyped]
            FrameType,
            MessageType,
        )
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

    def _build_ack_frame(self, frame: Any, biz_rt: int) -> bytes:
        from lark_oapi.ws.const import HEADER_BIZ_RT

        header = frame.headers.add()
        header.key = HEADER_BIZ_RT
        header.value = str(biz_rt)
        return bytes(frame.SerializeToString())

    async def _ping_loop(self, ws: Any, service_id: int) -> None:
        while self._stop is not None and not self._stop.is_set():
            try:
                await ws.send(self._build_ping_frame(service_id))
            except Exception:
                return
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._ping_interval)
                return
            except TimeoutError:
                pass

    async def _handle_frame(self, ws: Any, message: bytes) -> None:
        """处理 protobuf 帧。"""
        try:
            from lark_oapi.ws.client import _get_by_key  # type: ignore[import-untyped]
            from lark_oapi.ws.const import HEADER_TYPE
            from lark_oapi.ws.enum import FrameType, MessageType
            from lark_oapi.ws.pb.pbbp2_pb2 import Frame

            frame = Frame()
            frame.ParseFromString(message)

            ft = FrameType(frame.method)
            if ft == FrameType.CONTROL:
                return

            if ft == FrameType.DATA:
                start_ms = int(round(time.time() * 1000))
                type_val = _get_by_key(frame.headers, HEADER_TYPE)
                msg_type = MessageType(type_val)

                if msg_type == MessageType.EVENT:
                    event = json.loads(frame.payload.decode("utf-8"))
                    event_type = event.get("header", {}).get("event_type", "")
                    logger.info("[%s] 飞书收到事件: type=%s", self.name, event_type)

                    resp: dict[str, Any] = {"code": 200}

                    if event_type == "card.action.trigger":
                        # 同步等待处理结果（2.9 秒超时）
                        try:
                            result = None
                            if self._card_action_handler:
                                result = await asyncio.wait_for(
                                    self._card_action_handler(event),
                                    timeout=2.9,
                                )
                        except TimeoutError:
                            logger.warning("[%s] 卡片操作超时", self.name)
                            result = None

                        if result and isinstance(result, dict):
                            card_json = json.dumps(result, ensure_ascii=False)
                            resp = {
                                "code": 200,
                                "data": base64.b64encode(
                                    card_json.encode("utf-8")
                                ).decode("ascii"),
                            }
                    elif self._acknowledge_after_dispatch:
                        # Allow a durable receipt to commit inside Feishu's ACK window.
                        try:
                            async with asyncio.timeout(2.5):
                                await self._other_event_dispatcher(event_type, event)
                        except Exception as exc:
                            logger.warning(
                                "[%s] 飞书事件未受理：%s", self.name, type(exc).__name__
                            )
                            resp = {"code": 500}
                    else:
                        asyncio.create_task(
                            self._other_event_dispatcher(event_type, event)
                        )

                    frame.payload = json.dumps(resp, ensure_ascii=False).encode("utf-8")

                end_ms = int(round(time.time() * 1000))
                ack = self._build_ack_frame(frame, end_ms - start_ms)
                await ws.send(ack)
        except Exception:
            logger.exception("[%s] 飞书帧处理失败", self.name)

    async def _run_ws(self, app_id: str, app_secret: str) -> None:
        """Connect and back off after consecutive handshake failures."""
        attempt = 0
        while self._stop is not None and not self._stop.is_set():
            backoff = 5
            try:
                ws_url, service_id = await self._get_ws_url(app_id, app_secret)
                if not ws_url:
                    attempt += 1
                    backoff = 10
                    self.last_error = "飞书 WS 端点不可用"
                    logger.warning(
                        "[%s] 飞书 WS URL 获取失败 (%d/3)", self.name, attempt
                    )
                else:
                    await load_feishu_sdk()
                    proxy = (
                        os.getenv("FEISHU_HTTPS_PROXY", "").strip()
                        if self._use_feishu_proxy
                        else ""
                    )
                    async with websockets.connect(
                        ws_url,
                        ssl=ssl.create_default_context(),
                        # Preserve websockets' default proxy discovery otherwise.
                        proxy=proxy or True,
                        max_size=2**23,
                        ping_interval=None,
                        ping_timeout=None,
                        close_timeout=5,
                    ) as ws:
                        self._connected = True
                        self.last_error = None
                        attempt = 0
                        try:
                            await self._receive(ws, service_id)
                        finally:
                            self._connected = False
            except asyncio.CancelledError:
                break
            except Exception as exc:
                attempt += 1
                self.last_error = f"飞书 WS 连接失败（{type(exc).__name__}）"
                logger.warning(
                    "[%s] 飞书 WS 连接失败：%s (%d/3)",
                    self.name,
                    type(exc).__name__,
                    attempt,
                )

            if attempt >= 3 and not self._keep_reconnecting:
                logger.error("[%s] 飞书 WS 连续失败 3 次，停止重连", self.name)
                break
            if attempt > 0:
                if self._keep_reconnecting:
                    backoff = min(backoff * 2 ** min(attempt - 1, 4), 60)
                await asyncio.sleep(backoff)

    async def _receive(self, ws: Any, service_id: int) -> None:
        ping_task = asyncio.create_task(self._ping_loop(ws, service_id))
        try:
            while self._stop is not None and not self._stop.is_set():
                try:
                    message = await asyncio.wait_for(ws.recv(), timeout=180)
                except TimeoutError:
                    continue
                if isinstance(message, bytes):
                    await self._handle_frame(ws, message)
        finally:
            ping_task.cancel()
            await asyncio.gather(ping_task, return_exceptions=True)


async def _default_other_event_dispatcher(
    event_type: str, event: dict[str, Any]
) -> None:
    """异步分发非卡片事件（如消息接收）。"""
    if event_type == "im.message.receive_v1":
        try:
            # 新线平台事件处理器可能未提供原始消息入口（供平台连接使用），
            # 人事专属连接正常只收卡片动作，缺失时静默跳过
            from app.platform.integrations.feishu import event_handler as _eh

            raw_handler = getattr(_eh, "_on_message_receive_raw", None)
            if raw_handler is not None:
                await raw_handler(event)
        except Exception:
            logger.exception("消息事件处理失败")
