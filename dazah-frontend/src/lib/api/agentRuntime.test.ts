import { afterEach, describe, expect, it, vi } from "vitest"
import { resumeAgentRun, streamAgentMessage } from "./agent"
import { followAgentRun } from "./agentRuntime"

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

  it("rebuilds public progress in canonical order after a dropped connection", async () => {
    const plan = { step_id: "plan-1", stage: "plan", text: "我会先核对供应商。" }
    const result = { step_id: "result-1-1", stage: "result", text: "查询返回 1 条记录。" }
    const request = vi.fn()
      .mockResolvedValueOnce(new Response(event("agent_progress", 2, result)))
      .mockResolvedValueOnce(Response.json({ status: "running", progress: [plan, result] }))
      .mockResolvedValueOnce(new Response([
        event("agent_progress", 3, result),
        event("agent_progress", 4, { ...result, stage: "unrecognized" }),
        event("text_delta", 5, { text: "你好" }),
      ].join("")))
      .mockResolvedValueOnce(completedReply())
    vi.stubGlobal("fetch", request)
    const onRunProgress = vi.fn()
    const onDone = vi.fn()
    await streamAgentMessage({ message: "核对供应商" }, { onRunProgress, onDone })
    expect(onRunProgress.mock.calls).toEqual([[[result]], [[plan, result]]])
    expect(request.mock.calls[2][1].headers["Last-Event-ID"]).toBe("2")
    expect(onDone).toHaveBeenCalledOnce()
  })

  it("passes the current pending operation back to the conversation", async () => {
    const pending = {
      id: "run-1", session_id: "session-1", status: "waiting_confirmation",
      interaction: { id: "preview", kind: "business_write", revision: 3, payload: {} },
    }
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(event("waiting_confirmation", 1, {})))
      .mockResolvedValueOnce(Response.json(pending)))
    const onDone = vi.fn()
    const onWaiting = vi.fn()
    await streamAgentMessage({ message: "创建一条模拟计划" }, { onDone, onWaiting })
    expect(onWaiting).toHaveBeenCalledExactlyOnceWith(pending)
    expect(onDone).toHaveBeenCalledWith(expect.objectContaining({
      message: expect.objectContaining({
        content: "请核对并确认本次业务操作。",
      }),
    }))
  })

  it("merges step transitions without rolling restored states back on replay", async () => {
    const started = { step_id: "query-1", stage: "query", text: "正在查询", status: "started", sequence: 1 } as const
    const completed = { ...started, text: "已取得结果", status: "completed", sequence: 3 } as const
    const next = { ...started, step_id: "review-1", stage: "review", sequence: 4 } as const
    const failed = { ...next, text: "核对未完成", status: "failed", sequence: 5 } as const
    const request = vi.fn()
      .mockResolvedValueOnce(new Response(event("agent_progress", 1, started)))
      .mockResolvedValueOnce(Response.json({ status: "running", progress: [started] }))
      .mockResolvedValueOnce(new Response([
        event("agent_progress", 3, completed),
        event("agent_progress", 4, next),
        event("agent_progress", 5, failed),
      ].join("")))
      .mockResolvedValueOnce(Response.json({
        status: "completed", session_id: "session-1", progress: [completed, failed],
        result: { message: { role: "assistant", content: "已汇总现有证据。" } },
      }))
    vi.stubGlobal("fetch", request)
    const onRunProgress = vi.fn()
    await resumeAgentRun({ id: "run-1" }, { onRunProgress }, {
      initialProgress: [completed],
    })
    expect(onRunProgress.mock.calls).toEqual([
      [[completed]], [[completed, next]], [[completed, failed]], [[completed, failed]],
    ])
  })

  it("replays an existing run without enqueueing and skips steps already restored from history", async () => {
    const plan = { step_id: "plan-1", stage: "plan", text: "准备核对供应商。" } as const
    const result = { step_id: "result-1", stage: "result", text: "查到一条记录。" }
    const request = vi.fn()
      .mockResolvedValueOnce(new Response(event("agent_progress", 1, plan) + event("text_delta", 2, { text: "你" })))
      .mockResolvedValueOnce(Response.json({ status: "running", progress: [plan] }))
      .mockResolvedValueOnce(new Response(event("agent_progress", 3, result) + event("text_delta", 4, { text: "好" })))
      .mockResolvedValueOnce(completedReply())
    vi.stubGlobal("fetch", request)
    const onStart = vi.fn()
    const onDelta = vi.fn()
    const onRunProgress = vi.fn()
    const onDone = vi.fn()
    await resumeAgentRun({ id: "run-1" }, {
      onStart, onDelta, onRunProgress, onDone,
    }, { initialProgress: [plan] })
    expect(onStart).not.toHaveBeenCalled()
    expect(onDelta.mock.calls).toEqual([["你"], ["好"]])
    expect(onRunProgress.mock.calls).toEqual([[[plan]], [[plan, result]]])
    expect(onDone).toHaveBeenCalledOnce()
    expect(request).toHaveBeenNthCalledWith(3, "/api/v1/agent/runs/run-1/events", expect.objectContaining({
      headers: { "Last-Event-ID": "2", Accept: "text/event-stream" },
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
