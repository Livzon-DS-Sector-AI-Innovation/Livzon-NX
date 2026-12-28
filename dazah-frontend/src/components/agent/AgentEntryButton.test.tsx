/* @vitest-environment happy-dom */

import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { useAgentStore } from "@/stores/agent"
import { AGENT_PANEL_ID, AgentEntryButton } from "./AgentEntryButton"

describe("AgentEntryButton", () => {
  let host: HTMLDivElement
  let root: Root

  beforeEach(() => {
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
    host = document.createElement("div")
    document.body.append(host)
    root = createRoot(host)
  })

  afterEach(async () => {
    await act(async () => root.unmount())
    host.remove()
    useAgentStore.getState().setOpen(false)
    vi.unstubAllGlobals()
  })

  it("opens and reopens the assistant from the same labeled toolbar button", async () => {
    await act(async () => root.render(<AgentEntryButton />))

    const button = host.querySelector<HTMLButtonElement>(".agent-toolbar-entry")
    expect(button?.textContent).toContain("智能助手")
    expect(host.querySelector(".ant-badge")).toBeNull()
    expect(button?.querySelector(".agent-toolbar-mark")?.getAttribute("aria-hidden")).toBe("true")
    expect(button?.getAttribute("aria-expanded")).toBe("false")
    await act(async () => button?.click())
    expect(useAgentStore.getState().open).toBe(true)
    expect(button?.getAttribute("aria-expanded")).toBe("true")
    expect(button?.getAttribute("aria-controls")).toBe(AGENT_PANEL_ID)

    await act(async () => useAgentStore.getState().setMinimized(true))
    expect(button?.getAttribute("aria-expanded")).toBe("false")
    await act(async () => button?.click())
    expect(useAgentStore.getState().minimized).toBe(false)
    expect(button?.getAttribute("aria-expanded")).toBe("true")
  })

  it("ignores the retired visibility preference", async () => {
    localStorage.setItem('dazah.agent.floating-entry-visible', 'false')
    try {
      await act(async () => root.render(<AgentEntryButton />))
      expect(host.querySelector('.agent-toolbar-entry')?.textContent).toContain('智能助手')
      expect(host.querySelector('.agent-toolbar-more')?.textContent).toContain('更多工具')
      expect(host.querySelector('.agent-toolbar-more')?.getAttribute('aria-label')).toBe('更多工具')
    } finally {
      localStorage.removeItem('dazah.agent.floating-entry-visible')
    }
  })
})
