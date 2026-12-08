import { beforeEach, describe, expect, it, vi } from "vitest"
import { createAgentRun, decideAgentRun, steerAgentRun } from "./agent-runtime"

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
