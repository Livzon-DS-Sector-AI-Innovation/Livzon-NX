/* @vitest-environment happy-dom */

import { notifyManager } from "@tanstack/react-query"
import { App, ConfigProvider, theme } from "antd"
import { act } from "react"
import { createRoot } from "react-dom/client"
import { describe, expect, it, vi } from "vitest"
import { decideAgentRun } from "@/actions/agent-runtime"
import {
  getAgentRun, getAgentRunOverview, listAgentRuns,
  type AgentRunDetail,
} from "@/lib/api/agentRuntime"
import { AgentRunCenter } from "./AgentRunCenter"

vi.mock("@/actions/agent-runtime", () => ({ decideAgentRun: vi.fn() }))
vi.mock("@/lib/api/agentRuntime", async (original) => ({
  ...(await original<typeof import("@/lib/api/agentRuntime")>()),
  getAgentRun: vi.fn(),
  getAgentRunOverview: vi.fn(),
  listAgentRuns: vi.fn(),
}))

const waiting: AgentRunDetail = {
  id: "run-1",
  session_id: "session-1",
  status: "waiting_input",
  version: 5,
  sequence: 8,
  created_at: "2026-11-26T00:00:00Z",
  updated_at: "2026-11-26T00:00:00Z",
  fault_code: "purchase_result_unknown",
  lease_until: null,
  result: null,
  claims: 2,
  tool_calls: 1,
  timeline: [],
  interaction: {
    id: "interaction-1",
    kind: "recovery",
    revision: 2,
    expires_at: "2026-11-27T00:00:00Z",
    payload: {
      fault_id: "fault-1",
      operation_id: "action-1",
      diagnosis: "采购提交结果尚未核实。",
      next_action: "recheck",
      side_effect: "unknown",
      automatic_attempts: 3,
      budget_exhausted: true,
    },
  },
}

const overview = {
  usage: {
    open_runs: 1, running: 0, queued: 0, recovery_due: 0,
    waiting_for_user: 1, waiting_approval: 0, failed_last_day: 0,
  },
  limits: {
    open_runs: 13, concurrent_runs: 3, claims_per_run: 5,
    tool_calls_per_run: 30, execution_timeout_seconds: 300,
  },
}

function button(label: string) {
  return [...document.querySelectorAll("button")].find(
    (item) => item.textContent?.replace(/\s+/g, "") === label,
  )
}

describe("AgentRunCenter recovery handoff", () => {
  it.each([
    ["light", theme.defaultAlgorithm],
    ["dark", theme.darkAlgorithm],
  ] as const)("offers only receipt reconciliation in %s mode", async (_mode, algorithm) => {
    vi.resetAllMocks()
    notifyManager.setScheduler(queueMicrotask)
    vi.mocked(listAgentRuns).mockResolvedValue({ items: [waiting], has_more: false })
    vi.mocked(getAgentRun).mockResolvedValue(waiting)
    vi.mocked(getAgentRunOverview).mockResolvedValue(overview)
    vi.mocked(decideAgentRun).mockResolvedValue({ ok: true, data: waiting })
    const host = document.createElement("div")
    document.body.append(host)
    const root = createRoot(host)
    try {
      await act(async () => root.render(
        <ConfigProvider theme={{ algorithm, token: { motion: false } }}>
          <App><AgentRunCenter open onClose={() => {}} /></App>
        </ConfigProvider>,
      ))
      await vi.waitFor(() => expect(button("详情")).toBeDefined())
      await act(async () => button("详情")?.click())
      await vi.waitFor(() => expect(button("核对原采购申请")).toBeDefined())
      expect(document.body.textContent).toContain("故障编号 fault-1")
      expect(document.body.textContent).toContain("采购操作编号 action-1")
      expect(button("确认提交")).toBeUndefined()
      expect(button("从失败步骤继续")).toBeUndefined()
      await act(async () => button("核对原采购申请")?.click())
      expect(decideAgentRun).toHaveBeenCalledWith(
        "run-1", "interaction-1", { revision: 2, choice: "recheck", payload_hash: undefined },
        expect.any(String),
      )
    } finally {
      await act(async () => root.unmount())
      host.remove()
    }
  })
})

