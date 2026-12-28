/* @vitest-environment happy-dom */
import { act, createElement } from "react"
import { createRoot } from "react-dom/client"
import { describe, expect, it, vi } from "vitest"
import { glassMotion, flex, restingGlass } from "./NavigationGlassMotion"
import { reflectionMotion } from "./useReflection"
import { NavigationGlass, Reflection } from "./NavigationGlass"

describe("navigation glass motion", () => {
  const start = new DOMRect(30, 20, 98, 38)

  it("times adjacent and distant modules by center spacing in either direction", () => {
    const next = new DOMRect(131, 20, 144, 38)
    const forward = glassMotion(start, next, 3, "horizontal")
    const back = glassMotion(next, start, 3, "horizontal")
    const far = glassMotion(start, new DOMRect(9000, 20, 98, 38), 3, "horizontal")
    expect(forward.duration).toBe(205)
    expect(back.duration).toBe(forward.duration)
    expect(back.direction).toBe(-1)
    expect(far.duration).toBe(400)
    expect(far.stretch).toBeGreaterThan(forward.stretch)
    expect(far.stretch).toBeLessThanOrEqual(.067)
  })

  it("retains elastic momentum across reversals and settles at different refresh rates", () => {
    const end = new DOMRect(630, 20, 98, 38)
    const forward = glassMotion(start, end, 3, "horizontal")
    const reverse = glassMotion(end, start, 3, "horizontal")
    function simulate(dt: number) {
      const s = restingGlass()
      for (let t = dt; t <= 80; t += dt) flex(s, forward, t / 160, dt, true)
      const peak = s.strain
      expect(peak).toBeGreaterThan(.4)
      s.progress = 0
      flex(s, reverse, .08, 8, true)
      expect(s.strain).toBeGreaterThan(.4)
      expect(s.lean).toBeLessThan(0)
      for (let t = 0; t < 600; t += dt) flex(s, reverse, 1, dt, false)
      expect(s.strain).toBe(0)
      expect(s.rate).toBe(0)
      return peak
    }
    expect(simulate(8)).toBeCloseTo(simulate(16), 4)
  })

  it("uses the remaining distance from an interrupted slide and caps vertical travel", () => {
    const next = new DOMRect(30, 60, 98, 38)
    const halfway = new DOMRect(30, 40, 98, 38)
    expect(glassMotion(start, next, 2, "vertical").duration).toBe(190)
    expect(glassMotion(halfway, next, 2, "vertical").duration).toBe(162)
    expect(glassMotion(start, new DOMRect(30, 5000, 98, 38), 2, "vertical").duration).toBe(370)
    expect(glassMotion(start, start, 2, "vertical").stretch).toBe(0)
  })
})

it("retargets from the rendered frame and snaps to the next row with reduced motion", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  const host = document.createElement("aside")
  document.body.append(host)
  const root = createRoot(host)
  const items = ["a", "b", "c"].map(key => ({ key, label: key }))
  const render = async (selection: string) => {
    await act(async () => root.render(createElement("div", null,
      createElement(NavigationGlass, { axis: "vertical", selection, items }),
      items.map(({ key }) => createElement("div", {
        key,
        style: { marginBottom: "2px" },
        className: key === selection ? "ant-menu-item glass-target" : "ant-menu-item",
      }, key)),
    )))
  }
  let currentY = 0
  const bounds = vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    if (this.dataset.axis) return new DOMRect(0, currentY, 200, 38)
    const row = items.findIndex(item => item.key === this.textContent)
    return new DOMRect(0, Math.max(0, row) * 40, 200, 38)
  })
  try {
    await render("a")
    const band = host.querySelector<HTMLElement>("[data-axis]")
    const pane = band?.firstElementChild
    if (!band || !pane) throw new Error("Missing glass indicator")
    const animate = vi.fn()
    Object.defineProperty(band, "animate", { value: animate })
    Object.defineProperty(pane, "animate", { value: vi.fn() })
    await render("c")
    expect(band.style.top).toBe("80px")
    expect(animate.mock.calls[0][1].duration).toBe(234)

    currentY = 60
    await render("b")
    expect(band.style.top).toBe("40px")
    expect(animate.mock.calls[1][0][0].transform).toContain("translate(0px,20px)")
    expect(animate.mock.calls[1][1].duration).toBe(162)

    vi.stubGlobal("matchMedia", () => ({ matches: true }))
    await render("a")
    expect(band.style.top).toBe("0px")
    expect(animate).toHaveBeenCalledTimes(2)
  } finally {
    await act(async () => root.unmount())
    host.remove()
    bounds.mockRestore()
    vi.unstubAllGlobals()
  }
})

