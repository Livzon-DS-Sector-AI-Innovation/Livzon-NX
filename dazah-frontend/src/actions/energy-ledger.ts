'use server'

import { revalidatePath } from 'next/cache'
import { z } from 'zod'
import { getAuthHeaders } from '@/lib/auth'
import { ActionRequestError, requireActionResponse, serverActionResult } from '@/lib/server-action-result'
import { serverApiUrl } from '@/lib/server-api'
import { UserFacingError } from '@/lib/user-error'
import {
  ledgerRequest, EnergyLedgerRequestError, type LedgerActionResult,
  type BotWrite, type Bot, type Notification, type ImportPreview, type ImportConfirm,
  type TemplateDraft, type DirectReadingWrite, type DirectReading,
  type UsageReviewResponse, type UsageReviewUpdate,
  type EntryCardSettings, type EntryCardSettingsWrite, type EntryCardSend,
} from '@/lib/api/energy-ledger'

async function write<T>(path: string, payload: unknown, method = 'POST') {
  return actionResult(async () => {
    const headers = await getAuthHeaders()
    // Imports and reviews use the settings grant, not report grants.
    if (path.startsWith('/imports/') || path.startsWith('/usage-reviews')) headers['X-Dazah-Page-Path'] = '/energy/settings'
    if (path === '/input-readings') headers['X-Dazah-Page-Path'] = '/energy/entry'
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
export async function retryLedgerNotification(id: string) {
  return write<Notification>(`/notification-runs/${encodeURIComponent(id)}/retry`, {})
}

const entryCardErrors = {
  409: {
    ENERGY_ENTRY_CARD_SETTINGS_CHANGED: '填报计划已被修改，请重新载入后保存',
    ENERGY_ENTRY_CARD_BOT_DISABLED: '请先启用能源飞书机器人',
  },
  422: {
    ENERGY_ENTRY_CARD_RECIPIENT_INVALID: '收件人需绑定飞书用户 ID 并具有原始数据填写权限',
    ENERGY_ENTRY_CARD_DATE_IN_FUTURE: '填报日期不能晚于今天',
  },
}

const entryDataset = z.enum(['饮用水码', '冰水码', '蒸汽码', '循环水码', '空气码', '电量'])
const entrySettingsPayload = z.strictObject({
  version: z.number().int().nonnegative(),
  schedules: z.array(z.strictObject({
    dataset: entryDataset,
    recipient_id: z.uuid().nullish(),
    send_time: z.string().regex(/^(?:[01]\d|2[0-3]):[0-5]\d$/).nullish(),
    previous_day: z.boolean().optional(),
  })).max(6),
})
const entrySendPayload = z.strictObject({ dataset: entryDataset, reading_date: z.iso.date() })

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
    if (!parsed.success) throw new UserFacingError('请核对填报表、收件人和日期时间')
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
  return mutateEntryCards<Notification>('/entry-card-sends', 'POST', payload)
}
export async function previewLedgerImport(formData: FormData) {
  const headers = await getAuthHeaders()
  headers['X-Dazah-Page-Path'] = '/energy/settings'
  delete headers['Content-Type']
  const query = new URLSearchParams()
  for (const key of ['year', 'start_date', 'end_date']) {
    const value = formData.get(key)
    if (typeof value === 'string' && value) query.set(key, value)
    formData.delete(key)
  }
  return actionResult(() => ledgerRequest<ImportPreview>(`/imports/preview?${query}`, { method: 'POST', body: formData }, headers))
}
export async function confirmLedgerImport(id: string, payload: ImportConfirm) {
  return write<ImportPreview>(`/imports/${encodeURIComponent(id)}/confirm`, payload)
}
export async function prepareLedgerImport(id: string) {
  return write<TemplateDraft>(`/imports/${encodeURIComponent(id)}/prepare`, {})
}
export async function saveUsageReviews(payload: UsageReviewUpdate) {
  return write<UsageReviewResponse[]>('/usage-reviews', payload, 'PUT')
}
export async function saveDirectReadings(payload: DirectReadingWrite) {
  return write<DirectReading>('/input-readings', payload, 'PUT')
}
