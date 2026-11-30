import { afterEach, describe, expect, it, vi } from "vitest"
import { streamAgentMessage } from "./agent"
import { followAgentRun, getAgentRunOverview, listAgentExperiences, listAgentRuns } from "./agentRuntime"

vi.mock("@/actions/agent-runtime", () => ({
  createAgentRun: vi.fn(async () => ({
    ok: true, data: { id: "run-1", session_id: "session-1", status: "queued" },
  })),
}))

function event(type: string, sequence: number, data: Record<string, unknown>, runId = "run-1") {
  return `id: ${sequence}\nevent: ${type}\ndata: ${JSON.stringify({
    run_id: runId, sequence, type, data,
  })}\n\n`
}

function completedReply() {
  return Response.json({
    id: "run-1", session_id: "session-1", status: "completed",
    result: { message: { role: "assistant", content: "你好" } },
  })
}

describe("Web Agent durable stream", () => {
  afterEach(() => vi.unstubAllGlobals())

  it("reads monitoring usage and filters the paginated task collection", async () => {
    const request = vi.fn()
      .mockResolvedValueOnce(Response.json({ usage: { open_runs: 2 }, limits: { open_runs: 13 } }))
      .mockResolvedValueOnce(Response.json({ items: [], has_more: false }))
    vi.stubGlobal("fetch", request)
    const controller = new AbortController()
    expect((await getAgentRunOverview(controller.signal)).usage.open_runs).toBe(2)
    expect((await listAgentRuns("waiting_input", 1, controller.signal)).has_more).toBe(false)
    expect(request).toHaveBeenNthCalledWith(1, "/api/v1/agent/runs/overview", {
      cache: "no-store", signal: controller.signal,
    })
    expect(request).toHaveBeenNthCalledWith(2, "/api/v1/agent/runs?limit=20&offset=20&status=waiting_input", {
      cache: "no-store", signal: controller.signal,
    })
  })

  it("restores persisted events after disconnect and emits one canonical reply", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(event("thinking", 1, {})))
      .mockResolvedValueOnce(Response.json({ status: "recovering" }))
      .mockResolvedValueOnce(new Response(event("tool_result", 2, { operation: "warehouse.list_raw_materials" })))
      .mockResolvedValueOnce(completedReply())
    vi.stubGlobal("fetch", fetchMock)
    const onStart = vi.fn()
    const onDelta = vi.fn()
    const onDone = vi.fn()
    const onProgress = vi.fn()
    await streamAgentMessage({ message: "测试" }, { onStart, onDelta, onDone, onProgress })
    expect(onStart).toHaveBeenCalledWith({ session_id: "session-1", run_id: "run-1" })
    expect(onDelta).toHaveBeenCalledExactlyOnceWith("你好")
    expect(onDone).toHaveBeenCalledOnce()
    expect(onProgress).toHaveBeenCalledTimes(2)
    expect(fetchMock).toHaveBeenNthCalledWith(3, "/api/v1/agent/runs/run-1/events", {
      headers: { "Last-Event-ID": "1", Accept: "text/event-stream" },
      signal: undefined,
    })
  })

  it("rejects events from a different run and repeated sequence numbers", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(event("thinking", 1, {}, "other")))
      .mockResolvedValueOnce(new Response(event("thinking", 1, {}) + event("thinking", 1, {})))
    vi.stubGlobal("fetch", fetchMock)
    await expect(streamAgentMessage({ message: "测试" }, {})).rejects.toThrow("任务事件顺序无效")
    await expect(streamAgentMessage({ message: "测试" }, {})).rejects.toThrow("任务事件顺序无效")
  })

  it("directs confirmed business writes to the task review panel", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(event("waiting_confirmation", 1, {})))
      .mockResolvedValueOnce(Response.json({
        id: "run-1", session_id: "session-1", status: "waiting_confirmation",
        interaction: { kind: "business_write" },
      })))
    const onDone = vi.fn()
    await streamAgentMessage({ message: "创建一条模拟计划" }, { onDone })
    expect(onDone).toHaveBeenCalledWith(expect.objectContaining({
      message: expect.objectContaining({
        content: "业务操作需要确认，请在任务列表核对操作及参数。",
      }),
    }))
  })

  it("replaces a draft from a failed or taken-over attempt with the completed reply", async () => {
    const frames = [
      event("thinking", 1, {}),
      event("text_delta", 2, { text: "废弃片段" }),
      event("recovering", 3, { fault_code: "model_unavailable" }),
      event("text_delta", 4, { text: "又一旧片段" }),
      event("thinking", 5, {}),
      event("text_delta", 6, { text: "你" }),
      event("text_delta", 7, { text: "好" }),
    ].join("")
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(frames))
      .mockResolvedValueOnce(completedReply()))
    const onDelta = vi.fn()
    const onReset = vi.fn()
    const onDone = vi.fn()
    await streamAgentMessage({ message: "测试" }, { onDelta, onReset, onDone })
    expect(onReset).toHaveBeenCalledTimes(2)
    expect(onDelta.mock.calls).toEqual([
      ["废弃片段"], ["又一旧片段"], ["你"], ["好"],
    ])
    expect(onDone).toHaveBeenCalledWith(expect.objectContaining({
      message: expect.objectContaining({ content: "你好" }),
    }))
  })
})

