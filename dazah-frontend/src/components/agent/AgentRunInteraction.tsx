import { App, Button, Space, Typography } from "antd"
import { useCallback, useEffect, useRef, useState } from "react"
import { decideAgentRun, reviseAgentRun } from "@/actions/agent-runtime"
import { AgentParameterEditor, parameterLabel, parameterLabels, type ParameterChanges } from "./AgentParameterEditor"
import { getAgentRun, type AgentRunDecision, type AgentRunDetail } from "@/lib/api/agentRuntime"
import { getUserErrorMessage } from "@/lib/user-error"
import { ClockCircleOutlined, SafetyCertificateOutlined, SyncOutlined } from "@ant-design/icons"

function DecisionFields({ value }: { value: unknown }) {
  if (!value || typeof value !== "object") return null
  return <dl className="agent-decision-fields">
    {Object.entries(value).filter(([, item]) => item !== "").map(([key, item]) => <div key={key}>
      <dt>{Array.isArray(value) ? "第 " + (Number(key) + 1) + " 项" : parameterLabels.get(key) ?? key}</dt>
      <dd>{/password|secret|token|authorization|cookie|api[_-]?key|密钥|密码|令牌/i.test(key) ? "已隐藏"
        : item && typeof item === "object" ? <DecisionFields value={item} />
          : typeof item === "boolean" ? item ? "是" : "否" : String(item ?? "未填写")}</dd>
    </div>)}
  </dl>
}

