import { useEffect, useRef, useState } from "react"
import {
  DeleteOutlined, EditOutlined, InboxOutlined, PushpinFilled, PushpinOutlined, RollbackOutlined,
  SearchOutlined, SortAscendingOutlined, SortDescendingOutlined, ThunderboltOutlined,
} from "@ant-design/icons"
import { App, Button, Checkbox, Empty, Input, Modal, Segmented, Select, Skeleton, Tag, Tooltip } from "antd"
import { organizeAgentSessions } from "@/actions/agent-runtime"
import { ReferencePicker, type SelectedReference } from "./AgentMemory"
import { AgentSemanticSearch } from "./AgentSemanticSearch"
import type { AgentHistoryFilters, AgentSessionItem } from "@/lib/api/agent"

type Update = Parameters<typeof organizeAgentSessions>[0]
const views = [
  { value: "recent", label: "最近" }, { value: "pinned", label: "已置顶" },
  { value: "pending", label: "待确认" }, { value: "archived", label: "已归档" },
] as const

function period(updated: string, today: Date) {
  const when = new Date(updated)
  const day = (date: Date) => Date.UTC(date.getFullYear(), date.getMonth(), date.getDate())
  const age = (day(today) - day(when)) / 86400000
  return age <= 0 ? "今天" : age === 1 ? "昨天" : age < 7 ? "近七天" : "更早"
}

function highlight(text: string, term: string) {
  const start = term ? text.toLowerCase().indexOf(term.toLowerCase()) : -1
  if (start < 0) return text
  const end = start + term.length
  return <>{text.slice(0, start)}<mark>{text.slice(start, end)}</mark>{text.slice(end)}</>
}

