'use server'

import { getAuthHeaders } from '@/lib/auth'
import { requireActionResponse, serverActionResult, type BusinessErrorMessages } from '@/lib/server-action-result'
import { getUserErrorMessage, UserFacingError } from '@/lib/user-error'
import { revalidatePath } from 'next/cache'
import { z } from 'zod'

import type { components, paths } from '@/types/generated/schema'

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.INTERNAL_API_BASE_URL ||
  'http://dazah-backend-app-1:8000'

function getDefaultRecentWindowDays(): number {
  return 7
}

async function actionFetch<T>(path: string, options?: RequestInit): Promise<T | null> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers: {
      ...await getAuthHeaders(),
      ...(options?.body ? { 'Content-Type': 'application/json' } : {}),
      ...options?.headers,
    },
  })

  if (!response.ok) {
    const errorBody = await response.text().catch(() => '')
    throw new Error(errorBody || `请求失败: ${response.status} ${response.statusText}`)
  }

  if (response.status === 204) {
    return null
  }

  const result = await response.json()
  return (result.data ?? null) as T | null
}

function revalidateRegulatoryTrackerPaths() {
  revalidatePath('/registration/regulation')
}

/**
 * 标记法规文档为已读
 */
export async function markDocumentRead(id: string): Promise<{ id: string } | null> {
  const result = await actionFetch<{ id: string }>(
    `/api/v1/regulatory-documents/${encodeURIComponent(id)}/read`,
    {
      method: 'PATCH',
    }
  )

  revalidateRegulatoryTrackerPaths()
  return result
}

const analysisAccepted = z.object({
  job_id: z.string().uuid(),
}) satisfies z.ZodType<components['schemas']['TrackerAnalysisJobAccepted']>

export async function analyzeRegulatoryDocument(id: string) {
  return serverActionResult('分析单条法规', async () => {
    const document = z.string().uuid().safeParse(id)
    if (!document.success) throw new UserFacingError('法规文档标识无效')
    return requestRegulatoryData(
      `/api/v1/regulatory-documents/${document.data}/analyze`,
      analysisAccepted,
      { method: 'POST' },
    )
  })
}

const syncStartResult = z.object({
  job_id: z.string().uuid(), status: z.enum(['started', 'running']), message: z.string(),
  max_wait_ms: z.number().int().positive(),
}) satisfies z.ZodType<components['schemas']['TrackerSyncStartRead']>

export async function manualSyncRegulatoryTracker(recentDays: number = getDefaultRecentWindowDays()) {
  return serverActionResult('触发法规抓取', async () => {
    const days = z.number().int().min(1).max(366).safeParse(recentDays)
    if (!days.success) throw new UserFacingError('抓取天数无效')
    return requestRegulatoryData(
      `/api/v1/regulatory-documents/sync?recentDays=${days.data}`, syncStartResult, { method: 'POST' },
    )
  })
}

const notificationSettingsPath = '/api/v1/regulatory-documents/notification-settings'
const templates = {
  header_template: z.string().max(500).nullish(),
  footer_template: z.string().max(500).nullish(),
}
const notificationSettingsInput = z.object({
  ...templates,
  is_enabled: z.boolean(),
  recent_days: z.number().int().min(1).max(30),
  recipient_open_id: z.string().trim().max(255).nullish(),
}) satisfies z.ZodType<components['schemas']['RegulatoryTrackerNotificationSettingUpdate']>
const notificationSettingsResult = z.object({
  ...templates,
  is_enabled: z.boolean(),
  recent_days: z.number().int(),
  recipient_open_id: z.string().nullish(),
  recipient_name: z.string().nullish(),
  recipient_department: z.string().nullish(),
  schedule_time: z.string(),
  pending_count: z.number().int().nonnegative(),
}) satisfies z.ZodType<components['schemas']['RegulatoryTrackerNotificationSettingRead']>
const notificationTestInput = z.object({
  ...templates,
  recipient_open_id: z.string().trim().min(1).max(255),
}) satisfies z.ZodType<components['schemas']['RegulatoryTrackerNotificationTestRequest']>
const notificationTestResult = z.object({
  sent: z.boolean(), recipient_name: z.string().nullish(), detail: z.string(),
}) satisfies z.ZodType<components['schemas']['RegulatoryTrackerNotificationTestResult']>

export async function saveRegulatoryTrackerNotificationSettings(input: unknown) {
  return serverActionResult('保存法规通知设置', async () => {
    const result = notificationSettingsInput.safeParse(input)
    if (!result.success) throw new UserFacingError('请填写有效的通知配置')
    if (result.data.is_enabled && !result.data.recipient_open_id) {
      throw new UserFacingError('启用自动推送时必须选择接收人')
    }
    const settings = await requestRegulatoryData(notificationSettingsPath, notificationSettingsResult, {
      method: 'PUT', body: JSON.stringify(result.data),
    })
    revalidateRegulatoryTrackerPaths()
    return settings
  })
}

