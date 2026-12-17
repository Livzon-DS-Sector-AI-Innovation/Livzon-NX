import { createAgentRun } from "@/actions/agent-runtime"
import { unwrapServerActionResult } from "@/lib/server-action-result"
import { getUserErrorMessage } from "@/lib/user-error"
import type { components } from "@/types/generated/schema"

export type AgentRun = components["schemas"]["RunOut"]
export type AgentRunDetail = components["schemas"]["RunDetail"]
export type AgentSteeringStatus = NonNullable<AgentRunDetail["steering_status"]>
export type AgentRunDecision = components["schemas"]["DecisionIn"]
export type AgentRunInput = components["schemas"]["CreateRun"]
export type PersonalMemory = components["schemas"]["PersonalMemoryOut"]
export type ConversationReference = components["schemas"]["ConversationReference"]

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

class TransientRunError extends Error {}

async function readTransport<T>(request: Promise<T>): Promise<T> {
  try {
    return await request
  } catch (error) {
    if (error instanceof TypeError) throw new TransientRunError("连接已中断")
    throw error
  }
}

function checkResponse(response: Response) {
  if (response.ok) return
  const message = getUserErrorMessage(undefined, undefined, response.status)
  if ([408, 502, 503, 504].includes(response.status)) throw new TransientRunError(message)
  throw new Error(message)
}

function waitToReconnect(delay: number, signal?: AbortSignal) {
  signal?.throwIfAborted()
  return new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", abort)
      resolve()
    }, delay)
    function abort() {
      clearTimeout(timer)
      reject(signal?.reason)
    }
    signal?.addEventListener("abort", abort, { once: true })
  })
}

export async function fetchPersonalMemory(signal?: AbortSignal): Promise<PersonalMemory> {
  const response = await fetch("/api/v1/agent/memory/personal", { cache: "no-store", signal })
  checkResponse(response)
  return response.json()
}

export async function fetchConversationReferences(sessionId: string, signal?: AbortSignal): Promise<ConversationReference[]> {
  const response = await fetch(`/api/v1/agent/memory/references/${encodeURIComponent(sessionId)}`, { cache: "no-store", signal })
  checkResponse(response)
  return response.json()
}

export async function getAgentRun(id: string, signal?: AbortSignal): Promise<AgentRunDetail> {
  const response = await readTransport(fetch(`/api/v1/agent/runs/${encodeURIComponent(id)}`, { cache: "no-store", signal }))
  checkResponse(response)
  return readTransport(response.json())
}

export async function enqueueAgentRun(input: AgentRunInput, key = crypto.randomUUID()) {
  return unwrapServerActionResult(await createAgentRun(input, key))
}

export async function followAgentRun(
  run: Pick<AgentRun, "id">,
  callbacks: {
    onFrame: (event: string, data: Record<string, unknown>) => void
    onPing?: () => void
    onProgressSnapshot?: (steps: NonNullable<AgentRunDetail["progress"]>) => void
    onSteeringStatus?: (status: AgentSteeringStatus) => void
  },
  signal?: AbortSignal,
): Promise<AgentRunDetail> {
  let cursor = 0
  async function readEvents() {
    const stream = await readTransport(fetch(`/api/v1/agent/runs/${encodeURIComponent(run.id)}/events`, {
      headers: { "Last-Event-ID": String(cursor), Accept: "text/event-stream" }, signal,
    }))
    checkResponse(stream)
    if (!stream.body) throw new TransientRunError()
    const reader = stream.body.pipeThrough(new TextDecoderStream()).getReader()
    let buffer = ""
    try {
      while (!signal?.aborted) {
        const { value, done } = await readTransport(reader.read())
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
      if (!(error instanceof TransientRunError) || signal?.aborted) throw error
    } finally {
      await reader.cancel().catch(() => undefined)
      reader.releaseLock()
    }
  }
  for (let attempt = 0; attempt < 4; attempt += 1) {
    if (attempt) await waitToReconnect(200 * 2 ** (attempt - 1), signal)
    signal?.throwIfAborted()
    let latest: AgentRunDetail
    try {
      await readEvents()
      signal?.throwIfAborted()
      latest = await getAgentRun(run.id, signal)
    } catch (error) {
      signal?.throwIfAborted()
      if (error instanceof TransientRunError) continue
      throw error
    }
    if (latest.progress?.length) callbacks.onProgressSnapshot?.(latest.progress)
    if (latest.steering_status) callbacks.onSteeringStatus?.(latest.steering_status)
    if (!["running", "recovering", "queued"].includes(latest.status)) return latest
  }
  throw new Error("连接已中断，请重新连接查看任务进展。")
}
