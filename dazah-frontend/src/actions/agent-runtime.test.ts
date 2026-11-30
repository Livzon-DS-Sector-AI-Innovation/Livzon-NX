import { beforeEach, describe, expect, it, vi } from "vitest"
import { createAgentRun, decideAgentExperience, decideAgentRun, proposeAgentExperience } from "./agent-runtime"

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

  it("requires authentication and a valid revision for experience writes", async () => {
    authHeaders.mockResolvedValue({})
    await expect(proposeAgentExperience(key)).resolves.toMatchObject({ ok: false })
    await expect(decideAgentExperience(key, { choice: "approve", revision: 0 }))
      .resolves.toMatchObject({ ok: false })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("submits only the experience decision and its bound revision", async () => {
    authHeaders.mockResolvedValue({ Authorization: "Bearer synthetic" })
    fetchMock.mockResolvedValue(Response.json({ status: "withdrawn" }))
    await expect(decideAgentExperience(key, { choice: "withdraw", revision: 9 }))
      .resolves.toMatchObject({ ok: true, data: { status: "withdrawn" } })
    expect(fetchMock).toHaveBeenCalledWith(
      `http://test-agent/api/v1/agent/experiences/${key}/decision`,
      expect.objectContaining({
        headers: { Authorization: "Bearer synthetic" },
        body: JSON.stringify({ choice: "withdraw", revision: 9 }),
      }),
    )
  })
})
