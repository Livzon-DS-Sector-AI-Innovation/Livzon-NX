"use server"

import { getAuthHeaders } from "@/lib/auth"
import { getServerApiBaseUrl } from "@/lib/server-api"
import { requireActionResponse, serverActionResult } from "@/lib/server-action-result"
import { UserFacingError } from "@/lib/user-error"
import type { components } from "@/types/generated/schema"

type CreateRun = components["schemas"]["CreateRun"]
type RunOut = components["schemas"]["RunOut"]
type Decision = components["schemas"]["DecisionIn"]
type Revision = components["schemas"]["ConfirmationRevision"]
type Steering = components["schemas"]["SteeringIn"]
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i

async function requestRun<T extends RunOut = RunOut>(path: string, key: string, input?: object): Promise<T> {
  if (!uuid.test(key)) throw new UserFacingError("无效的任务请求标识")
  const headers = await getAuthHeaders()
  if (!headers.Authorization && !headers.Cookie) throw new UserFacingError("请登录后操作")
  const response = await fetch(`${getServerApiBaseUrl()}/api/v1/agent/runs${path}`, {
    method: "POST",
    headers: { ...headers, "Idempotency-Key": key },
    body: input ? JSON.stringify(input) : undefined,
    cache: "no-store",
  })
  await requireActionResponse(response, {
    409: {
      AGENT_CLAIM_LIMIT: "任务领取次数已达上限，请取消任务或查看执行记录。",
      AGENT_STEERING_KEY: "请求标识已使用，请刷新任务状态后再提交。",
      AGENT_STEERING_UNAVAILABLE: "当前任务已无法接收补充指令。",
      AGENT_STEERING_VERSION: "任务状态已变化，请刷新状态后再提交。",
      AGENT_STEERING_PENDING: "上一条补充指令仍在等待处理。",
    },
    429: { AGENT_OPEN_RUN_LIMIT: "活跃任务已达上限，请先处理或取消已有任务。" },
  })
  return response.json()
}

export async function searchMemory(input: components["schemas"]["MemorySearchIn"]) {
  return serverActionResult("agent.searchMemory", async () => {
    const query = typeof input?.query === "string" ? input.query.trim() : ""
    if (Array.from(query).length < 2 || Array.from(query).length > 100) {
      throw new UserFacingError("请输入 2 至 100 个字的搜索内容")
    }
    const headers = await getAuthHeaders()
    if (!headers.Authorization && !headers.Cookie) throw new UserFacingError("请登录后操作")
    const response = await fetch(`${getServerApiBaseUrl()}/api/v1/agent/memory/search`, {
      method: "POST", headers: { ...headers, "Content-Type": "application/json" },
      cache: "no-store", body: JSON.stringify({ query }),
    })
    if (response.status === 422) throw new UserFacingError("请使用不含敏感信息的主题或关键词")
    await requireActionResponse(response)
    const data: components["schemas"]["MemorySearchOut"] = await response.json()
    if (!Array.isArray(data?.items) || data.items.some(item =>
      !uuid.test(item.session_id) || !uuid.test(item.message_id) || !Array.isArray(item.matches))) {
      throw new UserFacingError("无法读取检索结果，请稍后重试")
    }
    return data
  })
}

export async function updatePersonalMemory(input: components["schemas"]["PersonalMemoryChange"]) {
  return serverActionResult("agent.memory", async () => {
    if (!input || !Number.isSafeInteger(input.version) || input.version < 1 ||
      !["auto", "explicit_only", "paused", "add", "edit", "forget", "clear"].includes(input.action) ||
      (input.item_id != null && !uuid.test(input.item_id)) ||
      (input.text != null && (typeof input.text !== "string" || Array.from(input.text).length > 120))) {
      throw new UserFacingError("请检查记忆内容")
    }
    const headers = await getAuthHeaders()
    if (!headers.Authorization && !headers.Cookie) throw new UserFacingError("请登录后操作")
    const response = await fetch(`${getServerApiBaseUrl()}/api/v1/agent/memory/personal`, {
      method: "POST", headers: { ...headers, "Content-Type": "application/json" },
      cache: "no-store", body: JSON.stringify(input),
    })
    if (response.status === 409) throw new UserFacingError("记忆已变更、重复或达到上限，请刷新后核对。")
    if (response.status === 422) throw new UserFacingError("请仅填写非敏感的回答偏好或关注主题，请勿填写凭据或操作指令。")
    if (response.status === 503) throw new UserFacingError("记忆加密服务暂不可用，请稍后重试。")
    await requireActionResponse(response)
    const data: components["schemas"]["PersonalMemoryOut"] = await response.json()
    if (!Array.isArray(data?.items) || data.version <= input.version) throw new UserFacingError("请重新打开个人记忆核对结果")
    return data
  })
}

