import { App, Button, Space, Typography } from "antd"
import { useState } from "react"
import { decideAgentRun } from "@/actions/agent-runtime"
import type { AgentRunDecision, AgentRunDetail } from "@/lib/api/agentRuntime"
import { getUserErrorMessage } from "@/lib/user-error"

export function AgentRunInteraction({ run, onResolved }: {
  run: AgentRunDetail
  onResolved: () => void
}) {
  const { modal } = App.useApp()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const interaction = run.interaction
  if (!interaction) return null
  const { payload, kind } = interaction
  const recovery = kind === "recovery"
  const purchase = kind === "purchase"
  if (!recovery && !purchase && kind !== "business_write") return null
  const receiptUnverified = recovery && (
    payload.side_effect === "unknown" || run.fault_code === "purchase_result_unknown"
  )
  const summary = typeof payload.summary === "string" ? payload.summary : ""
  const effect = typeof payload.effect === "string" ? payload.effect : ""
  const args = payload.arguments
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
    : "确认后立即启用，按所列时间生成站内待办。"

  async function decide(choice: AgentRunDecision["choice"]) {
    if (busy || !interaction) return
    setBusy(true)
    setError("")
    try {
      const response = await decideAgentRun(run.id, interaction.id, {
        choice,
        revision: interaction.revision,
        payload_hash: typeof payload.payload_hash === "string" ? payload.payload_hash : undefined,
      }, crypto.randomUUID())
      if (response.ok) onResolved()
      else setError(response.message)
    } catch (err) {
      setError(getUserErrorMessage(err instanceof Error ? err.message : undefined, "操作未完成，请重试。"))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section
      aria-label={recovery ? "继续处理当前对话" : "确认本次操作"}
      className={`ml-9 flex min-w-0 flex-col gap-2${reminder ? " rounded-lg border border-[var(--color-hairline)] bg-[var(--color-canvas)] p-3" : ""}`}
    >
      {reminder ? (
        <>
          <Typography.Text strong>定时提醒待确认</Typography.Text>
          {reminderDetails}
          <Typography.Text type="secondary">{reminderEffect}</Typography.Text>
        </>
      ) : summary && <Typography.Text>{summary}</Typography.Text>}
      {recovery && typeof payload.diagnosis === "string" && <Typography.Text>{payload.diagnosis}</Typography.Text>}
      {receiptUnverified && typeof payload.fault_id === "string" && (
        <Typography.Text copyable={{ text: payload.fault_id }}>故障编号 {payload.fault_id}</Typography.Text>
      )}
      {error && <Typography.Text type="danger" role="status">{error}</Typography.Text>}
      <Space wrap>
        {!recovery && !outdatedReminder && (
          <Button type="primary" loading={busy} onClick={() => modal.confirm({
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
                <pre className="m-0 max-h-52 overflow-auto whitespace-pre-wrap break-all">
                  {JSON.stringify(payload.arguments, null, 2)}
                </pre>
              </Space>
            ),
            onOk: () => decide("confirm"),
          })}>{purchase ? "确认提交" : "核对并确认"}</Button>
        )}
        {recovery && payload.next_action !== "cancel" && (
          <Button type="primary" loading={busy} onClick={() => void decide(payload.next_action === "recheck" ? "recheck" : "retry")}>
            {payload.next_action === "recheck" ? "核对原采购申请" : "从失败步骤继续"}
          </Button>
        )}
        <Button danger disabled={busy} onClick={() => {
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
      </Space>
    </section>
  )
}
