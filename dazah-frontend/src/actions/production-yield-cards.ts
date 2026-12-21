'use server'

import { getAuthHeaders } from '@/lib/auth'
import { getServerApiBaseUrl } from '@/lib/server-api'
import { requireActionResponse, serverActionResult } from '@/lib/server-action-result'
import { UserFacingError } from '@/lib/user-error'
import type { components } from '@/types/generated/schema'

type Command = components['schemas']['YieldCommand']

async function request(product: string, path: string, body?: Command) {
  if (!['FA', 'MC', 'DR', 'LV', 'MV', 'TY'].includes(product)) throw new UserFacingError('不支持此产品')
  const headers = await getAuthHeaders()
  if (!headers.Authorization) throw new UserFacingError('请先登录')
  headers['X-Dazah-Page-Key'] = 'production:plan:scheduling'
  const response = await fetch(getServerApiBaseUrl() + '/api/v1/production/feishu/schedule/yield-group/' + product + path, {
    headers, cache: 'no-store', method: body ? 'POST' : 'GET',
    body: body ? JSON.stringify(body) : undefined,
  })
  if (response.status === 409) throw new UserFacingError('群配置、排产或卡片已更新，请刷新后核对')
  if (response.status === 403) throw new UserFacingError('当前账号或环境不允许此操作')
  await requireActionResponse(response)
  return response
}

export async function getYieldRecords(product: string, batch = '') {
  return serverActionResult('getYieldRecords', async () => {
    if (typeof batch !== 'string' || batch.length > 64) throw new UserFacingError('请核对批号')
    const response = await request(product, '/records?batch=' + encodeURIComponent(batch))
    const { data }: components['schemas']['ApiResponseEnvelope_YieldRecords_'] = await response.json()
    if (!data || !Array.isArray(data.rows) || !Array.isArray(data.events)) throw new Error('Invalid records')
    return data
  }, '填报记录加载失败')
}

export async function runYieldCommand(product: string, input: Command) {
  return serverActionResult('runYieldCommand', async () => {
    const { action, batch, revision, request_id, reason, planned_at, expected_key } = input
    if (!['trial', 'check', 'cancel', 'resend', 'remind'].includes(action) || !revision || !request_id
        || typeof reason !== 'string' || reason.length > 200 || (action === 'cancel' && !reason.trim())
        || (!['trial', 'check'].includes(action) && (!batch || !planned_at))) throw new UserFacingError('请核对批次及操作信息')
    const response = await request(product, '/command', {
      action, batch, revision, request_id, reason, planned_at, expected_key,
    })
    const { data }: components['schemas']['ApiResponseEnvelope_YieldResult_'] = await response.json()
    if (!data || typeof data.message !== 'string' || typeof data.ok !== 'boolean') throw new Error('Invalid result')
    if (!data.ok) throw new UserFacingError(data.message)
    return data.message
  }, '操作结果未确认，请刷新记录并核对群消息')
}
