"use client"

import {
  enqueueAgentRun, followAgentRun, isRecord, type AgentRun, type AgentRunDetail, type AgentSteeringStatus,
} from "./agentRuntime"
import type { components, operations } from "@/types/generated/schema"

export type AgentRole = "system" | "user" | "assistant" | "tool"

export interface AgentMessage {
  id?: string
  role: AgentRole
  content: string
  created_at?: string
  metadata?: Record<string, unknown>
}

export type AgentAttachmentInput = components["schemas"]["AgentAttachmentIn"]

export interface AgentConfirmation {
  id: string
  operation: string
  summary: string
  risk_level: "low" | "medium" | "high" | string
  status: string
  expires_at: string
  request_payload?: Record<string, unknown>
  result_payload?: Record<string, unknown> | null
  executed_at?: string | null
  updated_at?: string | null
}

export type AgentSessionItem = components["schemas"]["AgentSessionItem"]
type HistoryQuery = NonNullable<operations["list_my_agent_sessions_api_v1_agent_sessions_get"]["parameters"]["query"]>
export type AgentHistoryFilters = Pick<HistoryQuery, "channel" | "view" | "order" | "q">
export type AgentSessionPage = components["schemas"]["AgentSessionPage"]
export type AgentSessionDetail = components["schemas"]["AgentSessionDetail"]
export type AgentProgress = components["schemas"]["AgentProgress"]
export type AgentRunProgress = components["schemas"]["AgentRunProgress"]
export type AgentSessionRun = components["schemas"]["AgentSessionRun"]

function readAgentProgress(value: unknown): AgentProgress | undefined {
  if (!isRecord(value)) return
  const { step_id, stage, text, status, sequence } = value
  if (typeof step_id !== "string" || !/^[a-z0-9-]{1,80}$/.test(step_id)
    || typeof text !== "string" || !text.trim() || text.length > 400) return
  if (stage !== "plan" && stage !== "query" && stage !== "result" && stage !== "review") return
  if (status == null && sequence == null) return { step_id, stage, text }
  if (status !== "started" && status !== "completed" && status !== "failed") return
  if (typeof sequence !== "number" || !Number.isSafeInteger(sequence) || sequence < 1) return
  const at = value.occurred_at
  return { step_id, stage, text, status, sequence,
    ...(typeof at === "string" && Number.isFinite(Date.parse(at)) && { occurred_at: at }) }
}

export interface LivzonTaskTrigger {
  id: string
  automation_id: string
  trigger_type: string
  status: string
  schedule: Record<string, unknown>
  event_type?: string | null
  event_filter?: Record<string, unknown>
  timezone: string
  next_fire_at?: string | null
  last_fired_at?: string | null
}

export interface LivzonTaskItem {
  id: string
  owner_user_id: string
  name: string
  description?: string | null
  scope_type: string
  status: string
  active_version?: number | null
  triggers: LivzonTaskTrigger[]
  last_run_status?: string | null
  last_run_at?: string | null
  created_at?: string | null
  updated_at?: string | null
  legacy_source_workflow_id?: string | null
}

export interface LivzonTaskPage {
  items: LivzonTaskItem[]
  page: number
  page_size: number
  total: number
}

export interface LivzonTaskVersion {
  id: string
  automation_id: string
  version: number
  definition: Record<string, unknown>
  change_summary?: string | null
  created_at?: string | null
}

export interface LivzonTaskRun {
  id: string
  automation_id: string
  status: string
  error_code?: string | null
  error_message?: string | null
  started_at?: string | null
  finished_at?: string | null
  created_at?: string | null
}

export interface LivzonTaskStepRun {
  id: string
  step_key: string
  operation?: string | null
  attempt: number
  status: string
  error_code?: string | null
  error_message?: string | null
  started_at?: string | null
  finished_at?: string | null
}

export interface LivzonTaskRunPage {
  items: LivzonTaskRun[]
  page: number
  page_size: number
  total: number
}

