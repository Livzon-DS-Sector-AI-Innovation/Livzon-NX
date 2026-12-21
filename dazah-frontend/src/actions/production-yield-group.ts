'use server'

import { getAuthHeaders } from '@/lib/auth'
import { getServerApiBaseUrl } from '@/lib/server-api'
import { requireActionResponse, serverActionResult } from '@/lib/server-action-result'
import { UserFacingError } from '@/lib/user-error'
import type { components } from '@/types/generated/schema'

type Config = components['schemas']['YieldGroupUpdate']
type View = components['schemas']['YieldGroupView']

function validTime(value: unknown): value is string {
  return typeof value === 'string' && /^([01]\d|2[0-3]):[0-5]\d$/.test(value)
}

async function requestGroup(product: string, body?: Config): Promise<View> {
  if (!['FA', 'MC', 'DR', 'LV', 'MV', 'TY'].includes(product)) throw new UserFacingError('不支持此产品')
  const headers = await getAuthHeaders()
  if (!headers.Authorization) throw new UserFacingError('请先登录')
  headers['X-Dazah-Page-Key'] = 'production:plan:scheduling'
  const response = await fetch(getServerApiBaseUrl() + '/api/v1/production/feishu/schedule/yield-group/' + product, {
    headers, cache: 'no-store', method: body ? 'PUT' : 'GET',
    body: body ? JSON.stringify(body) : undefined,
  })
  if (response.status === 409) throw new UserFacingError('配置已变更，请重新打开核对')
  await requireActionResponse(response, {
    403: { yield_test_only: '本机仅允许绑定指定的测试应用和测试群' },
    422: { yield_app_invalid: '飞书应用校验失败，请核对 App ID 和 App Secret' },
  })
  const { data }: components['schemas']['ApiResponseEnvelope_YieldGroupView_'] = await response.json()
  if (!data || typeof data.chat_id !== 'string' || typeof data.app_ready !== 'boolean' || typeof data.app_id !== 'string'
    || (data.default_time !== null && !validTime(data.default_time))
    || (data.push_time != null && !validTime(data.push_time))
    || (data.updated_by_name != null && typeof data.updated_by_name !== 'string')
    || (data.updated_at != null && (typeof data.updated_at !== 'string' || !Number.isFinite(Date.parse(data.updated_at))))
    || (data.revision !== null && typeof data.revision !== 'string')) throw new Error('Invalid configuration')
  const { app_id, app_ready, chat_id, default_time, push_time, revision, updated_by_name, updated_at } = data
  const { active_batches, default_batches, active_count, allowed, auto_send, connected, development } = data
  return { app_id, app_ready, chat_id, default_time, push_time, revision, updated_by_name, updated_at,
    active_batches, default_batches, active_count, allowed, auto_send, connected, development }
}

export async function getYieldGroup(product: string) {
  return serverActionResult('getYieldGroup', () => requestGroup(product), '产量填报群加载失败')
}

export async function saveYieldGroup(product: string, input: Config) {
  return serverActionResult('saveYieldGroup', async () => {
    if (typeof input?.chat_id !== 'string' || !/^(oc_[a-zA-Z0-9]{1,125})?$/.test(input.chat_id.trim())) {
      throw new UserFacingError('请输入以 oc_ 开头的飞书群 ID')
    }
    const chatId = input.chat_id.trim()
    const appId = typeof input.app_id === 'string' ? input.app_id.trim() : ''
    const secret = typeof input.app_secret === 'string' ? input.app_secret.trim() : ''
    if (((chatId || secret) && !appId) || (appId && !/^cli_[a-zA-Z0-9]{1,124}$/.test(appId))) {
      throw new UserFacingError('请输入以 cli_ 开头的产量填报应用 App ID')
    }
    if (secret.length > 256) throw new UserFacingError('请核对 App Secret')
    const time = input.default_time
    if ((product === 'DR' && chatId && !time) || (time !== null && !validTime(time))) {
      throw new UserFacingError('请设置有效的默认放罐时刻')
    }
    if (input.push_time != null && !validTime(input.push_time)) {
      throw new UserFacingError('请设置有效的填报卡推送时间')
    }
    if (input.revision !== null && (typeof input.revision !== 'string'
        || !/^[a-f\d-]{36}$/i.test(input.revision))) throw new UserFacingError('请重新打开设置')
    return requestGroup(product, {
      chat_id: chatId, default_time: time, push_time: input.push_time, revision: input.revision,
      ...(typeof input.auto_send === 'boolean' && { auto_send: input.auto_send }),
      app_id: appId, ...(secret && { app_secret: secret }),
    })
  })
}
