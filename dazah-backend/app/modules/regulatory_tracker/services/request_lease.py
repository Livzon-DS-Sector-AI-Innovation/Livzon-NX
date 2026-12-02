"""Atomic Redis transitions for bounded regulatory request leases."""

import asyncio
from collections.abc import Awaitable
from typing import cast

from redis.asyncio import Redis

CLAIM = """
local state = redis.call('GET', KEYS[1])
if state then
    return state
end
redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[2])
return 'claimed'
"""

PUBLISH = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then
    return 0
end
redis.call('SET', KEYS[1], ARGV[2], 'PX', ARGV[3])
return 1
"""

RELEASE = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then
    return 0
end
return redis.call('DEL', KEYS[1])
"""


async def lease_transition(
    client: Redis,
    script: str,
    key: str,
    *args: str | int,
) -> str | int:
    async with asyncio.timeout(2):
        return await cast(Awaitable[str | int], client.eval(script, 1, key, *args))
