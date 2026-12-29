import { useLayoutEffect, useRef } from 'react'
import { startDaylight } from './daylight'
import { foldLoginCard } from './foldLoginCard'
import styles from './AuthLayout.module.css'

function layout(host: HTMLElement, surface: HTMLElement, sheet: HTMLElement, anchor: HTMLElement) {
  const tactile = window.matchMedia('(pointer: coarse)')
  const cap = (n: number, min: number, max: number) => Math.min(max, Math.max(min, n))
  const width = host.clientWidth || 1024
  const phone = width <= 748
  const h = host.clientHeight || 640,
    middle = width < 1140
  const tight = phone ? h < 750 || width < 354 : h <= 610 || width < 868
  const size = phone
    ? cap((width - 320) / 165, 0, 1) * 0.4
    : Math.min(cap((h - 580) / 340, 0, 1), cap((width - 790) / 870, 0, 1))
  host.dataset.layout = phone ? 'mobile' : middle ? 'middle' : 'wide'
  host.dataset.slim = String(tight)
  host.dataset.wide = String(width / h > 2.04)
  const px = (key: string, v: number) => surface.style.setProperty('--' + key, v.toFixed(2) + 'px')
  const cardWidth = phone
    ? Math.min(width - 32, 405)
    : Math.min(width * 0.447, Math.max(330, 340 + size * 121))
  const hero = phone ? cap(width * 0.081, 25, 39) : cap(Math.min(width * 0.042, h * 0.079), 32, 66)
  px('panel', cardWidth)
  px('pad', phone ? cap(width * 0.067, 19, 36) : 27 + size * 19)
  px('py', tight ? 19 : phone ? 24 : 26 + size * 18)
  px('gap', tight ? 17 : phone ? 20 : 23 + size * 11)
  px('hero-size', hero)
  px('latin', Math.max(11, hero * 0.27))
  px('lh', phone ? 30 : 34 + size * 8)
  px('head', phone ? 25 : 26 + size * 6)
  px('fs', tight ? 13 : phone ? 14 : 13.5 + size * 2)
  px('btn', tight ? 46 : phone ? 49 : 48 + size * 9)
  px('bio', tight ? 32 : 38 + size * 5)
  px('inner', tight ? 276 : phone ? 297 : 299 + size * 69)
  surface.style.setProperty('--ic', tight ? '.74' : phone ? '.81' : (0.85 + 0.2 * size).toFixed(3))
  surface.style.setProperty('--tracking', (hero < 29 ? '.146' : hero < 36 ? '.26' : '.327') + 'em')
  const w = tactile.matches ? 42 : phone ? 31 : 33 + size * 5
  px('tap-width', w)
  px('tap-height', tactile.matches ? 40 : phone ? 28 : 29 + size * 4)
  if (phone) {
    const ph = cap(h * 0.58, 360, 650)
    px('photo-y', ph)
    px('name-y', Math.min(h * 0.17, ph * 0.285))
  }
  const center = phone ? Math.min(h * 0.68, h - 67 - sheet.offsetHeight / 2) : h * 0.5
  anchor.style.left =
    Math.round((phone ? 0.5 : middle ? 0.74 : 0.7525) * width - sheet.offsetWidth / 2) + 'px'
  anchor.style.top = Math.round(center - sheet.offsetHeight / 2) + 'px'
}

export function useAuthMotion(step?: string, cycle = false) {
  const ref = useRef<HTMLElement>(null)
  useLayoutEffect(() => {
    const host = ref.current
    if (!host) return
    const surface = host.querySelector<HTMLElement>('.' + styles.login)
    const anchor = host.querySelector<HTMLElement>('.' + styles.anchor)
    const sheetElement = host.querySelector<HTMLElement>('.' + styles.sheet)
    if (!surface || !anchor || !sheetElement) return
    const sheet = sheetElement
    const resize = () => layout(host, surface, sheet, anchor)
    resize()
    const stopCycle = cycle ? startDaylight(host, surface, sheet) : undefined
    const observer = new ResizeObserver(resize)
    observer.observe(host)
    observer.observe(sheet)
    const preferMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
    let aimX = 0,
      aimY = 0,
      lit = 0,
      glow = 0,
      x = 0,
      y = 0,
      job = 0,
      last = 0
    function reflect(tm: number) {
      job = 0
      const dt = last ? Math.min(48, Math.max(1, tm - last)) : 16
      last = tm
      const speed = 1 - Math.exp(-dt / 82)
      x += (aimX - x) * speed
      y += (aimY - y) * speed
      glow += (lit - glow) * speed
      sheet.style.setProperty('--glint', (x * 27).toFixed(2) + '%')
      sheet.style.setProperty('--lit', (glow * 0.53).toFixed(3))
      sheet.style.setProperty('--yaw', (x * 8).toFixed(2) + 'deg')
      sheet.style.setProperty('--pitch', (-y * 6).toFixed(2) + 'deg')
      if (Math.abs(aimX - x) + Math.abs(aimY - y) + Math.abs(lit - glow) > 0.003)
        job = requestAnimationFrame(reflect)
      else last = 0
    }
    function move(e: PointerEvent) {
      if (
        e.pointerType === 'touch' ||
        preferMotion.matches ||
        surface?.classList.contains(styles.flying)
      )
        return
      const b = sheet.getBoundingClientRect()
      aimX = (2 * (e.clientX - b.x)) / b.width - 1
      aimY = (2 * (e.clientY - b.y)) / b.height - 1
      lit = 1
      if (!job) job = requestAnimationFrame(reflect)
    }
    sheet.addEventListener('pointermove', move)
    function rest() {
      aimX = aimY = lit = 0
      if (!job) job = requestAnimationFrame(reflect)
    }
    window.addEventListener('blur', rest)
    sheet.addEventListener('pointerleave', rest)
    return () => {
      stopCycle?.()
      observer.disconnect()
      cancelAnimationFrame(job)
      window.removeEventListener('blur', rest)
      sheet.removeEventListener('pointerleave', rest)
      sheet.removeEventListener('pointermove', move)
    }
  }, [cycle])
  const previousStep = useRef(step)
  useLayoutEffect(() => {
    const host = ref.current
    const previous = previousStep.current
    previousStep.current = step
    if (host && previous !== step) {
      const content = host.querySelector<HTMLElement>('.' + styles.content)
      if (content) content.parentElement?.scrollTo?.(0, 0)
      if (document.activeElement === document.body && previous && step !== 'signedOut') {
        content
          ?.querySelector<HTMLElement>('input:not([type=hidden]), summary, button, a')
          ?.focus({ preventScroll: true })
      }
    }
    if (
      !host ||
      (step !== 'signedOut' && step !== 'resume') ||
      previous === 'help' ||
      previous === 'local' ||
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    )
      return
    return foldLoginCard(host, true)
  }, [step])
  return ref
}
