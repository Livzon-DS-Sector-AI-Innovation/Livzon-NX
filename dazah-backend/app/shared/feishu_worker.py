"""Run independent Feishu listeners without starting HTTP, schedulers or seed jobs."""

import asyncio
import json
import logging
import os
import sys
from typing import Any, BinaryIO

logger = logging.getLogger(__name__)


async def dispatch(command: str) -> dict[str, Any]:
    from app.modules.hr.feishu import ws_client as hr
    from app.modules.safety.feishu import event_client as safety
    from app.modules.warehouse import ws_client as warehouse

    match command:
        case "warehouse.status":
            return (await warehouse.get_ws_status()).model_dump(mode="json")
        case "warehouse.restart":
            return (await warehouse.restart_ws_from_db()).model_dump(mode="json")
        case "warehouse.stop":
            await warehouse.stop_ws()
            return {}
        case "safety.status":
            return await safety.get_ws_status()
        case "safety.reporting.status":
            from app.modules.safety.reporting.listener import is_connected

            return {"connected": await is_connected()}
        case "safety.restart":
            return await safety.restart_ws()
        case "hr.restart":
            return {"started": await hr.start_hr_ws_if_configured()}
        case _:
            raise ValueError("Unknown listener command")


async def serve(output: BinaryIO) -> None:
    while line := await asyncio.to_thread(sys.stdin.buffer.readline):
        try:
            response = json.dumps(await dispatch(json.loads(line))).encode()
        except Exception as exc:
            logger.error("Feishu worker command failed (%s)", type(exc).__name__)
            response = b'{"error":true}'
        output.write(response + b"\n")
        output.flush()


async def run(output: BinaryIO) -> None:
    from app.core.database import engine
    from app.core.redis import redis_client
    from app.modules.hr.feishu import ws_client as hr
    from app.modules.safety.feishu import event_client as safety
    from app.modules.warehouse import ws_client as warehouse
    from app.modules.warehouse.feishu_events import register_feishu_event_handlers

    register_feishu_event_handlers()
    warehouse.set_main_loop(asyncio.get_running_loop())
    await warehouse.start_ws_from_db()
    task = asyncio.create_task(safety.start_ws())
    try:
        try:
            await hr.start_hr_ws_if_configured()
        except Exception as exc:
            logger.error("HR listener startup failed (%s)", type(exc).__name__)
        await serve(output)
    finally:
        await safety.stop_ws()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        hr.stop_hr_ws()
        await warehouse.stop_ws()
        await engine.dispose()
        await redis_client.aclose()


if __name__ == "__main__":
    # Reserve a private response channel before importing third-party libraries.
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as pipe:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        logging.basicConfig(level=logging.WARNING)
        asyncio.run(run(pipe))