it("reads the requested experience page and handles a denied request", async () => {
  const request = vi.fn()
    .mockResolvedValueOnce(Response.json({ items: [], has_more: true }))
    .mockResolvedValueOnce(new Response(null, { status: 403 }))
  vi.stubGlobal("fetch", request)
  try {
    const signal = new AbortController().signal
    await expect(listAgentExperiences(2, signal)).resolves.toEqual({ items: [], has_more: true })
    expect(request).toHaveBeenCalledWith("/api/v1/agent/experiences?limit=20&offset=40", {
      cache: "no-store", signal,
    })
    await expect(listAgentExperiences(3)).rejects.toThrow()
  } finally {
    vi.unstubAllGlobals()
  }
})

const queuedRun = {
  id: "run-1", session_id: "session-1", status: "queued", version: 1, sequence: 0,
  result: null, fault_code: null,
  created_at: "2026-11-30T00:00:00Z", updated_at: "2026-11-30T00:00:00Z",
}

it("handles a keepalive and snapshot before forwarding new events", async () => {
  const run = queuedRun
  const snapshot = 'id: 1\nevent: snapshot\ndata: {"id":"run-1"}\n\n'
  const request = vi.fn()
    .mockResolvedValueOnce(new Response(": ping\n\n" + snapshot + event("thinking", 2, {})))
    .mockResolvedValueOnce(completedReply())
  vi.stubGlobal("fetch", request)
  try {
    const onFrame = vi.fn()
    const onPing = vi.fn()
    await expect(followAgentRun(run, { onFrame, onPing })).resolves.toMatchObject({ status: "completed" })
    expect(onPing).toHaveBeenCalledOnce()
    expect(onFrame).toHaveBeenCalledExactlyOnceWith("thinking", {})
  } finally {
    vi.unstubAllGlobals()
  }
})

it("bounds reconnection when a queued run stays open after repeated disconnects", async () => {
  const run = queuedRun
  let path: string | undefined
  const request = vi.fn(async (url: string) => {
    path = url
    return url.endsWith("/events") ? new Response("") : Response.json(run)
  })
  vi.stubGlobal("fetch", request)
  try {
    await expect(followAgentRun(run, { onFrame: vi.fn() })).rejects.toThrow("连接已中断")
    expect(request).toHaveBeenCalledTimes(8)
    expect(path).toBe("/api/v1/agent/runs/run-1")
  } finally {
    vi.unstubAllGlobals()
  }
})
