import { getOverviewProductStages } from './production-workbench'
import { expandEquipmentPagePermissions, syncPages } from './menu-config'
import type { AuthUser } from '@/stores/auth'
import type { components } from '@/types/generated/schema'

export type Change = components['schemas']['SyncChange']
export type Domain = keyof typeof syncPages
export type Source = components['schemas']['FeishuSyncSource'] & { page: string }
export type Observation = components['schemas']['SyncObservation']
type Overview = components['schemas']['ApiResponseEnvelope_list_FeishuSyncSource__']

export function authorizedPages(domain: Domain, user: AuthUser) {
  const grants = expandEquipmentPagePermissions(user.page_permissions)
  return Object.entries(syncPages[domain]).filter(([key]) => user.role === 'admin' || grants.some(
    grant => grant.page_key === key && grant.permissions?.includes('access') && grant.permissions.includes('query'),
  ))
}

export async function readSources(page: string, signal: AbortSignal): Promise<Source[]> {
  const path = page === 'equipment:inspection' ? 'equipment/inspection/feishu'
    : page === 'equipment:maintenance' ? 'equipment/repair' : 'production/feishu'
  const response = await fetch(`/api/v1/${path}/sync-overview`, {
    headers: { 'X-Dazah-Page-Key': page }, cache: 'no-store', signal,
  })
  if (!response.ok) throw new Error('加载同步状态失败')
  const body: Overview = await response.json()
  if (body.code !== 200 || !Array.isArray(body.data)) throw new Error('同步状态不可用')
  return body.data.map(row => ({ ...row, page }))
}

export function businessLink({ page, code }: Source) {
  const workshop = '/production/batches/workshop/'
  switch (page) {
    case 'equipment:inspection':
    case 'equipment:maintenance':
      return '/equipment?' + new URLSearchParams({ module: page.split(':')[1], workshop: code })
    case 'production:overview':
      if (code === 'FL') return '/production?product=FL'
      return '/production/batches/data/' + (code === 'MV' ? 'mevastatin' : 'lovastatin')
    case 'production:plan:scheduling': return '/production/scheduling?product=' + encodeURIComponent(code)
    case 'production:plan:sales-plan': return '/production/plan?tab=' + code
    case 'production:shift-log:shift-log-quality': return '/production/shift-log/quality'
    case 'production:batches:workshop-101-1':
      return workshop + '101-1?product=' + (code === 'LN' ? 'lincomycin' : 'doramectin')
    case 'production:batches:workshop-103:ws103-phenylalanine': return workshop + '103/phenylalanine'
    default: return workshop + page.split('workshop-')[1]
  }
}

export const states = {
  failed: ['同步失败', 'error'],
  partial: ['待核对', 'warning'],
  success: ['同步成功', 'success'],
  archived: ['有归档', 'processing'],
  configured: ['已配置', 'processing'],
  disabled: ['已停用', 'default'],
  missing: ['未配置', 'default'],
} as const

export const rowKey = (row: Source) => row.page + '/' + row.code
export function latestRecord(row: Source) {
  const latest = row.history?.find(item => item.label !== '策略修改')
  if (latest?.label !== '连接设置' && latest?.at && (!row.records?.[0]?.at || Date.parse(latest.at) >= Date.parse(row.records[0].at))) return latest
  return row.records?.find(record => record.result === 'failed' && row.state === 'failed') ?? row.records?.[0]
}

export function matchingSources(rows: Source[], category: string | undefined, text: string) {
  const search = text.trim().toLowerCase()
  const order = Object.keys(states)
  return rows.filter(row => (!category || category === row.category)
    && [row.code, row.name, row.category].some(value => value.toLowerCase().includes(search)))
    .sort((a, b) => order.indexOf(a.state) - order.indexOf(b.state))
}

export function syncAccess(user: AuthUser, row: Source) {
  const grant = expandEquipmentPagePermissions(user.page_permissions).find(g => g.page_key === row.page)
  const admin = user.role === 'admin'
  const schedule = row.page === 'production:plan:scheduling'
  const statin = row.page === 'production:overview' && ['MV', 'LV'].includes(row.code)
  const permitted = admin || !!(grant?.permissions?.includes('access') && grant.permissions.includes('query') &&
    (schedule || (grant.permissions.includes('operate') && grant.sensitive_actions?.includes('sync_config'))) &&
    (!statin || getOverviewProductStages(user, row.code, 'operate').fermentation))
  const configured = !['missing', 'disabled'].includes(row.state)
  const settings = permitted && (admin || !row.page.startsWith('equipment:') || grant?.visible_sections == null)
  const needsVersion = (statin || row.page.endsWith('ws103-phenylalanine')) && !row.records?.length
  return {
    settings, edit: settings && configured && !needsVersion &&
      (!schedule || admin || !!(grant?.permissions?.includes('operate') && grant.sensitive_actions?.includes('sync_config'))),
    run: permitted && configured && row.code !== 'ipc',
  }
}

export const periods = [5, 10, 15, 30, 60, 120, 360, 720] as const
export function intervalName(n: number) {
  return n >= 60 ? `${n / 60} 小时` : `${n} 分钟`
}
