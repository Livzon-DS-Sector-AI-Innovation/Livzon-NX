'use server'

import { z } from 'zod'
import { getAuthHeaders } from '@/lib/auth'
import { serverApiUrl } from '@/lib/server-api'
import { requireActionResponse, serverActionResult } from '@/lib/server-action-result'
import { UserFacingError } from '@/lib/user-error'
import { base, configIssue, pageKey, type DirectoryImport, type Flow, type FlowUpdate } from './reportingConfig'

const people = z.array(z.uuid()).max(50)
const name = z.string().trim().min(1).max(80)
const point = z.string().regex(/^0[1-6]\.\d{2}$/)
const appId = z.string().regex(/^cli_[A-Za-z0-9_-]{1,96}$/)
const setting = z.strictObject({ title: name, message: z.string().trim().max(400), copy_to: people })
const schema = z.strictObject({
  version: z.int().nonnegative(), mode: z.enum(['停用', '测试', '正式']),
  notify_on_rejection: z.boolean().default(false),
  rejection_message: z.string().trim().max(400).default(''),
  apps: z.array(z.strictObject({ name, app_id: appId })).max(1).optional(),
  testers: people, alerts: people, exceptions: people, general: people, major: people,
  workshops: z.array(z.strictObject({ name, checkers: people, leaders: people })).max(100),
  settings: z.record(point, setting),
  additions: z.array(setting.extend({ id: z.uuid(), after: point, when: z.enum(['全部', '一般', '重大']) })).max(150),
})

export async function saveFlow(flow: Flow, secrets: Record<string, string> = {}) {
  return serverActionResult('saveHazardReportingFlow', async () => {
    const input = schema.safeParse(flow)
    if (!input.success) throw new UserFacingError('请核对流程节点和人员配置')
    const credentials = z.record(appId, z.string().trim().min(1).max(512)).safeParse(secrets)
    if (!credentials.success || Object.keys(credentials.data).some(id => id !== input.data.apps?.[0]?.app_id)) {
      throw new UserFacingError('请核对隐患台账自建应用凭证')
    }
    const issue = configIssue(input.data)
    if (issue) throw new UserFacingError(issue)
    const [secret] = Object.values(credentials.data)
    const body: FlowUpdate = secret ? { ...input.data, app_secret: secret } : input.data
    const response = await fetch(serverApiUrl(base + '/config'), {
      method: 'PUT', headers: { ...await getAuthHeaders(), 'X-Dazah-Page-Key': pageKey },
      body: JSON.stringify(body), cache: 'no-store',
    })
    await requireActionResponse(response)
    const result = schema.safeParse((await response.json()).data)
    if (!result.success) throw new UserFacingError('请刷新核对已保存的版本')
    return result.data
  })
}

export async function syncReportingPeople(input: DirectoryImport) {
  return serverActionResult('syncReportingPeople', async () => {
    const check = z.strictObject({ revision: z.string().regex(/^[a-f0-9]{64}$/) }).safeParse(input)
    if (!check.success) throw new UserFacingError('请先刷新人员名单')
    const response = await fetch(serverApiUrl(base + '/directory/sync'), {
      method: 'POST', headers: { ...await getAuthHeaders(), 'Content-Type': 'application/json', 'X-Dazah-Page-Key': pageKey },
      body: JSON.stringify(check.data), cache: 'no-store',
    })
    if (response.status === 409) throw new UserFacingError('人员名单有变化，请刷新后重新核对')
    await requireActionResponse(response)
    const body = z.object({ data: z.object({ people: z.array(z.object({ id: z.uuid() })) }) }).safeParse(await response.json())
    if (!body.success) throw new UserFacingError('请刷新核对人员同步结果')
    return body.data.data.people.length
  })
}

export async function retryRecord(id: string) {
  return serverActionResult('retryHazardReporting', async () => {
    if (!z.uuid().safeParse(id).success) throw new UserFacingError('上报编号无效')
    const response = await fetch(serverApiUrl(base + '/records/' + id + '/retry'), {
      method: 'POST', headers: { ...await getAuthHeaders(), 'X-Dazah-Page-Key': pageKey }, cache: 'no-store',
    })
    await requireActionResponse(response)
    return true
  })
}
