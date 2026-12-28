import { useEffect, useState } from "react"
import { insertPage, type WorkPage } from "./workFolders"

type Drag = { id: string; x: number; y: number; preview: boolean; waiting?: boolean; slot?: number }

export function useFolderDrag(
  pages: Map<string, WorkPage>, items: string[], visible: boolean,
  commit: (items: string[], id: string) => void,
) {
  const [drag, setDrag] = useState<Drag>()
  useEffect(() => {
    let origin: { id: string; pointer: number; x: number; y: number } | undefined
    let live: Drag | undefined
    let wait = 0
    let frame = 0
    let suppress = false
    let clickTimer = 0
    function begin(event: PointerEvent) {
      if (!event.isPrimary || event.button !== 0 || !(event.target instanceof Element)) return
      const id = event.target.closest<HTMLElement>("[data-work-page]")?.dataset.workPage
      if (!id || !pages.has(id)) return
      origin = { id, pointer: event.pointerId, x: event.clientX, y: event.clientY }
    }
    function locate() {
      if (!live) return
      const { x, y } = live
      const target = document.elementFromPoint(x, y)
      const tab = target?.closest("[data-folder-tab]")
      live.waiting = !visible && !live.preview && !!tab
      if (live.waiting) {
        if (!wait) wait = window.setTimeout(() => {
          if (live) {
            live.preview = true
            live.waiting = false
            setDrag({ ...live })
          }
        }, 400)
      } else {
        clearTimeout(wait)
        wait = 0
      }
      live.slot = undefined
      cancelAnimationFrame(frame)
      const list = target?.closest<HTMLElement>("[data-folder-list]")
      if (target?.closest("[data-folder-cover]")) live.slot = items.length
      if (list) {
        const rows = Array.from(list.querySelectorAll("[data-folder-row]"))
        const slot = rows.findIndex(row => {
          const rect = row.getBoundingClientRect()
          return y < rect.top + rect.height / 2
        })
        live.slot = slot < 0 ? rows.length : slot
        const rect = list.getBoundingClientRect()
        const speed = y < rect.top + 28 ? -7 : y > rect.bottom - 28 ? 7 : 0
        if (speed) frame = requestAnimationFrame(() => {
          const top = list.scrollTop
          list.scrollTop += speed
          if (top !== list.scrollTop) locate()
        })
      }
      setDrag({ ...live })
    }
    function move(event: PointerEvent) {
      if (!origin || origin.pointer !== event.pointerId) return
      const x = event.clientX, y = event.clientY
      if (!live && Math.hypot(x - origin.x, y - origin.y) < 6) return
      event.preventDefault()
      live = { id: origin.id, x, y, preview: live?.preview ?? false }
      locate()
    }
    function finish(event?: PointerEvent) {
      if (event && event.pointerId !== origin?.pointer) return
      origin = undefined
      clearTimeout(wait)
      wait = 0
      cancelAnimationFrame(frame)
      if (!live) return
      if (event?.type === "pointerup") {
        live.x = event.clientX
        live.y = event.clientY
        locate()
        cancelAnimationFrame(frame)
      }
      if (event?.type === "pointerup" && live.slot !== undefined) {
        commit(insertPage(items, live.id, live.slot), live.id)
      }
      live = undefined
      setDrag(undefined)
      suppress = true
      clickTimer = window.setTimeout(() => { suppress = false }, 0)
    }
    function cancel() { finish() }
    function escape(e: KeyboardEvent) { if (e.key === "Escape") cancel() }
    function guard(e: MouseEvent) {
      if (!suppress) return
      e.preventDefault()
      e.stopImmediatePropagation()
    }
    document.addEventListener("pointerdown", begin, true)
    document.addEventListener("pointermove", move, true)
    document.addEventListener("pointerup", finish, true)
    document.addEventListener("pointercancel", finish, true)
    document.addEventListener("keydown", escape, true)
    document.addEventListener("click", guard, true)
    window.addEventListener("blur", cancel)
    return () => {
      clearTimeout(wait)
      clearTimeout(clickTimer)
      if (live) setDrag(undefined)
      cancelAnimationFrame(frame)
      document.removeEventListener("pointerdown", begin, true)
      document.removeEventListener("pointermove", move, true)
      document.removeEventListener("pointerup", finish, true)
      document.removeEventListener("pointercancel", finish, true)
      document.removeEventListener("keydown", escape, true)
      document.removeEventListener("click", guard, true)
      window.removeEventListener("blur", cancel)
    }
  }, [pages, items, visible, commit])
  return drag
}
