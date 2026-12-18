import { useEffect, useState } from "react"
import { DeleteOutlined, EditOutlined, PauseCircleOutlined, ReloadOutlined, ThunderboltOutlined } from "@ant-design/icons"
import { App, Button, Input, Modal, Segmented, Skeleton, Tag } from "antd"
import { updatePersonalMemory } from "@/actions/agent-runtime"
import {
  fetchConversationReferences, fetchPersonalMemory,
  type ConversationReference, type PersonalMemory,
} from "@/lib/api/agentRuntime"

type Change = Omit<Parameters<typeof updatePersonalMemory>[0], "version">
type Item = PersonalMemory["items"][number]
export type SelectedReference = ConversationReference & { sessionId: string; title: string }

function modeDescription(profile: PersonalMemory) {
  if (profile.ceiling === "disabled") return "当前策略已禁用个人记忆，无法切换模式。"
  if (!profile.enabled) return profile.ceiling === "explicit_only"
    ? "个人记忆尚未启用。当前策略仅允许开启手动记忆。"
    : "个人记忆尚未启用。选择手动记忆或自动记忆后，偏好可跨对话使用。"
  if (profile.effective_mode === "disabled") return "已暂停读取和保存个人记忆。已有记忆会保留，恢复后可继续使用。"
  if (profile.effective_mode === "explicit_only") return "只保存你手动添加的内容，回复时会参考相关记忆。" +
    (profile.ceiling === "explicit_only" ? "当前策略不允许开启自动记忆。" : "")
  return "自动保存明确的偏好和长期关注的主题，例如“以后先说结论，分点回答”或“我长期关注原材料库存”。手动设置优先。"
}

