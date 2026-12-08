/* @vitest-environment happy-dom */

import { act, createElement } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { App } from "antd"

import {
  AgentFloatingAssistant,
  getAgentStreamTimeoutMs,
} from "./AgentFloatingAssistant"
import type { AgentSessionDetail, AgentSessionItem, streamAgentMessage } from "@/lib/api/agent"
import * as agentApi from "@/lib/api/agent"
import type { AgentRunDetail } from "@/lib/api/agentRuntime"
import { useAgentStore } from "@/stores/agent"

const mocks = vi.hoisted(() => ({
  streamAgentMessage: vi.fn(),
  fetchAgentSessions: vi.fn(),
  fetchAgentSession: vi.fn(),
  archiveAgentSession: vi.fn(),
  decideAgentRun: vi.fn(),
}))

vi.mock("@/actions/agent-runtime", async (original) => ({
  ...(await original<typeof import("@/actions/agent-runtime")>()),
  decideAgentRun: mocks.decideAgentRun,
}))

vi.mock("@/lib/api/agent", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/agent")>()),
  streamAgentMessage: mocks.streamAgentMessage,
  fetchAgentSessions: mocks.fetchAgentSessions,
  fetchAgentSession: mocks.fetchAgentSession,
  archiveAgentSession: mocks.archiveAgentSession,
}))

