import { useEffect, useEffectEvent, useId, useRef, useState, type KeyboardEvent, type RefObject } from "react"
import { Button, Modal, Tooltip } from "antd"
import type { TextAreaRef } from "antd/es/input/TextArea"
import { DownOutlined, FileOutlined, ReadOutlined, TableOutlined } from "@ant-design/icons"
import type { AgentAttachmentInput } from "@/lib/api/agent"
import { suggestionList } from "./AgentWelcome"
import type { AgentPageSource } from "./AgentFloatingAssistant"
import { currentPageHint } from "./pageContext"
import { agentChartChanged } from "@/lib/agent-chart-data"

const filterLabels: Record<string, string> = {
  keyword: "关键词", status: "状态", page: "页码", page_size: "每页条数", date_from: "开始日期",
  date_to: "结束日期", department_id: "部门", product_id: "产品", year: "年份", month: "月份", dataset: "数据集",
}

function usePageUpdates(path: string | undefined, update: (hint: ReturnType<typeof currentPageHint>) => void) {
  const receive = useEffectEvent(update)
  useEffect(() => {
    if (!path) return
    const root = document.querySelector<HTMLElement>("main[data-agent-page]")
    if (!root || root.dataset.agentPage !== path) return
    let timer: number | undefined
    const schedule = () => {
      if (timer !== undefined) return
      timer = window.setTimeout(() => {
        timer = undefined
        receive(currentPageHint(path))
      }, 120)
    }
    const observer = new MutationObserver(schedule)
    observer.observe(root, {
      subtree: true, childList: true, characterData: true, attributes: true,
      attributeFilter: ["hidden", "aria-hidden", "class", "style", "open", "inert", "data-agent-private",
        "data-agent-page", "data-agent-chart-loading", "data-agent-record"],
    })
    root.addEventListener(agentChartChanged, schedule)
    window.addEventListener("popstate", schedule)
    return () => {
      observer.disconnect()
      root.removeEventListener(agentChartChanged, schedule)
      window.removeEventListener("popstate", schedule)
      window.clearTimeout(timer)
    }
  }, [path])
}

export function AgentSharingScope({ page }: { page: AgentPageSource }) {
  const [preview, setPreview] = useState<{ hint: ReturnType<typeof currentPageHint> }>()
  usePageUpdates(preview && page.path, hint => setPreview({ hint }))
  const snapshot = preview?.hint?.snapshot
  return <>
    <button type="button" className="agent-page-sharing-copy" aria-label={"查看共享范围 " + page.name}
      onClick={() => setPreview({ hint: currentPageHint(page.path) })}>
      <span>正在共享{" "}</span>
      <strong className="agent-page-sharing-name" title={page.name}>{page.name}</strong>
      <span className="agent-page-sharing-mode">{" "}只读</span>
      <DownOutlined aria-hidden="true" />
    </button>
    {preview && <Modal open title={"共享范围 · " + page.name} footer={null} onCancel={() => setPreview(undefined)}>
      <div className="agent-local-preview">
        <p>只读 · 发送时按页面最新内容获取</p>
        {Object.entries(preview.hint?.filters ?? {}).map(([key, value]) =>
          <div key={key}>{filterLabels[key] || key}　{value}</div>)}
        {snapshot?.charts?.map((chart, i) => <details key={i}>
          <summary>图表 · {chart.title}</summary><pre>{chart.data}</pre>
        </details>)}
        {snapshot?.text ? <pre>{snapshot.text}</pre> : <p>当前没有可共享的页面正文</p>}
        {snapshot?.truncated && <p>页面内容较长，仅共享以上片段</p>}
      </div>
    </Modal>}
  </>
}

type Choice = { title: string; detail: string; text: string; icon: typeof ReadOutlined }
type Menu = { start: number; end: number; marker: "/" | "@"; value: string; path?: string; hint?: ReturnType<typeof currentPageHint> }

