import { navigationFeedback } from "./NavigationFeedback"
import { useEffect, useRef, useState, type ReactNode } from "react"
import { NavigationDialog } from "./NavigationDialog"
import {
  CheckOutlined, CloseOutlined, DeleteOutlined, EditOutlined, FileTextOutlined,
  FolderAddOutlined, FolderOpenOutlined, FolderOutlined, MinusOutlined, PlusOutlined,
  HolderOutlined, SearchOutlined, SettingOutlined,
} from "@ant-design/icons"
import type { Panel, WorkFolders } from "./workFolderContext"
import { insertPage, type WorkPage } from "./workFolders"
import { Bookmark } from "./WorkFolderRail"
import styles from "./WorkFolders.module.css"

function Catalog({ work, mode }: { work: WorkFolders; mode: "add" | "search" }) {
  const pages = [...work.pages.values()]
  const groups = [...new Map(pages.map(p => [p.module, p.group]))]
  const [group, setGroup] = useState(work.current?.module ?? groups[0]?.[0])
  const [query, setQuery] = useState("")
  const [index, highlight] = useState(0)
  const list = useRef<HTMLDivElement>(null)
  const lower = (s: string) => s.toLowerCase().replace(/\s/g, "")
  const term = lower(query)
  const rank = (p: WorkPage) => Number(lower(p.item.label) === term) * 100 +
    Number(lower(p.item.label).includes(term)) * 12 + Number(work.folder.items.includes(p.id)) * 6 + Number(p.module === group) * 2
  const matches = term ? pages.filter(p => lower(p.group + p.section + p.item.label).includes(term))
    .sort((a, b) => rank(b) - rank(a)) : pages.filter(p => p.module === group)
  const activate = (page: WorkPage) => {
    if (mode === "add") work.mark(page.id)
    else work.open(page.id)
  }
  useEffect(() => {
    list.current?.querySelector('[data-lit="true"]')?.scrollIntoView?.({ block: "nearest" })
  }, [index, group, query])
  return <>
    <label className={styles.search}><SearchOutlined aria-hidden />
      <input type="search" autoFocus autoComplete="off" aria-label="搜索全部页面" placeholder="搜索页面、模块或菜单"
        value={query} onChange={e => { setQuery(e.target.value); highlight(0) }}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing) return
          if (e.key === "Enter" && matches[index]) activate(matches[index])
          if (e.key === "ArrowDown" || e.key === "ArrowUp") {
            e.preventDefault()
            highlight(Math.max(0, Math.min(matches.length - 1, index + (e.key === "ArrowDown" ? 1 : -1))))
          }
        }} /><kbd>Esc</kbd>
    </label>
    <div className={styles.catalog}>
      <nav aria-label="按模块筛选">{groups.map(([id, name]) =>
        <button key={id} aria-pressed={!term && id === group} onClick={() => {
          setGroup(id); setQuery(""); highlight(0)
        }}>{name}<small>{pages.filter(p => p.module === id).length}</small></button>)}</nav>
      <div ref={list}>
        {!matches.length && <p>没有匹配的页面，请换个关键词。</p>}
        {matches.map((p, i) => {
          const pinned = work.folder.items.includes(p.id)
          return <div key={p.id}>
            {!term && (!i || p.section !== matches[i - 1].section) && <h4>{p.section || p.group}</h4>}
            <div className={styles.line} data-lit={i === index} onPointerMove={() => highlight(i)}>
              <button onClick={() => activate(p)}>
                <FileTextOutlined aria-hidden /><span>{p.item.label}</span>
                {work.current === p && <small>当前页</small>}{term && <small>{p.group}</small>}
              </button>
              {mode === "add" ? <button className={styles.add} aria-pressed={pinned} onClick={() => work.mark(p.id)}>
                {pinned ? <CheckOutlined aria-hidden /> : <PlusOutlined aria-hidden />}{pinned ? "已添加" : "添加"}
              </button> : <Bookmark work={work} page={p} />}
            </div>
          </div>
        })}
      </div>
    </div>
    <div className={styles.footer}><FolderOutlined aria-hidden />{work.folder.title}
      {mode === "add" ? <button className={styles.primary} onClick={() => work.panel(null)}>完成 <CheckOutlined aria-hidden /></button>
        : <small>方向键选择　回车打开</small>}
    </div>
  </>
}