it("tracks the full panel, balances edge reflections and fades out after leaving", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  let paint: FrameRequestCallback | undefined
  vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
    paint = callback
    return 1
  })
  try {
    await act(async () => root.render(createElement(Reflection, { vertical: true })))
    vi.spyOn(host, "getBoundingClientRect").mockReturnValue(new DOMRect(10, 20, 200, 600))
    const beam = host.querySelector<HTMLElement>("span > span")!
    const move = (clientX: number, pointerType = "mouse") => host.dispatchEvent(new PointerEvent("pointermove", {
      pointerType, isPrimary: true, clientX, clientY: 220,
    }))
    move(10, "touch")
    expect(beam.style.opacity).toBe("")
    move(10)
    paint?.(16)
    expect(beam.style.transform).toContain("180.6px")
    expect(beam.style.getPropertyValue("--near")).toBe("1.000")
    move(210)
    paint?.(32)
    expect(beam.style.transform).not.toContain("219.4px")
    for (let t = 48; t <= 800; t += 16) paint?.(t)
    expect(beam.style.getPropertyValue("--far")).toBe("1.000")
    expect(Number(beam.style.opacity)).toBe(1)
    host.dispatchEvent(new PointerEvent("pointerleave"))
    for (let t = 816; t <= 1504; t += 16) paint?.(t)
    expect(Number(beam.style.opacity)).toBe(0)
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  }
})

it("responds to speed and acceleration, reverses tilt and settles without drifting", () => {
  const motion = reflectionMotion()
  const move = (clientX: number, timeStamp: number) => motion(16, { clientX, clientY: 10, timeStamp })
  expect(move(100, 0).energy).toBe(0)
  const slow = move(102, 16)
  const fast = move(142, 32)
  expect(fast.energy).toBeGreaterThan(slow.energy)
  expect(fast.vx).toBeGreaterThan(0)
  const turn = move(102, 48)
  expect(turn.vx).toBeLessThan(0)
  expect(turn.energy).toBeGreaterThan(slow.energy)
  expect(move(10000, 49).energy).toBeLessThanOrEqual(1)
  for (let i = 0; i < 60; i++) motion(16)
  expect(motion(16)).toEqual({ vx: 0, vy: 0, energy: 0 })
  expect(move(0, 2000).energy).toBe(0)
})

it.each([false, true])("projects the pointer onto nearby glass and sleeps at rest (vertical=%s)", async vertical => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true)
  const host = document.createElement("div")
  document.body.append(host)
  const root = createRoot(host)
  let paint: FrameRequestCallback | undefined
  vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
    paint = callback
    return 1
  })
  let time = 0
  function settle() {
    for (let n = 0; paint && n < 100; n++) {
      const frame = paint
      paint = undefined
      frame(time += 16)
    }
    expect(paint).toBeUndefined()
  }
  try {
    await act(async () => root.render(createElement(Reflection, { vertical, interactive: true })))
    vi.spyOn(host, "getBoundingClientRect").mockReturnValue(new DOMRect(10, 20, 200, 100))
    const glint = host.querySelector<HTMLElement>("span > span")!
    expect(glint.childElementCount).toBe(0)
    expect(glint.parentElement?.childElementCount).toBe(1)
    const move = (clientX: number, clientY: number) => window.dispatchEvent(new PointerEvent("pointermove", {
      pointerType: "mouse", isPrimary: true, clientX, clientY,
    }))
    move(110, 70)
    settle()
    expect(glint.style.transform).toContain("100px,50px")
    expect(glint.style.transform).toContain("scale(1,1)")
    expect(glint.style.getPropertyValue("--near")).toBe("")
    const inside = Number(glint.style.opacity)
    const item = document.createElement("button")
    host.append(item)
    item.addEventListener("pointermove", event => event.stopPropagation())
    const dragTo = (clientX: number, clientY: number) => item.dispatchEvent(new PointerEvent("pointermove", {
      bubbles: true, pointerType: "mouse", isPrimary: true, buttons: 1, clientX, clientY,
    }))
    dragTo(140, 65)
    dragTo(190, 95)
    paint?.(time += 16)
    expect(glint.style.transform).toContain("180px,75px")
    expect(Number(glint.style.opacity)).toBeGreaterThanOrEqual(inside)
    dragTo(25, 40)
    paint?.(time += 16)
    expect(glint.style.transform).toContain("15px,20px")
    move(250, 70)
    settle()
    expect(Number(glint.style.opacity)).toBeGreaterThan(0)
    expect(Number(glint.style.opacity)).toBeLessThan(inside)
    move(600, 500)
    settle()
    expect(Number(glint.style.opacity)).toBe(0)
  } finally {
    await act(async () => root.unmount())
    host.remove()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  }
})