export async function organizeAgentSessions(input: components["schemas"]["AgentHistoryUpdate"]) {
  return serverActionResult("agent.organizeSessions", async () => {
    const { action, session_ids: ids } = input
    const name = typeof input.name === "string" ? input.name.trim() : ""
    if (!Array.isArray(ids) || !ids.length || ids.length > 50 ||
      ids.some(id => typeof id !== "string" || !uuid.test(id)) || new Set(ids).size !== ids.length ||
      !["pin", "unpin", "rename", "reset_title", "archive", "restore", "delete"].includes(action) ||
      (["rename", "reset_title"].includes(action) && ids.length !== 1) ||
      (action === "rename" ? !name || Array.from(name).length > 60 : input.name != null)) {
      throw new UserFacingError("请检查会话选择和名称")
    }
    const headers = await getAuthHeaders()
    if (!headers.Authorization && !headers.Cookie) throw new UserFacingError("请登录后操作")
    const response = await fetch(`${getServerApiBaseUrl()}/api/v1/agent/sessions/organize`, {
      method: "POST", headers: { ...headers, "Content-Type": "application/json" }, cache: "no-store",
      body: JSON.stringify({ action, session_ids: ids, ...(name && { name }) }),
    })
    if (action === "delete" && response.status === 409) {
      throw new UserFacingError("未删除任何会话。请确认所选会话仍在归档中，并先处理未结束的任务或待确认事项。")
    }
    if (action === "delete" && response.status === 404) {
      throw new UserFacingError("部分会话已不可用，请重新加载历史会话后再试。")
    }
    await requireActionResponse(response)
    const data: components["schemas"]["AgentHistoryResult"] | undefined = (await response.json())?.data
    if (data?.updated !== ids.length) throw new UserFacingError("请刷新历史会话，核对整理结果")
    return data.updated
  })
}

export async function summarizeAgentTitle(sessionId: string) {
  return serverActionResult("agent.summarizeTitle", async () => {
    if (!uuid.test(sessionId)) throw new UserFacingError("会话标识无效")
    const headers = await getAuthHeaders()
    if (!headers.Authorization && !headers.Cookie) throw new UserFacingError("请登录后操作")
    const response = await fetch(`${getServerApiBaseUrl()}/api/v1/agent/sessions/${sessionId}/summarize-title`, {
      method: "POST", headers, cache: "no-store",
    })
    await requireActionResponse(response)
    const data: components["schemas"]["AgentSessionTitle"] | undefined = (await response.json())?.data
    if (typeof data?.title !== "string" || !data.title.trim() || data.title.length > 18) {
      throw new UserFacingError("未能生成标题，已保留原标题")
    }
    return data.title
  }, "未能生成标题，已保留原标题")
}

export async function steerAgentRun(runId: string, input: Steering, key: string) {
  return serverActionResult("agent.steerRun", () => {
    if (!uuid.test(runId) || !input || typeof input.text !== "string"
      || !input.text.trim() || Array.from(input.text.trim()).length > 1000
      || !Number.isSafeInteger(input.expected_version) || input.expected_version < 0) {
      throw new UserFacingError("请输入有效的补充指令。")
    }
    return requestRun(`/${runId}/steering`, key, {
      expected_version: input.expected_version, text: input.text.trim(),
    })
  })
}

export async function createAgentRun(input: CreateRun, key: string) {
  return serverActionResult("agent.createRun", async () => {
    if (!input || typeof input.message !== "string" || !input.message.trim() || Array.from(input.message).length > 8000
      || (input.session_id && !uuid.test(input.session_id))
      || (input.attachments && (!Array.isArray(input.attachments) || input.attachments.length > 5))) {
      throw new UserFacingError("请核对任务内容和附件")
    }
    return requestRun("", key, input)
  })
}

export async function reviseAgentRun(runId: string, interactionId: string, input: Revision, key: string) {
  return serverActionResult("agent.reviseRun", async () => {
    if (!uuid.test(runId) || !uuid.test(interactionId) || !Number.isSafeInteger(input?.revision)
      || input.revision < 1 || typeof input.payload_hash !== "string" || !/^[a-f0-9]{64}$/.test(input.payload_hash)
      || !input.changes || typeof input.changes !== "object" || Array.isArray(input.changes)) {
      throw new UserFacingError("请刷新任务后重新核对参数。")
    }
    const entries = Object.entries(input.changes)
    if (!entries.length || entries.length > 50 || entries.some(([name, value]) =>
      name.length > 80 || !/^[a-z][a-z_]*(?:\.\d+\.[a-z][a-z_]*)?$/.test(name)
      || typeof value !== "string" || Array.from(value).length > 3000)) {
      throw new UserFacingError("请核对修改的参数。")
    }
    const updated = await requestRun<components["schemas"]["RunDetail"]>(
      `/${runId}/interactions/${interactionId}/revisions`, key,
      { revision: input.revision, payload_hash: input.payload_hash, changes: Object.fromEntries(entries) },
    )
    if (updated.id !== runId || updated.status !== "waiting_confirmation" || !updated.interaction
      || updated.interaction.id === interactionId || !uuid.test(updated.interaction.id)
      || updated.interaction.revision !== input.revision + 1
      || typeof updated.interaction.payload?.payload_hash !== "string"
      || !/^[a-f0-9]{64}$/.test(updated.interaction.payload.payload_hash)) {
      throw new UserFacingError("无法核对新版确认内容，请刷新任务状态。")
    }
    return updated
  }, "暂时无法核对修改结果，请刷新任务状态。")
}

export async function decideAgentRun(runId: string, interactionId: string, input: Decision, key: string) {
  return serverActionResult("agent.decideRun", async () => {
    if (!uuid.test(runId) || !uuid.test(interactionId) || !Number.isSafeInteger(input.revision)
      || input.revision < 1 || !["confirm", "retry", "recheck", "cancel"].includes(input.choice)) {
      throw new UserFacingError("无效的任务操作")
    }
    return requestRun(`/${runId}/interactions/${interactionId}/decisions`, key, input)
  })
}

export async function cancelAgentRun(runId: string, key: string) {
  return serverActionResult("agent.cancelRun", async () => {
    if (!uuid.test(runId)) throw new UserFacingError("无效的任务标识")
    return requestRun(`/${runId}/cancel`, key)
  })
}
