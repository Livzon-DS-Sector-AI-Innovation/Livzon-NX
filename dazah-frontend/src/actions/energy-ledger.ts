'use server'

import type { components } from '@/types/generated/schema'
import { revalidatePath } from 'next/cache'
import { z } from 'zod'
import { getAuthHeaders } from '@/lib/auth'
import { ActionRequestError, requireActionResponse, serverActionResult } from '@/lib/server-action-result'
import { serverApiUrl } from '@/lib/server-api'
import { UserFacingError } from '@/lib/user-error'
import {
  ledgerRequest, EnergyLedgerRequestError, type LedgerActionResult,
  type BotWrite, type Bot, type Notification, type ImportPreview, type NumberImportConfirm,
  type DirectReadingWrite, type DirectReading,
  type EntryCardSettings, type EntryCardSettingsWrite, type EntryCardSend, type EntryCardSendResponse,
  type WorkbookCell, type WorkbookNumberWrite,
  type WorkbookCreate, type WorkbookDataset, type WorkbookEdit, type WorkbookReport,
} from '@/lib/api/energy-ledger'

async function write<T>(path: string, payload: unknown, method = 'POST') {
  return actionResult(async () => {
    const headers = await getAuthHeaders()
    if (path.startsWith('/imports/') || path === '/input-readings' || path === '/input-number') {
      headers['X-Dazah-Page-Path'] = '/energy/reports'
    }
    const result = await ledgerRequest<T>(path, { method, body: JSON.stringify(payload) }, headers)
    revalidatePath('/energy', 'layout')
    return result
  })
}

async function actionResult<T>(action: () => Promise<T>): Promise<LedgerActionResult<T>> {
  try { return { ok: true, data: await action() } }
  catch (error) { return { ok: false, message: error instanceof EnergyLedgerRequestError ? error.message : '请求未完成，请稍后重试；本次输入已保留' } }
}
export async function saveLedgerBot(payload: BotWrite) {
  return write<Bot>('/bot-config', payload, 'PUT')
}
export async function retryLedgerNotification(id: string, review?: components['schemas']['NotificationReview']) {
  return write<Notification>(`/notification-runs/${encodeURIComponent(id)}/retry`, review ?? {})
}

const entryCardErrors = {
  409: {
    ENERGY_ENTRY_CARD_ALREADY_QUEUED: '今天的卡片已加入发送队列，请移除今天后再保存',
    ENERGY_ENTRY_CARD_SETTINGS_CHANGED: '填报计划已被修改，请刷新页面后重新编辑并保存',
    ENERGY_ENTRY_CARD_BOT_DISABLED: '请先启用能源飞书机器人',
    ENERGY_ENTRY_CARD_RECEIPT_NOT_RETRYABLE: '卡片更新状态已变化，请刷新后重试',
    ENERGY_ENTRY_CARD_RECEIPT_BOT_UNAVAILABLE: '原飞书机器人已停用或更换，无法更新原卡片',
  },
  422: {
    ENERGY_ENTRY_CARD_RECIPIENT_INVALID: '请选择账号已启用且已绑定飞书用户 ID 的收件人',
    ENERGY_ENTRY_CARD_TEMPLATE_DAYS_INVALID: '请选择与目标月份天数一致的排班模板',
    ENERGY_ENTRY_CARD_TIME_PAST: '所选发送时间已过，请调整时间或移除今天',
    ENERGY_ENTRY_CARD_FIELDS_INVALID: '所选字段不属于该原始数据表或已不可填报，请重新分配',
    ENERGY_ENTRY_CARD_DATE_IN_FUTURE: '填报日期不能晚于今天',
    ENERGY_ENTRY_CARD_WORKBOOK_FIELDS_MISSING: '所选月份的报表没有配置飞书填报字段',
  },
}