export function AgentRunInteraction({ run, onResolved, onRevised }: {
  run: AgentRunDetail
  onResolved: () => void
  onRevised?: (latest: AgentRunDetail) => void
}) {
  const { modal } = App.useApp()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [editing, setEditing] = useState(false)
  const revisionKey = useRef<{ content: string; key: string } | null>(null)
  const interaction = run.interaction
  const expiry = Date.parse(interaction?.expires_at ?? "")
  const [expired, setExpired] = useState(() => !Number.isFinite(expiry) || expiry <= Date.now())
  const keys = useRef(new Map<AgentRunDecision["choice"], string>())
  const inFlight = useRef(false)
  const mounted = useRef(false)
  const reconcile = useCallback(async (fallback = "") => {
    try {
      const latest = await getAgentRun(run.id)
      if (!mounted.current) return
      if (latest.id !== run.id || latest.session_id !== run.session_id) {
        setError("无法核对当前任务，请刷新对话。")
      } else if (onRevised && latest.status === "waiting_confirmation" && interaction
        && latest.interaction && latest.interaction.revision > interaction.revision
        && latest.interaction.id !== interaction.id && latest.interaction.kind === interaction.kind) {
        setEditing(false)
        onRevised(latest)
      } else if (latest.status !== run.status || latest.interaction?.id !== interaction?.id
        || latest.interaction?.revision !== interaction?.revision) {
        onResolved()
      } else {
        setError(Date.parse(latest.interaction?.expires_at ?? "") <= Date.now()
          ? "本次操作已过期，请刷新任务状态。" : fallback)
      }
    } catch {
      if (mounted.current) setError(fallback || "暂时无法核对结果，请刷新任务状态。")
    }
  }, [run.id, run.session_id, run.status, interaction, onResolved, onRevised])

  const refresh = useCallback(async () => {
    if (inFlight.current) return
    inFlight.current = true
    setBusy(true)
    try {
      await reconcile()
    } finally {
      inFlight.current = false
      if (mounted.current) setBusy(false)
    }
  }, [reconcile])

  useEffect(() => {
    mounted.current = true
    const delay = Date.parse(interaction?.expires_at ?? "") - Date.now()
    const timer = Number.isFinite(delay)
      ? window.setTimeout(refresh, Math.min(2_147_483_647, Math.max(0, delay) + 5000)) : undefined
    const deadline = Number.isFinite(delay) && delay > 0 && delay < 2_147_483_647
      ? window.setTimeout(() => setExpired(true), delay) : undefined
    window.addEventListener("focus", refresh)
    return () => {
      mounted.current = false
      window.clearTimeout(timer)
      window.clearTimeout(deadline)
      window.removeEventListener("focus", refresh)
    }
  }, [interaction?.expires_at, refresh])
  if (!interaction) return null
  const { payload, kind } = interaction
  const recovery = kind === "recovery"
  const purchase = kind === "purchase"
  if (!recovery && !purchase && kind !== "business_write") return null
  const receiptUnverified = recovery && (
    payload.side_effect === "unknown" || run.fault_code === "purchase_result_unknown"
    || run.fault_code === "business_result_unknown"
  )
  const canResume = payload.next_action === "recheck" || (!receiptUnverified && payload.next_action === "retry")
  const summary = typeof payload.summary === "string" ? payload.summary : ""
  const effect = typeof payload.effect === "string" ? payload.effect : ""
  const args = payload.arguments
  const fields = interaction.editable_fields
  const digest = payload.payload_hash
  const canEdit = !recovery && run.status === "waiting_confirmation" && fields
    && Object.keys(fields).length > 0 && typeof digest === "string" && /^[a-f0-9]{64}$/.test(digest)
  const revised = Array.isArray(payload.revised_fields)
    ? payload.revised_fields.filter((path): path is string => typeof path === "string").map(parameterLabel) : []
  const reminder = payload.operation === "agent.create_scheduled_reminder"
    && args && typeof args === "object" && !Array.isArray(args)
    && "title" in args && typeof args.title === "string"
    && "time" in args && typeof args.time === "string"
    && "timezone" in args && typeof args.timezone === "string"
    && "repeat" in args && (args.repeat === "weekdays" || args.repeat === "daily")
    ? { title: args.title, time: args.time, timezone: args.timezone, repeat: args.repeat }
    : null
  const reminderDetails = reminder && (
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 break-words">
      <dt>提醒事项</dt><dd>{reminder.title}</dd>
      <dt>重复</dt><dd>{reminder.repeat === "weekdays" ? "工作日（周一至周五）" : "每天"}</dd>
      <dt>时间</dt><dd>{reminder.time}（{reminder.timezone}）</dd>
    </dl>
  )
  const outdatedReminder = Boolean(reminder) && payload.operation_version !== "2.0"
  const reminderEffect = outdatedReminder
    ? "提醒创建方式已更新，请取消本次请求后重新发起。"
    : "确认后立即启用，按所列时间创建人工任务。"

  async function revise(changes: ParameterChanges) {
    if (!interaction || inFlight.current || !mounted.current || typeof digest !== "string" || !canEdit) return
    if (!Number.isFinite(expiry) || expiry <= Date.now()) {
      setExpired(true)
      return
    }
    const content = JSON.stringify(changes)
    if (revisionKey.current?.content !== content) revisionKey.current = { content, key: crypto.randomUUID() }
    inFlight.current = true
    setBusy(true)
    setError("")
    try {
      const response = await reviseAgentRun(run.id, interaction.id, {
        revision: interaction.revision, payload_hash: digest, changes,
      }, revisionKey.current.key)
      if (!mounted.current) return
      if (!response.ok) await reconcile(response.message)
      else if (response.data.session_id !== run.session_id || response.data.interaction?.kind !== kind) {
        await reconcile("任务已变化，请重新核对。")
      } else {
        setEditing(false)
        if (onRevised) onRevised(response.data)
        else onResolved()
      }
    } catch {
      if (mounted.current) await reconcile("无法核对修改结果，请刷新任务状态。")
    } finally {
      inFlight.current = false
      if (mounted.current) setBusy(false)
    }
  }

  async function decide(choice: AgentRunDecision["choice"]) {
    if (inFlight.current || !interaction || !mounted.current) return
    if (!Number.isFinite(expiry) || expiry <= Date.now()) {
      setExpired(true)
      await refresh()
      return
    }
    inFlight.current = true
    const key = keys.current.get(choice) ?? crypto.randomUUID()
    keys.current.set(choice, key)
    setBusy(true)
    setError("")
    try {
      const response = await decideAgentRun(run.id, interaction.id, {
        choice,
        revision: interaction.revision,
        payload_hash: typeof payload.payload_hash === "string" ? payload.payload_hash : undefined,
      }, key)
      if (!mounted.current) return
      if (response.ok) onResolved()
      else await reconcile(response.message)
    } catch (err) {
      if (mounted.current) await reconcile(getUserErrorMessage(err instanceof Error ? err.message : undefined,
        "操作结果待核实，请刷新任务状态。"))
    } finally {
      inFlight.current = false
      if (mounted.current) setBusy(false)
    }
  }

  return (
    <section
      aria-label={recovery ? "继续处理当前对话" : "确认本次操作"}
      className="agent-decision" data-recovery={recovery || undefined}
    >
      <header>
        {recovery ? <SyncOutlined /> : <SafetyCertificateOutlined />}
        <strong>{recovery ? receiptUnverified ? "执行结果待核实" : "任务已暂停"
          : purchase ? "采购申请待确认" : "业务操作待确认"}</strong>
        {Number.isFinite(expiry) && <time dateTime={interaction.expires_at} title={new Date(expiry).toLocaleString()}>
          <ClockCircleOutlined /> {expired ? "已过期" : new Date(expiry).toLocaleTimeString("zh-CN", { hour12: false }) + " 前有效"}
        </time>}
      </header>
      {revised.length > 0 && <div className="agent-revised-fields" role="status">
        已更新  {revised.join("、")}
      </div>}
      {reminder ? (
        <>
          <Typography.Text strong>定时提醒待确认</Typography.Text>
          {reminderDetails}
          <Typography.Text type="secondary">{reminderEffect}</Typography.Text>
        </>
      ) : summary && <Typography.Text>{summary}</Typography.Text>}
      {!recovery && !reminder && <>
        {typeof payload.page_name === "string" && <Typography.Text type="secondary">{payload.page_name}</Typography.Text>}
        {args && typeof args === "object" ? <DecisionFields value={args} /> : null}
        {effect && <Typography.Text type="secondary">{effect}</Typography.Text>}
      </>}
      {recovery && typeof payload.diagnosis === "string" && <Typography.Text>{payload.diagnosis}</Typography.Text>}
      {recovery && payload.budget_exhausted === true && <span>自动恢复已结束，需要手动处理。</span>}
      {receiptUnverified && <strong>原操作可能已生效，请先核对原单据，避免重复提交。</strong>}
      {recovery && typeof payload.fault_id === "string" && (
        <Typography.Text copyable={{ text: payload.fault_id }}>故障编号 {payload.fault_id}</Typography.Text>
      )}
      {editing && canEdit && <AgentParameterEditor fields={fields} args={args} summary={reminder ? "创建定时提醒" : summary}
        expired={expired} error={error} busy={busy} purchase={purchase}
        onCancel={() => { if (!inFlight.current) { setEditing(false); setError("") } }}
        onSave={changes => void revise(changes)} />}
      {!editing && (expired || error) && <Typography.Text type="danger" role="status">
        {expired ? "本次操作已过期，请刷新任务状态。" : error}</Typography.Text>}
      <Space wrap>
        {canEdit && !outdatedReminder && <Button disabled={busy || expired}
          onClick={() => { setError(""); setEditing(true) }}>修改参数</Button>}
        {!recovery && !outdatedReminder && (
          <Button type="primary" loading={busy && !editing} disabled={expired || editing} onClick={() => modal.confirm({
            title: purchase ? "确认提交采购申请" : summary || "确认业务操作",
            okText: purchase ? "提交采购申请" : reminder ? "确认创建并启用" : "确认执行",
            cancelText: "返回核对",
            content: purchase ? [summary, effect].filter(Boolean).join(" ") : reminder ? (
              <Space orientation="vertical">
                {reminderDetails}
                <Typography.Text>{reminderEffect}</Typography.Text>
              </Space>
            ) : (
              <Space orientation="vertical">
                {typeof payload.page_name === "string" && <Typography.Text>{payload.page_name}</Typography.Text>}
                {effect && <Typography.Text>{effect}</Typography.Text>}
                <DecisionFields value={payload.arguments} />
              </Space>
            ),
            onOk: () => decide("confirm"),
          })}>{purchase ? "确认提交" : "核对并确认"}</Button>
        )}
        {recovery && canResume && (
          <Button type="primary" loading={busy} disabled={expired} onClick={() => void decide(payload.next_action === "recheck" ? "recheck" : "retry")}>
            {payload.next_action === "recheck" ? "核对原采购申请" : "从失败步骤继续"}
          </Button>
        )}
        <Button danger disabled={busy || expired} onClick={() => {
          if (!receiptUnverified) {
            void decide("cancel")
            return
          }
          modal.confirm({
            title: "结束采购跟踪",
            content: "原采购申请仍需核对。结束跟踪后，已提交的采购申请会继续按业务流程处理。",
            okText: "结束跟踪",
            cancelText: "返回",
            onOk: () => decide("cancel"),
          })
        }}>{receiptUnverified ? "结束跟踪" : "取消本次请求"}</Button>
        <Button type="link" disabled={busy} onClick={() => void refresh()}>刷新任务状态</Button>
      </Space>
    </section>
  )
}
