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
import { findTranscriptRanges } from "./AgentConversationFind"
import { registerAgentChart } from "@/lib/agent-chart-data"

const mocks = vi.hoisted(() => ({
  streamAgentMessage: vi.fn(),
  fetchAgentSessions: vi.fn(),
  fetchAgentSession: vi.fn(),
  organizeAgentSessions: vi.fn(),
  summarizeAgentTitle: vi.fn(),
  archiveAgentSession: vi.fn(),
  decideAgentRun: vi.fn(),
  cancelAgentRun: vi.fn(),
}))

vi.mock("@/actions/agent-runtime", async (original) => ({
  ...(await original<typeof import("@/actions/agent-runtime")>()),
  decideAgentRun: mocks.decideAgentRun,
  cancelAgentRun: mocks.cancelAgentRun,
  summarizeAgentTitle: mocks.summarizeAgentTitle,
  organizeAgentSessions: mocks.organizeAgentSessions,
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
    title_generated: false,
    title_customized: false,
    pinned: false,
    history_archived: false,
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
    mocks.summarizeAgentTitle.mockReset()
    mocks.organizeAgentSessions.mockReset()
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

  it("finds literal text across inline formatting, skips hidden controls and respects block boundaries", () => {
    host.innerHTML = '<div class="agent-message-content"><p>批次<strong>[A+]</strong>核对</p>' +
      '<p>完成</p><button>批次</button><span hidden>批次</span>' +
      '<details><summary>明细</summary><p>批次</p></details></div>'
    const matches = (term: string) => findTranscriptRanges(host, term).map(range => range.toString())
    expect(matches("批次[a+]")).toEqual(["批次[A+]"])
    expect(matches("核对完成")).toEqual([])
    expect(matches("批次")).toEqual(["批次"])
    host.querySelector("details")!.open = true
    expect(matches("批次")).toEqual(["批次", "批次"])
  })

  it("opens a centered dialog without docking or resize controls and minimizes on backdrop click", async () => {
    await act(async () => root.render(<App><AgentFloatingAssistant /></App>))
    const overlay = host.querySelector<HTMLElement>('[role="dialog"][aria-modal="true"][aria-label="智能助手"]')!
    expect(overlay.querySelector('[aria-label$="停放"]')).toBeNull()
    expect(overlay.querySelector('[aria-label="调节助手宽度"]')).toBeNull()
    expect(overlay.querySelector('[aria-label="放大窗口"], [aria-label="还原窗口"], [aria-label="全屏显示"]')).toBeNull()
    const search = new KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true, cancelable: true })
    overlay.dispatchEvent(search)
    expect(search.defaultPrevented).toBe(true)
    await act(async () => overlay.click())
    expect(overlay.querySelector(".agent-floating-assistant-closing") || useAgentStore.getState().minimized).toBeTruthy()
  })

  it("fits above a narrow screen keyboard and releases viewport overrides on zoom or dismissal", async () => {
    const viewport = Object.assign(new EventTarget(), { scale: 1, height: 340, offsetTop: 18 })
    vi.stubGlobal("visualViewport", viewport)
    vi.stubGlobal("innerHeight", 720)
    vi.stubGlobal("innerWidth", 360)
    await act(async () => root.render(<App><AgentFloatingAssistant /></App>))
    const panel = host.querySelector<HTMLElement>(".agent-floating-assistant")!
    expect(panel.hasAttribute("data-compact")).toBe(true)
    expect(panel.style.getPropertyValue("--agent-visible-height")).toBe("340px")
    expect(panel.style.getPropertyValue("--agent-visible-top")).toBe("18px")
    viewport.scale = 1.5
    viewport.dispatchEvent(new Event("resize"))
    expect(panel.style.getPropertyValue("--agent-visible-height")).toBe("")
    viewport.scale = 1
    viewport.height = 720
    viewport.offsetTop = 0
    viewport.dispatchEvent(new Event("resize"))
    expect(panel.hasAttribute("data-compact")).toBe(false)
    expect(panel.style.getPropertyValue("--agent-visible-height")).toBe("700px")
    await act(async () => useAgentStore.getState().setMinimized(true))
    viewport.dispatchEvent(new Event("resize"))
    expect(panel.style.getPropertyValue("--agent-visible-height")).toBe("")
  })

  it("scopes find to the open transcript and returns focus without sending or losing a draft", async () => {
    useAgentStore.getState().loadConversation({ sessionId: session.id, messages: [
      { role: "user", content: "核对 A.1 批次" },
      { role: "assistant", content: "已核对 **a.1** 批次，另有 AB1" },
    ] })
    useAgentStore.getState().setDraft("A.1 未发送")
    await act(async () => root.render(<App><AgentFloatingAssistant /></App>))
    const composer = host.querySelector("textarea")!
    await act(async () => composer.focus())
    const press = async (element: HTMLElement, key: string, options?: KeyboardEventInit) => {
      const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...options })
      await act(async () => { element.dispatchEvent(event) })
      return event.defaultPrevented
    }
    expect(await press(composer, "f", { ctrlKey: true, isComposing: true })).toBe(false)
    expect(await press(composer, "f", { metaKey: true })).toBe(true)
    const field = host.querySelector<HTMLInputElement>('input[aria-label="查找当前对话"]')!
    expect(document.activeElement).toBe(field)
    async function typeQuery(text: string) {
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(field, text)
        field.dispatchEvent(new Event("input", { bubbles: true }))
      })
    }
    const count = () => host.querySelector(".agent-find [role=status]")?.textContent
    await typeQuery("A.1")
    expect(count()).toBe("1 / 2")
    await press(field, "Enter", { isComposing: true })
    expect(count()).toBe("1 / 2")
    await press(field, "Enter", { shiftKey: true })
    expect(count()).toBe("2 / 2")
    await press(field, "Enter")
    expect(count()).toBe("1 / 2")
    await typeQuery("未发送")
    expect(count()).toBe("无匹配")
    expect(host.querySelector<HTMLButtonElement>('[aria-label="下一处"]')?.disabled).toBe(true)
    await press(field, "Escape")
    expect(host.querySelector(".agent-find")).toBeNull()
    expect(document.activeElement).toBe(composer)
    expect(composer.value).toBe("A.1 未发送")
    expect(mocks.streamAgentMessage).not.toHaveBeenCalled()
  })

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

  it("shows a single welcome until the conversation has a message", async () => {
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
    const body = host.querySelector(".agent-conversation-body")
    expect(body?.querySelector("h3")?.textContent).toMatch(/^(早上好|中午好|下午好|晚上好)，今天想处理什么？$/)
    expect(body?.querySelector('p[lang="en"]')).toBeNull()
    expect(body?.querySelectorAll(".agent-suggestions button")).toHaveLength(4)
    expect(body?.children).toHaveLength(1)

    await act(async () => useAgentStore.getState().addMessage({ role: "user", content: "查询供应商清单" }))
    expect(body?.querySelector(".agent-user-bubble")?.textContent).toBe("查询供应商清单")
  })

  it("offers context-aware drafts without submitting or overwriting input", async () => {
    const page = { name: "供应商", path: "/purchasing/supplier" }
    await act(async () => root.render(<App><AgentFloatingAssistant page={page} /></App>))
    const suggestion = host.querySelector<HTMLButtonElement>('[aria-label="概括当前页面"]')
    expect(suggestion).toBeTruthy()
    await act(async () => suggestion?.click())
    expect(host.querySelector("textarea")?.value).toContain("当前页面")
    expect(document.activeElement).toBe(host.querySelector("textarea"))
    expect(mocks.streamAgentMessage).not.toHaveBeenCalled()
    await act(async () => useAgentStore.getState().setDraft("我的备注"))
    await act(async () => root.render(<App><AgentFloatingAssistant page={page} sharePage={false} /></App>))
    expect(host.querySelector('[aria-label="概括当前页面"]')).toBeNull()
    expect(host.querySelector("textarea")?.value).toBe("我的备注")
    await act(async () => useAgentStore.getState().setDraft(""))
    expect(host.querySelector('[aria-label="查看可用能力"]')).toBeTruthy()
  })

  it("offers editable follow-ups and feedback, and regenerates without replaying business actions", async () => {
    useAgentStore.getState().loadConversation({ sessionId: session.id, messages: [
      { id: "q", role: "user", content: "提交采购申请" },
      { id: "a", role: "assistant", content: "请核对申请。" },
    ] })
    await act(async () => root.render(<App><AgentFloatingAssistant /></App>))
    const action = (label: string) => host.querySelector<HTMLButtonElement>(`.agent-reply-actions [aria-label="${label}"]`)
    expect(action("复制回复")).toBeTruthy()
    for (const [name, snippet] of [["继续追问", "上一条回复"], ["有帮助", "有帮助"], ["需要改进", "改进"]]) {
      await act(async () => action(name)?.click())
      expect(useAgentStore.getState().draft).toContain(snippet)
      expect(document.activeElement).toBe(host.querySelector("textarea"))
      expect(mocks.streamAgentMessage).not.toHaveBeenCalled()
      expect(action("需要改进")?.disabled).toBe(true)
      await act(async () => useAgentStore.getState().setDraft(""))
    }
    await act(async () => useAgentStore.getState().setDraft("保留我的草稿"))
    mocks.streamAgentMessage.mockImplementationOnce((_input, handlers) => {
      handlers.onDone({ session_id: session.id, message: { role: "assistant", content: "新的答复" } })
    })
    await act(async () => action("重新生成")?.click())
    expect(mocks.streamAgentMessage).toHaveBeenCalledOnce()
    const request = mocks.streamAgentMessage.mock.calls[0][0]
    expect(request.message).toContain("重新回答")
    expect(request.message).not.toContain("提交采购申请")
    expect(request.context.page_context).toEqual({ read_only: true })
    expect(request.attachments).toEqual([])
    expect(request.session_id).toBe(session.id)
    expect(useAgentStore.getState().draft).toBe("保留我的草稿")
    expect(host.textContent).toContain("请核对申请。")
    expect(host.textContent).toContain("新的答复")
    expect(host.querySelectorAll('[aria-label="重新生成"]')).toHaveLength(1)
  })

  it("keeps history open and allows retry after session restoration fails", async () => {
    mocks.fetchAgentSession.mockRejectedValueOnce(new Error("TypeError: internal failure"))
    await openHistory()
    const restore = () => host.querySelector<HTMLButtonElement>('[aria-label="继续对话 质量偏差查询"]')
    await act(async () => restore()?.click())
    expect(host.textContent).toContain("恢复历史会话失败")
    expect(host.textContent).not.toContain("internal failure")
    expect(restore()).toBeTruthy()
    await act(async () => restore()?.click())
    expect(host.textContent).toContain("已恢复历史对话")
    expect(host.textContent).not.toContain("恢复历史会话失败")
  })

  it("shows verified metric gaps and prevents charting unknown units", async () => {
    mocks.fetchAgentSession.mockResolvedValueOnce({
      session, messages: [{ role: "assistant", content: "仅取得小计", metadata: { query_sources: [{
        operation: "energy.get_electricity_trend", result_kind: "statistics",
        metrics: [{ kind: "electricity", month: "2026-09-01", through: "2026-09-30", source: "日用量第6列",
          revision: "revision01", source_digest: "a".repeat(64), version: "1", generated_at: "2026-10-01T00:00:00Z", status: "invalid",
          valid: 29, expected: 30, values: { 用电量: 125 }, issues: ["单位未核实"], missing_dates: ["2026-09-05"] }],
      }] } }],
    })
    await openHistory()
    await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="继续对话 质量偏差查询"]')?.click())
    expect(host.textContent).toContain("单位未核实")
    expect(host.textContent).toContain("2026-09-05")
    expect(host.textContent).toContain("a".repeat(64))
    expect(host.textContent).toContain("125")
    expect(host.querySelector(".agent-result-tools")?.textContent).not.toContain("图表")
  })

  it("shows verified and incomplete sources without exposing raw parameters or trusting contradictory counts", async () => {
    const source = {
      operation: "sample.list", result_kind: "records", label: "供应商清单",
      rows_returned: 4, total: 12, rows_presented: 2, arguments: "不应展示的原始参数",
      coverage: { status: "timeout", pages_read: 2, rows_read: 4, next_page: 3 },
    }
    mocks.fetchAgentSession.mockResolvedValueOnce({
      session,
      messages: [{ role: "assistant", content: "已核对部分记录", metadata: { query_sources: [
        source, null, { ...source, rows_returned: -1 },
        { ...source, label: "不可信来源", coverage: { ...source.coverage, status: "complete" } },
        { ...source, label: "部门统计", total: 4, presentation: "grouped", rows_presented: 0,
          coverage: { status: "complete", pages_read: 2, rows_read: 4 } },
      ] } }],
    })
    await openHistory()
    await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="继续对话 质量偏差查询"]')?.click())
    const details = host.querySelector(".agent-query-sources")
    expect(details?.querySelector("summary")?.textContent).toContain("部分范围待核实")
    expect(details?.querySelectorAll("li")).toHaveLength(2)
    expect(details?.textContent).toContain("第 3 页起待查")
    expect(details?.textContent).toContain("用于回答的明细 2 条")
    expect(details?.textContent).toContain("已读完全部分页")
    expect(details?.textContent).toContain("按组汇总")
    expect(details?.textContent).not.toMatch(/不可信来源|原始参数|sample.list|明细 0 条/)
  })

  it("shows source scope on completion and leaves legacy messages readable", async () => {
    mocks.streamAgentMessage.mockImplementationOnce(async (_input, handlers: Parameters<typeof streamAgentMessage>[1]) => {
      handlers.onDone?.({
        session_id: session.id, pending_confirmations: [], tool_trace: [],
        message: { role: "assistant", content: "当前页没有记录。", metadata: { query_sources: [
          { operation: "legacy.query", result_kind: "records", page: 4, rows_returned: 0, total: 8 },
          { operation: "sample.get", result_kind: "knowledge", offset: 0, next_offset: 55 },
        ] } },
      })
    })
    useAgentStore.getState().setDraft("核对第 4 页")
    await act(async () => root.render(<App><AgentFloatingAssistant /></App>))
    await act(async () => host.querySelector<HTMLButtonElement>(".agent-send-button")?.click())
    expect(host.querySelector(".agent-query-sources")?.textContent).toContain("第 4 页 · 仅覆盖部分范围")
    expect(host.textContent).toContain("知识资料")
    expect(host.textContent).not.toContain("已读完全部分页")
  })

  it("prepares a scoped continuation only for a single, resumable last query", async () => {
    const source = {
      operation: "sample.list", result_kind: "records", label: "供应商清单",
      rows_returned: 4, total: 12, page: 1, page_size: 2,
      coverage: { status: "budget_exhausted", pages_read: 2, rows_read: 4, next_page: 3 },
    }
    const message = { role: "assistant" as const, content: "已核对部分记录", metadata: { query_sources: [source] } }
    useAgentStore.getState().loadConversation({ sessionId: session.id, messages: [message, message] })
    await act(async () => root.render(<App><AgentFloatingAssistant /></App>))
    const next = host.querySelectorAll<HTMLButtonElement>(".agent-query-sources button")
    expect(next).toHaveLength(1)
    await act(async () => next[0].click())
    expect(useAgentStore.getState().draft).toContain("同一来源第 3 页，每页 2 条")
    expect(mocks.streamAgentMessage).not.toHaveBeenCalled()
    expect(host.querySelector(".agent-query-sources button")).toBeNull()
    const page = { ...source, page: 3, rows_returned: 2, coverage: undefined }
    await act(async () => useAgentStore.getState().loadConversation({
      sessionId: session.id, messages: [{ ...message, metadata: { query_sources: [page] } }],
    }))
    await act(async () => host.querySelector<HTMLButtonElement>(".agent-query-sources button")?.click())
    expect(useAgentStore.getState().draft).toContain("同一来源第 4 页，每页 2 条")
    await act(async () => useAgentStore.getState().loadConversation({
      sessionId: session.id, messages: [{ ...message, metadata: { query_sources: [{ ...page, page: 6 }] } }],
    }))
    expect(host.querySelector(".agent-query-sources button")).toBeNull()
  })

  it("preserves overlong input and blocks submission with Enter or the send button", async () => {
    const text = "核".repeat(8001)
    useAgentStore.getState().setDraft(text)
    await act(async () => root.render(<App><AgentFloatingAssistant /></App>))
    expect(host.querySelector<HTMLButtonElement>(".agent-send-button")?.disabled).toBe(true)
    const input = host.querySelector("textarea")
    expect(input?.getAttribute("aria-invalid")).toBe("true")
    await act(async () => {
      input?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }))
    })
    expect(mocks.streamAgentMessage).not.toHaveBeenCalled()
    expect(input?.value).toBe(text)
    await act(async () => useAgentStore.getState().setDraft(text.slice(1)))
    expect(host.querySelector<HTMLButtonElement>(".agent-send-button")?.disabled).toBe(false)
  })

  it("ignores stale filter results and preserves the new view on retry", async () => {
    await openHistory()
    let release!: (value: unknown) => void
    mocks.fetchAgentSessions.mockReturnValueOnce(new Promise(resolve => { release = resolve }))
      .mockResolvedValueOnce({ items: [], total: 0, page: 1, page_size: 20 })
    const view = (name: string) => [...host.querySelectorAll(".ant-segmented-item-label")]
      .find(item => item.textContent === name) as HTMLElement
    await act(async () => view("已置顶").click())
    await act(async () => view("已归档").click())
    expect(mocks.fetchAgentSessions).toHaveBeenLastCalledWith(1, 20, { view: "archived" })
    await act(async () => release({ items: [session], page: 1, total: 1, page_size: 20 }))
    expect(host.textContent).toContain("还没有归档会话")
    expect(host.textContent).not.toContain(session.title)
  })

  it("references one prior question by id for one turn without copying it to the draft", async () => {
    mocks.fetchAgentSessions.mockResolvedValueOnce({
      items: [{ ...session, channel: "web" }], page: 1, page_size: 20, total: 1,
    })
    const request = vi.fn().mockResolvedValueOnce(Response.json([{
      message_id: "source-id", text: "前一个问题", created_at: session.created_at,
    }]))
    vi.stubGlobal("fetch", request)
    mocks.streamAgentMessage.mockResolvedValue(undefined)
    useAgentStore.getState().setDraft("接着分析")
    await openHistory()
    await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="引用问题 质量偏差查询"]')!.click())
    await act(async () => document.querySelector<HTMLButtonElement>(".agent-reference-option")!.click())
    expect(useAgentStore.getState().draft).toBe("接着分析")
    await act(async () => host.querySelector<HTMLButtonElement>(".agent-send-button")!.click())
    const sent = mocks.streamAgentMessage.mock.calls[0][0]
    expect(sent.personal_context).toEqual({ skip_memory: false, reference_message_id: "source-id" })
    expect(JSON.stringify(sent)).not.toContain("前一个问题")
    await act(async () => useAgentStore.getState().setDraft("另一个问题"))
    await act(async () => host.querySelector<HTMLButtonElement>(".agent-send-button")!.click())
    expect(mocks.streamAgentMessage.mock.calls[1][0]).not.toHaveProperty("personal_context")
  })

  it("previews explicit memory locally and never submits a save command as a task", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      items: [], version: 1, mode: "explicit_only", effective_mode: "explicit_only", enabled: true, ceiling: "explicit_only",
    })))
    useAgentStore.getState().setDraft("记住：回答先列要点")
    await act(async () => root.render(<App><AgentFloatingAssistant /></App>))
    await act(async () => host.querySelector<HTMLButtonElement>(".agent-send-button")!.click())
    expect(document.querySelector<HTMLInputElement>('[aria-label="记忆内容"]')?.value).toBe("回答先列要点")
    const panel = document.querySelector(".agent-memory-panel")!
    expect(panel.querySelector('input[type="checkbox"]')).toBeNull()
    expect(panel.textContent).toContain("记忆模式")
    expect(panel.textContent).toContain("当前策略不允许开启自动记忆")
    expect(panel.textContent).toContain("暂停记忆")
    expect(mocks.streamAgentMessage).not.toHaveBeenCalled()
    const auto = [...document.querySelectorAll(".agent-memory-panel label")]
      .find(label => label.textContent === "自动记忆")
    expect(auto?.querySelector("input")?.disabled).toBe(true)
  })

  it("keeps the current conversation on delete failure and preserves its draft on success", async () => {
    useAgentStore.getState().loadConversation({ sessionId: session.id, messages: [] })
    useAgentStore.getState().setDraft("待发送的草稿")
    await openHistory()
    expect(host.querySelector('[aria-label="删除 质量偏差查询"]')).toBeNull()
    mocks.fetchAgentSessions.mockResolvedValueOnce({
      items: [{ ...session, history_archived: true, pending_confirmation_count: 0 }],
      total: 1, page: 1, page_size: 20,
    }).mockResolvedValueOnce({ items: [], total: 0, page: 1, page_size: 20 })
    const archived = [...host.querySelectorAll<HTMLElement>(".ant-segmented-item-label")]
      .find(item => item.textContent === "已归档")!
    await act(async () => archived.click())
    await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="删除 质量偏差查询"]')!.click())
    expect(mocks.organizeAgentSessions).not.toHaveBeenCalled()
    const confirm = () => [...document.querySelectorAll<HTMLButtonElement>('[role="dialog"]:not(.agent-window-overlay) button')]
      .find(item => item.textContent === "确认删除")!
    mocks.organizeAgentSessions.mockResolvedValueOnce({ ok: false, message: "保存失败" })
      .mockResolvedValueOnce({ ok: true, data: 1 })
    await act(async () => confirm().click())
    expect(useAgentStore.getState().sessionId).toBe(session.id)
    await act(async () => confirm().click())
    expect(mocks.organizeAgentSessions).toHaveBeenLastCalledWith({ action: "delete", session_ids: [session.id] })
    expect(mocks.fetchAgentSessions).toHaveBeenLastCalledWith(1, 20, { view: "archived" })
    expect(useAgentStore.getState()).toMatchObject({ sessionId: null, draft: "待发送的草稿" })
    expect(host.textContent).toContain("还没有归档会话")
  })

  it("blocks deletion of archived sessions with pending confirmations", async () => {
    await openHistory()
    mocks.fetchAgentSessions.mockResolvedValueOnce({
      items: [{ ...session, history_archived: true }], total: 1, page: 1, page_size: 20,
    })
    await act(async () => [...host.querySelectorAll<HTMLElement>(".ant-segmented-item-label")]
      .find(item => item.textContent === "已归档")!.click())
    await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="删除 质量偏差查询"]')!.click())
    const confirm = [...document.querySelectorAll<HTMLButtonElement>('[role="dialog"]:not(.agent-window-overlay) button')]
      .find(item => item.textContent === "确认删除")!
    expect(confirm.disabled).toBe(true)
    expect(document.querySelector('[role="dialog"]:not(.agent-window-overlay)')?.textContent).toContain("请先处理待确认事项")
    expect(mocks.organizeAgentSessions).not.toHaveBeenCalled()
  })

  it("uses the same scrollbar for conversation history and the transcript", async () => {
    await openHistory()
    const history = host.querySelector(".agent-history")?.parentElement
    const transcript = host.querySelector('[aria-label="对话记录"]')
    expect(history?.className).toContain("assistantScroll")
    expect(transcript?.className).toContain("assistantScroll")
  })

  it("keeps selected sessions after failed batch updates and retries the same ids", async () => {
    await openHistory()
    mocks.organizeAgentSessions.mockResolvedValueOnce({ ok: false, message: "整理失败" })
      .mockResolvedValueOnce({ ok: true, data: 2 })
    const button = (name: string) => [...host.querySelectorAll("button")]
      .find(el => el.textContent?.replace(/\s/g, "") === name)!
    await act(async () => button("批量管理").click())
    await act(async () => host.querySelector<HTMLInputElement>(".agent-history-batch input")!.click())
    await act(async () => button("归档").click())
    expect(host.querySelectorAll(".agent-history-record[data-checked]")).toHaveLength(2)
    await act(async () => button("归档").click())
    expect(mocks.organizeAgentSessions).toHaveBeenCalledTimes(2)
    for (const [payload] of mocks.organizeAgentSessions.mock.calls) {
      expect(payload).toMatchObject({ action: "archive", session_ids: [session.id, "empty-session"] })
    }
    expect(host.querySelector(".agent-history-batch")).toBeNull()
  })

  it("searches earlier messages on the server and retries without scanning every page", async () => {
    mocks.fetchAgentSessions.mockResolvedValueOnce({ items: [session], total: 2, page: 1, page_size: 1 })
      .mockRejectedValueOnce(new Error("TypeError: offline"))
      .mockResolvedValueOnce({
        items: [{ ...session, id: "older", title: "上月培训", match_preview: "这是旧批次" }],
        total: 1, page: 1, page_size: 20,
      })
    await openHistory()
    const search = host.querySelector<HTMLInputElement>('input[aria-label="搜索历史会话"]')!
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(search, "旧批次")
      search.dispatchEvent(new Event("input", { bubbles: true }))
    })
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 350)) })
    expect(mocks.fetchAgentSessions).toHaveBeenLastCalledWith(1, 20, { q: "旧批次" })
    expect(host.textContent).toContain("加载历史会话失败")
    expect(host.textContent).not.toContain("没有匹配的会话")
    await act(async () => [...host.querySelectorAll("button")].find(button => button.textContent === "重新加载")?.click())
    expect(mocks.fetchAgentSessions).toHaveBeenLastCalledWith(1, 20, { q: "旧批次" })
    expect(host.querySelector("mark")?.textContent).toBe("旧批次")
    expect(search.value).toBe("旧批次")
    expect(host.textContent).toContain("上月培训")
    expect(host.textContent).not.toContain("质量偏差查询")
    await act(async () => { search.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })) })
    expect(host.textContent).toContain("质量偏差查询")
  })

  it("only offers references from the shared page and leaves email addresses and IME input alone", async () => {
    const previousUrl = window.location.pathname + window.location.search
    window.history.replaceState(null, "", "/production/batches")
    const main = document.createElement("main")
    main.dataset.agentPage = "/production/batches"
    main.innerHTML = '<table><tbody><tr><td>编号</td><td>B-01</td></tr><tr data-agent-private><td>内部</td><td>B-02</td></tr></tbody></table>'
    document.body.append(main)
    try {
      const render = (sharePage: boolean) => root.render(<App><AgentFloatingAssistant
        page={{ path: "/production/batches", name: "生产批次" }} sharePage={sharePage} /></App>)
      await act(async () => render(true))
      const input = host.querySelector("textarea")!
      async function type(text: string) {
        await act(async () => {
          Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(input, text)
          input.setSelectionRange(text.length, text.length)
          input.dispatchEvent(new Event("input", { bubbles: true }))
        })
      }
      await type("demo@example")
      expect(host.querySelector('[role="listbox"]')).toBeNull()
      await type("请核对 @")
      const options = host.querySelector('[role="listbox"]')
      expect(options?.textContent).toContain("B-01")
      expect(options?.textContent).not.toContain("B-02")
      await act(async () => { input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", isComposing: true, bubbles: true })) })
      expect(input.value).toBe("请核对 @")
      await act(async () => render(false))
      expect(host.querySelector('[role="listbox"]')).toBeNull()
      expect(mocks.streamAgentMessage).not.toHaveBeenCalled()
    } finally {
      main.remove()
      window.history.replaceState(null, "", previousUrl)
    }
  })

  it("only titles the first persisted reply and keeps the cached title in history", async () => {
    mocks.summarizeAgentTitle.mockResolvedValue({ ok: true, data: "质量偏差核对" })
    mocks.streamAgentMessage.mockImplementation(async (_, handlers) => {
      handlers.onDone({ session_id: session.id, message: { id: crypto.randomUUID(), role: "assistant", content: "核对完成" } })
    })
    await act(async () => root.render(<App><AgentFloatingAssistant /></App>))
    for (const draft of ["核对本月质量偏差", "后续话题"]) {
      await act(async () => useAgentStore.getState().setDraft(draft))
      await act(async () => host.querySelector<HTMLButtonElement>(".agent-send-button")?.click())
    }
    await openHistory()
    expect(host.querySelector(".agent-history-title")?.textContent).toBe("质量偏差核对")
    expect(mocks.summarizeAgentTitle).toHaveBeenCalledExactlyOnceWith(session.id)
  })

  it("keeps an older title on failure and permits a manual retry", async () => {
    mocks.summarizeAgentTitle.mockResolvedValueOnce({ ok: false, message: "总结暂不可用" })
      .mockResolvedValueOnce({ ok: true, data: "本月质量偏差" })
    await openHistory()
    const action = () => host.querySelector<HTMLButtonElement>('[aria-label="AI 总结标题 质量偏差查询"]')
    await act(async () => action()?.click())
    expect(host.querySelector(".agent-history-title")?.textContent).toBe("质量偏差查询")
    await act(async () => action()?.click())
    expect(host.querySelector(".agent-history-title")?.textContent).toBe("本月质量偏差")
    expect(action()).toBeNull()
  })

  it("reaches older sessions and retries the failed page without losing existing results", async () => {
    mocks.fetchAgentSessions.mockResolvedValueOnce({ items: [session], total: 2, page: 1, page_size: 1 })
      .mockRejectedValueOnce(new Error("TypeError: offline"))
      .mockResolvedValueOnce({
        items: [{ ...session, id: "older", title: "上月培训" }], total: 2, page: 2, page_size: 1,
      })
    await openHistory()
    const loadMore = () => [...host.querySelectorAll("button")].find((b) => b.textContent === "加载更多")
    await act(async () => loadMore()?.click())
    expect(host.textContent).toContain("质量偏差查询")
    expect(host.textContent).toContain("加载历史会话失败")
    await act(async () => loadMore()?.click())
    expect(mocks.fetchAgentSessions).toHaveBeenLastCalledWith(2, 1)
    expect(host.textContent).toContain("上月培训")
    expect(loadMore()).toBeUndefined()
  })

  it("updates open page references and sharing preview when data arrives", async () => {
    const previousUrl = window.location.pathname + window.location.search
    window.history.replaceState(null, "", "/energy")
    const main = document.createElement("main")
    main.dataset.agentPage = "/energy"
    document.body.append(main)
    try {
      await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant, {
        page: { path: "/energy", name: "能源管理" },
      }))))
      const click = async (label: string) => {
        await act(async () => host.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)?.click())
      }
      await click("引用上下文")
      await act(async () => {
        main.innerHTML = "<table><tr><td>蒸汽</td><td>42</td></tr></table>"
        await new Promise(resolve => setTimeout(resolve, 250))
      })
      expect(host.querySelector('[role="listbox"]')?.textContent).toContain("蒸汽 | 42")
      await click("引用上下文")
      await click("查看共享范围 能源管理")
      await act(async () => {
        main.querySelector("tr")!.lastElementChild!.textContent = "76"
        await new Promise(resolve => setTimeout(resolve, 250))
      })
      expect(document.querySelector(".agent-local-preview")?.textContent).toContain("蒸汽 | 76")
      const chart = document.createElement("div")
      main.append(chart)
      let value = 45
      let finished: (() => void) | undefined
      await act(async () => {
        registerAgentChart({
          getDom: () => chart,
          isDisposed: () => false,
          getOption: () => ({ series: [{ name: "电量", data: [value] }] }),
          on: (event, callback) => { if (event === "finished") finished = callback },
        })
        await new Promise(resolve => setTimeout(resolve, 250))
      })
      expect(document.querySelector(".agent-local-preview")?.textContent).toContain("电量：1=45")
      await act(async () => {
        value = 68
        finished?.()
        await new Promise(resolve => setTimeout(resolve, 250))
      })
      expect(document.querySelector(".agent-local-preview")?.textContent).toContain("电量：1=68")
    } finally {
      main.remove()
      window.history.replaceState(null, "", previousUrl)
    }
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
    await act(async () => restoredToggle?.click())
    expect([...host.querySelectorAll(".agent-progress-step-text")].map(item => item.textContent))
      .toEqual(steps.map(step => step.text))
    expect(restored?.querySelectorAll("button")).toHaveLength(1)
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
    expect(process?.querySelectorAll(".agent-progress-step")).toHaveLength(1)
    expect(process?.querySelector('[data-status="failed"]')?.textContent).toBe(`${failed.text}失败`)
    expect(process?.querySelector('[data-running="true"]')).toBeNull()
    await act(async () => toggle?.click())
    expect(toggle?.getAttribute("aria-expanded")).toBe("true")
    expect(process?.querySelectorAll("button")).toHaveLength(1)
    expect(process?.querySelector('[data-status="completed"]')).toBeNull()
    expect(process?.querySelector('[data-status="failed"]')?.textContent).toBe(`${failed.text}失败`)

    await act(async () => {
      handlers?.onDelta?.("合同有效。")
      await new Promise((resolve) => window.setTimeout(resolve, 40))
    })
    const bubble = host.querySelector(".agent-assistant-bubble")
    expect(bubble?.textContent).toContain("合同有效。")
    expect(bubble?.querySelector(".agent-stream-cursor")).toBeTruthy()
    expect(host.querySelector(".agent-reply-actions")).toBeNull()
    expect(process?.querySelector('[aria-current="step"]')).toBeNull()
    expect(toggle?.getAttribute("aria-expanded")).toBe("false")
    expect(toggle?.getAttribute("aria-label")).toBe("已思考")
    expect(steps?.getAttribute("aria-hidden")).toBe("true")
    expect(bubble?.closest(".agent-disclosure")).toBe(reply)
    expect(reply?.getAttribute("data-expanded")).toBe("true")
    expect(toggle?.textContent).toBe("已思考")
    await act(async () => toggle?.click())
    expect(steps?.querySelectorAll("li")).toHaveLength(2)
    expect(steps?.querySelector('[data-status="completed"]')?.textContent).toBe(`${result.text}已完成`)
    expect(steps?.querySelector('[data-status="failed"]')?.textContent).toBe(`${failed.text}失败`)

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

  it("refreshes the current conversation without losing a draft", async () => {
    useAgentStore.getState().loadConversation({ sessionId: session.id, messages: [] })
    useAgentStore.getState().setDraft("暂存")
    await openHistory()
    await act(async () => host.querySelector<HTMLButtonElement>(".agent-history-current button")?.click())
    expect(host.textContent).toContain("已恢复历史对话")
    expect(useAgentStore.getState().draft).toBe("暂存")
  })

  it("continues an interrupted reply from the current conversation without a task list", async () => {
    const question = { id: "question", role: "user", content: "核对台账" }
    const detail: AgentRunDetail = {
      id: "run-1", session_id: session.id, status: "waiting_input", version: 2, sequence: 2,
      claims: 1, tool_calls: 1, lease_until: null, steering_status: "unavailable", timeline: [],
      created_at: session.created_at, updated_at: session.updated_at, result: null, fault_code: null,
      interaction: {
        id: "recovery", kind: "recovery", revision: 2, expires_at: new Date(Date.now() + 60000).toISOString(),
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
        id: "reminder", kind: "business_write", revision: 1, expires_at: new Date(Date.now() + 60000).toISOString(),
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
    expect(card?.textContent).not.toContain("站内待办")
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
      const dialog = document.querySelector('[role="dialog"]:not(.agent-window-overlay)')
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

  it("reconnects to the accepted run without sending the user's request again", async () => {
    useAgentStore.getState().setDraft("核对台账")
    mocks.streamAgentMessage.mockImplementationOnce(async (_, handlers) => {
      handlers.onStart({ run_id: "existing", session_id: session.id })
      throw new TypeError("offline")
    })
    const resume = vi.spyOn(agentApi, "resumeAgentRun").mockImplementationOnce(async (_, handlers) => {
      handlers.onDone?.({ session_id: session.id, message: { role: "assistant", content: "核对完毕" },
        pending_confirmations: [], tool_trace: [] })
    })
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
    const click = (label: string) => [...host.querySelectorAll("button")].find(b => b.textContent === label)?.click()
    await act(async () => click("发送"))
    await act(async () => click("重新连接"))
    expect(resume.mock.calls[0][0]).toEqual({ id: "existing" })
    expect(host.textContent).toContain("核对完毕")
    expect(mocks.streamAgentMessage).toHaveBeenCalledOnce()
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
    { name: "Unicode supplement", draft: "😀".repeat(6000), confirm: true,
      message: `${selectionMessage}\n补充要求：${"😀".repeat(6000)}` },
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

  it.each(["cancelled", "completed", "unknown"])("checks the server stop result %s before reporting success", async (status) => {
    let finish!: () => void
    mocks.cancelAgentRun.mockImplementationOnce(() => new Promise((resolve) => {
      finish = () => resolve(status === "unknown" ? { ok: false } : { ok: true, data: { id: "run-1", status } })
    }))
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
    await act(async () => useAgentStore.getState().setDraft("核对"))
    const click = (label: string) => [...host.querySelectorAll("button")].find(b => b.textContent === label)?.click()
    await act(async () => click("发送"))
    await act(async () => mocks.streamAgentMessage.mock.calls[0][1].onStart({ run_id: "run-1", session_id: "s" }))
    await act(async () => click("停止生成"))
    expect(host.textContent).toContain("正在停止")
    expect(host.textContent).not.toContain("编辑消息")
    expect(host.textContent).not.toContain("已停止生成")
    await act(async () => finish())
    expect(host.textContent).toContain(status === "cancelled" ? "已停止生成"
      : status === "unknown" ? "停止结果待核实" : "查看任务结果")
    expect(host.textContent?.includes("编辑消息")).toBe(status === "cancelled")
  })

  it("edits only the stopped question, keeps the composer draft and submits a new read-only turn", async () => {
    const render = (sharePage: boolean) => root.render(
      <App><AgentFloatingAssistant page={{ path: "/", name: "生产管理" }} sharePage={sharePage} /></App>,
    )
    await act(async () => render(true))
    const button = (label: string) => [...host.querySelectorAll("button")].find(b => b.textContent === label)
    const click = async (label: string) => act(async () => button(label)?.click())
    const editor = () => host.querySelector<HTMLTextAreaElement>('textarea[aria-label="编辑已发送的消息"]')
    const change = async (value: string) => act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(editor(), value)
      editor()?.dispatchEvent(new Event("input", { bubbles: true }))
    })
    await act(async () => useAgentStore.getState().setDraft("查询生产记录"))
    await click("发送")
    await act(async () => mocks.streamAgentMessage.mock.calls[0][1].onStart({ run_id: "run-1", session_id: "s" }))
    await act(async () => useAgentStore.getState().setDraft("我的下一条草稿"))
    mocks.cancelAgentRun.mockResolvedValueOnce({ ok: true, data: { id: "run-1", status: "cancelled" } })
    await click("停止生成")
    await click("编辑消息")
    expect(editor()?.value).toBe("查询生产记录")
    await change("先不发送")
    await click("取消编辑")
    expect(editor()).toBeNull()
    expect(mocks.streamAgentMessage).toHaveBeenCalledOnce()
    await click("编辑消息")
    expect(editor()?.value).toBe("查询生产记录")
    await change("  ")
    expect(button("重新发送")?.disabled).toBe(true)
    await change("😀".repeat(8001))
    expect(button("重新发送")?.disabled).toBe(true)
    await act(async () => render(false))
    await change("只查本周")
    await click("重新发送")
    expect(mocks.streamAgentMessage).toHaveBeenCalledTimes(2)
    expect(mocks.streamAgentMessage.mock.calls[1][0]).toMatchObject({
      session_id: "s", message: "只查本周", context: { page_context: { read_only: true } },
    })
    expect(useAgentStore.getState().draft).toBe("我的下一条草稿")
    expect(useAgentStore.getState().messages.filter(m => m.role === "user").map(m => m.content))
      .toEqual(["查询生产记录", "只查本周"])
    expect(button("编辑消息")).toBeUndefined()
  })

  it("resends the original file and session when stop precedes the run acknowledgement", async () => {
    let acknowledge!: () => void
    mocks.streamAgentMessage.mockImplementationOnce((_input, handlers) => new Promise<void>(resolve => {
      acknowledge = () => {
        handlers.onStart({ run_id: "late", session_id: "original-session" })
        resolve()
      }
    }))
    mocks.cancelAgentRun.mockResolvedValueOnce({ ok: true, data: { id: "late", status: "cancelled" } })
    await act(async () => root.render(<App><AgentFloatingAssistant /></App>))
    const attach = async (filename: string) => {
      const input = host.querySelector<HTMLInputElement>('input[type="file"]')
      if (!input) throw new Error("未找到附件输入框")
      Object.defineProperty(input, "files", {
        configurable: true, value: [new File(["image-bytes"], filename, { type: "image/png" })],
      })
      await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })) })
    }
    const click = async (label: string) => act(async () => [...host.querySelectorAll("button")]
      .find(button => button.textContent === label)?.click())
    await attach("original.png")
    await click("发送")
    await click("停止生成")
    await act(async () => acknowledge())
    await attach("draft.png")
    await click("编辑消息")
    const editor = host.querySelector<HTMLTextAreaElement>('textarea[aria-label="编辑已发送的消息"]')
    expect(editor?.value).toBe("请分析这些附件")
    await act(async () => {
      editor?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", shiftKey: true, bubbles: true }))
    })
    expect(mocks.streamAgentMessage).toHaveBeenCalledOnce()
    await act(async () => {
      editor?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }))
    })
    const requests = mocks.streamAgentMessage.mock.calls
    expect(requests[1][0].session_id).toBe("original-session")
    expect(requests[1][0].attachments).toEqual(requests[0][0].attachments)
    expect(requests[1][0].attachments[0].filename).toBe("original.png")
    expect(host.querySelector('[aria-label="待发送附件"]')?.textContent).toContain("draft.png")
  })

  it("rotates a single waiting line, follows real steps and excludes placeholders from history", async () => {
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
    await act(async () => useAgentStore.getState().setDraft("概括当前页面"))
    const send = [...host.querySelectorAll("button")].find((button) => button.textContent === "发送")
    await act(async () => send?.click())
    const handlers: Parameters<typeof streamAgentMessage>[1] = mocks.streamAgentMessage.mock.calls[0][1]
    const initial = host.querySelector(".agent-reply-progress")
    expect(initial?.textContent).toBe("正在接收请求")
    await act(async () => vi.advanceTimersByTimeAsync(3200))
    expect(initial?.textContent).not.toBe("正在接收请求")
    const plan = {
      step_id: "plan", stage: "plan", status: "started", text: "正在制定步骤。", sequence: 1,
    } as const
    await act(async () => {
      handlers.onStart?.({ run_id: "run-1" })
      handlers.onRunProgress?.([plan])
    })
    const line = () => host.querySelector(".agent-progress-step-text")?.textContent
    expect(line()).toBe(plan.text)
    await act(async () => vi.advanceTimersByTimeAsync(3200))
    const waiting = line()
    expect(waiting).toBeTruthy()
    expect(waiting).not.toBe(plan.text)
    await act(async () => handlers.onRunProgress?.([plan]))
    expect(line()).toBe(waiting)
    const page = { ...plan, step_id: "page", status: "completed", text: "已读取共享页面。", sequence: 2 } as const
    const reply = { ...plan, step_id: "reply", stage: "result", text: "正在组织回复。", sequence: 4 } as const
    const done = { ...plan, status: "completed", text: "已选择回答方式。", sequence: 3 } as const
    await act(async () => handlers.onRunProgress?.([done, page, reply]))
    expect(line()).toBe(reply.text)
    expect(host.querySelectorAll(".agent-progress-step")).toHaveLength(1)
    expect(host.querySelector(".agent-run-progress")?.textContent).not.toMatch(/\d+\s*\/\s*\d+/)
    expect(host.querySelectorAll(".agent-run-progress button")).toHaveLength(1)
    await act(async () => handlers.onDelta?.("回复内容"))
    await act(async () => vi.advanceTimersByTimeAsync(4000))
    expect(host.querySelector(".agent-run-progress")?.textContent).not.toContain(waiting)
    expect(host.querySelector(".agent-progress-pulse")).toBeNull()
    await act(async () => host.querySelector<HTMLButtonElement>(".agent-progress-toggle")?.click())
    expect([...host.querySelectorAll(".agent-progress-step-text")].map(item => item.textContent))
      .toEqual([page.text, done.text, reply.text])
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
