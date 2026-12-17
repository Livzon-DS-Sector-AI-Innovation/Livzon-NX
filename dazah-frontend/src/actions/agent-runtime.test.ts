import { beforeEach, describe, expect, it, vi } from "vitest"
import { createAgentRun, decideAgentRun, organizeAgentSessions, reviseAgentRun, searchMemory, steerAgentRun, summarizeAgentTitle, updatePersonalMemory } from "./agent-runtime"

const { fetchMock, authHeaders } = vi.hoisted(() => ({
  fetchMock: vi.fn(),
  authHeaders: vi.fn(),
}))
vi.mock("@/lib/auth", () => ({ getAuthHeaders: authHeaders }))
vi.mock("@/lib/server-api", () => ({ getServerApiBaseUrl: () => "http://test-agent" }))

const key = "2f8109cd-05b1-4b56-95bb-5ceb7329d980"

describe("Agent runtime server actions", () => {
  beforeEach(() => {
    fetchMock.mockReset()
    authHeaders.mockReset()
    vi.stubGlobal("fetch", fetchMock)
  })

  it("submits only the explicit query and handles local matches and rejected input", async () => {
    authHeaders.mockResolvedValue({})
    expect((await searchMemory({ query: "进修" })).ok).toBe(false)
    authHeaders.mockResolvedValue({ Authorization: "synthetic" })
    expect((await searchMemory({ query: " " })).ok).toBe(false)
    expect(fetchMock).not.toHaveBeenCalled()
    const data = { mode: "local", items: [] }
    fetchMock.mockResolvedValueOnce(Response.json(data))
    const input = { query: " 进修 ", history: "不转发" }
    expect(await searchMemory(input)).toEqual({ ok: true, data })
    expect(fetchMock.mock.calls[0][0]).toBe("http://test-agent/api/v1/agent/memory/search")
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ query: "进修" })
    fetchMock.mockResolvedValueOnce(Response.json({ detail: "不可回显" }, { status: 422 }))
    const failure = await searchMemory(input)
    expect(failure.ok).toBe(false)
    expect(JSON.stringify(failure)).not.toContain("不可回显")
  })

  it("requires authentication and rejects stale memory updates without echoing content", async () => {
    const input = { version: 2, action: "add" as const, text: "显示计划", kind: "focus" as const }
    authHeaders.mockResolvedValue({})
    expect((await updatePersonalMemory(input)).ok).toBe(false)
    authHeaders.mockResolvedValue({ Authorization: "synthetic" })
    expect((await updatePersonalMemory({ ...input, version: 0 })).ok).toBe(false)
    expect(fetchMock).not.toHaveBeenCalled()
    fetchMock.mockResolvedValueOnce(Response.json({ detail: input.text }, { status: 409 }))
    const conflict = await updatePersonalMemory(input)
    expect(conflict.ok).toBe(false)
    expect(JSON.stringify(conflict)).not.toContain(input.text)
    fetchMock.mockResolvedValueOnce(Response.json({ items: [], version: 3 }))
    expect((await updatePersonalMemory(input)).ok).toBe(true)
    expect(fetchMock.mock.calls[1][0]).toBe("http://test-agent/api/v1/agent/memory/personal")
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual(input)
  })

  it("summarizes only a valid owned session identifier without forwarding text", async () => {
    authHeaders.mockResolvedValue({})
    expect((await summarizeAgentTitle(key)).ok).toBe(false)
    authHeaders.mockResolvedValue({ Authorization: "synthetic" })
    expect((await summarizeAgentTitle("../history")).ok).toBe(false)
    expect(fetchMock).not.toHaveBeenCalled()
    fetchMock.mockResolvedValueOnce(Response.json({ data: { title: "批次核对" } }))
    expect(await summarizeAgentTitle(key)).toEqual({ ok: true, data: "批次核对" })
    expect(fetchMock.mock.calls[0][0]).toBe(`http://test-agent/api/v1/agent/sessions/${key}/summarize-title`)
    expect(fetchMock.mock.calls[0][1].body).toBeUndefined()
    fetchMock.mockResolvedValueOnce(Response.json({ data: { title: "" } }))
    expect((await summarizeAgentTitle(key)).ok).toBe(false)
  })

  it("validates history updates before sending and verifies the returned count", async () => {
    const rename = { action: "rename" as const, session_ids: [key], name: " 月报 " }
    authHeaders.mockResolvedValue({})
    expect((await organizeAgentSessions(rename)).ok).toBe(false)
    authHeaders.mockResolvedValue({ Authorization: "synthetic" })
    expect((await organizeAgentSessions({ ...rename, name: " " })).ok).toBe(false)
    expect((await organizeAgentSessions({ action: "pin", session_ids: [key, key] })).ok).toBe(false)
    expect((await organizeAgentSessions({ action: "restore", session_ids: ["bad"] })).ok).toBe(false)
    expect(fetchMock).not.toHaveBeenCalled()
    fetchMock.mockResolvedValueOnce(Response.json({ data: { updated: 1 } }))
    expect(await organizeAgentSessions(rename)).toEqual({ ok: true, data: 1 })
    expect(fetchMock.mock.calls[0][0]).toBe("http://test-agent/api/v1/agent/sessions/organize")
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ ...rename, name: "月报" })
    fetchMock.mockResolvedValueOnce(Response.json({ data: { updated: 0 } }))
    expect((await organizeAgentSessions(rename)).ok).toBe(false)
  })

  it("sends explicit archive deletions and gives safe feedback for concurrent changes", async () => {
    authHeaders.mockResolvedValue({ Authorization: "synthetic" })
    const payload = { action: "delete" as const, session_ids: [key, key.replace(/^2/, "3")] }
    fetchMock.mockResolvedValueOnce(Response.json({ data: { updated: 2 } }))
    expect(await organizeAgentSessions(payload)).toEqual({ ok: true, data: 2 })
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual(payload)
    for (const status of [409, 404]) {
      fetchMock.mockResolvedValueOnce(Response.json({ detail: "internal" }, { status }))
      const result = await organizeAgentSessions(payload)
      expect(result).toMatchObject({ ok: false, message: expect.stringContaining("会话") })
      expect(JSON.stringify(result)).not.toContain("internal")
    }
  })

  it("counts Unicode code points for messages and supplements", async () => {
    authHeaders.mockResolvedValue({ Authorization: "Bearer synthetic" })
    fetchMock.mockImplementation(async () => Response.json({ id: key }))
    expect((await createAgentRun({ message: "😀".repeat(8000) }, key)).ok).toBe(true)
    expect((await createAgentRun({ message: "😀".repeat(8001) }, key)).ok).toBe(false)
    expect((await steerAgentRun(key, { expected_version: 1, text: "😀".repeat(1000) }, key)).ok).toBe(true)
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it("does not send writes without authentication or a valid request", async () => {
    authHeaders.mockResolvedValue({})
    expect(await createAgentRun({ message: "测试" }, key)).toMatchObject({ ok: false })
    expect(await decideAgentRun("bad", key, { choice: "confirm", revision: 1 }, key))
      .toMatchObject({ ok: false })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("forwards the idempotency key and authenticated invocation", async () => {
    authHeaders.mockResolvedValue({ Authorization: "Bearer synthetic" })
    fetchMock.mockResolvedValue(Response.json({ id: key, status: "queued" }, { status: 202 }))
    await expect(createAgentRun({ message: "查看采购" }, key)).resolves.toMatchObject({
      ok: true, data: { id: key, status: "queued" },
    })
    expect(fetchMock).toHaveBeenCalledWith("http://test-agent/api/v1/agent/runs", expect.objectContaining({
      method: "POST",
      headers: { Authorization: "Bearer synthetic", "Idempotency-Key": key },
    }))
  })

  it("submits a supplement only to the bound Run with a valid version and identity", async () => {
    authHeaders.mockResolvedValue({})
    expect(await steerAgentRun(key, { expected_version: 2, text: "缩小查询范围" }, key)).toMatchObject({ ok: false })
    authHeaders.mockResolvedValue({ Authorization: "Bearer synthetic" })
    expect(await steerAgentRun(key, { expected_version: -1, text: "缩小查询范围" }, key)).toMatchObject({ ok: false })
    expect(fetchMock).not.toHaveBeenCalled()
    fetchMock.mockResolvedValue(Response.json({ id: key, version: 3 }, { status: 202 }))
    expect(await steerAgentRun(key, { expected_version: 2, text: " 只查一号车间 " }, key))
      .toMatchObject({ ok: true, data: { version: 3 } })
    expect(fetchMock).toHaveBeenCalledWith(`http://test-agent/api/v1/agent/runs/${key}/steering`, expect.objectContaining({
      method: "POST",
      headers: { Authorization: "Bearer synthetic", "Idempotency-Key": key },
      body: JSON.stringify({ expected_version: 2, text: "只查一号车间" }),
    }))
  })

  it("sends a bounded patch to a separate authenticated preview endpoint", async () => {
    const input = { revision: 2, payload_hash: "a".repeat(64), changes: { "items.0.quantity": "9.25" } }
    authHeaders.mockResolvedValue({})
    expect((await reviseAgentRun(key, key, input, key)).ok).toBe(false)
    authHeaders.mockResolvedValue({ Authorization: "synthetic" })
    expect((await reviseAgentRun(key, key, { ...input, changes: {} }, key)).ok).toBe(false)
    expect((await reviseAgentRun(key, key, { ...input, changes: { "items.-1.quantity": "4" } }, key)).ok).toBe(false)
    expect((await reviseAgentRun(key, key, { ...input, payload_hash: "" }, key)).ok).toBe(false)
    expect(fetchMock).not.toHaveBeenCalled()
    fetchMock.mockResolvedValueOnce(Response.json({ id: key, status: "waiting_confirmation", interaction: {
      id: "6f8109cd-05b1-4b56-95bb-5ceb7329d980", revision: 3, payload: { payload_hash: "b".repeat(64) },
    } }))
    const extra = { ...input, choice: "confirm", operation: "other" }
    expect((await reviseAgentRun(key, key, extra, key)).ok).toBe(true)
    expect(fetchMock).toHaveBeenCalledWith(`http://test-agent/api/v1/agent/runs/${key}/interactions/${key}/revisions`,
      expect.objectContaining({ method: "POST", body: JSON.stringify(input),
        headers: { Authorization: "synthetic", "Idempotency-Key": key } }))
    fetchMock.mockResolvedValueOnce(Response.json({ id: key, status: "queued" }))
    expect((await reviseAgentRun(key, key, input, key)).ok).toBe(false)
  })

  it("forwards the current interaction, revision, and payload hash for an explicit confirmation", async () => {
    authHeaders.mockResolvedValue({ Authorization: "Bearer synthetic" })
    fetchMock.mockResolvedValue(Response.json({ status: "queued" }))
    const decision = { choice: "confirm", revision: 9, payload_hash: "a".repeat(64) } as const
    await expect(decideAgentRun(key, key, decision, key))
      .resolves.toMatchObject({ ok: true, data: { status: "queued" } })
    expect(fetchMock).toHaveBeenCalledWith(
      `http://test-agent/api/v1/agent/runs/${key}/interactions/${key}/decisions`,
      expect.objectContaining({
        headers: { Authorization: "Bearer synthetic", "Idempotency-Key": key },
        body: JSON.stringify(decision),
      }),
    )
  })
})