export function useAgentShortcuts({ composer, draft, setDraft, page, attachments, disabled }: {
  composer: RefObject<TextAreaRef | null>
  draft: string
  setDraft: (text: string) => void
  page?: AgentPageSource
  attachments: AgentAttachmentInput[]
  disabled: boolean
}) {
  const listId = useId()
  const list = useRef<HTMLDivElement>(null)
  const [menu, setMenu] = useState<Menu>()
  const [active, setActive] = useState(0)
  const current = !disabled && menu?.value === draft && menu.path === page?.path ? menu : undefined
  usePageUpdates(current?.marker === "@" ? current.path : undefined, hint => {
    setMenu(previous => previous?.marker === "@" ? { ...previous, hint } : previous)
  })
  const references = Boolean(page || attachments.length)
  const query = current ? draft.slice(current.start, current.end).replace(/^[@/]/, "").toLowerCase() : ""
  const choices: Choice[] = []
  if (current?.marker === "/") {
    choices.push(...suggestionList(!!page, !!attachments.length))
    choices.push({ title: "总结对话", detail: "提炼结论与下一步", text: "请总结本次对话中的结论、待确认事项和下一步。", icon: ReadOutlined })
  } else if (current) {
    if (page) choices.push({ title: page.name, detail: "当前共享页面", text: "当前页面「" + page.name + "」", icon: ReadOutlined })
    for (const item of attachments) {
      choices.push({ title: item.filename, detail: "待发送附件", text: "附件「" + item.filename + "」", icon: FileOutlined })
    }
    for (const chart of current.hint?.snapshot?.charts ?? []) {
      choices.push({ title: chart.title, detail: "页面图表", text: "图表「" + chart.title + "」", icon: TableOutlined })
    }
    for (const row of new Set(current.hint?.snapshot?.text.split("\n") ?? [])) {
      if (row.includes(" | ")) choices.push({ title: row, detail: "页面记录", text: "记录「" + row + "」", icon: TableOutlined })
    }
  }
  const matches = choices.filter(item => (item.title + item.detail).toLowerCase().includes(query))
  const selected = matches[active] ? active : 0
  const visible = !!current && matches.length > 0
  useEffect(() => {
    if (visible) list.current?.children[selected]?.scrollIntoView?.({ block: "nearest" })
  }, [visible, selected, query])

  function show(marker: Menu["marker"], value: string, start: number, end: number) {
    const hint = marker === "@" && page
      ? current?.marker === marker && current.start === start ? current.hint : currentPageHint(page.path)
      : undefined
    setMenu({ marker, start, end, value, path: page?.path, hint })
    setActive(0)
  }

  function change(input: HTMLTextAreaElement) {
    const { value, selectionStart: end } = input
    setDraft(value)
    const match = value.slice(0, end).match(/(?:^|[\s，。！？：、]|[\p{Script=Han}](?=@))([/@])([^\s/@]{0,40})$/u)
    if (!disabled && match && (match[1] === "/" || references)) {
      show(match[1] === "/" ? "/" : "@", value, end - match[2].length - 1, end)
    } else setMenu(undefined)
  }

  function choose(item: Choice) {
    if (!current) return
    const insert = item.text + (current.marker === "@" ? " " : "")
    const cursor = current.start + insert.length
    setMenu(undefined)
    setDraft(draft.slice(0, current.start) + insert + draft.slice(current.end))
    const target = composer.current
    target?.focus({ preventScroll: true })
    window.requestAnimationFrame(() => target?.resizableTextArea?.textArea.setSelectionRange(cursor, cursor))
  }

  function keyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (!visible || event.nativeEvent.isComposing || event.keyCode === 229) return false
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      setActive((selected + (event.key === "ArrowDown" ? 1 : -1) + matches.length) % matches.length)
    } else if (event.key === "Escape") {
      setMenu(undefined)
    } else if (event.key === "Enter" && !event.shiftKey) {
      choose(matches[selected])
    } else {
      if (["ArrowLeft", "ArrowRight", "Home", "End", "Tab"].includes(event.key)) setMenu(undefined)
      return false
    }
    event.preventDefault()
    event.stopPropagation()
    return true
  }

  function trigger(marker: Menu["marker"], label: string) {
    return <Tooltip title={label} trigger={["hover", "focus"]}>
      <Button type="text" className="agent-shortcut-button" aria-label={label} disabled={disabled}
        onMouseDown={event => event.preventDefault()}
        onClick={() => {
          const input = composer.current?.resizableTextArea?.textArea
          composer.current?.focus({ preventScroll: true })
          if (visible && current.marker === marker) setMenu(undefined)
          else show(marker, draft, input?.selectionStart ?? draft.length, input?.selectionStart ?? draft.length)
        }}>{marker}</Button>
    </Tooltip>
  }

  return {
    change, keyDown,
    close: () => setMenu(undefined),
    inputProps: visible ? { "aria-controls": listId, "aria-activedescendant": listId + "-" + selected,
      "aria-autocomplete": "list" as const } : {},
    buttons: <>{trigger("/", "快捷指令")}{references && trigger("@", "引用上下文")}</>,
    popup: visible && <div className="agent-shortcut-menu" role="listbox" ref={list} id={listId}
      aria-label={current.marker === "/" ? "快捷指令" : "引用上下文"}>
      {matches.map(({ title, detail, icon: Icon }, index) => (
        <button type="button" role="option" aria-selected={selected === index} key={index} id={listId + "-" + index}
          tabIndex={-1} title={title} onMouseDown={event => event.preventDefault()}
          onClick={() => choose(matches[index])}>
          <Icon aria-hidden="true" /><strong>{title}</strong><span>{detail}</span>
        </button>
      ))}
    </div>,
  }
}