describe("AgentRunCenter business confirmation", () => {
  it("shows the business page and record IDs after a confirmed batch", async () => {
    vi.resetAllMocks()
    notifyManager.setScheduler(queueMicrotask)
    const completed: AgentRunDetail = {
      ...waiting, status: "completed", fault_code: null, interaction: null,
      result: {
        business: {
          record_ids: ["training-1", "training-2"],
          page_path: "/hr/training/plan-tracking",
        },
      },
    }
    vi.mocked(listAgentRuns).mockResolvedValue({ items: [completed], has_more: false })
    vi.mocked(getAgentRun).mockResolvedValue(completed)
    vi.mocked(getAgentRunOverview).mockResolvedValue(overview)
    const host = document.createElement("div")
    document.body.append(host)
    const root = createRoot(host)
    try {
      await act(async () => root.render(<App><AgentRunCenter open onClose={() => {}} /></App>))
      await vi.waitFor(() => expect(button("详情")).toBeDefined())
      await act(async () => button("详情")?.click())
      await vi.waitFor(() => {
        const link = document.querySelector('a[href="/hr/training/plan-tracking"]')
        expect(link?.textContent).toBe("查看业务记录")
        expect(document.body.textContent).toContain("复制新增记录编号")
      })
      expect(decideAgentRun).not.toHaveBeenCalled()
    } finally {
      await act(async () => root.unmount())
      host.remove()
    }
  })

  it.each([
    ["light", theme.defaultAlgorithm],
    ["dark", theme.darkAlgorithm],
  ] as const)("shows the proposed page and parameters before executing in %s mode", async (_mode, algorithm) => {
    vi.resetAllMocks()
    notifyManager.setScheduler(queueMicrotask)
    const write: AgentRunDetail = {
      ...waiting, status: "waiting_confirmation", fault_code: null,
      interaction: {
        id: "write-1", revision: 3, kind: "business_write",
        expires_at: "2026-11-27T00:00:00Z",
        payload: {
          summary: "登记生产计划基础信息", page_name: "排产计划",
          effect: "确认后将按所示参数执行业务操作。",
          arguments: { product_name: "AGENT-DEMO 模拟产品" },
          payload_hash: "a".repeat(64),
        },
      },
    }
    vi.mocked(listAgentRuns).mockResolvedValue({ items: [write], has_more: false })
    vi.mocked(getAgentRun).mockResolvedValue(write)
    vi.mocked(getAgentRunOverview).mockResolvedValue(overview)
    vi.mocked(decideAgentRun).mockResolvedValue({ ok: true, data: write })
    const host = document.createElement("div")
    document.body.append(host)
    const root = createRoot(host)
    try {
      await act(async () => root.render(
        <ConfigProvider theme={{ algorithm, token: { motion: false } }}>
          <App><AgentRunCenter open onClose={() => {}} /></App>
        </ConfigProvider>,
      ))
      await vi.waitFor(() => expect(button("详情")).toBeDefined())
      await act(async () => button("详情")?.click())
      await vi.waitFor(() => expect(button("核对并确认")).toBeDefined())
      await act(async () => button("核对并确认")?.click())
      await vi.waitFor(() => expect(button("确认执行")).toBeDefined())
      expect(document.body.textContent).toContain("排产计划")
      expect(document.body.textContent).toContain("AGENT-DEMO 模拟产品")
      expect(decideAgentRun).not.toHaveBeenCalled()
      await act(async () => button("确认执行")?.click())
      expect(decideAgentRun).toHaveBeenCalledWith(
        write.id, "write-1", { revision: 3, choice: "confirm", payload_hash: "a".repeat(64) },
        expect.any(String),
      )
    } finally {
      await act(async () => root.unmount())
      host.remove()
    }
  })
})
