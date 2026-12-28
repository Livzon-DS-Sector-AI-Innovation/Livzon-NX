import { useEffect, type ReactNode, type RefObject } from "react"

// The on-screen keyboard can shrink the visual viewport without changing 100dvh.
export function useAssistantViewport(panel: RefObject<HTMLElement | null>, visible: boolean) {
  useEffect(() => {
    const element = panel.current
    const screen = window.visualViewport
    if (!visible || !element || !screen) return
    function reset() {
      element?.style.removeProperty("--agent-visible-height")
      element?.style.removeProperty("--agent-visible-top")
      element?.removeAttribute("data-compact")
    }
    function measure() {
      if (!element || !screen || window.innerWidth > 480 || screen.scale !== 1) return reset()
      const gap = window.innerHeight - screen.height > 100 ? 0 : 10
      element.toggleAttribute("data-compact", screen.height < 540)
      element.style.setProperty("--agent-visible-top", (screen.offsetTop + gap) + "px")
      element.style.setProperty("--agent-visible-height", (screen.height - 2 * gap) + "px")
    }
    measure()
    screen.addEventListener("resize", measure)
    screen.addEventListener("scroll", measure)
    window.addEventListener("resize", measure)
    return () => {
      screen.removeEventListener("resize", measure)
      screen.removeEventListener("scroll", measure)
      window.removeEventListener("resize", measure)
      reset()
    }
  }, [panel, visible])
}

export function AssistantDialog({ children, onDismiss }: { children: ReactNode; onDismiss: () => void }) {
  return (
    <div role="dialog" aria-modal="true" aria-label="智能助手" className="agent-window-overlay"
      onClick={event => {
        if (event.target === event.currentTarget) onDismiss()
      }}
      onKeyDown={event => {
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
          event.preventDefault()
          event.stopPropagation()
          return
        }
        const root = event.currentTarget
        if (event.key !== "Tab" || event.defaultPrevented || !root.contains(event.target as Node)) return
        const controls = Array.from(root.querySelectorAll<HTMLElement>(
          "button, input, select, textarea, a[href], [tabindex], [contenteditable=true]",
        )).filter(el => el.tabIndex >= 0 && !el.matches(":disabled") && el.getClientRects().length)
        const first = controls[0]
        const last = controls.at(-1)
        if (event.shiftKey ? event.target === first || event.target === root.firstElementChild : event.target === last) {
          event.preventDefault()
          const next = event.shiftKey ? last : first
          next?.focus()
        }
      }}
    >
      {children}
    </div>
  )
}
