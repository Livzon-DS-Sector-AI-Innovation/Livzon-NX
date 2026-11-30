/* @vitest-environment happy-dom */

import { act, createElement } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { App } from "antd"

import {
  AgentFloatingAssistant,
  confirmationExecutionFeedback,
  confirmationNarrative,
  getAgentStreamTimeoutMs,
} from "./AgentFloatingAssistant"
import type { AgentConfirmation, AgentSessionDetail, AgentSessionItem } from "@/lib/api/agent"
import { useAgentStore } from "@/stores/agent"

const mocks = vi.hoisted(() => ({
  streamAgentMessage: vi.fn(),
  fetchAgentSessions: vi.fn(),
  fetchAgentSession: vi.fn(),
  archiveAgentSession: vi.fn(),
}))

vi.mock("@/lib/api/agent", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/agent")>()),
  streamAgentMessage: mocks.streamAgentMessage,
  fetchAgentSessions: mocks.fetchAgentSessions,
  fetchAgentSession: mocks.fetchAgentSession,
  archiveAgentSession: mocks.archiveAgentSession,
}))

const nativeConfirmation: AgentConfirmation = {
  id: "00000000-0000-0000-0000-000000000001",
  operation: "sheets +cells-set",
  summary: "修改飞书电子表格",
  risk_level: "medium",
  status: "pending",
  expires_at: "2026-08-05T12:00:00Z",
  request_payload: {
    resource_domain: "feishu_native",
    resource: "飞书资源 …ample",
    reason: "修改既有值",
    impact_count: 3,
  },
}

describe("Feishu native confirmation feedback", () => {
  it("shows the resource, impact and risk reason", () => {
    expect(confirmationNarrative(nativeConfirmation)).toContain("飞书资源 …ample")
    expect(confirmationNarrative(nativeConfirmation)).toContain("预计影响 3 项")
    expect(confirmationNarrative(nativeConfirmation)).toContain("修改既有值")
  })

  it("does not claim success when execution fails", () => {
    expect(
      confirmationExecutionFeedback(nativeConfirmation, {
        ok: false,
        operation: nativeConfirmation.operation,
      }),
    ).toContain("执行失败")
  })

  it("distinguishes an unverified write", () => {
    const feedback = confirmationExecutionFeedback(nativeConfirmation, {
      ok: false,
      operation: nativeConfirmation.operation,
      data: { status: "verification_failed" },
    })
    expect(feedback).toContain("回读验证未通过")
    expect(feedback).toContain("未确认")
    expect(feedback).not.toContain("已执行")
  })
})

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

  it("preserves a draft when reopening a minimized conversation", async () => {
    useAgentStore.getState().setDraft("保留草稿")
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
    await act(async () => useAgentStore.getState().setMinimized(true))
    expect(host.querySelector('.agent-floating-assistant')).toBeNull()
    const entry = host.querySelector<HTMLButtonElement>('button[aria-label="展开中枢助手"]')
    expect(entry).not.toBeNull()
    await act(async () => entry!.click())
    expect(host.querySelector('.agent-floating-assistant')).not.toBeNull()
    expect(useAgentStore.getState().draft).toBe("保留草稿")
  })

  it("starts a new conversation before slow archiving and preserves new messages", async () => {
    let finishArchive!: () => void
    mocks.archiveAgentSession.mockImplementation(() => new Promise<void>((resolve) => { finishArchive = resolve }))
    useAgentStore.getState().loadConversation({ sessionId: session.id, messages: [{ role: "assistant", content: "旧会话" }], confirmations: [] })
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

  it("sends current page filters with a question without a fixed business scope", async () => {
    const previousUrl = window.location.pathname + window.location.search
    window.history.replaceState(null, "", "/production/batches?status=open&token=private")
    useAgentStore.getState().setDraft("查询供应商清单")
    mocks.streamAgentMessage.mockResolvedValue(undefined)
    try {
      await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
      expect(mocks.streamAgentMessage).not.toHaveBeenCalled()
      expect(host.querySelector("textarea")?.value).toBe("查询供应商清单")
      const send = [...host.querySelectorAll("button")].find((button) => button.textContent === "发送")
      await act(async () => send?.click())
      expect(mocks.streamAgentMessage).toHaveBeenCalled()
      expect(mocks.streamAgentMessage.mock.calls.at(-1)?.[0].context).toEqual({
        entry: "floating-assistant",
        page_context: { route_path: "/production/batches", filters: { status: "open" } },
      })
    } finally {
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

  it("runs a reply action without sending or clearing the composer draft", async () => {
    useAgentStore.getState().addMessage({
      role: "assistant",
      content: "已找到自动化",
      metadata: { artifact: { type: "automation_list", queryRef: "mine" } },
    })
    useAgentStore.getState().setDraft("这条草稿还在编辑")
    mocks.streamAgentMessage.mockResolvedValueOnce(undefined)
    await act(async () => root.render(createElement(App, null, createElement(AgentFloatingAssistant))))
    const refresh = [...host.querySelectorAll("button")].find((button) => button.textContent === "刷新列表")
    await act(async () => refresh?.click())
    expect(mocks.streamAgentMessage).toHaveBeenCalledWith(
      expect.objectContaining({ message: "刷新并展示我的自动化列表", attachments: [] }),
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

  it("restores the selected conversation", async () => {
    await openHistory()
    const restoreButtons = [...document.body.querySelectorAll("button")].filter(
      (button) => button.textContent === "继续对话",
    )
    expect(restoreButtons).toHaveLength(2)
    await act(async () => restoreButtons[0].click())

    expect(mocks.fetchAgentSession).toHaveBeenCalledWith(session.id)
    expect(useAgentStore.getState().sessionId).toBe(session.id)
    expect(host.textContent).toContain("已恢复历史对话")
  })

  it("preserves the active conversation if restoring history fails", async () => {
    const technical = "TypeError: internal session adapter"
    useAgentStore.getState().loadConversation({
      sessionId: "current-session", messages: [{ role: "user", content: "当前问题" }], confirmations: [],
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

  it("ignores a history response after the user has returned to the current conversation", async () => {
    let finishRestore!: (detail: AgentSessionDetail) => void
    mocks.fetchAgentSession.mockImplementationOnce(
      () => new Promise<AgentSessionDetail>((resolve) => { finishRestore = resolve }),
    )
    useAgentStore.getState().loadConversation({
      sessionId: "current-session", messages: [{ role: "user", content: "当前问题" }], confirmations: [],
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

  it("restores a clarification reply and can recover a failed supplement", async () => {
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
    expect(input).toBeDefined()
    expect(card?.querySelectorAll('input[type="radio"]')).toHaveLength(3)
    expect(send?.disabled).toBe(true)

    const supplement = "只核对一号仓的库存"
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, supplement)
      input?.dispatchEvent(new Event("input", { bubbles: true }))
    })
    expect(send?.disabled).toBe(false)
    await act(async () => send?.click())
    expect(mocks.streamAgentMessage).toHaveBeenCalledOnce()
    expect(mocks.streamAgentMessage).toHaveBeenCalledWith(
      expect.objectContaining({ session_id: session.id, message: supplement }),
      expect.anything(),
      expect.anything(),
    )
    const recover = [...host.querySelectorAll("button")].find(button => button.textContent === "恢复上次输入")
    expect(recover).toBeDefined()
    await act(async () => recover?.click())
    expect(host.querySelector("textarea")?.value).toBe(supplement)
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