const entryDataset = z.enum(['饮用水码', '冰水码', '蒸汽码', '循环水码', '空气码', '电量'])
const entryAssignments = z.array(z.strictObject({ recipient_id: z.uuid(), point_ids: z.array(z.uuid()).min(1) })).optional()
const entrySettingsPayload = z.strictObject({
  version: z.number().int().nonnegative(),
  template: z.strictObject({
    name: z.string().trim().min(1).max(40),
    action: z.enum(['save', 'delete']),
    field_month: z.iso.date(),
  }).nullish(),
  apply_template: z.string().trim().min(1).max(40).nullish(),
  send_dates: z.array(z.iso.date()).min(1).max(31).optional(),
  restore_default: z.boolean().optional(),
  schedules: z.array(z.strictObject({
    dataset: entryDataset,
    recipient_id: z.uuid().nullish(),
    assignments: entryAssignments,
    send_time: z.string().regex(/^(?:[01]\d|2[0-3]):[0-5]\d$/).nullish(),
    previous_day: z.boolean().optional(),
  })).max(31),
}).refine(({ template, schedules, apply_template, send_dates, restore_default }) => {
  if (template) {
    if (send_dates || restore_default || apply_template) return false
    if (template.action === 'delete') return schedules.length === 1
    return schedules.length >= 28 && schedules.every(item => item.dataset === schedules[0].dataset &&
      item.send_time && (item.recipient_id || item.assignments?.length))
  }
  if (apply_template) return Boolean(send_dates && !restore_default && schedules.length === 1)
  return schedules.length <= 6
})
const entrySendPayload = z.strictObject({
  request_id: z.uuid().optional(),
  dataset: z.string().trim().min(1).max(100),
  reading_date: z.iso.date(),
  recipient_id: z.uuid().nullish(),
  assignments: entryAssignments,
})

async function mutateEntryCards<T>(
  path: '/entry-card-settings' | '/entry-card-sends',
  method: 'PUT' | 'POST',
  payload: EntryCardSettingsWrite | EntryCardSend,
) {
  return serverActionResult(path, async () => {
    const headers = await getAuthHeaders()
    if (!headers.Authorization) throw new ActionRequestError(401, '请先登录')
    const schema = path === '/entry-card-settings' ? entrySettingsPayload : entrySendPayload
    const parsed = schema.safeParse(payload)
    if (!parsed.success) throw new UserFacingError('请核对填报表、收件人、分配字段和日期时间')
    headers['X-Dazah-Page-Path'] = '/energy/settings'
    const response = await fetch(serverApiUrl(`/api/v1/energy${path}`), {
      method, headers, body: JSON.stringify(parsed.data), cache: 'no-store',
    })
    await requireActionResponse(response, entryCardErrors)
    const envelope: { data: T } = await response.json()
    return envelope.data
  })
}

export async function saveEnergyEntryCardSettings(payload: EntryCardSettingsWrite) {
  return mutateEntryCards<EntryCardSettings>('/entry-card-settings', 'PUT', payload)
}

export async function sendEnergyEntryCard(payload: EntryCardSend) {
  return mutateEntryCards<EntryCardSendResponse>('/entry-card-sends', 'POST', payload)
}

export async function retryEnergyEntryCardReceipt(id: string, page: 'reports' | 'settings') {
  return serverActionResult('重试更新飞书卡片', async () => {
    const record = z.uuid().safeParse(id)
    if (!record.success) throw new UserFacingError('填报卡片编号无效')
    if (page !== 'reports' && page !== 'settings') throw new UserFacingError('当前页面不支持重试填报回执')
    const headers = await getAuthHeaders()
    if (!headers.Authorization) throw new ActionRequestError(401, '请先登录')
    headers['X-Dazah-Page-Path'] = `/energy/${page}`
    const response = await fetch(serverApiUrl(`/api/v1/energy/entry-card-receipts/${record.data}/retry`), {
      method: 'POST', headers, cache: 'no-store',
    })
    await requireActionResponse(response, entryCardErrors)
    const envelope: { data: Notification } = await response.json()
    return envelope.data
  })
}

