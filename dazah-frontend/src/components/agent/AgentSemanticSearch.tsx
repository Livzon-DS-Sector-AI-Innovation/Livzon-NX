import { useState } from "react"
import { SearchOutlined } from "@ant-design/icons"
import { Button, Input, Modal, Skeleton } from "antd"
import { searchMemory } from "@/actions/agent-runtime"
import type { components } from "@/types/generated/schema"
import type { SelectedReference } from "./AgentMemory"

export function AgentSemanticSearch({ initial, onClose, onOpen, onPick }: {
  initial: string
  onClose: () => void
  onOpen: (id: string) => void
  onPick?: (value: SelectedReference) => void
}) {
  const [query, setQuery] = useState(initial)
  const [results, setResults] = useState<components["schemas"]["MemorySearchOut"]>()
  const [pending, setPending] = useState(false)
  const [error, setError] = useState("")
  const ready = Array.from(query.trim()).length >= 2

  async function search() {
    if (pending || !ready) return
    setPending(true)
    setError("")
    setResults(undefined)
    try {
      const response = await searchMemory({ query: query.trim() })
      if (response.ok) setResults(response.data)
      else setError(response.message)
    } catch {
      setError("检索失败，请稍后重试。")
    } finally {
      setPending(false)
    }
  }

  return <Modal open title="跨会话语义检索" width={520} footer={null} onCancel={onClose}>
    <div className="agent-memory-panel">
      <div className="agent-history-search">
        <Input autoFocus allowClear aria-label="检索主题" maxLength={100} placeholder="例如，上次的员工进修安排"
          value={query} disabled={pending}
          onChange={event => { setQuery(event.target.value); setError(""); setResults(undefined) }}
          onPressEnter={event => { if (!event.nativeEvent.isComposing) void search() }} />
        <Button type="primary" aria-label="检索" icon={<SearchOutlined aria-hidden="true" />} disabled={!ready} loading={pending}
          onClick={() => void search()}>检索</Button>
      </div>
      <p>检索全部网页会话中的提问，含已归档会话。提交后，仅将搜索词发送给当前模型扩展同义词。</p>
      {(error || pending || results) && <div role="status">
        {error || (pending ? "正在查找相关问题…" : results && <>
          {results.mode === "local" ? "本地匹配" : "AI 同义词匹配"} · {results.items.length
            ? `找到 ${results.items.length} 个相关会话` : "未找到相关问题，请换个说法试试"}
        </>)}
      </div>}
      {pending && <Skeleton active title={false} paragraph={{ rows: 3 }} />}
      {!!results?.items.length && <>
        {onPick && <p>只读引用仅将下方所示问题带入下一次回复。</p>}
        <ul className="agent-semantic-results" aria-label="相关历史问题">
          {results.items.map(item => <li key={item.message_id}>
            <strong>{item.title}</strong>
            <small>{new Date(item.created_at).toLocaleDateString()} · 匹配「{item.matches.join("、")}」</small>
            <span>{item.text}</span>
            <div className="agent-memory-row">
              <Button type="link" size="small" onClick={() => onOpen(item.session_id)}>打开会话</Button>
              {onPick && <Button size="small" onClick={() => onPick({
                message_id: item.message_id, text: item.text, created_at: item.created_at,
                sessionId: item.session_id, title: item.title,
              })}>只读引用</Button>}
            </div>
          </li>)}
        </ul>
      </>}
    </div>
  </Modal>
}