describe("agent session history", () => {
  const session: AgentSessionItem = {
    id: "00000000-0000-0000-0000-000000000002",
    title: "质量偏差查询",
    channel: "feishu",
    status: "active",
    created_at: "2026-08-05T10:00:00Z",
    updated_at: "2026-08-05T11:00:00Z",
    message_count: 3,
    pending_confirmation_count: 2,
    last_message_preview: "查询本月偏差记录",
  }
  let root: Root
  let host: HTMLDivElement

  beforeEach(() => {
    useAgentStore.getState().startNewConversation()
    useAgentStore.getState().setOpen(true)
    mocks.fetchAgentSessions.mockResolvedValue({
      items: [session, { ...session, id: "empty-session", title: null, channel: "web", last_message_preview: null, pending_confirmation_count: 0 }],
      page: 1,
      page_size: 20,
      total: 2,
    })
    mocks.fetchAgentSession.mockResolvedValue({
      session,
      messages: [{ role: "assistant", content: "已恢复历史对话" }],
      confirmations: [],
    })
    host = document.createElement("div")
    document.body.append(host)
    root = createRoot(host)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    host.remove()
    useAgentStore.getState().startNewConversation()
    useAgentStore.getState().setOpen(false)
    mocks.fetchAgentSessions.mockReset()
    mocks.fetchAgentSession.mockReset()
    mocks.archiveAgentSession.mockReset()
    mocks.streamAgentMessage.mockReset()
    mocks.decideAgentRun.mockReset()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  async function openHistory() {
    await act(async () => {
      root.render(createElement(App, null, createElement(AgentFloatingAssistant)))
    })
    const historyButton = [...host.querySelectorAll("button")].find((button) => button.textContent === "历史会话")
    expect(historyButton).toBeDefined()
    expect(host.querySelector('button[aria-label="查看能力与运行"]')).toBeNull()
    expect(document.body.textContent).not.toContain("Livzon 能力与运行")
    await act(async () => historyButton?.click())
  }

  it("preserves the current conversation and draft when reopening the panel", async () => {
    useAgentStore.getState().loadConversation({ sessionId: session.id, messages: [{ role: "assistant", content: "上次回复" }] })
    useAgentStore.getState().setDraft("保留草稿")
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
    await act(async () => useAgentStore.getState().setMinimized(true))
    expect(host.querySelector('.agent-floating-assistant')).toBeNull()
    expect(host.querySelector("button")).toBeNull()
    await act(async () => useAgentStore.getState().setOpen(true))
    expect(host.querySelector('.agent-floating-assistant')).not.toBeNull()
    expect(host.textContent).toContain("上次回复")
    expect(host.querySelector("textarea")?.value).toBe("保留草稿")
    expect(useAgentStore.getState().sessionId).toBe(session.id)
    expect(useAgentStore.getState().draft).toBe("保留草稿")
  })

  it("starts a new conversation before slow archiving and preserves new messages", async () => {
    let finishArchive!: () => void
    mocks.archiveAgentSession.mockImplementation(() => new Promise<void>((resolve) => { finishArchive = resolve }))
    useAgentStore.getState().loadConversation({ sessionId: session.id, messages: [{ role: "assistant", content: "旧会话" }] })
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
    const buttons = [...host.querySelectorAll<HTMLButtonElement>(".agent-conversation-actions button")]
    expect(buttons.map((button) => button.textContent)).toEqual(["新对话", "历史会话"])
    const [newConversation] = buttons
    await act(async () => newConversation?.click())
    expect(mocks.archiveAgentSession).toHaveBeenCalledWith(session.id)
    expect(useAgentStore.getState().sessionId).toBeNull()
    expect(host.textContent).not.toContain("旧会话")
    act(() => useAgentStore.getState().addMessage({ role: "user", content: "新请求" }))
    await act(async () => finishArchive())
    expect(host.textContent).toContain("新请求")
  })

  it("reads the displayed page and filters at send time, even after navigation", async () => {
    const previousUrl = window.location.pathname + window.location.search
    window.history.replaceState(null, "", "/purchasing/supplier")
    useAgentStore.getState().setDraft("这页显示哪些记录？")
    mocks.streamAgentMessage.mockResolvedValue(undefined)
    const main = document.createElement("main")
    main.dataset.agentPage = "/purchasing/supplier"
    main.innerHTML = "<h1>供应商清单</h1>"
    document.body.append(main)
    try {
      const renderPage = (path: string, name: string, sharePage = true): void => root.render(
        createElement(App, null, createElement(AgentFloatingAssistant, {
          page: { path, name }, sharePage,
          onSharePageChange: (enabled) => renderPage(path, name, enabled),
        })),
      )
      async function sendQuestion() {
        const send = [...host.querySelectorAll("button")].find((button) => button.textContent === "发送")
        expect(send).toBeDefined()
        await act(async () => send?.click())
      }
      await act(async () => renderPage("/purchasing/supplier", "供应商管理"))
      expect(mocks.streamAgentMessage).not.toHaveBeenCalled()
      expect(host.querySelector("textarea")?.value).toBe("这页显示哪些记录？")
      expect(host.querySelector(".agent-page-sharing")?.textContent).toContain("正在共享 供应商管理 只读")
      window.history.replaceState(null, "", "/production/batches?status=open&token=private")
      main.dataset.agentPage = "/production/batches"
      main.innerHTML = "<h1>生产批次</h1><p>批号 B-01</p><button>新增批次</button>"
      await act(async () => renderPage("/production/batches", "生产批次"))
      expect(host.querySelector(".agent-page-sharing")?.textContent).toContain("正在共享 生产批次 只读")
      await sendQuestion()
      expect(mocks.streamAgentMessage).toHaveBeenCalledTimes(1)
      expect(mocks.streamAgentMessage.mock.calls.at(-1)?.[0].context).toEqual({
        entry: "floating-assistant",
        page_context: {
          route_path: "/production/batches", filters: { status: "open" },
          read_only: true,
          snapshot: { text: "生产批次\n批号 B-01", truncated: false },
        },
      })
      window.history.replaceState(null, "", "/purchasing/supplier?status=closed")
      await act(async () => useAgentStore.getState().setDraft("切页时查询"))
      await sendQuestion()
      expect(mocks.streamAgentMessage.mock.calls.at(-1)?.[0].context).toEqual({
        entry: "floating-assistant",
        page_context: { read_only: true },
      })
      window.history.replaceState(null, "", "/production/batches?status=open")
      const unshare = host.querySelector<HTMLButtonElement>('button[aria-label="停止共享当前页面"]')
      expect(unshare).not.toBeNull()
      await act(async () => unshare?.click())
      expect(host.querySelector(".agent-page-sharing")).toBeNull()
      await act(async () => useAgentStore.getState().setDraft("再看一下"))
      await sendQuestion()
      expect(mocks.streamAgentMessage).toHaveBeenCalledTimes(3)
      expect(mocks.streamAgentMessage.mock.calls.at(-1)?.[0].context).toEqual({
        entry: "floating-assistant",
      })
    } finally {
      main.remove()
      window.history.replaceState(null, "", previousUrl)
      mocks.streamAgentMessage.mockReset()
    }
  })

  it("shows the bilingual welcome until the conversation has a message", async () => {
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
    const body = host.querySelector(".agent-conversation-body")
    expect(body?.querySelector("h3")?.textContent).toMatch(/^(早上好|中午好|下午好|晚上好)，今天想处理什么？$/)
    expect(body?.querySelector('p[lang="en"]')?.textContent).toContain("What would you like to work on today?")
    expect(body?.children).toHaveLength(1)

    await act(async () => useAgentStore.getState().addMessage({ role: "user", content: "查询供应商清单" }))
    expect(body?.querySelector(".agent-user-bubble")?.textContent).toBe("查询供应商清单")
  })

  it("keeps a clarification in read-only page sharing and captures the current display", async () => {
    const previousUrl = window.location.pathname + window.location.search
    window.history.replaceState(null, "", "/energy/reports")
    const main = document.createElement("main")
    main.dataset.agentPage = "/energy/reports"
    main.innerHTML = "<h1>能源报表</h1><p>蒸汽用量 42 吨</p>"
    document.body.append(main)
    const summary = "请选择关注的指标。"
    useAgentStore.getState().loadConversation({
      sessionId: session.id,
      messages: [{ role: "assistant", content: summary, metadata: {
        clarification: { summary, options: [
          { title: "用电量", description: "查看用电趋势" },
          { title: "蒸汽量", description: "核对蒸汽报表" },
          { title: "用水量", description: "汇总各车间数据" },
        ] },
      } }],
    })
    mocks.streamAgentMessage.mockResolvedValue(undefined)
    try {
      await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant, {
        page: { path: "/energy/reports", name: "能源报表" },
      }))))
      const card = host.querySelector('[aria-label="推荐方案"]')
      const choose = [...(card?.querySelectorAll("button") ?? [])].find(
        (button) => button.textContent === "选择此方案，查看下一步",
      )
      await act(async () => card?.querySelectorAll<HTMLInputElement>('input[type="radio"]')[1]?.click())
      await act(async () => choose?.click())
      expect(mocks.streamAgentMessage).toHaveBeenCalledOnce()
      expect(mocks.streamAgentMessage.mock.calls[0]?.[0].context).toMatchObject({
        page_context: {
          read_only: true,
          route_path: "/energy/reports",
          snapshot: { text: "能源报表\n蒸汽用量 42 吨" },
        },
      })
    } finally {
      main.remove()
      window.history.replaceState(null, "", previousUrl)
    }
  })

  it("runs a reply action in read-only mode without sharing page data or the composer draft", async () => {
    useAgentStore.getState().addMessage({
      role: "assistant",
      content: "已找到自动化",
      metadata: { artifact: { type: "automation_list", queryRef: "mine" } },
    })
    useAgentStore.getState().setDraft("这条草稿还在编辑")
    mocks.streamAgentMessage.mockResolvedValueOnce(undefined)
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant, {
      page: { path: "/energy/reports", name: "能源报表" },
    }))))
    const refresh = [...host.querySelectorAll("button")].find((button) => button.textContent === "刷新列表")
    await act(async () => refresh?.click())
    expect(mocks.streamAgentMessage).toHaveBeenCalledWith(
      expect.objectContaining({
        message: "刷新并展示我的自动化列表", attachments: [],
        context: { entry: "floating-assistant", page_context: { read_only: true } },
      }),
      expect.anything(),
      expect.anything(),
    )
    expect(host.querySelector("textarea")?.value).toBe("这条草稿还在编辑")
  })

  it("renders session summaries and fallbacks without the deprecated List warning", async () => {
    const errors = vi.spyOn(console, "error")
    await openHistory()

    expect(mocks.fetchAgentSessions).toHaveBeenCalledOnce()
    expect(document.body.textContent).toContain("质量偏差查询")
    expect(document.body.textContent).toContain("查询本月偏差记录")
    expect(document.body.textContent).toContain("飞书 · 3 条消息")
    expect(document.body.textContent).toContain(new Date(session.updated_at).toLocaleString())
    expect(document.body.textContent).toContain("2 项待确认")
    expect(document.body.textContent).toContain("未命名对话")
    expect(document.body.textContent).toContain("暂无消息摘要")
    expect(document.body.textContent).toContain("网页 · 3 条消息")
    expect(errors.mock.calls.flat().join(" ")).not.toContain("[antd: List]")
  })

  it("shows a safe message if loading session history fails", async () => {
    const technicalError = "TypeError: internal history failure"
    mocks.fetchAgentSessions.mockRejectedValueOnce(new Error(technicalError))
    await openHistory()
    expect(document.body.textContent).toContain("加载历史会话失败")
    expect(document.body.textContent).not.toContain(technicalError)
    const retry = [...host.querySelectorAll("button")].find((button) => button.textContent === "重新加载")
    await act(async () => retry?.click())
    expect(host.textContent).toContain("质量偏差查询")
    expect(host.textContent).not.toContain("加载历史会话失败")
  })

  it("restores history and attachments without offering legacy confirmation actions", async () => {
    mocks.fetchAgentSession.mockResolvedValueOnce({
      session,
      messages: [{
        role: "user",
        content: "请核对历史台账",
        metadata: { attachments: [{
          filename: "历史台账.xlsx",
          content_type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          size: 1024,
          kind: "document",
        }] },
      }, { role: "assistant", content: "已恢复历史对话" }],
      confirmations: [{
        id: "00000000-0000-0000-0000-000000000001",
        operation: "identity.deliver_feishu_message",
        summary: "历史发送确认",
        risk_level: "medium",
        status: "pending",
        expires_at: "2099-08-05T12:00:00Z",
      }],
    })
    await openHistory()
    const restoreButtons = [...document.body.querySelectorAll("button")].filter(
      (button) => button.textContent === "继续对话",
    )
    expect(restoreButtons).toHaveLength(2)
    await act(async () => restoreButtons[0].click())

    expect(mocks.fetchAgentSession).toHaveBeenCalledWith(session.id)
    expect(useAgentStore.getState().sessionId).toBe(session.id)
    expect(host.textContent).toContain("已恢复历史对话")
    expect(host.textContent).toContain("历史台账.xlsx")
    expect(host.querySelector('[aria-label="待确认操作"]')).toBeNull()
    expect(host.textContent).not.toContain("确认执行")
  })

  it("preserves the active conversation if restoring history fails", async () => {
    const technical = "TypeError: internal session adapter"
    useAgentStore.getState().loadConversation({
      sessionId: "current-session", messages: [{ role: "user", content: "当前问题" }],
    })
    mocks.fetchAgentSession.mockRejectedValueOnce(new Error(technical))
    await openHistory()
    const restore = [...document.body.querySelectorAll("button")].find(button => button.textContent === "继续对话")
    expect(restore).toBeDefined()
    await act(async () => restore?.click())

    expect(mocks.fetchAgentSession).toHaveBeenCalledWith(session.id)
    expect(useAgentStore.getState().sessionId).toBe("current-session")
    expect(host.textContent).toContain("当前问题")
    expect(host.textContent).toContain("恢复历史会话失败")
    expect(document.body.textContent).not.toContain(technical)
  })

  it("folds the thinking process for a direct reply and in restored history", async () => {
    const steps = [
      { step_id: "plan-1", stage: "plan", text: "我会先核对供应商。" },
      { step_id: "query-supplement", stage: "query", text: "我会补查合同状态。" },
    ] as const
    const run = { run_id: "progress-run", message_id: "user-message", steps: [...steps] }
    mocks.streamAgentMessage.mockImplementation(async (_input, handlers) => {
      handlers.onStart({ session_id: session.id, run_id: run.run_id })
      handlers.onRunProgress(run.steps)
      handlers.onDone({ session_id: session.id, message: { role: "assistant", content: "合同有效。" } })
    })
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
    await act(async () => useAgentStore.getState().setDraft("核对供应商及合同"))
    const send = [...host.querySelectorAll("button")].find((button) => button.textContent === "发送")
    await act(async () => send?.click())
    const live = host.querySelector(".agent-run-progress")
    const liveToggle = live?.querySelector("button")
    expect(liveToggle?.getAttribute("aria-expanded")).toBe("false")
    expect(liveToggle?.getAttribute("aria-label")).toBe("已思考")
    expect(liveToggle?.textContent).toBe("已思考")
    expect(live?.textContent).toContain(steps[1].text)
    expect(live?.textContent).not.toContain("合同有效。")
    expect(host.textContent).toContain("合同有效。")

    mocks.fetchAgentSession.mockResolvedValueOnce({
      session, confirmations: [], run_progress: [run],
      messages: [{ id: run.message_id, role: "user", content: "核对供应商及合同" },
        { role: "assistant", content: "合同有效。" }],
    })
    await openHistory()
    const restore = [...host.querySelectorAll("button")].find((button) => button.textContent === "继续对话")
    await act(async () => restore?.click())
    const restored = host.querySelector(".agent-run-progress")
    const restoredToggle = restored?.querySelector("button")
    expect(restoredToggle?.getAttribute("aria-expanded")).toBe("false")
    expect(restoredToggle?.getAttribute("aria-label")).toBe("已思考")
    expect(restoredToggle?.textContent).toBe("已思考")
    expect(restored?.textContent).toContain(steps[1].text)
    expect(host.textContent).toContain("合同有效。")
  })

  it("highlights running steps and folds on the first reply while allowing reopening", async () => {
    let handlers: Parameters<typeof streamAgentMessage>[1] | undefined
    let finish: (() => void) | undefined
    mocks.streamAgentMessage.mockImplementation((_input: unknown, reply: Parameters<typeof streamAgentMessage>[1]) => {
      handlers = reply
      handlers.onStart?.({ session_id: session.id, run_id: "progress-run" })
      return new Promise<void>((resolve) => { finish = resolve })
    })
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
    await act(async () => useAgentStore.getState().setDraft("核对合同"))
    const send = [...host.querySelectorAll("button")].find((button) => button.textContent === "发送")
    await act(async () => send?.click())
    expect(host.querySelector(".agent-reply-progress")?.textContent).toBe("正在接收请求")
    expect(host.querySelector(".agent-assistant-bubble")).toBeNull()

    const query = {
      step_id: "query-1", stage: "query", text: "正在查询采购合同。", status: "started", sequence: 1,
    } as const
    const result = { ...query, text: "查询返回 1 条记录。", status: "completed", sequence: 2 } as const
    const review = {
      step_id: "review-1", stage: "review", text: "正在核对结果。", status: "started", sequence: 3,
    } as const
    const failed = { ...review, text: "核对未完成。", status: "failed", sequence: 4 } as const
    await act(async () => handlers?.onRunProgress?.([query]))
    const process = host.querySelector(".agent-run-progress")
    const toggle = process?.querySelector("button")
    const steps = process?.querySelector(".agent-disclosure")
    const reply = process?.closest(".agent-transcript")?.querySelector(".agent-transcript > .agent-disclosure")
    expect(toggle?.getAttribute("aria-expanded")).toBe("true")
    expect(toggle?.getAttribute("aria-label")).toBe("思考中")
    expect(toggle?.getAttribute("aria-controls")).toBe(steps?.id)
    expect(reply?.getAttribute("data-expanded")).toBe("false")
    expect(process?.querySelector('[aria-current="step"]')?.textContent).toBe(`${query.text}进行中`)
    expect(process?.querySelectorAll('li[data-running="true"]')).toHaveLength(1)
    expect(host.querySelector(".agent-reply-progress")).toBeNull()
    await act(async () => {
      toggle?.click()
      handlers?.onRunProgress?.([result, review])
    })
    expect(toggle?.getAttribute("aria-expanded")).toBe("false")
    expect(process?.querySelector(".agent-progress-preview")?.textContent).toBe(review.text)
    expect(process?.querySelector(".agent-progress-preview")?.getAttribute("data-running")).toBe("true")
    expect(host.querySelector('[role="status"]')?.textContent).toBe(review.text)
    await act(async () => handlers?.onRunProgress?.([result, failed]))
    expect(process?.querySelectorAll(".agent-progress-step")).toHaveLength(2)
    expect(process?.querySelector('[data-status="completed"]')?.textContent).toBe(`${result.text}已完成`)
    expect(process?.querySelector('[data-status="failed"]')?.textContent).toBe(`${failed.text}失败`)
    expect(process?.querySelector('[data-running="true"]')).toBeNull()
    await act(async () => toggle?.click())
    expect(toggle?.getAttribute("aria-expanded")).toBe("true")

    await act(async () => {
      handlers?.onDelta?.("合同有效。")
      await new Promise((resolve) => window.setTimeout(resolve, 40))
    })
    const bubble = host.querySelector(".agent-assistant-bubble")
    expect(bubble?.textContent).toContain("合同有效。")
    expect(bubble?.querySelector(".agent-stream-cursor")).toBeTruthy()
    expect(process?.querySelector('[aria-current="step"]')).toBeNull()
    expect(toggle?.getAttribute("aria-expanded")).toBe("false")
    expect(toggle?.getAttribute("aria-label")).toBe("已思考")
    expect(steps?.getAttribute("aria-hidden")).toBe("true")
    expect(steps?.querySelectorAll("li")).toHaveLength(2)
    expect(bubble?.closest(".agent-disclosure")).toBe(reply)
    expect(reply?.getAttribute("data-expanded")).toBe("true")
    expect(toggle?.textContent).toBe("已思考")
    await act(async () => toggle?.click())

    await act(async () => {
      handlers?.onDone?.({
        session_id: session.id,
        message: { id: "saved-reply", role: "assistant", content: "合同有效。" },
        pending_confirmations: [],
        tool_trace: [],
      })
      finish?.()
    })
    expect(host.querySelector(".agent-assistant-bubble")).toBe(bubble)
    expect(bubble?.querySelector(".agent-stream-cursor")).toBeNull()
    expect(toggle?.getAttribute("aria-expanded")).toBe("true")
  })

  it("ignores a history response after the user has returned to the current conversation", async () => {
    let finishRestore!: (detail: AgentSessionDetail) => void
    mocks.fetchAgentSession.mockImplementationOnce(
      () => new Promise<AgentSessionDetail>((resolve) => { finishRestore = resolve }),
    )
    useAgentStore.getState().loadConversation({
      sessionId: "current-session", messages: [{ role: "user", content: "当前问题" }],
    })
    await openHistory()
    const restore = host.querySelector<HTMLButtonElement>('button[aria-label="继续对话 质量偏差查询"]')
    await act(async () => restore?.click())
    expect(mocks.fetchAgentSession).toHaveBeenCalledWith(session.id)
    const back = [...host.querySelectorAll("button")].find(button => button.textContent === "返回对话")
    await act(async () => back?.click())
    await act(async () => finishRestore({ session, messages: [], confirmations: [] }))

    expect(useAgentStore.getState().sessionId).toBe("current-session")
    expect(host.textContent).toContain("当前问题")
    expect(host.querySelector('textarea')?.closest('footer')?.hidden).toBe(false)
  })

  it("does not add a duplicate reply when the task completes while its history is being read", async () => {
    mocks.fetchAgentSession.mockResolvedValueOnce({
      session, confirmations: [],
      active_run: { id: "run-1", message_id: "question" },
      messages: [
        { id: "question", role: "user", content: "核对合同" },
        { id: "answer", role: "assistant", content: "合同已核实。", metadata: { run_id: "run-1" } },
      ],
    })
    const request = vi.fn()
    vi.stubGlobal("fetch", request)
    await openHistory()
    const restore = host.querySelector<HTMLButtonElement>('button[aria-label="继续对话 质量偏差查询"]')
    await act(async () => restore?.click())
    expect(useAgentStore.getState().messages.map((message) => message.id)).toEqual(["question", "answer"])
    expect(request).not.toHaveBeenCalled()
    expect(mocks.streamAgentMessage).not.toHaveBeenCalled()
  })

  it("continues an interrupted reply from the current conversation without a task list", async () => {
    const question = { id: "question", role: "user", content: "核对台账" }
    const detail: AgentRunDetail = {
      id: "run-1", session_id: session.id, status: "waiting_input", version: 2, sequence: 2,
      claims: 1, tool_calls: 1, lease_until: null, steering_status: "unavailable", timeline: [],
      created_at: session.created_at, updated_at: session.updated_at, result: null, fault_code: null,
      interaction: {
        id: "recovery", kind: "recovery", revision: 2, expires_at: session.updated_at,
        payload: { next_action: "retry", diagnosis: "查询暂未完成。" },
      },
    }
    mocks.fetchAgentSession.mockResolvedValueOnce({
      session, messages: [question], active_run: { id: "run-1", message_id: question.id },
    })
    const resume = vi.spyOn(agentApi, "resumeAgentRun")
      .mockImplementationOnce(async (_run, handlers) => {
        handlers.onWaiting?.(detail)
        handlers.onDone?.({ session_id: session.id, message: { role: "assistant", content: "此次请求已暂停。" },
          pending_confirmations: [], tool_trace: [] })
      })
      .mockImplementationOnce(async (_run, handlers) => {
        handlers.onDone?.({ session_id: session.id, message: { id: "answer", role: "assistant", content: "台账已核实。" },
          pending_confirmations: [], tool_trace: [] })
      })
    mocks.decideAgentRun.mockResolvedValueOnce({ ok: true, data: { id: "run-1", status: "queued" } })

    await openHistory()
    const restore = host.querySelector<HTMLButtonElement>('button[aria-label="继续对话 质量偏差查询"]')
    await act(async () => restore?.click())
    await act(async () => vi.waitFor(() => expect(useAgentStore.getState().loading).toBe(false)))
    expect(host.querySelector('[aria-label="继续处理当前对话"]')?.textContent).toContain("查询暂未完成")
    expect([...host.querySelectorAll("button")].some((button) => button.textContent === "任务")).toBe(false)
    const retry = [...host.querySelectorAll("button")].find((button) => button.textContent === "从失败步骤继续")
    await act(async () => retry?.click())
    await act(async () => vi.waitFor(() => expect(useAgentStore.getState().loading).toBe(false)))

    expect(mocks.decideAgentRun).toHaveBeenCalledExactlyOnceWith(
      "run-1", "recovery", { choice: "retry", revision: 2, payload_hash: undefined }, expect.any(String),
    )
    expect(useAgentStore.getState().messages.map(({ content }) => content)).toEqual(["核对台账", "台账已核实。"])
    expect(resume.mock.calls.map(([run]) => run.id)).toEqual(["run-1", "run-1"])
    expect(mocks.streamAgentMessage).not.toHaveBeenCalled()
  })

  it.each(["1.0", "2.0"])("restores pending reminder version %s", async (version) => {
    const question = { id: "question", role: "user", content: "按这个安排创建提醒" }
    const detail: AgentRunDetail = {
      id: "run-1", session_id: session.id, status: "waiting_confirmation", version: 2, sequence: 2,
      claims: 1, tool_calls: 0, lease_until: null, steering_status: "unavailable", timeline: [],
      created_at: session.created_at, updated_at: session.updated_at, result: null, fault_code: null,
      interaction: {
        id: "reminder", kind: "business_write", revision: 1, expires_at: session.updated_at,
        payload: {
          operation: "agent.create_scheduled_reminder",
          operation_version: version,
          summary: version === "2.0" ? "创建并启用个人定时提醒" : "创建个人定时提醒草案",
          arguments: { title: "例行工作检查", time: "10:00", repeat: "weekdays", timezone: "Asia/Shanghai" },
          payload_hash: "reminder-arrangement-hash",
        },
      },
    }
    mocks.fetchAgentSession.mockResolvedValueOnce({
      session, messages: [question], confirmations: [], active_run: { id: "run-1", message_id: question.id },
    })
    vi.spyOn(agentApi, "resumeAgentRun")
      .mockImplementationOnce(async (_run, handlers) => {
        handlers.onWaiting?.(detail)
        handlers.onDone?.({ session_id: session.id, message: { role: "assistant", content: "" },
          pending_confirmations: [], tool_trace: [] })
      })
      .mockImplementationOnce(async (_run, handlers) => {
        handlers.onDone?.({ session_id: session.id, message: { role: "assistant", content: "已创建并启用提醒。" },
          pending_confirmations: [], tool_trace: [] })
      })
    mocks.decideAgentRun.mockResolvedValueOnce({ ok: true, data: { id: "run-1", status: "queued" } })

    await openHistory()
    const restore = host.querySelector<HTMLButtonElement>('button[aria-label="继续对话 质量偏差查询"]')
    await act(async () => restore?.click())
    await act(async () => vi.waitFor(() => expect(useAgentStore.getState().loading).toBe(false)))
    const card = host.querySelector('[aria-label="确认本次操作"]')
    expect(card?.textContent).toContain("定时提醒待确认")
    expect(card?.textContent).toContain("例行工作检查")
    expect(card?.textContent).toContain("工作日（周一至周五）")
    expect(card?.textContent).toContain("10:00（Asia/Shanghai）")
    expect(mocks.decideAgentRun).not.toHaveBeenCalled()

    const review = [...(card?.querySelectorAll("button") ?? [])].find(button => button.textContent === "核对并确认")
    if (version === "1.0") {
      expect(review).toBeUndefined()
      expect(card?.textContent).toContain("请取消本次请求后重新发起")
      return
    }
    await act(async () => review?.click())
    const confirm = await vi.waitFor(() => {
      const dialog = document.querySelector('[role="dialog"]')
      expect(dialog?.textContent).toContain("确认后立即启用")
      const button = [...(dialog?.querySelectorAll("button") ?? [])].find(button => button.textContent === "确认创建并启用")
      expect(button).toBeDefined()
      return button
    })
    expect(mocks.decideAgentRun).not.toHaveBeenCalled()
    await act(async () => confirm?.click())
    expect(mocks.decideAgentRun).toHaveBeenCalledExactlyOnceWith(
      "run-1", "reminder", { choice: "confirm", revision: 1, payload_hash: "reminder-arrangement-hash" }, expect.any(String),
    )
  })

  it("keeps history usable when permission to resume the task is revoked", async () => {
    mocks.fetchAgentSession.mockResolvedValueOnce({
      session, confirmations: [],
      active_run: { id: "run-1", message_id: "question" },
      messages: [{ id: "question", role: "user", content: "核对合同" }],
    })
    const request = vi.fn().mockResolvedValue(new Response(null, { status: 403 }))
    vi.stubGlobal("fetch", request)
    await openHistory()
    const restore = host.querySelector<HTMLButtonElement>('button[aria-label="继续对话 质量偏差查询"]')
    await act(async () => restore?.click())
    expect(host.textContent).toContain("没有执行此操作的权限")
    expect(host.textContent).not.toContain("恢复上次输入")
    expect(useAgentStore.getState().messages.map((message) => message.id)).toEqual(["question"])
    expect(useAgentStore.getState().loading).toBe(false)
    expect(mocks.streamAgentMessage).not.toHaveBeenCalled()
  })

  it("keeps the user's question and displays safe feedback if streaming cannot start", async () => {
    const technical = "TypeError: internal streaming adapter"
    useAgentStore.getState().setDraft("查询供应商清单")
    mocks.streamAgentMessage.mockRejectedValueOnce(new Error(technical))
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
    const send = [...host.querySelectorAll("button")].find((button) => button.textContent === "发送")
    await act(async () => send?.click())

    expect(mocks.streamAgentMessage).toHaveBeenCalledOnce()
    expect(useAgentStore.getState().messages.some(message => message.role === "user" && message.content.includes("供应商"))).toBe(true)
    expect(host.textContent).toContain("中枢助手请求失败")
    expect(host.textContent).not.toContain(technical)
    const restore = [...host.querySelectorAll("button")].find((button) => button.textContent === "恢复上次输入")
    await act(async () => restore?.click())
    expect(host.querySelector("textarea")?.value).toBe("查询供应商清单")
    expect(mocks.streamAgentMessage).toHaveBeenCalledOnce()
  })

  const selectionMessage = "我选择「均衡补货」（按采购周期补货），请按这个方向给出下一步方案。"
  const supplementMessage = "只核对一号仓的库存"
  const longSupplement = "补".repeat(8000)

  it.each([
    { name: "confirmation with a supplement", draft: ` ${supplementMessage} `, confirm: true,
      message: `${selectionMessage}\n补充要求：${supplementMessage}` },
    { name: "confirmation with a blank supplement", draft: "   ", confirm: true,
      message: selectionMessage },
    { name: "separate supplement with a selected option", draft: ` ${supplementMessage} `, confirm: false,
      message: supplementMessage },
    { name: "separate supplement when the combined message is too long", draft: longSupplement, confirm: false,
      message: longSupplement },
  ])("restores a clarification and can recover $name", async ({ draft, confirm, message }) => {
    const summary = "请确认补货范围。"
    mocks.fetchAgentSession.mockResolvedValueOnce({
      session,
      messages: [{
        role: "assistant", content: summary,
        metadata: { clarification: { summary, options: [
          { title: "保守补货", description: "先补安全库存" },
          { title: "均衡补货", description: "按采购周期补货" },
          { title: "集中补货", description: "覆盖较长需求周期" },
        ] } },
      }],
      confirmations: [],
    })
    mocks.streamAgentMessage.mockRejectedValueOnce(new Error("内部请求失败"))

    await openHistory()
    const restore = host.querySelector<HTMLButtonElement>('button[aria-label="继续对话 质量偏差查询"]')
    await act(async () => restore?.click())
    const card = host.querySelector('[aria-label="推荐方案"]')
    const input = card?.querySelector<HTMLInputElement>('input[aria-label="补充或重新描述需求"]')
    const send = [...(card?.querySelectorAll("button") ?? [])].find(button => button.textContent === "发送补充")
    const choose = [...(card?.querySelectorAll("button") ?? [])].find(button => button.textContent === "选择此方案，查看下一步")
    const options = card?.querySelectorAll<HTMLInputElement>('input[type="radio"]')
    expect(input).toBeDefined()
    expect(options).toHaveLength(3)
    expect(Array.from(card?.querySelectorAll('input, button') ?? []).slice(3)).toEqual([
      input,
      send,
      choose,
    ])
    expect(send?.disabled).toBe(true)
    expect(choose?.disabled).toBe(true)

    await act(async () => {
      options?.[1].click()
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, draft)
      input?.dispatchEvent(new Event("input", { bubbles: true }))
    })
    expect(options?.[1].checked).toBe(true)
    expect(send?.disabled).toBe(!draft.trim())
    expect(choose?.disabled).toBe(draft === longSupplement)
    if (draft === longSupplement) expect(card?.textContent).toContain("缩短补充内容，或单独发送补充")
    await act(async () => (confirm ? choose : send)?.click())
    expect(mocks.streamAgentMessage).toHaveBeenCalledOnce()
    expect(mocks.streamAgentMessage).toHaveBeenCalledWith(
      expect.objectContaining({ session_id: session.id, message }),
      expect.anything(),
      expect.anything(),
    )
    const recover = [...host.querySelectorAll("button")].find(button => button.textContent === "恢复上次输入")
    expect(recover).toBeDefined()
    await act(async () => recover?.click())
    expect(host.querySelector("textarea")?.value).toBe(message)
  })

  it("shows the empty state when there are no sessions", async () => {
    mocks.fetchAgentSessions.mockResolvedValue({ items: [], page: 1, page_size: 20, total: 0 })
    await openHistory()

    expect(document.body.textContent).toContain("还没有历史会话")
    expect([...document.body.querySelectorAll("button")].some(
      (button) => button.textContent === "继续对话",
    )).toBe(false)
  })
})

