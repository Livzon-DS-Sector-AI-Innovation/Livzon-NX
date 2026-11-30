"""Optional Redis hints; PostgreSQL polling remains authoritative."""

import asyncio
from inspect import isawaitable

from redis.exceptions import RedisError

from app.core.redis import redis_client

QUEUE_HINTS = "dazah:agent-runtime:wakeup"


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