export async function testRegulatoryTrackerNotificationSettings(input: unknown) {
  return serverActionResult('试发法规通知', async () => {
    const result = notificationTestInput.safeParse(input)
    if (!result.success) throw new UserFacingError('请填写有效的试发配置')
    return requestRegulatoryData(`${notificationSettingsPath}/test`, notificationTestResult, {
      method: 'POST', body: JSON.stringify(result.data),
    })
  })
}

const dispatchesPath = '/api/v1/registration/regulatory-notification-dispatches'
type DispatchStatus = NonNullable<NonNullable<
  paths[typeof dispatchesPath]['get']['parameters']['query']
>['status']>
type ReviewConflictCode = components['schemas']['RegulatoryNotificationReviewConflictDetail']['error_code']

const reviewNote = z.string().trim().min(1).max(500)
const dispatchReviewInput = z.discriminatedUnion('outcome', [
  z.object({ outcome: z.literal('sent'), note: reviewNote, message_id: z.string().min(4).max(128).regex(/^om_\S+$/) }),
  z.object({ outcome: z.literal('not_sent'), note: reviewNote }),
])
const dispatchIdSchema = z.string().uuid()
const reviewPageSchema = z.object({
  total: z.number().int().nonnegative(),
  items: z.array(z.object({
    dispatch_id: dispatchIdSchema,
    recipient_name: z.string().nullable(),
    attempted_at: z.string().datetime({ offset: true }),
    record_count: z.number().int().nonnegative(),
    card_title: z.string(),
    card_content: z.string(),
    review_reason: z.string(),
    reviewed_at: z.string().datetime({ offset: true }).nullable(),
    reviewer_name: z.string().nullable(),
    review_note: z.string().nullable(),
    message_id: z.string().nullable(),
  })),
}) satisfies z.ZodType<components['schemas']['RegulatoryNotificationDispatchReviewPage']>
const reviewResultSchema = z.object({
  dispatch_id: dispatchIdSchema,
  outcome: z.enum(['sent', 'not_sent']),
  record_count: z.number().int().positive(),
  pending_count: z.number().int().nonnegative(),
}) satisfies z.ZodType<components['schemas']['RegulatoryNotificationReviewResult']>
const reviewConflictMessages = {
  REGULATORY_NOTIFICATION_ALREADY_HANDLED: '本批次已有处理结果，请返回列表查看核对记录',
  REGULATORY_NOTIFICATION_RECOVERY_ACTIVE: '本批次仍处于发送或恢复阶段，请稍后核对',
  REGULATORY_NOTIFICATION_NO_ACTIVE_RECORDS: '本批次没有可核对的通知记录',
} satisfies Record<ReviewConflictCode, string>

async function requestRegulatoryData<T>(
  path: string, schema: z.ZodType<T>, request?: RequestInit, errors?: BusinessErrorMessages,
): Promise<T> {
  const auth = await getAuthHeaders()
  if (!auth.Authorization) throw new UserFacingError(getUserErrorMessage(undefined, undefined, 401))
  const response = await fetch(`${API_BASE_URL}${path}`, {
    headers: auth,
    cache: 'no-store',
    ...request,
  })
  await requireActionResponse(response, errors)
  return z.object({ data: schema }).parse(await response.json()).data
}

export async function fetchRegulatoryNotificationDispatches(page: number, status: DispatchStatus) {
  return serverActionResult('读取法规通知批次', async () => {
    if (!Number.isInteger(page) || page < 1 || page > 1_000_000 || (status !== 'pending' && status !== 'reviewed')) {
      throw new UserFacingError('批次查询参数无效')
    }
    const params = new URLSearchParams({ page: String(page), status })
    return requestRegulatoryData(`${dispatchesPath}?${params}`, reviewPageSchema)
  }, '法规通知批次加载失败，请重试')
}

export async function reviewRegulatoryNotificationDispatch(dispatchId: string, input: unknown) {
  return serverActionResult('记录法规通知核对结果', async () => {
    const id = dispatchIdSchema.safeParse(dispatchId)
    const review = dispatchReviewInput.safeParse(input)
    if (!id.success || !review.success) throw new UserFacingError('请填写有效的核对信息')
    return requestRegulatoryData(
      `${dispatchesPath}/${id.data}/review`, reviewResultSchema,
      { method: 'POST', body: JSON.stringify(review.data) }, { 409: reviewConflictMessages },
    )
  })
}
