/* @vitest-environment happy-dom */

import { notifyManager } from "@tanstack/react-query"
import { App, ConfigProvider, theme } from "antd"
import { act } from "react"
import { createRoot } from "react-dom/client"
import { describe, expect, it, vi } from "vitest"
import { cancelAgentRun, decideAgentRun, proposeAgentExperience } from "@/actions/agent-runtime"
import {
  enqueueAgentRun, getAgentRun, getAgentRunOverview, listAgentExperiences, listAgentRuns,
  type AgentRunDetail,
} from "@/lib/api/agentRuntime"
import { AgentRunCenter } from "./AgentRunCenter"

vi.mock("@/actions/agent-runtime", () => ({
  cancelAgentRun: vi.fn(), decideAgentRun: vi.fn(), proposeAgentExperience: vi.fn(),
}))
vi.mock("@/lib/api/agentRuntime", async (original) => ({
  ...(await original<typeof import("@/lib/api/agentRuntime")>()),
  enqueueAgentRun: vi.fn(),
  getAgentRun: vi.fn(),
  getAgentRunOverview: vi.fn(),
  listAgentExperiences: vi.fn(),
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

async function withRunCenter(check: () => Promise<void>) {
  vi.resetAllMocks()
  notifyManager.setScheduler(queueMicrotask)
  vi.mocked(listAgentRuns).mockResolvedValue({ items: [], has_more: false })
  vi.mocked(getAgentRunOverview).mockResolvedValue(overview)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  try {
    await act(async () => root.render(
      <ConfigProvider theme={{ token: { motion: false } }}>
        <App><AgentRunCenter open onClose={() => {}} /></App>
      </ConfigProvider>,
    ))
    await check()
  } finally {
    await act(async () => root.unmount())
    host.remove()
  }
}

async function click(label: string) {
  await vi.waitFor(() => expect(button(label)).toBeDefined())
  await act(async () => button(label)?.click())
}

it("shows the unverified business receipt and retries cancelling the run", async () => {
  await withRunCenter(async () => {
    const run: AgentRunDetail = {
      ...waiting,
      status: "queued",
      interaction: null,
      fault_code: "business_result_unknown",
      result: {
        business: { record_id: "training-1", page_name: "培训计划" },
        message: { content: "请先核对原记录" },
      },
      timeline: [{
        sequence: 1, kind: "recovering", occurred_at: waiting.updated_at,
        fault_code: "business_result_unknown",
      }],
    }
    vi.mocked(listAgentRuns).mockResolvedValue({ items: [run], has_more: false })
    vi.mocked(getAgentRun).mockResolvedValue(run)
    vi.mocked(cancelAgentRun)
      .mockResolvedValueOnce({ ok: false, message: "任务状态已变化，请重试" })
      .mockResolvedValueOnce({ ok: true, data: { ...run, status: "cancelled" } })
    // The query starts when the panel opens. Refresh with the configured response.
    await click("刷新列表")
    await click("详情")
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain("培训计划 · 记录编号 training-1")
      expect(document.body.textContent).toContain("请先核对原记录")
      expect(document.querySelector('[aria-label="任务事件"]')?.textContent).toContain("开始故障恢复")
    })
    await click("取消任务")
    expect(document.body.textContent).toContain("任务状态已变化，请重试")
    expect(vi.mocked(cancelAgentRun).mock.calls[0]).toEqual([run.id, expect.any(String)])
    vi.mocked(getAgentRun).mockResolvedValue({ ...run, status: "cancelled" })
    await click("取消任务")
    await vi.waitFor(() => expect(document.body.textContent).toContain("任务详情 · 已取消"))
    expect(decideAgentRun).not.toHaveBeenCalled()
  })
})

it("retains procurement fields on enqueue failure and opens the returned task after retry", async () => {
  await withRunCenter(async () => {
    vi.mocked(listAgentRuns).mockResolvedValue({ items: [waiting], has_more: false })
    vi.mocked(getAgentRun).mockResolvedValue(waiting)
    vi.mocked(enqueueAgentRun)
      .mockRejectedValueOnce(new Error("补货任务提交失败"))
      .mockResolvedValueOnce(waiting)
    await click("核对补货建议")
    const fields = { material_code: "M-2026", department: "样例部门", unit_price: "12.5" }
    for (const [name, value] of Object.entries(fields)) {
      const input = document.querySelector<HTMLInputElement>('input[id="' + name + '"]')
      expect(input).not.toBeNull()
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, value)
        input?.dispatchEvent(new Event("input", { bubbles: true }))
      })
    }
    const form = document.querySelector("form")
    await act(async () => form?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })))
    await vi.waitFor(() => expect(document.body.textContent).toContain("补货任务提交失败"))
    expect(document.querySelector<HTMLInputElement>('input[id="material_code"]')?.value).toBe("M-2026")
    await act(async () => form?.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })))
    await vi.waitFor(() => expect(getAgentRun).toHaveBeenCalledWith(waiting.id, expect.any(AbortSignal)))
    expect(enqueueAgentRun).toHaveBeenLastCalledWith({
      message: "核对物料 M-2026 的保守补货建议",
      replenishment: { ...fields, strategy: "conservative" },
    })
  })
})

it("returns from an empty task page", async () => {
  await withRunCenter(async () => {
    vi.mocked(listAgentRuns).mockImplementation(async (_status, page) => page === 1
      ? { items: [], has_more: false }
      : { items: [waiting], has_more: true })
    await click("刷新列表")
    await click("下一页")
    await vi.waitFor(() => {
      expect(document.body.textContent).toContain("第 2 页")
      expect(document.body.textContent).toContain("暂无助手任务")
    })
    expect(button("下一页")?.disabled).toBe(true)
    expect(listAgentRuns).toHaveBeenLastCalledWith(undefined, 1, expect.any(AbortSignal))
    await click("上一页")
    await vi.waitFor(() => expect(button("详情")).toBeDefined())
    expect(listAgentRuns).toHaveBeenLastCalledWith(undefined, 0, expect.any(AbortSignal))
  })
})

it("keeps experience review reachable after an extraction failure", async () => {
  await withRunCenter(async () => {
    const completed: AgentRunDetail = { ...waiting, status: "completed", interaction: null }
    vi.mocked(listAgentRuns).mockResolvedValue({ items: [completed], has_more: false })
    vi.mocked(getAgentRun).mockResolvedValue(completed)
    const experience = {
      source_run_id: completed.id, owner_name: "演练人员", revision: 1, status: "pending" as const,
      can_approve: false, can_withdraw: true, steps: [], updated_at: completed.updated_at,
    }
    vi.mocked(listAgentExperiences).mockResolvedValue({ items: [experience], has_more: false })
    vi.mocked(proposeAgentExperience)
      .mockResolvedValueOnce({ ok: false, message: "经验提取暂不可用" })
      .mockResolvedValueOnce({ ok: true, data: experience })
    await click("刷新列表")
    await click("详情")
    await click("提取经验")
    expect(document.body.textContent).toContain("经验提取暂不可用")
    await click("提取经验")
    await vi.waitFor(() => expect(listAgentExperiences).toHaveBeenCalled())
    expect(proposeAgentExperience).toHaveBeenLastCalledWith(completed.id)
    await click("返回任务")
    await vi.waitFor(() => expect(button("刷新列表")).toBeDefined())
  })
})
