'use server'

import { getAuthHeaders } from '@/lib/auth'
import { getServerApiBaseUrl } from '@/lib/server-api'
import { syncPages } from '@/lib/menu-config'
import type { components } from '@/types/generated/schema'

type Change = components['schemas']['SyncChange']

export async function updateSource(page: string, code: string, action: 'run' | Change) {
  const equipment = Object.hasOwn(syncPages.equipment, page)
  if ((!equipment && !Object.hasOwn(syncPages.production, page)) || !/^[a-zA-Z0-9-]{1,32}$/.test(code)) {
    return { ok: false, message: '无效的数据源' }
  }
  const run = action === 'run'
  const group = page === 'equipment:inspection' ? 'inspection/feishu' : 'repair'
  const path = equipment
    ? `equipment/${group}/${run ? 'sync?workshop=' + code : 'sync-policy/' + code}`
    : `production/feishu/${page === 'production:plan:scheduling' ? 'schedule' : 'sync-overview'}/${code}/${run ? 'run' : 'policy'}`
  try {
    const response = await fetch(`${getServerApiBaseUrl()}/api/v1/${path}`, {
      method: run ? 'POST' : 'PUT',
      headers: { ...await getAuthHeaders(), 'X-Dazah-Page-Key': page, 'Content-Type': 'application/json' },
      body: run ? undefined : JSON.stringify(action),
    })
    const result = await response.json()
    if (!response.ok || result.code !== 200) {
      const message = response.status === 403 ? '没有该数据源的操作权限'
        : response.status === 409 ? '请检查数据源是否已启用、已完成首次同步或正在执行'
          : run ? '同步未完成，请查看记录' : '设置未保存，请核对数据源和频率'
      return { ok: false, message }
    }
    if (run && equipment && (!result.data || !Object.keys(result.data).length ||
        Object.values(result.data).some(item => item && typeof item === 'object' && 'error' in item && item.error))) {
      return { ok: false, message: '部分或全部数据表同步失败，请查看记录' }
    }
    if (run && page === 'production:plan:scheduling' && typeof result.message === 'string') {
      return { ok: true, message: result.message || '排产同步完成' }
    }
    return { ok: true, message: run ? '同步完成' : '设置已保存' }
  } catch {
    return { ok: false, message: '执行结果未确认，请刷新状态后核对' }
  }
}