describe("agent stream timeout", () => {
  it("allows image analysis more time than ordinary text requests", () => {
    expect(getAgentStreamTimeoutMs([])).toBe(90_000)
    expect(
      getAgentStreamTimeoutMs([{ content_type: "image/png" }]),
    ).toBe(300_000)
  })

  let root: Root
  let host: HTMLDivElement

  beforeEach(() => {
    vi.useFakeTimers()
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
    useAgentStore.getState().startNewConversation()
    useAgentStore.getState().setOpen(true)
    host = document.createElement("div")
    document.body.append(host)
    root = createRoot(host)
    mocks.streamAgentMessage.mockImplementation(
      (_input: unknown, _handlers: unknown, options: { signal?: AbortSignal }) =>
        new Promise<void>((_resolve, reject) => {
          options.signal?.addEventListener(
            "abort",
            () => reject(new DOMException("Aborted", "AbortError")),
            { once: true },
          )
        }),
    )
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    host.remove()
    useAgentStore.getState().startNewConversation()
    useAgentStore.getState().setOpen(false)
    mocks.streamAgentMessage.mockReset()
    vi.clearAllTimers()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it("renews the wait when a step changes state and ignores a replay of the same state", async () => {
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
    await act(async () => useAgentStore.getState().setDraft("核对采购合同"))
    const send = [...host.querySelectorAll("button")].find((button) => button.textContent === "发送")
    await act(async () => send?.click())
    const handlers: Parameters<typeof streamAgentMessage>[1] = mocks.streamAgentMessage.mock.calls[0][1]
    const started = {
      step_id: "query-supplement-1", stage: "query", text: "正在补查合同。",
      status: "started", sequence: 1,
    } as const
    const completed = {
      ...started, text: "补查合同完成。", status: "completed", sequence: 2,
    } as const

    await act(async () => {
      handlers.onStart?.({ run_id: "run-1" })
      await vi.advanceTimersByTimeAsync(70_000)
      handlers.onRunProgress?.([started])
      await vi.advanceTimersByTimeAsync(25_000)
    })
    expect(useAgentStore.getState().loading).toBe(true)
    await act(async () => {
      handlers.onRunProgress?.([completed])
      await vi.advanceTimersByTimeAsync(65_000)
    })
    expect(useAgentStore.getState().loading).toBe(true)
    await act(async () => {
      handlers.onRunProgress?.([completed])
      await vi.advanceTimersByTimeAsync(25_000)
    })
    expect(host.textContent).toContain("超过 90 秒没有收到")
    expect(useAgentStore.getState().loading).toBe(false)
  })

  it("uses the extended timeout and reports when image analysis is aborted", async () => {
    await act(async () => {
      root.render(
        createElement(
          App,
          null,
          createElement(AgentFloatingAssistant),
        ),
      )
    })

    const fileInput = host.querySelector<HTMLInputElement>('input[type="file"]')
    expect(fileInput).not.toBeNull()
    Object.defineProperty(fileInput, "files", {
      configurable: true,
      value: [new File(["image-bytes"], "sample.png", { type: "image/png" })],
    })
    await act(async () => {
      fileInput!.dispatchEvent(new Event("change", { bubbles: true }))
      await Promise.resolve()
    })

    const sendButton = [...host.querySelectorAll("button")].find((button) =>
      button.textContent?.includes("发送"),
    )
    expect(sendButton).not.toBeUndefined()
    await act(async () => sendButton!.click())
    expect(mocks.streamAgentMessage).toHaveBeenCalledOnce()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(300_000)
    })

    expect(host.textContent).toContain("超过 300 秒")
    const restore = [...host.querySelectorAll("button")].find((button) => button.textContent === "恢复上次输入")
    await act(async () => restore?.click())
    expect(host.querySelector('[aria-label="待发送附件"]')?.textContent).toContain("sample.png")
    expect(mocks.streamAgentMessage).toHaveBeenCalledOnce()
  })
})
