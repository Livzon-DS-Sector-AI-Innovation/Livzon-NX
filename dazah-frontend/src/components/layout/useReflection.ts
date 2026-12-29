import { reducedNavigationMotion } from "./navigationInteraction"
import { useEffect, useRef } from "react"

const approach = (value: number, target: number, ms: number, time: number, snap: number) => {
  const next = target + (value - target) * Math.exp(-ms / time)
  return Math.abs(next - target) < snap ? target : next
}

// Velocity is in CSS pixels/ms. Bound the response to abrupt turns and sparse samples.
export function reflectionMotion() {
  let last: { x: number; y: number; time: number; dx: number; dy: number } | undefined
  let vx = 0, vy = 0, pulse = 0
  return (ms: number, point?: Pick<PointerEvent, "clientX" | "clientY" | "timeStamp">) => {
    let dx = 0, dy = 0, impulse = 0
    if (point) {
      const { clientX: x, clientY: y, timeStamp: time } = point
      const dt = last ? time - last.time : 0
      if (last && dt > 0 && dt < 120) {
        dx = (x - last.x) / dt
        dy = (y - last.y) / dt
        const limit = Math.max(1, Math.hypot(dx, dy) / 3)
        dx /= limit
        dy /= limit
        impulse = Math.min(1, Math.hypot(dx - last.dx, dy - last.dy) * 12 / Math.max(8, dt))
      }
      last = { x, y, time, dx, dy }
    }
    vx = approach(vx, dx, ms, point ? 34 : 84, .004)
    vy = approach(vy, dy, ms, point ? 34 : 84, .004)
    pulse = approach(pulse, impulse, ms, impulse > pulse ? 24 : 115, .005)
    const speed = Math.hypot(vx, vy)
    return { vx, vy, energy: Math.min(1, speed * .27 + pulse * .6) }
  }
}

export function useReflection(vertical: boolean, interactive: boolean) {
  const ref = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    const beam = ref.current
    const host = beam?.parentElement?.parentElement
    if (!host || !beam) return
    const media = reducedNavigationMotion()
    let motion = reflectionMotion()
    let x = 0, y = 0, proximity = 0
    let frame = 0, previous = 0, strength = 0
    let position = 0, desired = 0, edge = .5, across = .5
    let point: PointerEvent | undefined
    let active = false
    function reset() {
      cancelAnimationFrame(frame)
      frame = previous = strength = 0
      point = undefined
      active = false
      motion = reflectionMotion()
      if (beam) beam.style.opacity = "0"
    }
    function schedule() {
      if (!frame) frame = requestAnimationFrame(paint)
    }
    function dismiss() {
      active = false
      point = undefined
      if (strength) schedule()
    }
    function sample(event: PointerEvent) {
      if (event.pointerType !== "mouse" || !event.isPrimary || (!interactive && event.buttons) || media.matches || document.hidden) {
        dismiss()
        return
      }
      point = event
      schedule()
    }
    function down(event: PointerEvent) {
      if (event.pointerType === "touch" || event.target instanceof HTMLInputElement) dismiss()
    }
    function paint(now: number) {
      frame = 0
      if (!host || !beam || document.hidden || media.matches) return reset()
      const ms = previous ? Math.min(48, Math.max(1, now - previous)) : 16
      previous = now
      const samplePoint = point
      if (point) {
        // Use panel coordinates, independent of menu scrolling and nested controls.
        const rect = host.getBoundingClientRect()
        x = point.clientX - rect.left - host.clientLeft
        y = point.clientY - rect.top - host.clientTop
        point = undefined
        const distance = Math.hypot(Math.max(0, -x, x - rect.width), Math.max(0, -y, y - rect.height))
        // A nearby pointer can illuminate both panels across the gap at the corner.
        const intensity = interactive ? Math.max(0, 1 - distance / 180) ** 2 : Number(distance === 0)
        active = rect.width > 0 && rect.height > 0 && intensity > 0
        if (active) {
          proximity = intensity
        }
        if (active && !interactive) {
          const size = vertical ? rect.width : rect.height
          const short = vertical ? x : y
          across = Math.max(0, Math.min(1, short / size))
          desired = (vertical ? y : x) + (short - size / 2) * (vertical ? .194 : .384)
          if (strength <= .02) {
            position = desired
            edge = across
          }
        }
      }
      if (!active && !strength) {
        previous = 0
        return
      }
      // Keep the light locked to the current sample, even on a single-frame pass.
      strength = interactive && active ? proximity : approach(strength, active ? proximity : 0, ms, active ? 75 : 99, .003)
      let moving = false
      if (interactive) {
        const { vx, vy, energy } = motion(ms, active ? samplePoint : undefined)
        // Rotate around the pointer. At rest the highlight is a circle with no preferred axis.
        const angle = Math.atan2(vy, vx)
        const stretch = Math.min(1, Math.hypot(vx, vy)) * energy
        beam.style.transform = `translate3d(${x}px,${y}px,0) translate(-50%,-50%) rotate(${angle}rad) scale(${1 + .32 * stretch},${1 - .12 * stretch})`
        beam.style.opacity = (strength * (.76 + .24 * energy)).toFixed(3)
        moving = energy > 0
      } else {
        if (active) {
          position = approach(position, desired, ms, 62, .18)
          edge = approach(edge, across, ms, 82, .003)
          beam.style.transform = vertical
            ? `translate3d(0,${position}px,0) translateY(-50%)`
            : `translate3d(${position}px,0,0) translateX(-50%)`
          beam.style.setProperty("--near", (1 - .82 * edge).toFixed(3))
          beam.style.setProperty("--far", (.18 + .82 * edge).toFixed(3))
          moving = position !== desired || edge !== across
        }
        beam.style.opacity = strength.toFixed(3)
      }
      if (strength !== (active ? proximity : 0) || (active && moving)) schedule()
      else {
        previous = 0
        if (!active) motion = reflectionMotion()
      }
    }
    const controller = new AbortController()
    const options = { signal: controller.signal, passive: true }
    if (interactive) {
      // Capture before menu items and drag handlers can consume the pointer.
      const capture = { ...options, capture: true }
      window.addEventListener("pointermove", sample, capture)
      window.addEventListener("pointerdown", sample, capture)
      window.addEventListener("pointerup", sample, capture)
      window.addEventListener("pointercancel", dismiss, capture)
      document.documentElement.addEventListener("pointerleave", dismiss, options)
    } else {
      host.addEventListener("pointerenter", sample, options)
      host.addEventListener("pointermove", sample, options)
      host.addEventListener("pointerdown", down, options)
      host.addEventListener("pointerleave", dismiss, options)
      host.addEventListener("pointercancel", dismiss, options)
    }
    host.addEventListener("dragstart", dismiss, { ...options, capture: true })
    window.addEventListener("blur", dismiss, options)
    window.addEventListener("resize", dismiss, options)
    window.addEventListener("pagehide", reset, options)
    document.addEventListener("visibilitychange", reset, options)
    media.addEventListener?.("change", reset, options)
    return () => {
      controller.abort()
      reset()
    }
  }, [vertical, interactive])
  return ref
}
