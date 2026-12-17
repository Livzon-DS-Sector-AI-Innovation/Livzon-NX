/* @vitest-environment happy-dom */
import { App } from "antd"
import { act } from "react"
import { createRoot } from "react-dom/client"
import { afterEach, expect, it, vi } from "vitest"
import { AgentRunInteraction } from "./AgentRunInteraction"
import { decideAgentRun } from "@/actions/agent-runtime"
import { getAgentRun, type AgentRunDetail } from "@/lib/api/agentRuntime"

vi.mock("@/actions/agent-runtime", () => ({ decideAgentRun: vi.fn(), reviseAgentRun: vi.fn() }))
vi.mock("@/lib/api/agentRuntime", () => ({ getAgentRun: vi.fn() }))

afterEach(() => {
  vi.resetAllMocks()
  vi.useRealTimers()
})

function waitingRun(): AgentRunDetail {
  const date = new Date().toISOString()
  return {
    id: "run", session_id: "s", status: "waiting_input", version: 2, sequence: 2,
    claims: 1, tool_calls: 1, lease_until: null, steering_status: "unavailable", timeline: [],
    created_at: date, updated_at: date, result: null, fault_code: null,
    interaction: { id: "i", kind: "recovery", revision: 2, expires_at: new Date(Date.now() + 60000).toISOString(),
      payload: { next_action: "retry" } },
  }
}

it("replaces a superseded preview on focus without resuming execution", async () => {
  const run = waitingRun()
  run.status = "waiting_confirmation"
  run.interaction!.kind = "business_write"
  run.interaction!.payload = { payload_hash: "b".repeat(64), arguments: { workshop: "原车间" } }
  run.interaction!.editable_fields = { workshop: "原车间" }
  const updated = { ...run, interaction: { ...run.interaction!, id: "new", revision: 3 } }
  vi.mocked(getAgentRun).mockResolvedValueOnce(updated)
  const host = document.createElement("div")
  const root = createRoot(host)
  const resume = vi.fn()
  const revise = vi.fn()
  try {
    await act(async () => root.render(<App><AgentRunInteraction run={run}
      onResolved={resume} onRevised={revise} /></App>))
    expect(host.textContent).toContain("修改参数")
    await act(async () => { window.dispatchEvent(new Event("focus")) })
    expect(revise).toHaveBeenCalledWith(updated)
    expect(resume).not.toHaveBeenCalled()
    expect(decideAgentRun).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
  }
})

it("refreshes on focus and after expiry without submitting a decision", async () => {
  vi.useFakeTimers()
  const run = waitingRun()
  const root = createRoot(document.createElement("div"))
  const resolved = vi.fn()
  vi.mocked(getAgentRun).mockResolvedValueOnce(run).mockResolvedValueOnce({ ...run, status: "cancelled", interaction: null })
  try {
    await act(async () => root.render(<App><AgentRunInteraction run={run} onResolved={resolved} /></App>))
    await act(async () => { window.dispatchEvent(new Event("focus")) })
    expect(getAgentRun).toHaveBeenCalledOnce()
    expect(resolved).not.toHaveBeenCalled()
    await act(async () => vi.advanceTimersByTimeAsync(65001))
    expect(resolved).toHaveBeenCalledOnce()
    expect(decideAgentRun).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
  }
})

it("blocks retries for unknown write outcomes and disables expired decisions", async () => {
  const run = waitingRun()
  run.interaction!.payload = { next_action: "retry", side_effect: "unknown", fault_id: "F-01" }
  const host = document.createElement("div")
  const root = createRoot(host)
  try {
    await act(async () => root.render(<App><AgentRunInteraction run={run} onResolved={vi.fn()} /></App>))
    expect(host.textContent).not.toContain("从失败步骤继续")
    expect(host.textContent).toContain("避免重复提交")
    const stale = waitingRun()
    stale.interaction!.kind = "business_write"
    stale.interaction!.expires_at = new Date(Date.now() - 1).toISOString()
    stale.interaction!.payload = { summary: "补录申请", arguments: { items: [{ material_name: "材料甲", password: "勿展示" }] } }
    await act(async () => root.render(<App><AgentRunInteraction key="expired" run={stale} onResolved={vi.fn()} /></App>))
    expect(host.textContent).toContain("已过期")
    expect(host.textContent).not.toContain("修改参数")
    expect(host.textContent).toContain("材料甲")
    expect(host.textContent).not.toContain("勿展示")
    expect([...host.querySelectorAll("button")].find(button => button.textContent === "核对并确认")?.disabled).toBe(true)
    expect(decideAgentRun).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
  }
})

it("reconciles a lost decision response and reuses the key only for the same decision", async () => {
  const run = waitingRun()
  const host = document.createElement("div")
  const root = createRoot(host)
  const resolved = vi.fn()
  const decide = vi.mocked(decideAgentRun).mockRejectedValue(new TypeError("offline"))
  vi.mocked(getAgentRun).mockResolvedValueOnce(run).mockResolvedValueOnce({ ...run, status: "queued", interaction: null })
  try {
    await act(async () => root.render(<App><AgentRunInteraction run={run} onResolved={resolved} /></App>))
    const retry = () => [...host.querySelectorAll("button")].find(b => b.textContent === "从失败步骤继续")?.click()
    await act(async () => retry())
    expect(getAgentRun).toHaveBeenCalledWith("run")
    expect(resolved).not.toHaveBeenCalled()
    await act(async () => retry())
    expect(decide.mock.calls[1][3]).toBe(decide.mock.calls[0][3])
    expect(resolved).toHaveBeenCalledOnce()
  } finally {
    await act(async () => root.unmount())
  }
})
