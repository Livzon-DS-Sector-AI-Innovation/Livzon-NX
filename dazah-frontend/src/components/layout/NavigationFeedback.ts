import { reducedNavigationMotion } from "./navigationInteraction"
import type { MouseEvent } from "react"
import styles from "./Glass.module.css"

const flashes = new WeakMap<HTMLElement, Animation>()

export function navigationFeedback(event: MouseEvent<HTMLElement>) {
  if (!(event.target instanceof Element) || event.target instanceof HTMLInputElement) return
  const key = event.target.closest<HTMLElement>(
    'button:enabled, a, .ant-menu-item, .ant-menu-submenu-title, .ant-radio-button-wrapper',
  )
  if (!key || !event.currentTarget.contains(key) || key.matches('[data-folder-cover], [aria-disabled="true"]')
    || !key.animate || reducedNavigationMotion().matches) return
  const box = key.getBoundingClientRect()
  key.style.setProperty("--tap-x", event.detail ? event.clientX - box.left + "px" : "50%")
  key.style.setProperty("--tap-y", event.detail ? event.clientY - box.top + "px" : "50%")
  key.classList.add(styles.tap)
  const easing = "cubic-bezier(.19,.8,.28,1)"
  flashes.get(key)?.cancel()
  const flash = key.animate([{ opacity: .92 }, { opacity: 0 }], { duration: 290, easing, pseudoElement: "::after" })
  flashes.set(key, flash)
  flash.onfinish = () => {
    if (flashes.get(key) !== flash) return
    flashes.delete(key)
    key.classList.remove(styles.tap)
    key.style.removeProperty("--tap-x")
    key.style.removeProperty("--tap-y")
  }
  requestAnimationFrame(() => {
    if (!key.isConnected || !key.matches('[aria-pressed="true"], .ant-radio-button-wrapper-checked')) return
    key.querySelector("svg")?.animate([{ scale: ".9" }, { scale: "1.12", offset: .52 }, { scale: "1" }],
      { duration: 250, easing })
  })
}
