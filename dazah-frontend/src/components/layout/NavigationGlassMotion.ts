export type Axis = "horizontal" | "vertical"
const clamp = (n: number) => Math.max(0, Math.min(1, n))

export function glassMotion(start: DOMRect, end: DOMRect, gap: number, axis: Axis) {
  const vertical = axis === "vertical"
  const size = vertical ? "height" : "width"
  const position = vertical ? "top" : "left"
  const distance = end[position] - start[position] + (end[size] - start[size]) / 2
  const steps = Math.abs(distance) / Math.max(1, (start[size] + end[size]) / 2 + gap)
  const weight = -Math.expm1(-steps / 3.5)
  const strength = steps / Math.hypot(steps, 2.5)
  const limit = vertical ? Math.min(.074, 3.25 / end.height) : Math.min(.067, 7.4 / end.width)
  return {
    duration: Math.round(vertical ? 130 + 240 * weight : 140 + 260 * weight),
    stretch: strength * limit, strength, limit, distance,
    direction: Math.sign(distance),
  }
}

export function restingGlass() {
  return { strain: 0, rate: 0, lean: 0, progress: 0, center: .5, tail: .5, level: 0, tempo: 1 }
}

type Surface = ReturnType<typeof restingGlass>
type Travel = ReturnType<typeof glassMotion>

// Integrate short intervals so that the overshoot stays consistent across refresh rates.
export function flex(s: Surface, travel: Travel, progress: number, ms: number, live: boolean) {
  const omega = 43, drag = 26.25 - 5.25 * travel.strength
  const frequency = Math.sqrt(omega ** 2 - drag ** 2)
  const steps = Math.ceil(ms / 8), dt = ms / (steps * 1000)
  const f = Math.exp(-drag * dt), c = Math.cos(frequency * dt), h = Math.sin(frequency * dt) / frequency
  for (let i = 0; i < steps; i++) {
    const r = s.progress + (progress - s.progress) * (i + .5) / steps
    const pull = Math.sin(Math.PI * clamp(r / .86))
    const brake = (.115 + .072 * travel.strength) * Math.sin(Math.PI * clamp((r - .805) / .195))
    const target = live ? (pull - brake) * travel.strength : 0
    const delta = s.strain - target
    s.strain = target + f * (delta * c + (s.rate + drag * delta) * h)
    s.rate = f * (s.rate * c - (drag * s.rate + omega ** 2 * delta) * h)
    s.lean += (travel.direction * (1 - 2 * r) - s.lean) * (1 - Math.exp(-dt * 44))
  }
  s.progress = progress
  if (Math.abs(s.strain) < .002 && Math.abs(s.rate) < .1 && (!live || progress > .999)) {
    s.strain = s.rate = 0
  }
}

export function createSlide(band: HTMLElement, axis: Axis) {
  const vertical = axis === "vertical"
  const pane = band.firstElementChild as HTMLElement
  const s = restingGlass()
  let frame = 0
  let animation: Animation | undefined
  function stop() {
    cancelAnimationFrame(frame)
    animation?.cancel()
    animation = undefined
    delete band.dataset.moving
    Object.assign(s, restingGlass())
    for (const key of ["--pg-at", "--pg-echo", "--pg-energy", "--lg-transform"]) pane.style.removeProperty(key)
  }
  function start(target: HTMLElement, from: DOMRect, end: DOMRect) {
    const gap = parseFloat(vertical ? getComputedStyle(target).marginBottom : getComputedStyle(target.parentElement ?? target).columnGap)
    const travel = glassMotion(from, end, gap || 0, axis)
    const { duration, direction, distance, limit } = travel
    if (Math.abs(distance) < 1) return stop()
    cancelAnimationFrame(frame)
    animation?.cancel()
    animation = band.animate([
      { transform: `translate(${from.left - end.left}px,${from.top - end.top}px) scale(${from.width / end.width},${from.height / end.height})` },
      { transform: "none" },
    ], { duration, easing: vertical ? "cubic-bezier(.333333,1,.666667,1)" : "cubic-bezier(.22,.72,.2,1)" })
    band.dataset.moving = ""
    const reference = vertical ? Math.min(335, 235 + Math.abs(distance) * .34) : target.matches("button") ? 270 : 320
    const tempo = Math.min(1.7, reference / duration)
    // Retain spring velocity and the two light positions when reversing mid-slide.
    s.rate *= s.tempo / tempo
    s.tempo = tempo
    s.progress = 0
    const enter = direction > 0 ? .035 : .965
    if (s.level < .02) s.center = s.tail = enter
    const origin = s.center, begin = s.level
    const gain = .79 + .21 * clamp(Math.abs(distance) / (vertical ? 140 : 240))
    const since = performance.now()
    let previous = 0
    function paint(now: number) {
      if (!band.isConnected || document.hidden || now - since > 825) return stop()
      const dt = (previous ? Math.max(1, Math.min(48, now - previous)) : 16) * tempo
      previous = now
      // Sample eased progress from the actual slide, independent of container scrolling.
      const progress = animation?.effect?.getComputedTiming().progress ?? 1
      const live = progress < 1 && now - since <= 560
      if (!live) delete band.dataset.moving
      const u = live ? .27 * progress + .73 * (1 - (1 - progress) ** .46) : 1
      const location = origin + (1 - enter - origin) * u
      const power = clamp(begin * (1 - u) + Math.sin(Math.PI * u) * (gain - .5 * begin))
      flex(s, travel, progress, dt, live)
      s.center += (location - s.center) * (1 - Math.exp(-dt / 22))
      s.tail += (s.center - s.tail) * (1 - Math.exp(-dt / 39))
      s.level += (power - s.level) * (1 - Math.exp(-dt / (live ? 23 : 38)))
      if (!live && s.level < .012 && !s.strain && !s.rate) return stop()
      const e = Math.max(-.32, Math.min(1, s.strain)) * limit
      const shift = e * s.lean * 19
      pane.style.setProperty("--lg-transform", vertical
        ? `translate3d(0,${shift}%,0) scale(${1 - e * .115},${1 + e})`
        : `translate3d(${shift}%,0,0) scale(${1 + e},${1 - e * .36})`)
      pane.style.setProperty("--pg-at", (1 - s.center) * 100 + "%")
      pane.style.setProperty("--pg-echo", (1 - s.tail) * 100 + "%")
      pane.style.setProperty("--pg-energy", s.level.toFixed(3))
      frame = requestAnimationFrame(paint)
    }
    frame = requestAnimationFrame(paint)
  }
  return { start, stop }
}
