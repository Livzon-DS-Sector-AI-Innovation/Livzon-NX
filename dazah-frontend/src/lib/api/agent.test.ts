import { afterEach, describe, expect, it, vi } from "vitest"

import {
  fetchAgentInteractions,
  fetchAgentSessions,
  fetchLivzonTaskRun,
  fetchPlatformLivzonTaskRuns,
  fetchPlatformLivzonTasks,
  submitAgentInteraction,
} from "./agent"

describe("agent session history", () => {
  afterEach(() => vi.unstubAllGlobals())
  it("encodes literal search terms and preserves filters on subsequent pages", async () => {
    const request = vi.fn().mockResolvedValue(Response.json({ data: { items: [], total: 0 } }))
    vi.stubGlobal("fetch", request)
    const filters = { view: "pending", channel: "feishu", order: "oldest", q: "培训 + &%_" } as const
    await fetchAgentSessions(2, 20, filters)
    const url = new URL(request.mock.calls[0][0], "http://test")
    expect(Object.fromEntries(url.searchParams)).toEqual({ ...filters, page: "2", page_size: "20" })
  })
})

describe('platform automation audit reads', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('requests paged platform definitions and runs', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => new Response(JSON.stringify({ data: { items: [], page: 2, page_size: 20, total: 0 } }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await fetchPlatformLivzonTasks(2, 20)
    await fetchPlatformLivzonTaskRuns(2, 20)
    expect(fetchMock).toHaveBeenNthCalledWith(1, '/api/v1/agent/automations?scope=platform&page=2&page_size=20', expect.objectContaining({ credentials: 'include', cache: 'no-store' }))
    expect(fetchMock).toHaveBeenNthCalledWith(2, '/api/v1/agent/automation-runs?scope=platform&page=2&page_size=20', expect.objectContaining({ credentials: 'include', cache: 'no-store' }))
  })
})

describe("Livzon Task interaction API", () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it("loads channel-neutral interaction artifacts", async () => {
    const artifact = {
      type: "form",
      request_id: "request-1",
      version: 1,
      title: "库存确认",
      status: "pending",
      actions: [],
      form_schema: [],
      expires_at: "2026-08-11T00:00:00Z",
    }
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
      success: true,
      data: { items: [artifact], page: 1, page_size: 100, total: 1 },
    })))
    vi.stubGlobal("fetch", fetchMock)

    const result = await fetchAgentInteractions()

    expect(result.items[0]).toEqual(artifact)
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/agent/interaction-requests?page=1&page_size=100",
      { credentials: "include" },
    )
  })

  it("submits the request version and idempotency key", async () => {
    vi.stubGlobal("crypto", { randomUUID: () => "submission-1" })
    const artifact = {
      type: "form" as const,
      request_id: "request-1",
      version: 3,
      title: "库存确认",
      status: "pending",
      actions: [],
      form_schema: [],
      expires_at: "2026-08-11T00:00:00Z",
    }
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
      success: true,
      data: { ...artifact, status: "completed" },
    })))
    vi.stubGlobal("fetch", fetchMock)

    await submitAgentInteraction(artifact, { quantity: 10 })

    const request = fetchMock.mock.calls[0][1] as RequestInit
    expect(JSON.parse(String(request.body))).toEqual({
      request_version: 3,
      idempotency_key: "submission-1",
      values: { quantity: 10 },
    })
  })

  it("loads a run with step timeline data", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
      success: true,
      data: { run: { id: "run-1", automation_id: "a-1", status: "waiting" }, steps: [] },
    })))
    vi.stubGlobal("fetch", fetchMock)

    const detail = await fetchLivzonTaskRun("run-1")

    expect(detail.run.status).toBe("waiting")
  })
})
