/* @vitest-environment happy-dom */

import { act } from "react"
import { createRoot } from "react-dom/client"
import { expect, it, vi } from "vitest"
import { AgentWelcome } from "./AgentWelcome"

it.each([
  [4, "晚上好", "早上好", "Good morning"],
  [11, "早上好", "中午好", "Good afternoon"],
  [13, "中午好", "下午好", "Good afternoon"],
  [17, "下午好", "晚上好", "Good evening"],
] as const)("updates the bilingual greeting after %i:59", async (hour, previous, next, english) => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date(2026, 10, 25, hour, 59, 59))
  const host = document.createElement("div")
  const root = createRoot(host)

  try {
    await act(async () => root.render(<AgentWelcome />))
    expect(host.querySelector("h3")?.textContent).toBe(`${previous}，今天想处理什么？`)
    await act(async () => vi.advanceTimersByTimeAsync(1000))
    expect(host.querySelector("h3")?.textContent).toBe(`${next}，今天想处理什么？`)
    expect(host.querySelector('p[lang="en"]')?.textContent).toBe(`${english}. What would you like to work on today?`)
  } finally {
    await act(async () => root.unmount())
    vi.useRealTimers()
  }
})
