"use client"

import { AlertOutlined } from "@ant-design/icons"
import { QueryClient, QueryClientProvider, useQuery, useQueryClient } from "@tanstack/react-query"
import { App, Button, Empty, Form, Input, Modal, Select, Space, Spin, Typography } from "antd"
import { useState } from "react"
import { cancelAgentRun, decideAgentRun, proposeAgentExperience } from "@/actions/agent-runtime"
import { AgentExperienceReview } from "./AgentExperienceReview"
import { enqueueAgentRun, getAgentRun, getAgentRunOverview, isRecord, listAgentRuns, runStatus } from "@/lib/api/agentRuntime"
import type { AgentRunDecision, AgentRunInput, AgentRunStatus } from "@/lib/api/agentRuntime"
import { unwrapServerActionResult } from "@/lib/server-action-result"
import { getUserErrorMessage } from "@/lib/user-error"

type ProcurementFields = NonNullable<AgentRunInput["replenishment"]>

const eventLabel: Record<string, string> = {
  accepted: "已受理", queued: "重新排队", thinking: "Worker 领取",
  lease_recovered: "Worker 接管", recovering: "开始故障恢复", waiting_input: "等待人工处理",
  waiting_confirmation: "等待确认", waiting_approval: "等待采购审批",
  finished: "任务完成", failed: "任务失败", cancelled: "任务取消",
  context_compacted: "上下文已压缩",
  experience_reused: "已复用审核经验",
  recovery_attempt: "已尝试恢复", recovery_verified: "恢复结果已核验",
  recovery_failed: "恢复未通过核验", recovery_decision: "已记录人工决定",
  business_decision: "已记录业务操作决定", business_dispatch: "已开始发送业务写入",
}

type RunCenterProps = { open: boolean; onClose: () => void }

export function AgentRunCenter(props: RunCenterProps) {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: false } } }))
  return (
    <QueryClientProvider client={client}>
      <AgentRunCenterContent {...props} />
    </QueryClientProvider>
  )
}