export async function previewLedgerImport(formData: FormData) {
  const headers = await getAuthHeaders()
  headers['X-Dazah-Page-Path'] = '/energy/reports'
  delete headers['Content-Type']
  const query = new URLSearchParams()
  for (const key of ['year', 'start_date', 'end_date']) {
    const value = formData.get(key)
    if (typeof value === 'string' && value) query.set(key, value)
    formData.delete(key)
  }
  return actionResult(() => ledgerRequest<ImportPreview>(`/imports/preview?${query}`, { method: 'POST', body: formData }, headers))
}
export async function confirmLedgerImport(id: string) {
  const payload: NumberImportConfirm = { reason: '通过能源报表导入 Excel' }
  return write<ImportPreview>(`/imports/${encodeURIComponent(id)}/confirm`, payload)
}
export async function saveWorkbookNumber(payload: WorkbookNumberWrite) {
  return write<WorkbookCell>('/input-number', payload, 'PUT')
}
export async function saveDirectReadings(payload: DirectReadingWrite) {
  return write<DirectReading>('/input-readings', payload, 'PUT')
}

const workbookPeriod = { year: z.number().int().min(2000).max(2100), month: z.number().int().min(1).max(12) }
const workbookColumn = z.number().int().min(2).max(200)
const workbookCreate = z.strictObject({ ...workbookPeriod, name: z.string().trim().min(1).max(31) })
const workbookSave = z.strictObject({
  ...workbookPeriod,
  dataset: z.string().trim().min(1).max(100),
  version: z.number().int().nonnegative(),
  reason: z.string().trim().max(1000).optional(),
  fields: z.array(z.strictObject({
    column: workbookColumn, label: z.string().trim().min(1).max(120),
    unit: z.string().trim().max(30).optional(), feishu_input: z.boolean().optional(), create: z.boolean().optional(),
  })).max(199).optional(),
  cells: z.array(z.strictObject({
    day: z.number().int().min(1).max(31), column: workbookColumn,
    input: z.strictObject({ kind: z.enum(['number', 'text', 'formula', 'blank']), content: z.string().max(2048).optional() }).nullable(),
  })).max(6200).optional(),
})

const workbookErrors = {
  409: {
    ENERGY_WORKBOOK_NAME_EXISTS: '本月已有同名报表',
    ENERGY_WORKBOOK_STALE: '报表已被修改，当前草稿已保留。请关闭编辑并重新打开后核对。',
    ENERGY_WORKBOOK_FIELD: '字段位置已被修改，请核对最新报表',
    ENERGY_WORKBOOK_LIMIT: '本月报表已达到容量上限',
  },
  422: {
    ENERGY_WORKBOOK_NAME: '请使用有效的 Excel 工作表名称',
    ENERGY_WORKBOOK_REASON: '覆盖或恢复已有数据必须填写更正原因',
    ENERGY_WORKBOOK_CELL: '单元格超出本月日期或字段范围',
  },
}

async function mutateWorkbook<T>(path: string, method: 'POST' | 'PUT', schema: z.ZodType, payload: unknown) {
  return serverActionResult(path, async () => {
    const headers = await getAuthHeaders()
    if (!headers.Authorization) throw new ActionRequestError(401, '请先登录')
    const parsed = schema.safeParse(payload)
    if (!parsed.success) throw new UserFacingError('请核对报表名称、字段和单元格内容')
    headers['X-Dazah-Page-Path'] = '/energy/reports'
    const response = await fetch(serverApiUrl(`/api/v1/energy${path}`), {
      method, headers, body: JSON.stringify(parsed.data), cache: 'no-store',
    })
    await requireActionResponse(response, workbookErrors)
    const envelope: { data: T } = await response.json()
    return envelope.data
  })
}

export async function createEnergyWorkbook(payload: WorkbookCreate) {
  return mutateWorkbook<WorkbookDataset>('/reporting/datasets', 'POST', workbookCreate, payload)
}

export async function saveEnergyWorkbook(payload: WorkbookEdit) {
  return mutateWorkbook<WorkbookReport>('/reporting/workbook', 'PUT', workbookSave, payload)
}
