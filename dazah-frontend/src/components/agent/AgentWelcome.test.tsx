/* @vitest-environment happy-dom */

import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { AgentWelcome } from "./AgentWelcome"

it.each([
  [4, "晚上好", "早上好"],
  [11, "早上好", "中午好"],
  [13, "中午好", "下午好"],
  [17, "下午好", "晚上好"],
] as const)("updates the greeting after %i:59", async (hour, previous, next) => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date(2026, 10, 25, hour, 59, 59))
  const host = document.createElement("div")
  const root = createRoot(host)

  try {
    await act(async () => root.render(<AgentWelcome />))
    expect(host.querySelector("h3")?.textContent).toBe(`${previous}，今天想处理什么？`)
    await act(async () => vi.advanceTimersByTimeAsync(1000))
    expect(host.querySelector("h3")?.textContent).toBe(`${next}，今天想处理什么？`)
    expect(host.querySelector('[lang="en"]')).toBeNull()
  } finally {
    await act(async () => root.unmount())
    vi.useRealTimers()
  }
})

it.each([
  [false, false, "查看可用能力", "起草工作报告"],
  [true, false, "概括当前页面", "查找异常与遗漏"],
  [false, true, "提取附件要点", "整理跟进清单"],
  [true, true, "核对缺失与冲突", "对照当前页面"],
] as const)("offers four editable suggestions for sharing=%s files=%s", async (sharing, withFiles, first, second) => {
  const host = document.createElement("div")
  const root = createRoot(host)
  const draft = vi.fn()
  try {
    await act(async () => root.render(<AgentWelcome sharing={sharing} withFiles={withFiles} onDraft={draft} />))
    const buttons = [...host.querySelectorAll("button")]
    expect(buttons).toHaveLength(4)
    expect(buttons.map(button => button.getAttribute("aria-label"))).toEqual(expect.arrayContaining([first, second]))
    buttons.forEach(button => button.click())
    expect(new Set(draft.mock.calls.map(([value]) => value)).size).toBe(4)
    if (!sharing) expect(draft.mock.calls.flat().join("")).not.toContain("当前页面")
  } finally {
    await act(async () => root.unmount())
  }
})