export function AgentMemory({ initial, onClose, onAdded }: {
  initial: string
  onAdded: () => void
  onClose: () => void
}) {
  const { message, modal } = App.useApp()
  const [profile, setProfile] = useState<PersonalMemory>()
  const [revision, setRevision] = useState(0)
  const [error, setError] = useState("")
  const [saving, setSaving] = useState(false)
  const [editing, setEditing] = useState<Item>()
  const [kind, setKind] = useState<Item["kind"]>("preference")
  const [text, setText] = useState(initial)
  const active = profile && profile.effective_mode !== "disabled"
  const restricted = profile?.ceiling === "disabled"
  const count = profile?.items.length ?? 0

  useEffect(() => {
    const controller = new AbortController()
    fetchPersonalMemory(controller.signal).then(value => {
      if (!controller.signal.aborted) setProfile(value)
    }).catch(() => {
      if (!controller.signal.aborted) setError("无法加载个人记忆，请检查访问权限或稍后再试。")
    })
    return () => controller.abort()
  }, [revision])

  function reset() {
    setEditing(undefined)
    setKind("preference")
    setText("")
  }

  async function change(input: Change) {
    if (!profile || saving) return
    setSaving(true)
    try {
      const result = await updatePersonalMemory({ version: profile.version, ...input })
      if (!result.ok) return void message.error(result.message)
      setProfile(result.data)
      if (input.action === "add") onAdded()
      if (["edit", "add", "clear"].includes(input.action) || (input.item_id && editing?.id === input.item_id)) reset()
      if (input.action === "clear") message.success("个人记忆已清空并暂停")
    } catch {
      message.error("保存失败，请刷新个人记忆后核对。")
    } finally {
      setSaving(false)
    }
  }

  function remove(item?: Item) {
    modal.confirm({
      title: item ? "忘记这条记忆？" : "清空个人记忆并暂停使用？",
      content: <div className="agent-memory-confirm">
        {item && <strong>{item.text}</strong>}
        <p>{item ? "后续对话将不再调用这条记忆。" : "将删除全部个人记忆，无法恢复。"}已有的会话记录会保留。</p>
      </div>,
      okText: item ? "确认忘记" : "确认清空", cancelText: "取消",
      okType: "default", okButtonProps: { color: "danger", variant: "solid" },
      onOk: () => change(item ? { action: "forget", item_id: item.id } : { action: "clear" }),
    })
  }

  return <Modal open title="个人记忆" width={490} footer={null} onCancel={() => { if (!saving) onClose() }}>
    <div className="agent-memory-panel">
      <div className="agent-memory-row">
        <strong>记忆模式</strong>
        <Button type="text" size="small" aria-label="刷新个人记忆" icon={<ReloadOutlined />} disabled={saving}
          onClick={() => { setError(""); setProfile(undefined); setRevision(value => value + 1) }} />
      </div>
      {error ? <div role="status">{error}</div> : !profile ? <Skeleton active paragraph={{ rows: 3 }} /> : <>
        <Segmented block className="agent-memory-mode" aria-label="记忆模式"
          value={profile.effective_mode === "disabled" ? "paused" : profile.effective_mode} disabled={saving || restricted}
          options={[
            { label: "暂停记忆", value: "paused", icon: <PauseCircleOutlined aria-hidden="true" /> },
            { label: "手动记忆", value: "explicit_only", icon: <EditOutlined aria-hidden="true" /> },
            { label: "自动记忆", value: "auto", icon: <ThunderboltOutlined aria-hidden="true" />, disabled: profile.ceiling !== "auto" },
          ]}
          onChange={(action: PersonalMemory["mode"]) => void change({ action })} />
        <div>
          <div role="status">{modeDescription(profile)}</div>
          {!restricted && <p>启用后，记忆会加密保存，回复时会将相关内容发送给当前模型。</p>}
        </div>
        <div className="agent-memory-row">
          <strong>我的记忆 · {count}/20</strong>
          {(count > 0 || profile.enabled) && <Button type="text" danger size="small" disabled={saving}
            onClick={() => remove()}>全部清空</Button>}
        </div>
        {active && <div className="agent-memory-editor">
          <Segmented size="small" value={kind} disabled={saving}
            options={[{ label: "回答偏好", value: "preference" }, { label: "关注主题", value: "focus" }]}
            onChange={setKind} />
          <Input aria-label="记忆内容" value={text} maxLength={120} showCount disabled={saving}
            placeholder={kind === "focus" ? "例如，培训计划重点关注到期提醒" : "例如，先给结论，再列核对步骤"}
            onChange={event => setText(event.target.value)} />
          <div className="agent-memory-row">
            <small>{kind === "focus" ? "话题相关时引用" : "请勿录入敏感信息或业务数据"}</small>
            {editing && <Button size="small" type="text" disabled={saving} onClick={reset}>取消编辑</Button>}
            <Button type="primary" size="small" disabled={!text.trim() || (!editing && count >= 20) || saving}
              onClick={() => {
                const input = { kind, text: text.trim() }
                if (!editing) void change({ ...input, action: "add" })
                else modal.confirm({
                  title: "更新这条记忆？", okText: "确认更新", cancelText: "取消",
                  content: <div className="agent-memory-confirm">{editing.text} → {input.text}</div>,
                  onOk: () => change({ ...input, action: "edit", item_id: editing.id }),
                })
              }}>{editing ? "更新记忆" : "添加记忆"}</Button>
          </div>
        </div>}
        {count > 0 && <ul className="agent-memory-items" aria-label="个人记忆列表">
          {profile.items.map(item => <li key={item.id}>
            <div>
              <Tag>{item.kind === "focus" ? "关注主题" : "回答偏好"}</Tag>
              <small>{item.source === "auto" ? "自动提取" : "手动保存"}</small>
              <div>{item.text}</div>
            </div>
            <Button type="text" size="small" aria-label={"编辑 " + item.text} icon={<EditOutlined />}
              disabled={!active || saving} onClick={() => { setEditing(item); setText(item.text); setKind(item.kind) }} />
            <Button type="text" danger size="small" aria-label={"忘记 " + item.text}
              icon={<DeleteOutlined />} disabled={saving} onClick={() => remove(item)} />
          </li>)}
        </ul>}
      </>}
    </div>
  </Modal>
}

export function ReferencePicker({ sessionId, title, onPick, onClose }: {
  sessionId: string
  title: string
  onPick: (value: SelectedReference) => void
  onClose: () => void
}) {
  const [items, setItems] = useState<ConversationReference[]>()
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    fetchConversationReferences(sessionId, controller.signal).then(value => {
      if (!controller.signal.aborted) setItems(value)
    }).catch(() => {
      if (!controller.signal.aborted) setFailed(true)
    })
    return () => controller.abort()
  }, [sessionId])
  return <Modal open title="引用历史问题" onCancel={onClose} footer={null}>
    <div className="agent-memory-panel">
      <strong>{title}</strong>
      <p>选一条原问题供下一次只读回复参考。仅引用下方展示的文字，不带入旧回复和附件。</p>
      {failed ? <div role="status">暂时无法加载历史问题，请稍后重试。</div> :
        !items ? <Skeleton active /> : !items.length ? <div>此会话暂无可引用的问题</div> :
          items.map(item => <button type="button" className="agent-reference-option" key={item.message_id}
            onClick={() => onPick({ ...item, sessionId, title })}>
            <small>{new Date(item.created_at).toLocaleString()}</small>
            <span>{item.text}</span>
          </button>)}
    </div>
  </Modal>
}
