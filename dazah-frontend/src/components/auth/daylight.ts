import s from './AuthLayout.module.css'

const cycle = 24000
const mirror = 23500
const edge = 5900
const ease = 'ease-in-out'
type Point<T = number> = [ms: number, value: T, easing?: string]

function reflect<T extends number | string>(points: Point<T>[]): Point<T>[] {
  const reverse = points.map<Point<T>>(([ms, value], i) => [mirror - ms, value, points[i - 1]?.[2]])
  return [...points, ...reverse.reverse(), [cycle, points[0][1]]]
}

export function startDaylight(host: HTMLElement, surface: HTMLElement, sheet: HTMLElement) {
  if (typeof host.animate !== 'function') return
  const motion = window.matchMedia('(prefers-reduced-motion: reduce), (forced-colors: active)')
  const tracks: Animation[] = []
  let playing = false
  let focused = true
  let timer = 0
  const position = () => Number(tracks[0]?.currentTime ?? 0) % cycle

  function track(el: Element, points: Point<number | string>[], property = 'opacity') {
    const keys = points.map(([ms, value, easing]) => ({
      offset: ms / cycle,
      easing: easing ?? 'linear',
      [property]: property === 'transform' ? `translateY(${value}%)`
        : property === 'backgroundPosition' ? `${value}% 50%` : value,
    }))
    const animation = el.animate(keys, { duration: cycle, iterations: Infinity, fill: 'both' })
    if (!playing) animation.pause()
    animation.currentTime = position()
    tracks.push(animation)
  }

  function tone() {
    window.clearTimeout(timer)
    if (!tracks.length) return
    const t = position()
    const dawn = mirror - edge
    host.dataset.tone = t >= edge && t < dawn ? 'dark' : 'light'
    const next = t < edge ? edge : t < dawn ? dawn : cycle + edge
    if (playing) timer = window.setTimeout(tone, Math.max(24, next - t + 8))
  }

  function stop() {
    playing = false
    window.clearTimeout(timer)
    tracks.splice(0).forEach(a => a.cancel())
    delete host.dataset.tone
  }

  const clip = window.CSS?.supports?.('background-clip', 'text')
  let fixed = 0
  function labels() {
    if (!tracks.length || !clip || !sheet.offsetHeight) return
    tracks.splice(fixed).forEach(a => a.cancel())
    // Use layout coordinates so the card's entrance and pointer tilt do not shift the sweep.
    for (const el of sheet.querySelectorAll<HTMLElement>('[data-ink]')) {
      if (!el.offsetHeight) continue
      let y = el.offsetHeight / 2
      for (let n: HTMLElement | null = el; n && n !== sheet; n = n.offsetParent instanceof HTMLElement ? n.offsetParent : null) {
        y += n.offsetTop
      }
      const t = edge + 1000 * (Math.min(1, y / sheet.offsetHeight) - 0.5)
      track(el, reflect([
        [0, 100], [t - 1960, 100], [t - 920, 76], [t - 345, 68.3], [t - 71, 62],
        [t + 71, 38], [t + 345, 31.7], [t + 920, 24], [t + 1960, 0],
      ]), 'backgroundPosition')

      const control = el.parentElement
      if (!control?.matches('summary, button, a') || !control.querySelector('svg')) continue
      // The leading icon crosses the light boundary before the text, the trailing one after.
      const cut = t + (control.matches('summary, a') ? 62 : -62)
      track(control, reflect([
        [0, '#51435d'], [cut - 1600, '#51435d'], [cut - 540, '#05030a'],
        [cut, '#000'], [cut + .01, '#fff'], [cut + 500, '#fff'], [cut + 1600, '#e0d7ee'],
      ]), 'color')
    }
  }

  function refresh() {
    if (!tracks.length) return
    const selector = [
      'h2', 'p', `.${s.identity} strong`, `.${s.identity} small`,
      `.${s.sub} > span`, `.${s.alt} > span`, 'summary > span',
    ].join(',')
    sheet.querySelectorAll<HTMLElement>(selector).forEach(el => { el.dataset.ink = '' })
    labels()
  }

  function start() {
    const find = (name: string) => host.querySelector<HTMLElement>('.' + name)
    const fade: Point[] = [[0, 0], [1250, 0, ease], [10250, 1], [13250, 1, ease], [22250, 0], [cycle, 0]]
    const warmth: Point[] = [
      [0, 0], [1500, 0, ease], [5620, .98, ease], [9620, 0],
      [13800, 0, ease], [17500, .74, ease], [22100, 0], [cycle, 0],
    ]
    const night = find(s.night), moon = find(s.moon), dusk = find(s.dusk)
    const horizon = find(s.horizon), warm = find(s.warm)
    if (!night || !moon || !dusk || !horizon || !warm) return
    track(night, fade)
    track(moon, fade)
    const sun = find(s.sun)
    const reflections = find(s.reflections)
    if (sun) track(sun, fade.map(([ms, opacity, easing]) => [ms, 1 - opacity, easing]))
    if (reflections) {
      track(reflections, reflect([
        [0, 1], [3450, 1, ease], [5120, .065], [6650, .065, ease], [8620, .65],
      ]))
    }
    track(horizon, warmth)
    track(warm, warmth)
    track(dusk, reflect([[0, 0], [3590, 0, ease], [5210, 1], [6590, 1, ease], [8390, 0]]))
    track(dusk, reflect([
      [0, -66.666667], [4560, -66.666667], [4780, -65.5], [5000, -62.5], [5230, -55.666667],
      [6570, -11], [6800, -4.17], [7020, -1.16], [7240, 0],
    ]), 'transform')
    if (clip) {
      for (const [selector, t, span] of [
        [`.${s.brand} strong`, 5010, 156], [`.${s.company}`, 5065, 177],
        [`.${s.name} h1`, 5500, 335], [`.${s.name} div`, 5780, 219],
        [`.${s.credit}`, 5860, 172],
      ] as const) {
        const el = host.querySelector<HTMLElement>(selector)
        if (!el) continue
        el.dataset.ink = ''
        track(el, reflect([
          [0, 100], [t - 1580, 100], [t - 440, 69], [t - span / 2, 62],
          [t + span / 2, 38], [t + 440, 31], [t + 1580, 0],
        ]), 'backgroundPosition')
      }
    }
    fixed = tracks.length
    refresh()
  }

  function sync() {
    if (motion.matches) return stop()
    if (!tracks.length) start()
    const next = focused && !document.hidden && !surface.classList.contains(s.flying)
    if (playing !== next) {
      playing = next
      for (const a of tracks) {
        if (playing) a.play()
        else a.pause()
      }
    }
    tone()
  }
  const blur = () => { focused = false; sync() }
  const focus = () => { focused = true; sync() }
  const changes = new MutationObserver(refresh)
  changes.observe(sheet, { childList: true, subtree: true, attributes: true, attributeFilter: ['open'] })
  const flight = new MutationObserver(sync)
  flight.observe(surface, { attributes: true, attributeFilter: ['class'] })
  const resize = new ResizeObserver(labels)
  resize.observe(sheet)
  motion.addEventListener('change', sync)
  document.addEventListener('visibilitychange', sync)
  window.addEventListener('blur', blur)
  window.addEventListener('focus', focus)
  sync()
  return () => {
    changes.disconnect()
    flight.disconnect()
    resize.disconnect()
    motion.removeEventListener('change', sync)
    document.removeEventListener('visibilitychange', sync)
    window.removeEventListener('blur', blur)
    window.removeEventListener('focus', focus)
    stop()
  }
}
