import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core import maintenance_middleware as middleware


async def test_login_and_interactive_precedence_is_bounded():
    slots = middleware._RequestSlots(1)
    order = []

    async def request(lane, i):
        async with slots.admit(lane):
            order.append((lane, i))

    async with slots.admit("interactive"):
        tasks = [asyncio.create_task(request("bulk", 0))]
        tasks.extend(asyncio.create_task(request("interactive", i)) for i in range(40))
        tasks.extend(asyncio.create_task(request("login", i)) for i in range(40))
        await asyncio.sleep(0)
    await asyncio.gather(*tasks)
    assert order[:3] == [("login", 0), ("interactive", 0), ("login", 1)]
    assert order.index(("bulk", 0)) <= 8
    for kind in ("interactive", "login"):
        assert [n for lane, n in order if lane == kind] == list(range(40))
    assert slots._free == 1


async def test_cancel_queued_and_already_granted_waiters():
    slots = middleware._RequestSlots(1)
    done = []

    async def request(lane):
        async with slots.admit(lane):
            done.append(lane)

    async with slots.admit("bulk"):
        login = asyncio.create_task(request("login"))
        cancelled = asyncio.create_task(request("interactive"))
        read = asyncio.create_task(request("bulk"))
        await asyncio.sleep(0)
        cancelled.cancel()
        await asyncio.sleep(0)
    login.cancel()
    await asyncio.wait_for(
        asyncio.gather(login, cancelled, read, return_exceptions=True), 2
    )
    assert login.cancelled() and cancelled.cancelled()
    assert done == ["bulk"]
    assert slots._free == 1


async def test_admission_classifies_only_registered_login_methods(monkeypatch):
    @asynccontextmanager
    async def activity(kind):
        yield

    monkeypatch.setattr(middleware, "business_activity", activity)
    api = FastAPI()
    path = "/api/v1/energy/reporting/workbook"
    barrier = middleware.MaintenanceMiddleware(
        api, journal=False, bulk_reads=frozenset({path})
    )
    seen = []
    acquire = barrier._slots.acquire

    async def record(lane):
        seen.append(lane)
        await acquire(lane)

    monkeypatch.setattr(barrier._slots, "acquire", record)
    async with AsyncClient(
        transport=ASGITransport(app=barrier), base_url="http://test"
    ) as client:
        await client.get(path)
        await client.post(path)
        await client.get("/api/v1/identity/auth/callback")
        await client.post("/api/v1/identity/auth/local/login")
        await client.get("/api/v1/identity/auth/local/login")
        await client.post("/api/v1/safety/daily-risk-reports/1/approve")
    assert seen == [
        "bulk",
        "interactive",
        "login",
        "login",
        "interactive",
        "interactive",
    ]


async def test_adaptive_admission_is_bounded_and_reclaims_after_contention():
    slots = middleware._RequestSlots(10)
    release = [asyncio.Event() for _ in range(30)]
    entered = []
    samples = [
        middleware.RequestTiming(0.0, sql_seconds=0.036, sql_count=3) for _ in release
    ]
    samples[2].sql_seconds = 0.005  # A fast request breaks the slow streak.
    samples[9].pool_seconds = 0.027

    async def request(i):
        async with slots.admit("interactive", samples[i]):
            entered.append(i)
            await release[i].wait()

    tasks = [asyncio.create_task(request(i)) for i in range(len(release))]
    try:
        await asyncio.sleep(0)
        assert entered == list(range(8))
        for i in range(21):
            release[i].set()
            await tasks[i]
            await asyncio.sleep(0)
            active = len(entered) - i - 1
            if i < 5:
                assert active == 8
            elif i < 8:
                assert active == 9
            elif i == 8:
                assert active == 10
            elif i == 9:
                assert active == 9
            elif i < 20:
                assert active == 8
            else:
                assert active == 9
        assert not slots._cooldown
    finally:
        for ready in release:
            ready.set()
        await asyncio.gather(*tasks)
    assert not slots._cooldown
    assert slots._free == 8 and slots._borrowed == 0
    assert not any(slots._queues.values())


async def test_cancel_and_stalled_sql_do_not_leak_extra_slots():
    slots = middleware._RequestSlots(10)
    start, stall, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def request(i):
        sample = middleware.RequestTiming(0.0, sql_seconds=0.04, sql_count=2)
        async with slots.admit("interactive", sample):
            if i < 3:
                await start.wait()
            elif i == 3:
                sample.sql_seconds = 0.3
                await stall.wait()
            else:
                await release.wait()

    tasks = [asyncio.create_task(request(i)) for i in range(25)]
    try:
        await asyncio.sleep(0)
        start.set()
        await asyncio.gather(*tasks[:3])
        assert slots._borrowed == 1
        tasks[11].cancel()
        await asyncio.gather(tasks[11], return_exceptions=True)
        stall.set()
        await tasks[3]
        assert slots._cooldown and slots._borrowed == 0
        assert slots._free == 0
    finally:
        release.set()
        stall.set()
        await asyncio.gather(*tasks, return_exceptions=True)
    assert slots._free == 8 and slots._borrowed == 0
    assert not any(slots._queues.values())


async def test_cpu_or_external_wait_does_not_expand_database_concurrency():
    slots = middleware._RequestSlots(10)
    ready = asyncio.Event()
    entered = []

    async def request(i):
        timing = middleware.RequestTiming(
            0.0, admitted=0.0, sql_seconds=0.040, sql_count=2
        )
        async with slots.admit("interactive", timing):
            entered.append(i)
            if i < 8:
                await ready.wait()
            else:
                await release.wait()

    release = asyncio.Event()
    tasks = [asyncio.create_task(request(i)) for i in range(20)]
    try:
        await asyncio.sleep(0)
        ready.set()
        await asyncio.gather(*tasks[:8])
        assert slots._borrowed == 0
        assert len(entered) == 16
    finally:
        release.set()
        await asyncio.gather(*tasks)
    assert slots._free == 8