function SortableList({ rows, onMove }: {
  rows: { id: string; label: string; content: ReactNode }[]
  onMove: (from: number, to: number) => void
}) {
  const list = useRef<HTMLDivElement>(null)
  const [drag, setDrag] = useState<{ from: number; to: number; pointer: number; start: number; offset: number }>()
  const scroll = useRef(0)
  const dragging = !!drag
  useEffect(() => {
    if (!dragging) return
    function cancel() { setDrag(undefined) }
    function escape(e: KeyboardEvent) {
      if (e.key !== "Escape") return
      e.stopPropagation()
      cancel()
    }
    window.addEventListener("keydown", escape, true)
    window.addEventListener("blur", cancel)
    return () => {
      window.removeEventListener("keydown", escape, true)
      window.removeEventListener("blur", cancel)
    }
  }, [dragging])

  function locate(x: number, y: number) {
    const host = list.current
    if (!host || !drag) return
    const rect = host.getBoundingClientRect()
    const bounds = host.parentElement?.getBoundingClientRect() ?? rect
    if (x < rect.left || x > rect.right || y < bounds.top - 12 || y > Math.min(bounds.bottom, rect.bottom) + 12) return
    const height = rect.height / rows.length
    const to = Math.max(0, Math.min(rows.length - 1, Math.floor((y - rect.top) / height)))
    return { ...drag, to, offset: y - rect.top - drag.start }
  }

  useEffect(() => () => cancelAnimationFrame(scroll.current), [dragging])
  function track(x: number, y: number) {
    const container = list.current?.parentElement
    if (!container || !drag) return
    const bounds = container.getBoundingClientRect()
    const speed = y < bounds.top + 24 ? -6 : y > bounds.bottom - 24 ? 6 : 0
    const next = locate(x, y)
    setDrag(next ?? { ...drag, to: drag.from, offset: 0 })
    cancelAnimationFrame(scroll.current)
    const canScroll = speed < 0 ? container.scrollTop > 0 : container.scrollTop + container.clientHeight < container.scrollHeight
    if (speed && next && canScroll) scroll.current = requestAnimationFrame(() => {
      const before = container.scrollTop
      container.scrollTop += speed
      if (container.scrollTop !== before) track(x, y)
    })
  }

  return <div ref={list}>
    {rows.map(({ id, label, content }, i) => {
      const moving = drag?.from === i
      const shift = drag && i > drag.from && i <= drag.to ? -1 : drag && i < drag.from && i >= drag.to ? 1 : 0
      return <div key={id} className={styles.line} data-moving={moving || undefined}
        style={{ translate: moving ? "0 " + drag.offset + "px" : shift ? "0 " + shift * 100 + "%" : undefined }}>
        {content}
        {rows.length > 1 && <button className={styles.handle} title="拖动排序"
          aria-label={"拖动排序「" + label + "」"} aria-keyshortcuts="PageUp PageDown Home End"
          onKeyDown={e => {
            const to = { PageUp: i - 1, PageDown: i + 1, Home: 0, End: rows.length - 1 }[e.key]
            if (drag || to === undefined || !rows[to]) return
            e.preventDefault()
            onMove(i, to)
          }}
          onPointerDown={e => {
            if (e.button !== 0 || !e.isPrimary || !list.current) return
            e.currentTarget.setPointerCapture(e.pointerId)
            setDrag({ from: i, to: i, pointer: e.pointerId, start: e.clientY - list.current.getBoundingClientRect().top, offset: 0 })
          }}
          onPointerMove={e => { if (drag?.pointer === e.pointerId) track(e.clientX, e.clientY) }}
          onPointerUp={e => {
            if (drag?.pointer !== e.pointerId) return
            const next = locate(e.clientX, e.clientY)
            setDrag(undefined)
            if (next && next.from !== next.to) onMove(next.from, next.to)
          }}
          onLostPointerCapture={() => setDrag(undefined)}
          onPointerCancel={() => setDrag(undefined)}><HolderOutlined aria-hidden /></button>}
      </div>
    })}
  </div>
}

