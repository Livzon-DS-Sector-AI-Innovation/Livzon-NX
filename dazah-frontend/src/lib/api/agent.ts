"use client"

import { enqueueAgentRun, followAgentRun, isRecord } from "./agentRuntime"
import type { components } from "@/types/generated/schema"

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
export type AgentSessionPage = components["schemas"]["AgentSessionPage"]
export type AgentSessionDetail = components["schemas"]["AgentSessionDetail"]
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

export interface AgentConfirmationExecuteData {
  confirmation: AgentConfirmation
  result: {
    ok: boolean
    operation: string
    data?: unknown
    meta?: Record<string, unknown>
  }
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
  message: string
  context?: Record<string, unknown>
  attachments?: AgentAttachmentInput[]
}): Promise<AgentChatData> {
  let reply: AgentChatData | undefined
  await streamAgentMessage(input, { onDone: (data) => { reply = data } })
  if (!reply) throw new Error("任务没有返回回复")
  return reply
}

export async function streamAgentMessage(
  input: {
    session_id?: string | null
    message: string
    context?: Record<string, unknown>
    attachments?: AgentAttachmentInput[]
  },
  handlers: {
    onStart?: (data: { session_id?: string; run_id?: string }) => void
    onDelta?: (text: string) => void
    onReset?: () => void
    onProgress?: (event: {
      type: "thinking" | "capability_search" | "tool_call" | "tool_result" | "confirmation" | "delivery"
      data: Record<string, unknown>
    }) => void
    onDone?: (data: AgentChatData) => void
    onPing?: () => void
  },
  options: {
    signal?: AbortSignal
  } = {},
): Promise<void> {
  const run = await enqueueAgentRun(input)
  handlers.onStart?.({ session_id: run.session_id, run_id: run.id })
  options.signal?.throwIfAborted()
  let displayedText = ""
  const result = await followAgentRun(run, {
    onPing: handlers.onPing,
    onFrame: (type, data) => {
      // A new claim or a provider retry can replay generation from the checkpoint.
      if ((type === "thinking" || type === "recovering") && displayedText) {
        displayedText = ""
        handlers.onReset?.()
      }
      if (type === "text_delta" && typeof data.text === "string") {
        displayedText += data.text
        handlers.onDelta?.(data.text)
      }
      if (type === "thinking" || type === "tool_call" || type === "tool_result") {
        handlers.onProgress?.({ type, data })
      }
    },
  }, options.signal)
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
    waiting_input: "任务已暂停，请在任务列表选择下一步。",
    waiting_confirmation: result.interaction?.kind === "business_write"
      ? "业务操作需要确认，请在任务列表核对操作及参数。"
      : "采购申请需要确认，请在任务列表核对。",
    waiting_approval: "采购申请已提交，等待业务审批。",
    cancelled: "任务已取消。",
  }
  const summary = summaries[result.status]
  if (!summary) throw new Error("任务未完成，请在任务列表查看状态。")
  handlers.onDone?.({
    session_id: result.session_id,
    message: { role: "assistant", content: summary },
    pending_confirmations: [], tool_trace: [],
  })
}

export async function executeAgentConfirmation(
  confirmationId: string,
): Promise<AgentConfirmationExecuteData> {
  const response = await fetch(`/api/v1/agent/confirmations/${confirmationId}/execute`, {
    method: "POST",
    credentials: "include",
  })
  return readEnvelope<AgentConfirmationExecuteData>(response)
}

export async function cancelAgentConfirmation(
  confirmationId: string,
): Promise<AgentConfirmation> {
  const response = await fetch(`/api/v1/agent/confirmations/${confirmationId}/cancel`, {
    method: "POST",
    credentials: "include",
  })
  return readEnvelope<AgentConfirmation>(response)
}

export async function fetchAgentSessions(
  page = 1,
  pageSize = 20,
): Promise<AgentSessionPage> {
  const response = await fetch(
    `/api/v1/agent/sessions?page=${page}&page_size=${pageSize}`,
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
