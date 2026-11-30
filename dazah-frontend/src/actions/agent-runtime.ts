"use server"

import { getAuthHeaders } from "@/lib/auth"
import { getServerApiBaseUrl } from "@/lib/server-api"
import { requireActionResponse, serverActionResult } from "@/lib/server-action-result"
import { UserFacingError } from "@/lib/user-error"
import type { components } from "@/types/generated/schema"

type CreateRun = components["schemas"]["CreateRun"]
type RunOut = components["schemas"]["RunOut"]
type Decision = components["schemas"]["DecisionIn"]
type Experience = components["schemas"]["ExperienceOut"]
type ExperienceDecision = components["schemas"]["ExperienceDecision"]
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i

async function requestRun(path: string, key: string, input?: object): Promise<RunOut> {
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
    409: { AGENT_CLAIM_LIMIT: "任务领取次数已达上限，请取消任务或查看执行记录。" },
    429: { AGENT_OPEN_RUN_LIMIT: "活跃任务已达上限，请先处理或取消已有任务。" },
  })
  return response.json()
}

export async function createAgentRun(input: CreateRun, key: string) {
  return serverActionResult("agent.createRun", async () => {
    if (!input || typeof input.message !== "string" || !input.message.trim() || input.message.length > 8000
      || (input.session_id && !uuid.test(input.session_id))
      || (input.attachments && (!Array.isArray(input.attachments) || input.attachments.length > 5))) {
      throw new UserFacingError("请核对任务内容和附件")
    }
    return requestRun("", key, input)
  })
}

export async function decideAgentRun(runId: string, interactionId: string, input: Decision, key: string) {
  return serverActionResult("agent.decideRun", async () => {
    if (!uuid.test(runId) || !uuid.test(interactionId) || !Number.isSafeInteger(input.revision)
      || input.revision < 1 || !["confirm", "retry", "cancel"].includes(input.choice)) {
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

async function requestExperience(path: string, input: object): Promise<Experience> {
  const headers = await getAuthHeaders()
  if (!headers.Authorization && !headers.Cookie) throw new UserFacingError("请登录后操作")
  const response = await fetch(`${getServerApiBaseUrl()}/api/v1/agent/experiences${path}`, {
    method: "POST", headers, body: JSON.stringify(input), cache: "no-store",
  })
  await requireActionResponse(response, {
    409: {
      AGENT_EXPERIENCE_NOT_ELIGIBLE: "此任务没有可提取的已核验查询步骤，或来源授权已变化。",
      AGENT_EXPERIENCE_REVISION: "经验状态已变化，请刷新后重试。",
    },
  })
  return response.json()
}

export async function proposeAgentExperience(sourceRunId: string) {
  return serverActionResult("agent.proposeExperience", async () => {
    if (!uuid.test(sourceRunId)) throw new UserFacingError("无效的来源任务标识")
    return requestExperience("", { source_run_id: sourceRunId })
  })
}

export async function decideAgentExperience(sourceRunId: string, input: ExperienceDecision) {
  return serverActionResult("agent.decideExperience", async () => {
    if (!uuid.test(sourceRunId) || !input || !Number.isSafeInteger(input.revision)
      || input.revision < 1 || !["approve", "withdraw"].includes(input.choice)) {
      throw new UserFacingError("无效的经验审核操作")
    }
    return requestExperience(`/${sourceRunId}/decision`, input)
  })
}