export function FolderDialog({ work, panel, back }: { work: WorkFolders; panel: Panel; back?: () => void }) {
  const { folder, prefs, pages } = work
  const rename = panel === "rename"
  const [name, setName] = useState(rename ? folder.title : "")
  const [error, setError] = useState("")
  const wide = panel === "add" || panel === "search"
  const titles = {
    folders: "我的工作夹", manage: "整理「" + folder.title + "」", new: "新建工作夹", rename: "重命名工作夹",
    delete: "删除工作夹", reset: "恢复初始工作夹", recent: "最近访问",
    add: "添加到「" + folder.title + "」", search: "搜索页面",
  }
  const close = () => work.panel(null)
  const recent = prefs.recent.filter(id => id !== work.current?.id)
  return <NavigationDialog title={titles[panel]} icon={panel === "search" ? "search" : "folderOpen"}
    close={close} back={back} width={wide ? 730 : 444} bodyClass={styles.dialog}>
      {wide && <Catalog work={work} mode={panel} />}
      {panel === "folders" && <>
        <SortableList onMove={work.moveFolder} rows={prefs.folders.map((f, i) => ({
          id: f.title, label: f.title,
          content: <button aria-pressed={i === prefs.active} onClick={() => work.select(i)} title={f.title}>
            <FolderOutlined aria-hidden /><span>{f.title}</span>
            <small>{f.items.length} 个页面{f.last && " · " + pages.get(f.last)?.item.label}</small>
            {i === prefs.active && <CheckOutlined aria-hidden />}
          </button>,
        }))} />
        <hr />
        <button onClick={() => work.panel("new")}><FolderAddOutlined aria-hidden />新建工作夹</button>
        <button onClick={() => work.panel("manage")}><SettingOutlined aria-hidden />整理当前工作夹</button>
      </>}
      {panel === "manage" && <>
        <SortableList onMove={(from, to) => {
          // insertPage takes a slot in the original list, before removal.
          work.edit({ items: insertPage(folder.items, folder.items[from], to > from ? to + 1 : to) })
        }} rows={folder.items.map(id => {
          const label = pages.get(id)?.item.label ?? id
          return { id, label, content: <>
            <FileTextOutlined aria-hidden /><span title={label}>{label}</span>
            <button aria-label={"从工作夹移除「" + label + "」"} onClick={() => work.mark(id)}><MinusOutlined aria-hidden /></button>
          </> }
        })} />
        <hr />
        <button onClick={() => work.panel("add")}><PlusOutlined aria-hidden />跨模块添加页面</button>
        <button onClick={() => work.panel("rename")}><EditOutlined aria-hidden />重命名工作夹</button>
        <button onClick={() => work.panel("delete")}><DeleteOutlined aria-hidden />删除这个工作夹</button>
        <button onClick={() => work.panel("reset")}><FolderOpenOutlined aria-hidden />恢复初始工作夹</button>
      </>}
      {(rename || panel === "new") && <form onSubmit={e => {
        e.preventDefault()
        const title = name.trim()
        if (!title) return setError("请填写工作夹名称")
        if (prefs.folders.some(f => f.title === title && (!rename || f !== folder))) return setError("已存在同名工作夹")
        if (rename) { work.edit({ title }); close() } else work.create(title)
      }}>
        <input autoFocus onFocus={e => e.target.select()} aria-label="工作夹名称" maxLength={14}
          autoComplete="off" placeholder="例如，月底盘点" value={name} onChange={e => { setName(e.target.value); setError("") }} />
        {error && <p role="alert">{error}</p>}
        <div className={styles.footer}><button type="button" onClick={back ?? close}>取消</button>
          <button className={styles.primary}>{rename ? "保存" : "创建并添加页面"}</button></div>
      </form>}
      {(panel === "delete" || panel === "reset") && <>
        <p>{panel === "delete" ? "删除「" + folder.title + "」及其快捷入口，原业务页面不受影响。" +
          (prefs.folders.length === 1 ? "将保留一个空的「我的工作夹」。" : "") :
          "清除自定义工作夹、页面排序和访问记录，恢复初始工作夹。"}</p>
        <div className={styles.footer}><button onClick={close}>取消</button>
          <button className={styles.primary} onClick={() => panel === "delete" ? work.removeFolder() : work.reset()}>
            {panel === "delete" ? "删除工作夹" : "确认恢复"}
          </button></div>
      </>}
      {panel === "recent" && <>
        {recent.map(id => <button key={id} onClick={() => work.open(id)}>
          <FileTextOutlined aria-hidden />{pages.get(id)?.item.label}<small>{pages.get(id)?.group}</small></button>)}
        {!recent.length && <button onClick={() => work.panel("search")}><SearchOutlined aria-hidden />选择业务页面</button>}
      </>}
  </NavigationDialog>
}

export function QuickPages({ module, anchor, work, close }: {
  module: string; anchor: HTMLElement; work: WorkFolders; close: () => void
}) {
  const ref = useRef<HTMLDivElement>(null)
  const rect = anchor.getBoundingClientRect()
  const pages = [...work.pages.values()].filter(p => p.module === module)
  useEffect(() => {
    const panel = ref.current
    panel?.querySelector<HTMLButtonElement>("button[data-work-page]")?.focus({ preventScroll: true })
  }, [anchor])
  useEffect(() => {
    const panel = ref.current
    function outside(e: PointerEvent) {
      if (e.target instanceof Node && !panel?.contains(e.target)) close()
    }
    document.addEventListener("pointerdown", outside)
    return () => document.removeEventListener("pointerdown", outside)
  }, [close])
  return <div onClickCapture={navigationFeedback} ref={ref} className={styles.quick} role="dialog" aria-label={anchor.textContent + "快捷菜单"}
    style={{ top: rect.bottom + 6, left: Math.max(8, Math.min(innerWidth - 308, rect.left)) }}
    onKeyDown={e => {
      if (e.key === "Escape") { close(); anchor.focus() }
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault()
        const rows = Array.from(e.currentTarget.querySelectorAll<HTMLButtonElement>("[data-work-page]"))
        const i = rows.findIndex(r => r === document.activeElement)
        rows[(i + (e.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length]?.focus()
      }
    }}>
    <div className={styles.line}><span>{anchor.textContent}</span><button aria-label="关闭" onClick={close}><CloseOutlined aria-hidden /></button></div>
    {pages.map((p, i) => <div key={p.id}>
      {p.section && pages[i - 1]?.section !== p.section && <h4>{p.section}</h4>}
      <div className={styles.line}><button data-work-page={p.id} onClick={() => work.open(p.id)}>
        <FileTextOutlined aria-hidden /><span>{p.item.label}</span></button><Bookmark work={work} page={p} /></div>
    </div>)}
  </div>
}
