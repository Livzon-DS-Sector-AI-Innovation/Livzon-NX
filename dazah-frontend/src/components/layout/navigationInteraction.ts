import type { MouseEvent } from "react"

export function isPlainNavigationClick(event: MouseEvent) {
  return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
}

export function reducedNavigationMotion() {
  return window.matchMedia("(prefers-reduced-motion: reduce), (forced-colors: active)")
}
