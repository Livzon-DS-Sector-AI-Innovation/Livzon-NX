import { useLayoutEffect, useRef } from "react"
import glass from "./Glass.module.css"
import styles from "./NavigationGlass.module.css"
import { createSlide, type Axis } from "./NavigationGlassMotion"
import { useReflection } from "./useReflection"

export function Reflection({ vertical = false, interactive = false }: { vertical?: boolean; interactive?: boolean }) {
  const beam = useReflection(vertical, interactive)
  return <span aria-hidden="true" className={glass.sheet}>
    {interactive ? <span ref={beam} className={glass.glint} /> : <span ref={beam} className={glass.sweep}>
      <span className={glass.near} /><span className={glass.far} />
    </span>}
  </span>
}

interface NavigationGlassProps {
  axis: Axis
  selection?: string
  items: readonly { key: string; label: string }[]
}

export function NavigationGlass({ axis, selection, items }: NavigationGlassProps) {
  const layout = items.map(item => item.key + "/" + item.label).join("|")
  const previous = useRef<string | undefined>(undefined)
  const ref = useRef<HTMLSpanElement>(null)
  const slideRef = useRef<ReturnType<typeof createSlide> | null>(null)
  useLayoutEffect(() => {
    if (!ref.current) return
    const slide = createSlide(ref.current, axis)
    slideRef.current = slide
    const motion = window.matchMedia("(prefers-reduced-motion: reduce), (forced-colors: active)")
    motion.addEventListener?.("change", slide.stop)
    document.addEventListener("visibilitychange", slide.stop)
    window.addEventListener("pagehide", slide.stop)
    return () => {
      motion.removeEventListener?.("change", slide.stop)
      document.removeEventListener("visibilitychange", slide.stop)
      window.removeEventListener("pagehide", slide.stop)
      slide.stop()
      slideRef.current = null
    }
  }, [axis])
  useLayoutEffect(() => {
    const band = ref.current
    const host = band?.parentElement
    if (!band || !host) return
    const vertical = axis === "vertical"
    const changed = previous.current !== undefined && previous.current !== selection
    previous.current = selection
    const selector = vertical
      ? "[data-settings-tab][data-target], [data-folder-row][data-target], .glass-target.ant-menu-item, .glass-target > .ant-menu-submenu-title"
      : ":scope > [data-target]"
    const motion = window.matchMedia("(prefers-reduced-motion: reduce), (forced-colors: active)")
    let lastWidth = 0
    const place = (slide: boolean) => {
      const target = host.querySelector<HTMLElement>(selector)
      if (!target) {
        slideRef.current?.stop()
        band.hidden = true
        return
      }
      // Measure both in the same frame before interrupting a previous slide.
      const start = band.getBoundingClientRect()
      const end = target.getBoundingClientRect()
      const bounds = host.getBoundingClientRect()
      const x = end.left - bounds.left + host.scrollLeft - host.clientLeft
      const y = end.top - bounds.top + host.scrollTop - host.clientTop
      if (!slide && !band.hidden && band.offsetLeft === Math.round(x) && band.offsetTop === Math.round(y)
        && band.offsetWidth === Math.round(end.width) && band.offsetHeight === Math.round(end.height)
        && host.clientWidth === lastWidth) return
      lastWidth = host.clientWidth
      if (!vertical && host.scrollWidth > host.clientWidth && host.clientWidth) {
        const left = Math.min(x - 5, Math.max(host.scrollLeft, x + end.width + 5 - host.clientWidth))
        if (Math.abs(left - host.scrollLeft) > 1) {
          host.scrollTo({ left, behavior: slide && !motion.matches ? "smooth" : "instant" })
        }
      }
      band.hidden = !end.width || !end.height
      Object.assign(band.style, {
        left: `${x}px`, top: `${y}px`, width: `${end.width}px`, height: `${end.height}px`,
      })
      if (!slide || band.hidden || !start.width || !start.height || motion.matches || !band.animate) return slideRef.current?.stop()
      slideRef.current?.start(target, start, end)
    }
    place(changed)
    const observer = new ResizeObserver(() => place(false))
    observer.observe(host)
    const observeTargets = () => {
      const target = host.querySelector<HTMLElement>(selector)
      if (target) observer.observe(target)
      if (vertical) {
        host.querySelectorAll(".ant-menu-sub").forEach(element => observer.observe(element))
        target?.scrollIntoView?.({ block: "nearest", inline: "nearest" })
      }
    }
    observeTargets()
    // Inline menu children mount lazily. Track their real size through expansion.
    const branches = new MutationObserver(() => {
      observeTargets()
      place(false)
    })
    if (vertical && host.querySelector(".ant-menu")) branches.observe(host, { childList: true, subtree: true })
    return () => {
      branches.disconnect()
      observer.disconnect()
    }
  }, [axis, selection, layout])

  return <span ref={ref} aria-hidden="true" className={`${styles.band} ${axis === "vertical" ? glass.vertical : ""}`} data-axis={axis}><span className={glass.pane} /></span>
}
