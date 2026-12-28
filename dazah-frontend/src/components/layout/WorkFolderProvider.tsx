import { Suspense, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react"
import { usePathname, useRouter, useSearchParams } from "next/navigation"
import type { ModuleMenu } from "@/lib/menu-config"
import { requestSidebarNavigation } from "@/lib/sidebar-navigation"
import type { User } from "@/types/user"
import { currentWorkPage, defaultFolders, restorePreferences, workHref, workPages, type Preferences } from "./workFolders"
import { FolderContext, type Panel, type WorkFolders } from "./workFolderContext"
import { FolderDialog, QuickPages } from "./WorkFolderPanels"
import { useFolderDrag } from "./useFolderDrag"
import styles from "./WorkFolders.module.css"

function RouteTracker({ update }: { update: (query: string) => void }) {
  const params = useSearchParams()
  useEffect(() => update(params.toString()), [params, update])
  return null
}

export function WorkFolderProvider({ user, modules, children }: {
  user: User; modules: ModuleMenu[]; children: ReactNode
}) {
  const pages = useMemo(() => workPages(modules, user), [modules, user])
  const storage = user.impersonation ? null : "dazah-work-folders:v1:" + user.id
  const router = useRouter()
  const pathname = usePathname()
  const [query, setQuery] = useState<string>()
  const search = useMemo(() => new URLSearchParams(query), [query])
  const current = useMemo(() => query === undefined ? undefined : currentWorkPage(pages, pathname, search),
    [pages, pathname, search, query])
  const [state, setState] = useState<Preferences>()
  const received = useRef<Preferences | undefined>(undefined)
  const [dialog, setDialog] = useState<{ stack: Panel[]; returnTo?: () => void } | null>(null)
  const activePanel = dialog?.stack.at(-1)
  function panel(next: Panel | null, returnTo?: () => void) {
    if (!next) return setDialog(null)
    setDialog(previous => previous && !returnTo
      ? { ...previous, stack: [...previous.stack, next] }
      : { stack: [next], returnTo })
  }
  function backPanel() {
    if (!dialog) return
    if (dialog.stack.length > 1) {
      setDialog({ ...dialog, stack: dialog.stack.slice(0, -1) })
    } else {
      setDialog(null)
      dialog.returnTo?.()
    }
  }
  const [fly, setFly] = useState<{ module: string; anchor: HTMLElement }>()
  const [pending, setPending] = useState<string>()
  const [failed, setFailed] = useState(false)
  const [feedback, notify] = useState<string>()
  useEffect(() => {
    if (!feedback) return
    const timeout = window.setTimeout(() => notify(undefined), 1800)
    return () => clearTimeout(timeout)
  }, [feedback])

  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      let raw = null
      try { if (storage) raw = localStorage.getItem(storage) } catch { setFailed(true) }
      setState(restorePreferences(raw, pages))
    })
    return () => cancelAnimationFrame(frame)
  }, [storage, pages])

  useEffect(() => {
    if (!storage) return
    function sync(event: StorageEvent) {
      if (event.key !== storage) return
      // Never echo a second window's snapshot back to storage.
      const next = restorePreferences(event.newValue, pages)
      received.current = next
      setState(next)
      // A confirmation must always refer to the folder the user saw.
      setDialog(null)
      setFly(undefined)
    }
    window.addEventListener("storage", sync)
    return () => window.removeEventListener("storage", sync)
  }, [storage, pages])

  useEffect(() => {
    if (!storage || !state || failed || state === received.current) return
    try {
      const serialized = JSON.stringify({ version: 2, ...state })
      if (localStorage.getItem(storage) !== serialized) localStorage.setItem(storage, serialized)
    } catch { queueMicrotask(() => setFailed(true)) }
  }, [storage, state, failed])

  // Opening administration must expose its navigation without overwriting the business rail preference.
  const settingsPage = pathname === "/settings"
  const [settingsFolder, setSettingsFolder] = useState(false)
  const [trail, setTrail] = useState<{ ids: string[]; index: number }>({ ids: [], index: -1 })
  const moving = useRef<number | undefined>(undefined)
  const currentId = current?.id
  const ready = Boolean(state)
  useEffect(() => {
    if (!ready) return
    const frame = requestAnimationFrame(() => {
      setPending(undefined)
      if (!settingsPage) setSettingsFolder(false)
      const to = moving.current
      moving.current = undefined
      if (!currentId) return
      setTrail(previous => {
        if (to !== undefined && previous.ids[to] === currentId) return { ...previous, index: to }
        if (previous.ids[previous.index] === currentId) return previous
        const ids = [...previous.ids.slice(0, previous.index + 1), currentId].slice(-60)
        return { ids, index: ids.length - 1 }
      })
      setState(old => {
        if (!old) return old
        const recent = [currentId, ...old.recent.filter(id => id !== currentId)].slice(0, 20)
        const folders = old.folders.map((f, i) =>
          i === old.active && f.items.includes(currentId) ? { ...f, last: currentId } : f)
        return { ...old, recent, folders }
      })
    })
    return () => cancelAnimationFrame(frame)
  }, [ready, currentId, pathname, query, settingsPage])

  useEffect(() => {
    if (!pending) return
    const timeout = window.setTimeout(() => setPending(undefined), 15000)
    return () => clearTimeout(timeout)
  }, [pending])

  useEffect(() => {
    function shortcut(e: KeyboardEvent) {
      if (e.defaultPrevented || !(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== "k" || !pages.size) return
      e.preventDefault()
      setFly(undefined)
      setDialog({ stack: ["search"] })
    }
    window.addEventListener("keydown", shortcut)
    return () => window.removeEventListener("keydown", shortcut)
  }, [pages])

  const saved = state ?? defaultFolders()
  const prefs = settingsPage ? { ...saved, visible: settingsFolder } : saved
  const folder = prefs.folders[prefs.active]
  const drop = useCallback((items: string[], id: string) => {
    if (settingsPage) setSettingsFolder(true)
    setState(old => old && ({ ...old, visible: settingsPage ? old.visible : true, folders: old.folders.map((f, i) =>
      i === old.active ? { ...f, items } : f) }))
    setFly(undefined)
    notify("「" + pages.get(id)?.item.label + "」已放入第 " + (items.indexOf(id) + 1) + " 位")
  }, [pages, settingsPage])
  const drag = useFolderDrag(pages, folder.items, prefs.visible, drop)

  function close() {
    panel(null)
    setFly(undefined)
  }
  function navigate(id?: string, apply?: () => void) {
    const page = id && pages.get(id)
    const href = page && workHref(page, search)
    if (!href || id === currentId) {
      close()
      apply?.()
      return
    }
    requestSidebarNavigation(() => {
      close()
      apply?.()
      setPending(id)
      router.push(href)
    })
  }
  function step(delta: -1 | 0 | 1) {
    const index = trail.index + delta
    navigate(trail.ids[index], () => { moving.current = index })
  }
  const visible = prefs.visible || Boolean(drag?.preview)
  const value: WorkFolders = {
    pages, prefs, folder, current, pending, panel,
    visible,
    dragging: drag?.id, waiting: drag?.waiting, slot: drag?.slot,
    show: visible => settingsPage ? setSettingsFolder(visible) : setState({ ...prefs, visible }),
    moduleHref(module) {
      if (module === current?.module) return current.item.path
      const previous = prefs.recent.map(id => pages.get(id)).find(page => page?.module === module)
      return previous?.item.path
    },
    quick: (module, anchor) => setFly({ module, anchor }),
    open: id => navigate(id),
    back: settingsPage && trail.index >= 0 ? () => step(0) : trail.index > 0 ? () => step(-1) : undefined,
    forward: !settingsPage && trail.index < trail.ids.length - 1 ? () => step(1) : undefined,
    select(active) {
      const target = prefs.folders[active]
      if (!target) return
      navigate(target.last ?? target.items[0], () => {
        setState({ ...saved, active, visible: true })
      })
    },
    moveFolder(index, to) {
      const folders = [...saved.folders]
      if (index === to || !folders[index] || !folders[to]) return
      const [moved] = folders.splice(index, 1)
      folders.splice(to, 0, moved)
      setState({ ...saved, folders, active: folders.indexOf(folder) })
    },
    removeFolder() {
      const remaining = saved.folders.filter(f => f !== folder)
      const folders = remaining.length ? remaining : defaultFolders().folders
      setState({ ...saved, folders, active: Math.min(saved.active, folders.length - 1) })
      close()
      notify("已删除工作夹，原业务页面不受影响")
    },
    edit(patch) {
      const next = { ...folder, ...patch }
      if (next.last && !next.items.includes(next.last)) next.last = undefined
      setState({ ...saved, folders: prefs.folders.map(f => f === folder ? next : f) })
    },
    create(title) {
      if (settingsPage) setSettingsFolder(true)
      setState({ ...saved, active: prefs.folders.length, visible: settingsPage ? saved.visible : true, folders: [...prefs.folders, { title, items: [] }] })
      // The new folder already exists. Returning must not reopen the creation form.
      setDialog({ stack: ["folders", "add"] })
    },
    reset() { setSettingsFolder(false); setState(defaultFolders()); close() },
    mark(id) {
      if (!pages.has(id)) return
      const items = folder.items.includes(id) ? folder.items.filter(item => item !== id) : [...folder.items, id]
      value.edit({ items, last: currentId === id ? id : folder.last })
      if (!dialog) notify("「" + pages.get(id)?.item.label + "」已" + (items.includes(id) ? "加入" : "移出") + "「" + folder.title + "」")
    },
  }

  return <FolderContext.Provider value={ready && pages.size ? value : null}>
    <Suspense fallback={null}><RouteTracker update={setQuery} /></Suspense>
    {children}
    {ready && dialog && activePanel && <FolderDialog key={activePanel} work={value} panel={activePanel}
      back={dialog.stack.length > 1 || dialog.returnTo ? backPanel : undefined} />}
    {fly && !drag && <QuickPages {...fly} work={value} close={close} />}
    {drag && <div className={styles.chip} style={{ left: drag.x + 12, top: drag.y + 10 }}>
      {pages.get(drag.id)?.item.label}{!visible && <small>移到「工作夹」上停留</small>}
    </div>}
    {(failed || feedback) && <div role="status" data-agent-private className={styles.toast}>
      {failed ? "工作夹无法保存到此浏览器" : feedback}
    </div>}
  </FolderContext.Provider>
}
