import { useLayoutEffect, useRef, useState, type RefObject } from "react"
import { CloseOutlined, DownOutlined, SearchOutlined, UpOutlined } from "@ant-design/icons"
import { Button } from "antd"

// Match displayed text across inline Markdown, but never join separate paragraphs or cells.
export function findTranscriptRanges(body: HTMLElement, term: string, cache = new WeakMap<Element, Range[]>()) {
  const results: Range[] = []
  if (!term) return results
  const literal = new RegExp(term.replace(/[.*+?^$()|[\]{}\\]/g, "\\$&"), "giu")
  for (const content of body.querySelectorAll(".agent-message-content")) {
    const cached = cache.get(content)
    if (cached) {
      for (const range of cached) results.push(range)
      continue
    }
    const first = results.length
    const walker = document.createTreeWalker(content, NodeFilter.SHOW_TEXT)
    const groups = new Map<Element, Node[]>()
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const parent = node.parentElement
      if (!parent || parent.closest('button,textarea,select,svg,[hidden],[aria-hidden="true"],.sr-only')) continue
      if (parent.closest("details:not([open])") && !parent.closest("summary")) continue
      const block = parent.closest("p,li,th,td,pre,h1,h2,h3,h4,h5,h6,div") ?? content
      const nodes = groups.get(block)
      if (nodes) nodes.push(node)
      else groups.set(block, [node])
    }
    for (const nodes of groups.values()) {
      const text = nodes.map(node => node.nodeValue).join("")
      let index = 0
      let offset = 0
      function locate(position: number) {
        while (index < nodes.length - 1 && position >= offset + (nodes[index].nodeValue?.length ?? 0)) {
          offset += nodes[index].nodeValue?.length ?? 0
          index++
        }
        return { node: nodes[index], at: position - offset }
      }
      for (const match of text.matchAll(literal)) {
        const start = locate(match.index)
        const end = locate(match.index + match[0].length - 1)
        const range = document.createRange()
        range.setStart(start.node, start.at)
        range.setEnd(end.node, end.at + 1)
        results.push(range)
      }
    }
    cache.set(content, results.slice(first))
  }
  return results
}

function reveal(body: HTMLElement, range: Range) {
  if (!body.clientHeight) return
  const parent = range.startContainer.parentElement
  // Bring nested table cells and code blocks into view before centering the line.
  parent?.scrollIntoView({ block: "nearest", inline: "nearest" })
  const bounds = body.getBoundingClientRect()
  const hit = range.getBoundingClientRect()
  body.scrollTop += hit.top - bounds.top - (body.clientHeight - hit.height) / 2
}

export function AgentConversationFind({ transcript, onClose }: {
  transcript: RefObject<HTMLDivElement | null>
  onClose: () => void
}) {
  const input = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState("")
  const [current, setCurrent] = useState(0)
  const [ranges, setRanges] = useState<Range[]>([])
  const jump = useRef(false)
  const term = query.trim()
  const count = ranges.length
  const active = Math.min(current, Math.max(0, count - 1))

  useLayoutEffect(() => { input.current?.focus({ preventScroll: true }) }, [])
  useLayoutEffect(() => {
    const body = transcript.current
    if (!body) return
    // Keep unchanged earlier messages out of the streaming text scan.
    const cache = new WeakMap<Element, Range[]>()
    const update = () => setRanges(findTranscriptRanges(body, term, cache))
    update()
    if (!term) return
    // Streamed text and switching result views can replace the underlying text nodes.
    let timer: number | undefined
    const observer = new MutationObserver(records => {
      let changed = false
      for (const record of records) {
        const target = record.target instanceof Element ? record.target : record.target.parentElement
        const content = target?.closest(".agent-message-content")
        if (content) {
          cache.delete(content)
          changed = true
        } else if (record.type === "childList") {
          changed ||= [...record.addedNodes, ...record.removedNodes].some(node =>
            node instanceof Element && (node.matches(".agent-message-content") || !!node.querySelector(".agent-message-content")))
        }
      }
      if (!changed) return
      if (timer !== undefined) return
      timer = window.setTimeout(() => {
        timer = undefined
        update()
      }, 120)
    })
    observer.observe(body, { childList: true, subtree: true, characterData: true,
      attributes: true, attributeFilter: ["open", "hidden", "aria-hidden"] })
    return () => {
      observer.disconnect()
      window.clearTimeout(timer)
    }
  }, [term, transcript])

  useLayoutEffect(() => {
    if (typeof Highlight === "undefined" || !CSS.highlights || !ranges.length) return
    const all = new Highlight()
    for (const range of ranges) all.add(range)
    CSS.highlights.set("agent-matches", all)
    return () => { CSS.highlights.delete("agent-matches") }
  }, [ranges])

  useLayoutEffect(() => {
    const body = transcript.current
    const range = ranges[active]
    if (!body || !range) return
    if (jump.current) reveal(body, range)
    jump.current = false
    if (typeof Highlight !== "undefined" && CSS.highlights) {
      CSS.highlights.set("agent-current", new Highlight(range))
      return () => { CSS.highlights.delete("agent-current") }
    }
    const element = range.startContainer.parentElement
    element?.setAttribute("data-agent-match", "")
    return () => element?.removeAttribute("data-agent-match")
  }, [ranges, active, transcript])

  function move(direction: number) {
    if (!count) return
    if (count === 1 && transcript.current) return reveal(transcript.current, ranges[0])
    jump.current = true
    setCurrent((active + direction + count) % count)
  }

  return <div className="agent-find" role="search" aria-label="对话内查找">
    <label>
      <SearchOutlined aria-hidden="true" />
      <input ref={input} aria-label="查找当前对话" placeholder="查找当前对话" value={query}
        autoComplete="off" maxLength={160}
        onChange={event => {
          const value = event.target.value
          if (term !== value.trim()) {
            jump.current = true
            setCurrent(0)
            setRanges([])
          }
          setQuery(value)
        }}
        onKeyDown={event => {
          if (event.key !== "Enter" || event.nativeEvent.isComposing || event.keyCode === 229) return
          event.preventDefault()
          move(event.shiftKey ? -1 : 1)
        }} />
      <span role="status" aria-atomic="true">{term && (count ? active + 1 + " / " + count : "无匹配")}</span>
    </label>
    <Button type="text" aria-label="上一处" title="上一处 (Shift + Enter)" disabled={!count}
      icon={<UpOutlined />} onClick={() => move(-1)} />
    <Button type="text" aria-label="下一处" title="下一处 (Enter)" disabled={!count}
      icon={<DownOutlined />} onClick={() => move(1)} />
    <Button type="text" aria-label="关闭查找" title="关闭查找 (Esc)" icon={<CloseOutlined />} onClick={onClose} />
  </div>
}