function AgentRunCenterContent({ open, onClose }: RunCenterProps) {
  const [selectedId, setSelectedId] = useState<string>()
  const [status, setStatus] = useState<AgentRunStatus>()
  const [page, setPage] = useState(0)
  const [busy, setBusy] = useState(false)
  const [drafting, setDrafting] = useState(false)
  const [reviewing, setReviewing] = useState(false)
  const [error, setError] = useState("")
  const [form] = Form.useForm<ProcurementFields>()
  const { modal } = App.useApp()
  const queryClient = useQueryClient()

  const tasks = useQuery({
    queryKey: ["agent-run-center", "tasks", status, page],
    queryFn: ({ signal }) => listAgentRuns(status, page, signal),
    enabled: open && !drafting && !reviewing,
    refetchInterval: 4000,
    gcTime: 0,
  })
  const overview = useQuery({
    queryKey: ["agent-run-center", "overview"],
    queryFn: ({ signal }) => getAgentRunOverview(signal),
    enabled: open && !drafting && !reviewing,
    refetchInterval: 4000,
    gcTime: 0,
  })
  const detail = useQuery({
    queryKey: ["agent-run-center", "detail", selectedId],
    queryFn: ({ signal }) => getAgentRun(selectedId!, signal),
    enabled: open && !drafting && !reviewing && Boolean(selectedId),
    refetchInterval: ({ state }) =>
      ["completed", "failed", "cancelled"].includes(state.data?.status ?? "") ? false : 2500,
    gcTime: 0,
  })
  const selected = detail.data
  const rows = tasks.data?.items ?? []
  const limits = overview.data?.limits
  const usage = overview.data?.usage
  const readError = tasks.error ?? detail.error ?? overview.error
  const recovery = selected?.interaction?.kind === "recovery"
    ? selected.interaction.payload : undefined
  const receiptUnverified = recovery?.side_effect === "unknown"
    || selected?.fault_code === "purchase_result_unknown"
  const businessReceipt = selected?.result?.business
  const createdRecords = isRecord(businessReceipt) && Array.isArray(businessReceipt.record_ids)
    ? businessReceipt.record_ids.filter((id): id is string => typeof id === "string")
    : []
  const businessPage = isRecord(businessReceipt) && typeof businessReceipt.page_path === "string"
    && /^\/(?!\/)[a-z0-9/-]+$/.test(businessReceipt.page_path) ? businessReceipt.page_path : null

  async function refresh() {
    setError("")
    await Promise.all([tasks.refetch(), overview.refetch(), selectedId && detail.refetch()])
  }

  function selectRun(id: string) {
    setError("")
    setSelectedId(id)
  }

  async function decide(choice: AgentRunDecision["choice"]) {
    if (!selected || busy) return
    setBusy(true)
    setError("")
    const interaction = selected.interaction
    const key = crypto.randomUUID()
    try {
      if (interaction) {
        const hash = interaction.payload.payload_hash
        unwrapServerActionResult(await decideAgentRun(selected.id, interaction.id, {
          revision: interaction.revision, choice,
          payload_hash: typeof hash === "string" ? hash : undefined,
        }, key))
      } else if (choice === "cancel") {
        unwrapServerActionResult(await cancelAgentRun(selected.id, key))
      }
      await refresh()
    } catch (err) {
      setError(getUserErrorMessage(err instanceof Error ? err.message : undefined, "任务操作未完成"))
    } finally {
      setBusy(false)
    }
  }

  async function submit(fields: ProcurementFields) {
    if (busy) return
    setBusy(true)
    setError("")
    try {
      const created = await enqueueAgentRun({
        message: `核对物料 ${fields.material_code} 的保守补货建议`,
        replenishment: { ...fields, strategy: "conservative" },
      })
      setDrafting(false)
      form.resetFields()
      setPage(0)
      setStatus(undefined)
      selectRun(created.id)
    } catch (err) {
      setError(getUserErrorMessage(err instanceof Error ? err.message : undefined, "补货任务未创建"))
    } finally {
      setBusy(false)
    }
  }

  async function proposeExperience() {
    if (!selected || busy) return
    setBusy(true)
    setError("")
    try {
      unwrapServerActionResult(await proposeAgentExperience(selected.id))
      await queryClient.invalidateQueries({ queryKey: ["agent-run-center", "experiences"] })
      setReviewing(true)
    } catch (err) {
      setError(getUserErrorMessage(err instanceof Error ? err.message : undefined, "经验提取未完成"))
    } finally {
      setBusy(false)
    }
  }

  const payload = selected?.interaction?.payload
  const summary = payload?.summary
  const effect = payload?.effect
  const receipt = selected?.result?.purchase_request_id
  const resultMessage = selected?.result?.message
  const resultText = isRecord(resultMessage)
    && typeof resultMessage.content === "string" ? resultMessage.content : undefined
  const claimLimitReached = Boolean(limits && selected && selected.claims >= limits.claims_per_run)
  const displayError = error || (readError ? getUserErrorMessage(readError.message, "无法读取任务") : "")

  if (reviewing) {
    return (
      <Modal open={open} title="经验审核" onCancel={onClose} footer={null}>
        <Space orientation="vertical" size="middle" style={{ width: "100%" }}>
          <Button type="link" onClick={() => setReviewing(false)}>返回任务</Button>
          {open && <AgentExperienceReview />}
        </Space>
      </Modal>
    )
  }

  return (
    <Modal open={open} title="助手任务" onCancel={onClose} footer={null}>
      <Space orientation="vertical" size="middle" style={{ width: "100%" }}>
        <Space wrap>
          {!drafting && (
            <Select
              aria-label="筛选任务状态"
              placeholder="全部状态"
              allowClear
              value={status}
              options={Object.entries(runStatus).map(([value, label]) => ({ value, label }))}
              onChange={(value) => {
                setStatus(value)
                setPage(0)
                setSelectedId(undefined)
              }}
              style={{ minWidth: 130 }}
            />
          )}
          <Button onClick={() => void refresh()} loading={tasks.isFetching}>刷新列表</Button>
          <Button onClick={() => setDrafting(!drafting)}>{drafting ? "返回任务" : "核对补货建议"}</Button>
          {!drafting && <Button onClick={() => setReviewing(true)}>经验审核</Button>}
        </Space>
        {displayError && <Typography.Text type="danger" role="status"><AlertOutlined /> {displayError}</Typography.Text>}
        {drafting ? (
          <Form form={form} layout="vertical" onFinish={(values) => void submit(values)}>
            <Form.Item name="material_code" label="物料编码" rules={[{ required: true, max: 64 }]}>
              <Input maxLength={64} />
            </Form.Item>
            <Form.Item name="department" label="申购部门" rules={[{ required: true, max: 200 }]}>
              <Input maxLength={200} />
            </Form.Item>
            <Form.Item name="unit_price" label="填报单价（元）" rules={[
              { required: true, pattern: /^(?=.*[1-9])\d{1,10}(?:\.\d{1,4})?$/ },
            ]}>
              <Input inputMode="decimal" />
            </Form.Item>
            <Button type="primary" htmlType="submit" loading={busy}>计算保守补货建议</Button>
          </Form>
        ) : (
          <>
            {usage && limits && (
              <Space size="middle" wrap>
                <Typography.Text>活跃任务 {usage.open_runs}/{limits.open_runs}</Typography.Text>
                <Typography.Text>执行中 {usage.running}/{limits.concurrent_runs}</Typography.Text>
                <Typography.Text>排队 {usage.queued}</Typography.Text>
                <Typography.Text>待接管 {usage.recovery_due}</Typography.Text>
              </Space>
            )}
            {tasks.isPending ? <Spin /> : rows.length ? (
              <ul className="m-0 max-h-72 list-none overflow-y-auto p-0">
                {rows.map((row) => (
                  <li key={row.id} className="flex items-center justify-between gap-3 py-2">
                    <Space orientation="vertical" size={0}>
                      <Typography.Text strong>{runStatus[row.status] ?? row.status}</Typography.Text>
                      <Typography.Text type="secondary">{new Date(row.created_at).toLocaleString("zh-CN")}</Typography.Text>
                    </Space>
                    <Button type="link" onClick={() => selectRun(row.id)}>详情</Button>
                  </li>
                ))}
              </ul>
            ) : tasks.isError ? null : <Empty description="暂无助手任务" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
            {(page > 0 || tasks.data?.has_more) && (
              <Space>
                <Button disabled={page === 0} onClick={() => { setPage(page - 1); setSelectedId(undefined) }}>上一页</Button>
                <Typography.Text type="secondary">第 {page + 1} 页</Typography.Text>
                <Button disabled={!tasks.data?.has_more} onClick={() => { setPage(page + 1); setSelectedId(undefined) }}>下一页</Button>
              </Space>
            )}
            {selectedId && detail.isPending && <Spin />}
            {selected && (
              <Space orientation="vertical" size="small" style={{ width: "100%" }}>
                <Typography.Text strong>任务详情 · {runStatus[selected.status] ?? selected.status}</Typography.Text>
                {typeof summary === "string" && <Typography.Paragraph>{summary}</Typography.Paragraph>}
                {resultText && <Typography.Paragraph>{resultText}</Typography.Paragraph>}
                {createdRecords.length > 0 && (
                  <Space orientation="vertical" size={0}>
                    {businessPage && <Typography.Link href={businessPage}>查看业务记录</Typography.Link>}
                    <Typography.Text copyable={{ text: createdRecords.join("\n") }}>
                      复制新增记录编号
                    </Typography.Text>
                  </Space>
                )}
                {typeof receipt === "string" && (
                  <Typography.Link href="/purchasing/approval/raw-auxiliary/department-head">采购申请 {receipt}</Typography.Link>
                )}
                {selected.fault_code && <Typography.Text type="secondary">故障代码 {selected.fault_code}</Typography.Text>}
                {selected.fault_code === "business_result_unknown" && (
                  <Space orientation="vertical" size={0}>
                    <Typography.Text>请在所属业务页面核对记录，再决定是否重新发起。</Typography.Text>
                    {isRecord(businessReceipt) && typeof businessReceipt.record_id === "string" && (
                      <Typography.Text copyable={{ text: businessReceipt.record_id }}>
                        {typeof businessReceipt.page_name === "string" && `${businessReceipt.page_name} · `}
                        记录编号 {businessReceipt.record_id}
                      </Typography.Text>
                    )}
                  </Space>
                )}
                {recovery && (
                  <Space orientation="vertical" size={0}>
                    {typeof recovery.diagnosis === "string" && <Typography.Text>{recovery.diagnosis}</Typography.Text>}
                    {typeof recovery.fault_id === "string" && (
                      <Typography.Text copyable={{ text: recovery.fault_id }}>故障编号 {recovery.fault_id}</Typography.Text>
                    )}
                    {typeof recovery.operation_id === "string" && (
                      <Typography.Text copyable={{ text: recovery.operation_id }}>采购操作编号 {recovery.operation_id}</Typography.Text>
                    )}
                    {typeof recovery.automatic_attempts === "number" && <Typography.Text>已自动尝试 {recovery.automatic_attempts} 次</Typography.Text>}
                    {recovery.budget_exhausted === true && <Typography.Text>已达到自动恢复上限</Typography.Text>}
                    {receiptUnverified && <Typography.Text>可凭故障编号联系管理员核对采购单据。</Typography.Text>}
                  </Space>
                )}
                {limits && (
                  <Space wrap>
                    <Typography.Text type="secondary">领取 {selected.claims}/{limits.claims_per_run} 次</Typography.Text>
                    <Typography.Text type="secondary">工具调用 {selected.tool_calls}/{limits.tool_calls_per_run} 次</Typography.Text>
                    <Typography.Text type="secondary">单次执行 {limits.execution_timeout_seconds} 秒</Typography.Text>
                  </Space>
                )}
                {selected.timeline?.length > 0 && (
                  <ul aria-label="任务事件" className="m-0 max-h-36 list-none overflow-y-auto p-0">
                    {selected.timeline.map((event) => (
                      <li key={event.sequence}>
                        <Space size="small" wrap>
                          <Typography.Text>{eventLabel[event.kind] ?? event.kind}</Typography.Text>
                          <Typography.Text type="secondary">{new Date(event.occurred_at).toLocaleTimeString("zh-CN")}</Typography.Text>
                          {event.fault_code && <Typography.Text type="secondary">{event.fault_code}</Typography.Text>}
                        </Space>
                      </li>
                    ))}
                  </ul>
                )}
                <Space wrap>
                  <Button loading={detail.isFetching} onClick={() => void detail.refetch()}>刷新状态</Button>
                  {selected.status === "completed" && selected.tool_calls > 0 && typeof receipt !== "string" && (
                    <Button loading={busy} onClick={() => void proposeExperience()}>提取经验</Button>
                  )}
                  {selected.interaction?.kind === "purchase" && (
                    <Button type="primary" disabled={claimLimitReached} loading={busy} onClick={() => modal.confirm({
                      title: "确认提交采购申请",
                      okText: "提交采购申请",
                      cancelText: "返回核对",
                      content: [summary, effect].filter((item) => typeof item === "string").join(" "),
                      onOk: () => decide("confirm"),
                    })}>确认提交</Button>
                  )}
                  {selected.interaction?.kind === "business_write" && (
                    <Button type="primary" disabled={claimLimitReached} loading={busy} onClick={() => modal.confirm({
                      title: typeof summary === "string" ? summary : "确认业务操作",
                      okText: "确认执行",
                      cancelText: "返回核对",
                      content: (
                        <Space orientation="vertical">
                          {typeof selected.interaction?.payload.page_name === "string" && (
                            <Typography.Text>{selected.interaction.payload.page_name}</Typography.Text>
                          )}
                          {typeof effect === "string" && <Typography.Text>{effect}</Typography.Text>}
                          <pre className="m-0 max-h-52 overflow-auto whitespace-pre-wrap break-all">
                            {JSON.stringify(selected.interaction?.payload.arguments, null, 2)}
                          </pre>
                        </Space>
                      ),
                      onOk: () => decide("confirm"),
                    })}>核对并确认</Button>
                  )}
                  {recovery && recovery.next_action !== "cancel" && (
                    <Button disabled={claimLimitReached} loading={busy} onClick={() => void decide(
                      recovery.next_action === "recheck" ? "recheck" : "retry",
                    )}>{recovery.next_action === "recheck" ? "核对原采购申请" : "从失败步骤继续"}</Button>
                  )}
                  {["queued", "running", "recovering", "waiting_input", "waiting_confirmation"].includes(selected.status) && (
                    <Button danger loading={busy} onClick={() => {
                      if (!receiptUnverified) {
                        void decide("cancel")
                        return
                      }
                      modal.confirm({
                        title: "结束采购任务跟踪",
                        content: "原采购申请仍需核对。结束跟踪后，已提交的采购申请会继续按业务流程处理。",
                        okText: "结束跟踪",
                        cancelText: "返回",
                        onOk: () => decide("cancel"),
                      })
                    }}>{receiptUnverified ? "结束跟踪" : "取消任务"}</Button>
                  )}
                </Space>
              </Space>
            )}
          </>
        )}
      </Space>
    </Modal>
  )
}