export interface LivzonTaskRunDetail {
  run: LivzonTaskRun
  steps: LivzonTaskStepRun[]
}

export interface AgentInteractionField {
  key: string
  label: string
  type: "text" | "number" | "date" | "single_select" | "multi_select" | "boolean"
  required?: boolean
  options?: string[]
}

export interface AgentInteractionArtifact {
  type: "form" | "table_link"
  request_id: string
  version: number
  title: string
  summary?: string | null
  status: string
  actions: Array<{ type: string; label: string; url?: string }>
  form_schema: AgentInteractionField[]
  table_resource?: { name?: string; url?: string; resource_type?: string }
  expires_at: string
  automation_id?: string | null
  run_id?: string | null
}

export interface AgentInteractionPage {
  items: AgentInteractionArtifact[]
  page: number
  page_size: number
  total: number
}

export interface AgentChatData {
  session_id: string
  message: AgentMessage
  pending_confirmations: AgentConfirmation[]
  tool_trace: Record<string, unknown>[]
}

interface ApiEnvelope<T> {
  success?: boolean
  code?: number
  message?: string
  data?: T
}

async function readEnvelope<T>(response: Response): Promise<T> {
  const text = await response.text()
  let payload: ApiEnvelope<T> | null = null
  if (text) {
    try {
      payload = JSON.parse(text) as ApiEnvelope<T>
    } catch {
      if (!response.ok) {
        throw new Error(text || `请求失败 (${response.status})`)
      }
      throw new Error("服务返回了无法解析的数据")
    }
  }
  if (!payload) {
    if (!response.ok) {
      throw new Error(`请求失败 (${response.status})`)
    }
    return undefined as T
  }
  if (!response.ok || payload.success === false) {
    throw new Error(payload.message || `请求失败 (${response.status})`)
  }
  if (payload.data === undefined) {
    return payload as T
  }
  return payload.data
}

export async function sendAgentMessage(input: {
  session_id?: string | null
  personal_context?: components["schemas"]["PersonalContextIn"]
  message: string
  context?: Record<string, unknown>
  attachments?: AgentAttachmentInput[]
}): Promise<AgentChatData> {
  let reply: AgentChatData | undefined
  await streamAgentMessage(input, { onDone: (data) => { reply = data } })
  if (!reply) throw new Error("任务没有返回回复")
  return reply
}

export type AgentReplyHandlers = {
  onStart?: (data: { session_id?: string; run_id?: string }) => void
  onDelta?: (text: string) => void
  onReset?: () => void
  onRunProgress?: (steps: AgentProgress[]) => void
  onProgress?: (event: {
    type: "thinking" | "capability_search" | "tool_call" | "tool_result" | "confirmation" | "delivery"
    data: Record<string, unknown>
  }) => void
  onWaiting?: (run: AgentRunDetail) => void
  onDone?: (data: AgentChatData) => void
  onPing?: () => void
  onSteeringStatus?: (status: AgentSteeringStatus) => void
}

const steeringStatusByEvent = new Map<string, AgentSteeringStatus>([
  ["steering_opened", "available"],
  ["steering_queued", "pending"],
  ["steering_applied", "available"],
  ["steering_closed", "unavailable"],
])

export async function streamAgentMessage(
  input: Parameters<typeof sendAgentMessage>[0],
  handlers: AgentReplyHandlers,
  options: { signal?: AbortSignal } = {},
): Promise<void> {
  const run = await enqueueAgentRun(input)
  handlers.onStart?.({ session_id: run.session_id, run_id: run.id })
  return resumeAgentRun(run, handlers, options)
}

