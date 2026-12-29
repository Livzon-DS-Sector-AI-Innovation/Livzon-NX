import { reducedNavigationMotion } from "./navigationInteraction"
import { useEffect, useRef } from "react"
import {
  LoadingOutlined, MoreOutlined, PlusOutlined,
} from "@ant-design/icons"
import glass from "./Glass.module.css"
import { NavigationIcon } from "./NavigationIcon"
import { NavigationGlass } from "./NavigationGlass"
import { useWorkFolders, type WorkFolders } from "./workFolderContext"
import type { WorkPage } from "./workFolders"
import styles from "./WorkFolders.module.css"

const modes = [{ key: "menu", label: "模块菜单" }, { key: "folder", label: "工作夹" }]

export function FolderSwitch({ work }: { work: WorkFolders }) {
  return <div className={styles.switcher} role="group" aria-label="切换左侧导航">
    <NavigationGlass axis="horizontal" selection={work.visible ? "folder" : "menu"} items={modes} />
    {modes.map(({ key, label }) => {
      const folder = key === "folder"
      return <button type="button" key={key} aria-pressed={work.visible === folder}
        data-folder-tab={folder || undefined} data-target={work.visible === folder || undefined}
        data-wait={folder && !!work.dragging && !work.visible || undefined}
        data-filling={folder && work.waiting || undefined}
        onClick={() => work.show(folder)}>{folder ? <NavigationIcon name="folder" /> : <NavigationIcon name="shelf" />}{label}</button>
    })}
  </div>
}

export function Bookmark({ work, page }: { work: WorkFolders; page: WorkPage }) {
  const marked = work.folder.items.includes(page.id)
  const title = (marked ? "移出" : "加入") + "「" + work.folder.title + "」"
  return <button type="button" title={title} aria-label={page.item.label + "，" + title}
    className={styles.bookmark} aria-pressed={marked}
    onKeyDown={e => e.stopPropagation()}
    onClick={e => { e.stopPropagation(); work.mark(page.id) }}>
    <NavigationIcon name="bookmark" filled={marked} />
  </button>
}

export function PageHistory() {
  const work = useWorkFolders()
  return <div className={styles.history}>
    <button disabled={!work?.back} aria-label="返回上一页" onClick={work?.back}><NavigationIcon name="left" /></button>
    <button disabled={!work?.forward} aria-label="前进" onClick={work?.forward}><NavigationIcon name="right" /></button>
  </div>
}

export function FolderTools() {
  const work = useWorkFolders()
  if (!work) return null
  return <>
    {work.current && <Bookmark work={work} page={work.current} />}
    <div className={styles.tools} data-agent-private>
      <button aria-label="搜索页面" title="搜索页面 (Ctrl K)" onClick={() => work.panel("search")}>
        <NavigationIcon name="search" /><span>搜索页面</span><kbd>Ctrl K</kbd>
      </button>
    </div>
  </>
}

export function FolderRail({ work }: { work: WorkFolders }) {
  const { folder, current, prefs, pending } = work
  const rows = folder.items.flatMap(id => work.pages.get(id) ?? [])
  const selected = pending ?? current?.id
  const list = useRef<HTMLDivElement>(null)
  const dropping = useRef<{ id: string; items: string[] } | undefined>(undefined)
  useEffect(() => {
    const previous = dropping.current
    dropping.current = work.slot !== undefined && work.dragging ? { id: work.dragging, items: folder.items } : undefined
    if (!previous || previous.items === folder.items || work.dragging || reducedNavigationMotion().matches) return
    const row = Array.from(list.current?.querySelectorAll<HTMLElement>("[data-work-page]") ?? [])
      .find(button => button.dataset.workPage === previous.id)?.parentElement
    row?.animate?.([
      { backgroundColor: "#7c56aa64", boxShadow: "inset 0 0 0 1px #cda8ff8c", transform: "translateX(4px)" },
      { backgroundColor: "#62497d65", boxShadow: "inset 0 0 0 1px #cda8ff53", transform: "translateX(0)", offset: .45 },
      { transform: "translateX(0)" },
    ], { duration: 1050, easing: "cubic-bezier(.18,.74,.16,1)" })
  }, [work.dragging, work.slot, folder.items])
  useEffect(() => {
    const host = list.current
    const row = host?.querySelector("[data-target]")
    if (!host || !row) return
    const r = row.getBoundingClientRect(), bounds = host.getBoundingClientRect()
    if (r.top < bounds.top) host.scrollTop += r.top - bounds.top - 4
    if (r.bottom > bounds.bottom) host.scrollTop += r.bottom - bounds.bottom + 4
  }, [selected, prefs.active])
  return <section className={styles.rail} data-dragging={!!work.dragging || undefined}
    data-preview={work.dragging && !prefs.visible || undefined} aria-label="个人工作夹" data-agent-private>
    <button className={styles.file} data-folder-cover aria-label={"切换工作夹，当前为" + folder.title}
      onClick={() => work.panel("folders")}>
      <i /><i /><i /><i />
      <span className={styles.cover}>
        <small>工作夹　{String(prefs.active + 1).padStart(2, "0")} <NavigationIcon name="chevrons" /></small>
        <b>{folder.title}</b>
      </span>
    </button>
    <div className={styles.caption}>夹内页面 <small>{rows.length}</small>
      <button aria-label="整理页面与顺序" onClick={() => work.panel("manage")}><NavigationIcon name="settings" /></button>
      <button aria-label="跨模块添加页面" onClick={() => work.panel("add")}><PlusOutlined aria-hidden /></button>
    </div>
    <div className={styles.list} ref={list} data-folder-list>
      <NavigationGlass key={folder.title} axis="vertical" selection={selected}
        items={rows.map(p => ({ key: p.id, label: p.item.label }))} />
      {rows.map((p, i) => <div key={p.id} className={styles.row} data-folder-row
        data-insert={work.slot === i || undefined} data-origin={work.dragging === p.id || undefined}
        data-target={selected === p.id || undefined}>
        <button data-work-page={p.id} onClick={() => work.open(p.id)}
          title={p.group + " · " + p.item.label} aria-current={current === p ? "page" : undefined}>
          <small>{pending === p.id ? <LoadingOutlined aria-hidden spin /> : String(i + 1).padStart(2, "0")}</small>
          <span>{p.item.label}</span>
        </button>
        {current === p && <button aria-label="整理工作夹" onClick={() => work.panel("manage")}><MoreOutlined aria-hidden /></button>}
      </div>)}
      <button className={styles.append} data-insert={work.slot === rows.length || undefined}
        onClick={() => work.panel("add")}><PlusOutlined aria-hidden />添加页面</button>
    </div>
  </section>
}

export function FolderFooter({ work }: { work: WorkFolders }) {
  return <div className={styles.tail} data-agent-private>
    <button onClick={() => work.panel("recent")}><NavigationIcon name="clock" />最近访问<small><NavigationIcon name="right" /></small></button>
    {work.visible
      ? <button onClick={() => work.panel("folders")}><NavigationIcon name="folderOpen" />全部工作夹<small>{work.prefs.folders.length}</small></button>
      : <button className={glass.favorite} onClick={() => work.show(true)}><i aria-hidden /><span>{work.folder.title}</span><small>{work.folder.items.length} 页</small></button>}
  </div>
}