export function AgentHistory({ sessions, total, currentId, restoring, loading, error, onSearch, onMore, onOpen, onDeleted, onReference, onSummarize, summarizing }: {
  sessions: AgentSessionItem[]
  total: number
  currentId?: string | null
  restoring: string | null
  loading: boolean
  error: { message: string; retryList: boolean } | null
  onSearch: (filters: AgentHistoryFilters) => void
  onMore?: (filters: AgentHistoryFilters) => void
  onOpen: (id: string) => void
  onDeleted: (ids: string[]) => void
  onReference?: (reference: SelectedReference) => void
  onSummarize: (id: string) => void
  summarizing: ReadonlySet<string>
}) {
  const { message } = App.useApp()
  const [edit, setEdit] = useState<{id: string; name: string; custom: boolean} | null>(null)
  const [filters, setFilters] = useState<AgentHistoryFilters>({})
  const [waiting, setWaiting] = useState(false)
  const [selected, setSelected] = useState<string[] | null>(null)
  const [saving, setSaving] = useState(false)
  const [deletion, setDeletion] = useState<AgentSessionItem[] | null>(null)
  const [source, setSource] = useState<{ id: string; title: string }>()
  const [semantic, setSemantic] = useState(false)
  const pendingDeletion = deletion?.some(item => item.pending_confirmation_count > 0)
  const timer = useRef<number | undefined>(undefined)
  const mounted = useRef(false)
  const { q = "", view = "recent", channel = "all", order = "newest" } = filters
  const term = q.trim()
  const blocked = saving || !!restoring
  const busy = blocked || waiting || loading
  const selection = selected?.length ? sessions.filter(item => selected.includes(item.id)) : []
  const allPinned = selection.length ? selection.every(item => item.pinned) : view === "pinned"
  const allArchived = selection.length ? selection.every(item => item.history_archived) : view === "archived"
  const today = new Date()
  const groups = new Map<string, AgentSessionItem[]>()
  for (const item of sessions) {
    const group = item.pinned ? "已置顶" : period(item.last_activity_at ?? item.updated_at, today)
    const items = groups.get(group)
    if (items) items.push(item)
    else groups.set(group, [item])
  }

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      window.clearTimeout(timer.current)
    }
  }, [])

  function search(next: AgentHistoryFilters, debounce = false) {
    window.clearTimeout(timer.current)
    setFilters(next)
    setSelected(null)
    setWaiting(debounce)
    const run = () => {
      setWaiting(false)
      onSearch(next.q ? { ...next, q: next.q.trim() } : next)
    }
    if (debounce) timer.current = window.setTimeout(run, 250)
    else run()
  }

  async function save(action: Update["action"], ids: string[], name?: string) {
    if (busy || !ids.length || (action === "rename" && !name)) return
    setSaving(true)
    try {
      const result = await organizeAgentSessions({ session_ids: ids, action, name })
      if (!mounted.current) return
      if (!result.ok) return void message.error(result.message)
      if (action === "delete") {
        onDeleted(ids)
        setDeletion(null)
        message.success(`已删除 ${ids.length} 个归档会话`)
      }
      setEdit(null)
      setSelected(null)
      if (action === "archive") message.success(`已归档 ${ids.length} 个会话，可在“已归档”中恢复`)
      if (action === "restore") message.success(`已恢复 ${ids.length} 个会话`)
      onSearch(filters)
    } catch {
      if (mounted.current) message.error("整理会话失败，请重试")
    } finally {
      if (mounted.current) setSaving(false)
    }
  }

  return <>
    {semantic && <AgentSemanticSearch initial={term} onClose={() => setSemantic(false)}
      onOpen={id => { setSemantic(false); onOpen(id) }} onPick={onReference} />}
    <div className="agent-history-toolbar">
      <div className="agent-history-search">
        <Input allowClear prefix={<SearchOutlined />} aria-label="搜索历史会话" placeholder="搜索标题或对话内容"
          value={q} disabled={blocked} maxLength={100}
          onChange={event => search({ ...filters, q: event.target.value }, !!event.target.value.trim())}
          onKeyDown={event => {
            if (event.nativeEvent.isComposing) return
            if (event.key === "Escape" && q) {
              event.stopPropagation()
              search({ ...filters, q: "" })
            } else if (event.key === "Enter" && waiting) search(filters)
          }} />
        <Button disabled={blocked || !!selected} onClick={() => setSemantic(true)}>语义检索</Button>
      </div>
      <Segmented block disabled={blocked} value={view} options={[...views]}
        onChange={value => search({ ...filters, view: value })} />
      <div className="agent-history-tools">
        <Select aria-label="会话来源" variant="borderless" disabled={blocked} value={channel}
          options={[{ value: "all", label: "全部来源" }, { value: "web", label: "网页" }, { value: "feishu", label: "飞书" }]}
          onChange={value => search({ ...filters, channel: value })} />
        <Button type="text" disabled={blocked} icon={order === "newest" ? <SortDescendingOutlined /> : <SortAscendingOutlined />}
          onClick={() => search({ ...filters, order: order === "newest" ? "oldest" : "newest" })}>
          {order === "newest" ? "最新优先" : "最早优先"}
        </Button>
        <span role="status">{!waiting && !error?.retryList && (!loading || sessions.length > 0) && `${total} 条`}</span>
        <Button type="link" disabled={busy || !sessions.length} onClick={() => setSelected(selected ? null : [])}>
          {selected ? "完成" : "批量管理"}
        </Button>
      </div>
      {selected && <div className="agent-history-batch">
        <Checkbox disabled={busy} checked={selected.length === Math.min(50, sessions.length)}
          indeterminate={selected.length > 0 && selected.length < Math.min(50, sessions.length)}
          onChange={event => setSelected(event.target.checked ? sessions.slice(0, 50).map(item => item.id) : [])}>
          {sessions.length > 50 ? "前 50 条" : onMore ? "全选已加载" : "全选"} · {selected.length}
        </Checkbox>
        <Button size="small" disabled={!selected.length || busy}
          onClick={() => void save(allPinned ? "unpin" : "pin", selected)}>{allPinned ? "取消置顶" : "置顶"}</Button>
        <Button size="small" disabled={!selected.length || busy}
          onClick={() => void save(allArchived ? "restore" : "archive", selected)}>{allArchived ? "恢复" : "归档"}</Button>
        {view === "archived" && <Button danger size="small" aria-label="批量删除"
          disabled={!selection.length || !allArchived || busy} onClick={() => setDeletion(selection)}>删除</Button>}
      </div>}
    </div>
    {error && !waiting && <div className="agent-history-error" role="status">
      <span>{error.message}</span>
      {error.retryList && <Button onClick={() => search(filters)}>重新加载</Button>}
    </div>}
    {waiting || (loading && !sessions.length) ? <Skeleton active paragraph={{ rows: 3 }} title={false} />
      : groups.size ? <ul aria-label="历史会话列表" className="agent-history-list">
      {[...groups].map(([group, items]) => items.map((item, index) => {
        const current = item.id === currentId
        const title = item.title || "未命名对话"
        const pin = item.pinned ? "取消置顶" : "置顶"
        const archive = item.history_archived ? "恢复" : "归档"
        const preview = item.match_preview || item.last_message_preview?.replace(/\*\*/g, "") || "暂无消息摘要"
        const checked = selected?.includes(item.id)
        return <li key={item.id} className={current ? "agent-history-current" : undefined}>
          {index === 0 && <h4>{group}</h4>}
          <div className="agent-history-record" data-checked={checked || undefined}>
            {selected && <Checkbox aria-label={"选择 " + title} checked={checked}
              disabled={busy || (!checked && selected.length >= 50)}
              onChange={() => setSelected(checked ? selected.filter(id => id !== item.id) : [...selected, item.id])} />}
            <div className="agent-history-summary">
              <div className="agent-history-title" title={title}>{highlight(title, term)}</div>
              {preview !== title && <div className="line-clamp-2">{highlight(preview, term)}</div>}
              <div className="agent-history-meta">
                {item.channel === "feishu" ? "飞书" : "网页"} · {item.message_count} 条消息 · {new Date(item.last_activity_at ?? item.updated_at).toLocaleString()}
              </div>
              {item.pending_confirmation_count > 0 && <Tag color="warning">{item.pending_confirmation_count} 项待确认</Tag>}
            </div>
            {!selected && <div className="agent-history-controls">
              <div className="agent-history-open">
              <Button type="link" aria-current={current ? "true" : undefined}
                aria-label={current ? "刷新当前对话" : "继续对话 " + title}
                loading={restoring === item.id} disabled={busy}
                onClick={() => onOpen(item.id)}>{current ? "当前对话" : "继续对话"}</Button>
              {!current && onReference && item.channel === "web" && item.message_count > 0 &&
                <Button type="text" size="small" disabled={busy} aria-label={"引用问题 " + title}
                  onClick={() => setSource({ id: item.id, title })}>引用<span className="agent-reference-label">问题</span></Button>}
              </div>
              <Tooltip title={pin} trigger={["hover", "focus"]}>
                <Button type="text" size="small" aria-label={pin + " " + title} aria-pressed={!!item.pinned}
                  icon={item.pinned ? <PushpinFilled /> : <PushpinOutlined />} disabled={busy}
                  onClick={() => void save(item.pinned ? "unpin" : "pin", [item.id])} />
              </Tooltip>
              <Tooltip title="重命名" trigger={["hover", "focus"]}>
                <Button type="text" size="small" aria-label={"重命名 " + title} icon={<EditOutlined />} disabled={busy}
                  onClick={() => setEdit({ id: item.id, name: title.slice(0, 60), custom: item.title_customized })} />
              </Tooltip>
              {!item.title_customized && !item.title_generated && item.message_count > 0 && (
                <Tooltip title="根据开头两轮对话总结标题" trigger={["hover", "focus"]}>
                  <Button type="text" size="small" aria-label={"AI 总结标题 " + title} disabled={busy}
                    loading={summarizing.has(item.id)} icon={<ThunderboltOutlined />}
                    onClick={() => onSummarize(item.id)} />
                </Tooltip>
              )}
              <Tooltip title={archive} trigger={["hover", "focus"]}>
                <Button type="text" size="small" aria-label={archive + " " + title} disabled={busy}
                  icon={item.history_archived ? <RollbackOutlined /> : <InboxOutlined />}
                  onClick={() => void save(item.history_archived ? "restore" : "archive", [item.id])} />
              </Tooltip>
              {view === "archived" && item.history_archived && <Tooltip title="删除会话" trigger={["hover", "focus"]}>
                <Button danger type="text" size="small" aria-label={"删除 " + title} disabled={busy}
                  icon={<DeleteOutlined />} onClick={() => setDeletion([item])} />
              </Tooltip>}
            </div>}
          </div>
        </li>
      }))}
    </ul> : !error && <Empty description={term || channel !== "all" ? "没有匹配的会话" :
      view === "recent" ? "还没有历史会话" : view === "pending" ? "没有待确认的会话" :
        view === "pinned" ? "还没有置顶会话" : "还没有归档会话"} />}
    {onMore && !waiting && <Button block type="text" loading={loading} disabled={busy} onClick={() => onMore(filters)}>
      加载更多
    </Button>}
    {source && onReference && <ReferencePicker sessionId={source.id} title={source.title}
      onClose={() => setSource(undefined)} onPick={onReference} />}
    {deletion && <Modal open title={`删除 ${deletion.length} 个归档会话？`}
      okText="确认删除" cancelText="取消" confirmLoading={saving} okType="default"
      okButtonProps={{ color: "danger", variant: "solid", disabled: busy || pendingDeletion }}
      cancelButtonProps={{ disabled: saving }} closable={!saving}
      onOk={() => { if (!pendingDeletion) void save("delete", deletion.map(item => item.id)) }}
      onCancel={() => { if (!saving) setDeletion(null) }}>
      <ul className="agent-history-delete-list" aria-label="将删除的会话">
        {deletion.map(item => <li key={item.id}>
          <strong>{item.title || "未命名对话"}</strong>
          {item.id === currentId && <Tag>当前对话</Tag>}
          {item.pending_confirmation_count > 0 && <Tag color="warning">待确认</Tag>}
          <div>{item.channel === "feishu" ? "飞书" : "网页"} · {new Date(item.last_activity_at ?? item.updated_at).toLocaleString()}</div>
        </li>)}
      </ul>
      {pendingDeletion
        ? <p>请先处理待确认事项，或取消选择带有“待确认”标记的会话。</p>
        : <p>删除后无法从历史会话恢复。已办理的业务和审计记录会保留。</p>}
    </Modal>}
    {edit && <Modal open title="重命名会话" okText="保存" cancelText="取消" confirmLoading={saving}
      okButtonProps={{ disabled: !edit.name.trim() }} onOk={() => void save("rename", [edit.id], edit.name.trim())}
      onCancel={() => { if (!saving) setEdit(null) }}>
      <Input autoFocus aria-label="会话名称" maxLength={60} value={edit.name} disabled={saving}
        onChange={event => setEdit({ ...edit, name: event.target.value })}
        onPressEnter={event => { if (!event.nativeEvent.isComposing) void save("rename", [edit.id], edit.name.trim()) }} />
      {edit.custom && <Button type="link" disabled={saving}
        onClick={() => void save("reset_title", [edit.id])}>恢复默认标题</Button>}
    </Modal>}
  </>
}