export async function resumeAgentRun(
  run: Pick<AgentRun, "id">,
  handlers: AgentReplyHandlers,
  options: { signal?: AbortSignal; initialProgress?: AgentProgress[] } = {},
): Promise<void> {
  options.signal?.throwIfAborted()
  let displayedText = ""
  let steering: AgentSteeringStatus = "unavailable"
  let progress = new Map(options.initialProgress?.map((step) => [step.step_id, step]))
  const result = await followAgentRun(run, {
    onPing: handlers.onPing,
    onSteeringStatus: (status) => {
      steering = status
      handlers.onSteeringStatus?.(status)
    },
    onProgressSnapshot: (entries) => {
      const canonical = new Map<string, AgentProgress>()
      for (const entry of entries) {
        const step = readAgentProgress(entry)
        if (step && !canonical.has(step.step_id)) canonical.set(step.step_id, step)
      }
      for (const [id, step] of progress) {
        const stored = canonical.get(id)
        if (!stored || (step.sequence ?? 0) > (stored.sequence ?? 0)) {
          canonical.set(id, step)
        }
      }
      progress = canonical
      handlers.onRunProgress?.([...progress.values()])
    },
    onFrame: (type, data) => {
      const nextSteering = steeringStatusByEvent.get(type)
      if (nextSteering) {
        steering = nextSteering
        handlers.onSteeringStatus?.(steering)
      } else if (type === "recovering") {
        handlers.onSteeringStatus?.("unavailable")
      } else if (type === "recovery_verified") {
        handlers.onSteeringStatus?.(steering)
      }
      // A new claim or a provider retry can replay generation from the checkpoint.
      if ((type === "thinking" || type === "recovering") && displayedText) {
        displayedText = ""
        handlers.onReset?.()
      }
      if (type === "text_delta" && typeof data.text === "string") {
        displayedText += data.text
        handlers.onDelta?.(data.text)
      }
      if (type === "agent_progress") {
        const step = readAgentProgress(data)
        const previous = step && progress.get(step.step_id)
        if (step && (!previous || (step.sequence ?? 0) > (previous.sequence ?? 0))) {
          progress.set(step.step_id, step)
          handlers.onRunProgress?.([...progress.values()])
        }
      }
      if (type === "thinking" || type === "tool_call" || type === "tool_result") {
        handlers.onProgress?.({ type, data })
      }
    },
  }, options.signal)
  options.signal?.throwIfAborted()
  if (result.status === "failed") {
    if (result.fault_code === "business_result_unknown" || result.fault_code === "purchase_result_unknown") {
      throw new Error("执行结果尚未核实，原操作可能已生效。请先核对业务单据，避免重复提交。")
    }
    if (result.fault_code === "access_revoked" || result.fault_code === "grant_changed") {
      throw new Error("当前权限已变化，任务已停止。请核对访问权限。")
    }
  }
  if ((result.status === "waiting_input" || result.status === "waiting_confirmation") && result.interaction) {
    handlers.onWaiting?.(result)
  }
  const message = result.result?.message
  if (isRecord(message)
    && typeof message.content === "string" && message.role === "assistant") {
    if (message.content.length > displayedText.length && message.content.startsWith(displayedText)) {
      handlers.onDelta?.(message.content.slice(displayedText.length))
    }
    handlers.onDone?.({
      session_id: result.session_id,
      message: { id: typeof message.id === "string" ? message.id : undefined,
        role: "assistant", content: message.content,
        created_at: typeof message.created_at === "string" ? message.created_at : undefined,
        metadata: isRecord(message.metadata) ? message.metadata : undefined },
      pending_confirmations: [], tool_trace: [],
    })
    return
  }
  const summaries: Record<string, string> = {
    waiting_input: "此次请求已暂停，请选择下一步。",
    waiting_confirmation: result.interaction?.kind === "business_write"
      ? "请核对并确认本次业务操作。"
      : "请核对并确认采购申请。",
    waiting_approval: "采购申请已提交，等待业务审批。",
    cancelled: "任务已取消。",
  }
  const summary = summaries[result.status]
  const purchaseId = result.result?.purchase_request_id
  const receipt = result.status === "waiting_approval" && typeof purchaseId === "string" ? {
    source: "runtime", business: { page_name: "原辅料采购申请", page_path: "/purchasing/request/raw-auxiliary",
      record_id: purchaseId, status: result.result?.purchase_status },
  } : undefined
  if (!summary) throw new Error("此次请求未完成，请查看对话中的执行过程。")
  handlers.onDone?.({
    session_id: result.session_id,
    message: { role: "assistant", content: summary, ...(receipt && { metadata: receipt }) },
    pending_confirmations: [], tool_trace: [],
  })
}

