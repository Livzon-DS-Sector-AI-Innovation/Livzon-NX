import { createAgentRun } from "@/actions/agent-runtime"
import { unwrapServerActionResult } from "@/lib/server-action-result"
import { getUserErrorMessage } from "@/lib/user-error"
import type { components, operations } from "@/types/generated/schema"

export type AgentRun = components["schemas"]["RunOut"]
export type AgentRunDetail = components["schemas"]["RunDetail"]
export type AgentRunDecision = components["schemas"]["DecisionIn"]
export type AgentRunInput = components["schemas"]["CreateRun"]
export type AgentRunOverview = components["schemas"]["RunOverview"]
export type AgentRunStatus = NonNullable<
  operations["list_runs_api_v1_agent_runs_get"]["parameters"]["query"]
>["status"]
type AgentRunPage = components["schemas"]["RunPage"]
export type AgentExperience = components["schemas"]["ExperienceOut"]

export const runStatus: Record<string, string> = {
  queued: "排队中", running: "执行中", recovering: "恢复中", waiting_input: "等待处理",
  waiting_confirmation: "待确认", waiting_approval: "待采购审批",
  completed: "已完成", failed: "失败", cancelled: "已取消",
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

async function fetchRunResource<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`/api/v1/agent/runs${path}`, { cache: "no-store", signal })
  if (!response.ok) throw new Error(getUserErrorMessage(undefined, undefined, response.status))
  return response.json()
}

export const agentRunPageSize = 20

export function listAgentRuns(status?: AgentRunStatus, page = 0, signal?: AbortSignal) {
  const params = new URLSearchParams({
    limit: String(agentRunPageSize),
    offset: String(page * agentRunPageSize),
  })
  if (status) params.set("status", status)
  return fetchRunResource<AgentRunPage>(`?${params}`, signal)
}

export function getAgentRunOverview(signal?: AbortSignal) {
  return fetchRunResource<AgentRunOverview>("/overview", signal)
}

export function getAgentRun(id: string, signal?: AbortSignal) {
  return fetchRunResource<AgentRunDetail>(`/${encodeURIComponent(id)}`, signal)
}

export async function listAgentExperiences(page: number, signal?: AbortSignal) {
  const query = new URLSearchParams({ limit: "20", offset: String(page * 20) })
  const response = await fetch(`/api/v1/agent/experiences?${query}`, {
    cache: "no-store", signal,
  })
  if (!response.ok) throw new Error(getUserErrorMessage(undefined, undefined, response.status))
  const result: components["schemas"]["ExperiencePage"] = await response.json()
  return result
}

export async function enqueueAgentRun(input: AgentRunInput, key = crypto.randomUUID()) {
  return unwrapServerActionResult(await createAgentRun(input, key))
}

export async function followAgentRun(
  run: AgentRun,
  callbacks: { onFrame: (event: string, data: Record<string, unknown>) => void; onPing?: () => void },
  signal?: AbortSignal,
): Promise<AgentRunDetail> {
  let cursor = 0
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const stream = await fetch(`/api/v1/agent/runs/${encodeURIComponent(run.id)}/events`, {
      headers: { "Last-Event-ID": String(cursor), Accept: "text/event-stream" }, signal,
    })
    if (!stream.ok || !stream.body) throw new Error(getUserErrorMessage(undefined, undefined, stream.status))
    const reader = stream.body.pipeThrough(new TextDecoderStream()).getReader()
    let buffer = ""
    try {
      while (!signal?.aborted) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += value
        const frames = buffer.split(/\r?\n\r?\n/)
        buffer = frames.pop() ?? ""
        for (const frame of frames) {
          if (frame.startsWith(":")) {
            callbacks.onPing?.()
            continue
          }
          const lines = frame.split(/\r?\n/)
          const kind = lines.find((line) => line.startsWith("event: "))?.slice(7)
          const raw = lines.find((line) => line.startsWith("data: "))?.slice(6)
          const id = Number(lines.find((line) => line.startsWith("id: "))?.slice(4))
          if (!kind || !raw || !Number.isSafeInteger(id)) throw new Error("任务事件格式无效")
          const event: unknown = JSON.parse(raw)
          if (kind === "snapshot") {
            if (!isRecord(event) || event.id !== run.id) throw new Error("任务快照标识不匹配")
            cursor = id
            continue
          }
          if (!isRecord(event) || event.run_id !== run.id || event.sequence !== id
            || event.type !== kind || id <= cursor || !isRecord(event.data)) throw new Error("任务事件顺序无效")
          cursor = id
          callbacks.onFrame(kind, event.data)
        }
      }
    } catch (error) {
      if (!(error instanceof TypeError) || signal?.aborted) throw error
    } finally {
      await reader.cancel().catch(() => undefined)
      reader.releaseLock()
    }
    const latest = await getAgentRun(run.id, signal)
    if (!["running", "recovering", "queued"].includes(latest.status)) return latest
  }
  throw new Error("连接已中断，任务仍在后台运行，可在任务列表查看。")
}
