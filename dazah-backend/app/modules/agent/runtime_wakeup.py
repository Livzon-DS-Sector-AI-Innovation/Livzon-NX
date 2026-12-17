"""Optional Redis hints; PostgreSQL polling remains authoritative."""

import asyncio
from inspect import isawaitable
from uuid import UUID

from redis.exceptions import RedisError

from app.core.redis import redis_client

QUEUE_HINTS = "dazah:agent-runtime:wakeup"


async def notify_events(run_id: UUID) -> None:
    """Wake idle readers only after commit. Never put event contents in Redis."""
    try:
        async with asyncio.timeout(0.1):
            hint = redis_client.publish(f"dazah:agent-runtime:events:{run_id}", "1")
            if isawaitable(hint):
                await hint
    except (RedisError, TimeoutError):
        return


async def wait_for_events(run_id: UUID, delay: float) -> None:
    """Bound idle latency even when a hint is lost or Redis is offline."""
    if delay < 1:
        await asyncio.sleep(delay)
        return
    loop = asyncio.get_running_loop()
    deadline = loop.time() + delay
    try:
        async with asyncio.timeout_at(deadline):
            async with redis_client.pubsub() as subscription:
                await subscription.subscribe(f"dazah:agent-runtime:events:{run_id}")
                while True:
                    message = await subscription.get_message(timeout=None)
                    if message and message["type"] == "message":
                        return
    except (RedisError, TimeoutError):
        remaining = deadline - loop.time()
        if remaining > 0:
            await asyncio.sleep(remaining)


async def wake_worker() -> None:
    try:
        async with asyncio.timeout(0.2):
            async with redis_client.pipeline(transaction=True) as pipe:
                pipe.lpush(QUEUE_HINTS, "1")
                pipe.ltrim(QUEUE_HINTS, 0, 127)
                pipe.expire(QUEUE_HINTS, 60)
                await pipe.execute()
    except (RedisError, TimeoutError):
        return


async def wait_for_work() -> None:
    try:
        async with asyncio.timeout(1.5):
            hint = redis_client.brpop(QUEUE_HINTS, timeout=1)
            if isawaitable(hint):
                await hint
    except (RedisError, TimeoutError):
        await asyncio.sleep(1)