export async function fetchAgentSessions(
  page = 1,
  pageSize = 20,
  filters: AgentHistoryFilters = {},
): Promise<AgentSessionPage> {
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  for (const [key, value] of Object.entries(filters)) {
    if (value) params.set(key, value)
  }
  const response = await fetch(
    `/api/v1/agent/sessions?${params}`,
    { credentials: "include", cache: "no-store" },
  )
  return readEnvelope<AgentSessionPage>(response)
}

export async function fetchAgentSession(
  sessionId: string,
): Promise<AgentSessionDetail> {
  const response = await fetch(`/api/v1/agent/sessions/${sessionId}`, {
    credentials: "include",
    cache: "no-store",
  })
  return readEnvelope<AgentSessionDetail>(response)
}

export async function archiveAgentSession(
  sessionId: string,
): Promise<AgentSessionItem> {
  const response = await fetch(`/api/v1/agent/sessions/${sessionId}/archive`, {
    method: "POST",
    credentials: "include",
  })
  return readEnvelope<AgentSessionItem>(response)
}

export async function fetchLivzonTasks(): Promise<LivzonTaskPage> {
  const response = await fetch("/api/v1/agent/automations?scope=mine&page=1&page_size=100", {
    credentials: "include",
  })
  return readEnvelope<LivzonTaskPage>(response)
}

export async function fetchPlatformLivzonTasks(page: number, pageSize: number): Promise<LivzonTaskPage> {
  const search = new URLSearchParams({ scope: 'platform', page: String(page), page_size: String(pageSize) })
  const response = await fetch(`/api/v1/agent/automations?${search}`, { credentials: 'include', cache: 'no-store' })
  return readEnvelope<LivzonTaskPage>(response)
}

export async function fetchLivzonTaskVersions(
  automationId: string,
): Promise<LivzonTaskVersion[]> {
  const response = await fetch(`/api/v1/agent/automations/${automationId}/versions`, {
    credentials: "include",
  })
  return readEnvelope<LivzonTaskVersion[]>(response)
}

export async function fetchLivzonTaskRuns(): Promise<LivzonTaskRunPage> {
  const response = await fetch("/api/v1/agent/automation-runs?scope=mine&page=1&page_size=100", {
    credentials: "include",
  })
  return readEnvelope<LivzonTaskRunPage>(response)
}

export async function fetchPlatformLivzonTaskRuns(page: number, pageSize: number): Promise<LivzonTaskRunPage> {
  const search = new URLSearchParams({ scope: 'platform', page: String(page), page_size: String(pageSize) })
  const response = await fetch(`/api/v1/agent/automation-runs?${search}`, { credentials: 'include', cache: 'no-store' })
  return readEnvelope<LivzonTaskRunPage>(response)
}

export async function fetchLivzonTaskRun(runId: string): Promise<LivzonTaskRunDetail> {
  const response = await fetch(`/api/v1/agent/automation-runs/${runId}`, {
    credentials: "include",
  })
  return readEnvelope<LivzonTaskRunDetail>(response)
}

export async function fetchAgentInteractions(): Promise<AgentInteractionPage> {
  const response = await fetch("/api/v1/agent/interaction-requests?page=1&page_size=100", {
    credentials: "include",
  })
  return readEnvelope<AgentInteractionPage>(response)
}

export async function submitAgentInteraction(
  artifact: AgentInteractionArtifact,
  values: Record<string, unknown>,
): Promise<AgentInteractionArtifact> {
  const response = await fetch(`/api/v1/agent/interaction-requests/${artifact.request_id}/submissions`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      request_version: artifact.version,
      idempotency_key: crypto.randomUUID(),
      values,
    }),
  })
  return readEnvelope<AgentInteractionArtifact>(response)
}
