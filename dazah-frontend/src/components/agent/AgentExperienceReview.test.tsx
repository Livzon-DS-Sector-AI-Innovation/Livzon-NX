/* @vitest-environment happy-dom */

import { notifyManager, QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { decideAgentExperience } from "@/actions/agent-runtime"
import { listAgentExperiences, type AgentExperience } from "@/lib/api/agentRuntime"
import { AgentExperienceReview } from "./AgentExperienceReview"

vi.mock("@/actions/agent-runtime", () => ({ decideAgentExperience: vi.fn() }))
vi.mock("@/lib/api/agentRuntime", () => ({ listAgentExperiences: vi.fn() }))
const confirm = vi.hoisted(() => vi.fn<(options: { title: string; onOk: () => Promise<void> }) => void>())
vi.mock("antd", async (original) => ({
  ...(await original<typeof import("antd")>()),
  App: { useApp: () => ({ modal: { confirm } }) },
}))

const pending: AgentExperience = {
  source_run_id: "10000000-0000-0000-0000-000000000001",
  owner_name: "经验作者",
  status: "pending",
  revision: 8,
  updated_at: "2026-11-26T06:00:00Z",
  steps: [{ operation: "procurement.list_suppliers", label: "查询供应商清单" }],
  can_approve: true,
  can_withdraw: true,
}

let host: HTMLDivElement
let root: Root

async function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  await act(async () => root.render(
    <QueryClientProvider client={client}><AgentExperienceReview /></QueryClientProvider>,
  ))
}

function button(name: string, parent: ParentNode = host) {
  return Array.from(parent.querySelectorAll("button"))
    .find((item) => item.textContent?.trim() === name)
}

async function click(name: string, parent: ParentNode = host) {
  await vi.waitFor(() => expect(button(name, parent)).toBeDefined())
  await act(async () => button(name, parent)?.click())
}

describe("AgentExperienceReview", () => {
  beforeEach(() => {
    vi.resetAllMocks()
    notifyManager.setScheduler(queueMicrotask)
    host = document.createElement("div")
    document.body.appendChild(host)
    root = createRoot(host)
  })
  afterEach(async () => {
    await act(async () => root.unmount())
    host.remove()
  })

  it("confirms the selected revision and refreshes the approved state", async () => {
    const approved: AgentExperience = {
      ...pending, status: "approved", revision: 9, can_approve: false,
    }
    vi.mocked(listAgentExperiences)
      .mockResolvedValueOnce({ items: [pending], has_more: false })
      .mockResolvedValue({ items: [approved], has_more: false })
    vi.mocked(decideAgentExperience).mockResolvedValue({ ok: true, data: approved })
    await show()
    await vi.waitFor(() => expect(host.textContent).toContain("查询供应商清单"))
    await click("通过审核")
    expect(decideAgentExperience).not.toHaveBeenCalled()
    const confirmation = confirm.mock.calls[0]?.[0]
    if (!confirmation) throw new Error("Missing experience confirmation")
    expect(confirmation.title).toBe("通过这条经验审核")
    await act(async () => confirmation.onOk())
    await vi.waitFor(() => expect(host.textContent).toContain("已通过"))
    expect(decideAgentExperience).toHaveBeenCalledWith(pending.source_run_id, {
      revision: 8, choice: "approve",
    })
  })

  it("shows only the allowed action and confirms withdrawal", async () => {
    const withdrawn: AgentExperience = {
      ...pending, status: "withdrawn", revision: 9, can_approve: false, can_withdraw: false,
    }
    vi.mocked(listAgentExperiences)
      .mockResolvedValueOnce({ items: [{ ...pending, can_approve: false }], has_more: false })
      .mockResolvedValue({ items: [withdrawn], has_more: false })
    vi.mocked(decideAgentExperience).mockResolvedValue({ ok: true, data: withdrawn })
    await show()
    await vi.waitFor(() => expect(host.textContent).toContain("待审核"))
    expect(button("通过审核")).toBeUndefined()
    await click("撤回")
    const confirmation = confirm.mock.calls[0]?.[0]
    if (!confirmation) throw new Error("Missing experience confirmation")
    expect(confirmation.title).toBe("撤回这条经验")
    await act(async () => confirmation.onOk())
    await vi.waitFor(() => expect(host.textContent).toContain("已撤回"))
    expect(decideAgentExperience).toHaveBeenCalledWith(pending.source_run_id, {
      revision: 8, choice: "withdraw",
    })
  })
})
