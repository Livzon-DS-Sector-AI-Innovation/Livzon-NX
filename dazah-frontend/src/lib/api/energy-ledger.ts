import type { components, paths } from '@/types/generated/schema'
import { serverApiUrl } from '@/lib/server-api'
import { getUserErrorMessage } from '@/lib/user-error'

type Schema = components['schemas']
export type LedgerActionResult<T> = { ok: true; data: T } | { ok: false; message: string }
export class EnergyLedgerRequestError extends Error {}

export async function resolveLedgerAction<T>(promise: Promise<LedgerActionResult<T>>): Promise<T> {
  const result = await promise
  if (!result.ok) throw new Error(result.message)
  return result.data
}
export type Meter = Schema['MeterResponse']
export type Options = Schema['LedgerOptions']
export type Bot = Schema['BotResponse']
export type BotWrite = Schema['BotWrite']
export type Notification = Schema['NotificationResponse']
export type EntryCardDayProgress = Schema['EntryCardDayProgress']
export type EntryCardSettings = Schema['EntryCardSettings']
export type EntryCardSettingsWrite = Schema['EntryCardSettingsWrite']
export type EntryCardSchedule = Schema['EntryCardSchedule']
export type EntryCardSend = Schema['EntryCardSend']
export type EntryCardSendResponse = Schema['EntryCardSendResponse']
export type ImportPreview = Schema['ImportResponse']
export type NumberImportConfirm = Schema['NumberImportConfirm']
export type Revision = Schema['RevisionResponse']
export type DirectReading = Schema['DirectReadingResponse']
export type DirectReadingWrite = Schema['DirectReadingWrite']
export type WorkbookDataset = Schema['WorkbookDataset']
type HistoryQuery = paths['/api/v1/energy/reporting/workbook/history']['get']['parameters']['query']
export function fetchWorkbookHistory(params: HistoryQuery) {
  return ledgerRequest<WorkbookHistory>('/reporting/workbook/history?' + reportQuery(params))
}

export type WorkbookHistory = Schema['WorkbookHistory']
export type WorkbookReport = Schema['WorkbookReport']
export type WorkbookCell = Schema['WorkbookCell']
export type WorkbookCreate = Schema['WorkbookCreate']
export type WorkbookEdit = Schema['WorkbookEdit']
export type WorkbookInput = NonNullable<WorkbookCell['edit_input']>
export type WorkbookNumberWrite = Schema['WorkbookNumberWrite']

export async function ledgerRequest<T>(path: string, init?: RequestInit, auth?: Record<string, string>): Promise<T> {
  const url = `/api/v1/energy${path}`
  const headers = new Headers(auth)
  if (!(init?.body instanceof FormData)) headers.set('Content-Type', 'application/json')
  if (typeof window !== 'undefined') headers.set('X-Dazah-Page-Path', window.location.pathname)
  new Headers(init?.headers).forEach((value, key) => headers.set(key, value))
  const response = await fetch(typeof window === 'undefined' ? serverApiUrl(url) : url, { ...init, headers, cache: 'no-store' })
  const fallback = response.status >= 500
    ? `能源服务暂不可用（${response.status}），请稍后重试`
    : `请求未完成（${response.status}），请检查输入或权限`
  let body: unknown
  try { body = await response.json() }
  catch { throw new EnergyLedgerRequestError(response.ok ? '能源服务返回格式异常，请稍后重试' : fallback) }
  if (!response.ok) {
    const message = body && typeof body === 'object' && 'message' in body && typeof body.message === 'string' ? body.message : fallback
    throw new EnergyLedgerRequestError(message)
  }
  if (!body || typeof body !== 'object' || !('data' in body)) throw new EnergyLedgerRequestError('能源服务返回格式异常，请稍后重试')
  // All callers use generated endpoint response types; the HTTP envelope is shared.
  return (body as { data: T }).data
}

export function reportQuery(params: Record<string, string | number | undefined>) {
  const query = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => { if (value !== undefined && value !== '') query.set(key, String(value)) })
  return query.toString()
}

export async function fetchEnergyWorkbookExport(
  { year, month, dataset }: paths['/api/v1/energy/reporting/workbook/export']['get']['parameters']['query'],
): Promise<ArrayBuffer> {
  const query = reportQuery({ year, month, dataset: dataset ?? undefined })
  const response = await fetch(`/api/v1/energy/reporting/workbook/export?${query}`, {
    headers: { 'X-Dazah-Page-Path': '/energy/reports' },
    cache: 'no-store',
  })
  if (!response.ok) throw new EnergyLedgerRequestError(getUserErrorMessage(undefined, '报表导出失败，请稍后重试', response.status))
  if (!response.headers.get('Content-Type')?.startsWith('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')) {
    throw new EnergyLedgerRequestError('报表导出返回格式异常，请稍后重试')
  }
  return response.arrayBuffer()
}

export const DAILY_USAGE_DATASET = '日用量'
export const ENERGY_READING_DATASETS = ['饮用水码', '冰水码', '蒸汽码', '循环水码', '空气码', '电量']

export function workbookDatasetName(name: string) {
  return name === '日总量' ? DAILY_USAGE_DATASET : name
}

export const QUALITY_LABELS: Record<string, string> = {
  source_field_missing: '本月缺少对应业务字段',
  source_date_conflict: '引用日期需核对',
  negative_usage: '用量为负，需核对',
  pending_review: '待确认',
  complete: '完整', partial: '部分数据', pending: '待计算', adjusted: '已调整',
  missing_reading: '待补数', missing_dependency: '待补数', reading_rollback: '读数回退',
  invalid_meter_event: '换表记录无效', zero_denominator: '不适用',
  abnormal_usage: '用量超出阈值', abnormal_dependency: '来源存在异常',
  out_of_range: '计算值超出计量范围', late_submission: '逾期补填',
  unconfigured: '待确认配置', not_applicable: '不适用', configuration_conflict: '配置冲突',
  source_blank: '原表空白', source_non_numeric: '原表非数值',
  source_formula_error: '原表公式需核对', source_formula_cycle: '原表循环引用',
  source_missing_sheet: '原表缺少引用表',
  workbook_invalid_reference: '引用超出报表范围',
}


export function formatAmount(value: string | number | null | undefined) {
  if (value === null || value === undefined) return '—'
  const text = String(value)
  if (/^[-+]?0(?:\.0+)?(?:e[-+]?\d+)?$/i.test(text)) return '0'
  return text.includes('.') && !/[eE]/.test(text) ? text.replace(/0+$/, '').replace(/\.$/, '') : text
}
