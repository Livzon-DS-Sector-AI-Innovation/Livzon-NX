'use client'

import { getUserErrorMessage, UserFacingError } from '@/lib/user-error'
import type { components } from '@/types/generated/schema'

interface ApiEnvelope<T> {
  code: number
  message: string
  data: T
}

export interface RegulatoryTrackerSummaryStats {
  totalCount: number
  todayNewCount: number
  unreadNewCount: number
  lastSyncTime: string | null
  lastSyncStatus: string | null
}

export interface RegulatoryTrackerSyncJob {
  id: string
  sourceId: string
  channelId: string
  jobType: string
  startedAt: string | null
  finishedAt: string | null
  status: string
  totalPages: number | null
  checkedCount: number
  newCount: number
  updatedCount: number
  errorMessage: string | null
  createdAt: string
}

export interface RegulatoryTrackerPagedResult<T> {
  items: T[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

export interface RegulatoryTrackerListParams {
  keyword?: string
  sourceSite?: string
  publishDateFrom?: string
  publishDateTo?: string
  captureDateFrom?: string
  captureDateTo?: string
  statusText?: string
  classification?: string
  isNew?: boolean
  page?: number
  pageSize?: number
}

export interface RegulatoryTrackerListItem {
  id: string
  capture_date?: string | null
  title: string
  version_text?: string | null
  publish_date?: string | null
  effective_date?: string | null
  summary_text?: string | null
  source_url?: string | null
  source_site_name?: string | null
  is_new: boolean
  ai_summary?: string | null
  ai_analysis_status?: string | null
  ai_analyzed_at?: string | null
}

export interface RegulatoryTrackerDetail extends RegulatoryTrackerListItem {
  ai_summary?: string | null
  ai_key_points?: string[] | null
  ai_relevance_score?: number | null
  ai_analysis_status?: string | null
  ai_analyzed_at?: string | null
}

export type RegulatoryTrackerNotificationRecipientOption =
  components['schemas']['RegulatoryTrackerNotificationRecipientRead']
export type RegulatoryTrackerNotificationSetting =
  components['schemas']['RegulatoryTrackerNotificationSettingRead']
export type RegulatoryTrackerNotificationStatus =
  components['schemas']['RegulatoryTrackerNotificationStatusRead']

export type RegulatoryTrackerSyncState = components['schemas']['TrackerManualSyncStateRead']

const HTTP_DATE_FORMATS = [
  /^(Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d{2} [A-Za-z]{3} \d{4} \d{2}:\d{2}:\d{2} GMT$/,
  /^(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), \d{2}-[A-Za-z]{3}-\d{2} \d{2}:\d{2}:\d{2} GMT$/,
  /^(Mon|Tue|Wed|Thu|Fri|Sat|Sun) [A-Za-z]{3} ( \d|\d{2}) \d{2}:\d{2}:\d{2} \d{4}$/,
]

interface TrackerLedgerPageRead {
  items: RegulatoryTrackerListItem[]
  total: number
  page: number
  pageSize: number
  totalPages: number
}

async function parseApiResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    throw new Error(getUserErrorMessage(undefined, undefined, response.status))
  }

  const json = (await response.json()) as ApiEnvelope<T>
  return json.data
}

function buildListSearchParams(params: RegulatoryTrackerListParams = {}): URLSearchParams {
  const searchParams = new URLSearchParams()

  if (params.keyword) searchParams.set('keyword', params.keyword)
  if (params.sourceSite) searchParams.set('sourceSite', params.sourceSite)
  if (params.publishDateFrom) searchParams.set('publishDateFrom', params.publishDateFrom)
  if (params.publishDateTo) searchParams.set('publishDateTo', params.publishDateTo)
  if (params.captureDateFrom) searchParams.set('captureDateFrom', params.captureDateFrom)
  if (params.captureDateTo) searchParams.set('captureDateTo', params.captureDateTo)
  if (params.statusText) searchParams.set('statusText', params.statusText)
  if (params.classification) searchParams.set('classification', params.classification)
  if (params.isNew !== undefined && params.isNew !== null) {
    searchParams.set('isNew', String(params.isNew))
  }
  if (params.page) searchParams.set('page', String(params.page))
  if (params.pageSize) searchParams.set('pageSize', String(params.pageSize))

  return searchParams
}

export async function fetchRegulatoryTrackerSummaryClient(): Promise<RegulatoryTrackerSummaryStats> {
  const response = await fetch('/api/v1/regulatory-tracker/summary', {
    cache: 'no-store',
  })

  return parseApiResponse<RegulatoryTrackerSummaryStats>(response)
}

export async function fetchRegulatoryTrackerDocumentsClient(
  params: RegulatoryTrackerListParams = {}
): Promise<RegulatoryTrackerPagedResult<RegulatoryTrackerListItem>> {
  const searchParams = buildListSearchParams(params)
  const suffix = searchParams.size ? `?${searchParams.toString()}` : ''
  const response = await fetch(`/api/v1/regulatory-documents${suffix}`, {
    cache: 'no-store',
  })
  const pageData = await parseApiResponse<TrackerLedgerPageRead>(response)

  return {
    items: pageData.items,
    total: pageData.total,
    page: pageData.page,
    pageSize: pageData.pageSize,
    totalPages: pageData.totalPages,
  }
}

export async function fetchRegulatoryTrackerDocumentDetailClient(
  docId: string
): Promise<RegulatoryTrackerDetail | null> {
  const response = await fetch(`/api/v1/regulatory-documents/${encodeURIComponent(docId)}`, {
    cache: 'no-store',
  })

  return parseApiResponse<RegulatoryTrackerDetail | null>(response)
}

export async function fetchRegulatoryTrackerAnalysisJobClient(
  docId: string, jobId: string, signal: AbortSignal,
): Promise<components['schemas']['TrackerAnalysisJobRead']> {
  const response = await fetch(
    `/api/v1/regulatory-documents/${encodeURIComponent(docId)}/analysis-jobs/${encodeURIComponent(jobId)}`,
    { cache: 'no-store', signal },
  )
  return parseApiResponse<components['schemas']['TrackerAnalysisJobRead']>(response)
}

export async function fetchRegulatoryTrackerSyncJobsClient(
  page: number = 1,
  pageSize: number = 20
): Promise<RegulatoryTrackerPagedResult<RegulatoryTrackerSyncJob>> {
  const searchParams = new URLSearchParams({
    page: String(page),
    pageSize: String(pageSize),
  })
  const response = await fetch(`/api/v1/sync-jobs?${searchParams.toString()}`, {
    cache: 'no-store',
  })

  return parseApiResponse<RegulatoryTrackerPagedResult<RegulatoryTrackerSyncJob>>(response)
}

export async function fetchRegulatoryTrackerSyncStatusClient(
  jobId: string, signal: AbortSignal,
): Promise<RegulatoryTrackerSyncState | { retryAfterMs: number } | null> {
  const params = new URLSearchParams({ jobId })
  const response = await fetch(`/api/v1/regulatory-documents/sync/status?${params}`, {
    cache: 'no-store', signal,
  })

  if (response.status === 404) return null
  if (response.status === 429 || response.status === 503) {
    const retryAfter = response.headers.get('retry-after')?.trim()
    if (retryAfter) {
      // HTTP-date starts with a weekday. Obsolete asctime dates still use UTC.
      const retryAfterMs = /^\d+$/.test(retryAfter)
        ? Number(retryAfter) * 1000
        : HTTP_DATE_FORMATS.some(format => format.test(retryAfter))
          ? Date.parse(retryAfter.endsWith('GMT') ? retryAfter : `${retryAfter} GMT`) - Date.now()
          : NaN
      if (retryAfterMs > 0) return { retryAfterMs }
    }
  }
  if (response.status >= 400 && response.status < 500
    && response.status !== 408 && response.status !== 429) {
    throw new UserFacingError(getUserErrorMessage(undefined, undefined, response.status))
  }
  return parseApiResponse<RegulatoryTrackerSyncState>(response)
}

export async function fetchRegulatoryTrackerNotificationSettingsClient(): Promise<RegulatoryTrackerNotificationSetting> {
  const response = await fetch('/api/v1/regulatory-documents/notification-settings', {
    cache: 'no-store',
  })

  return parseApiResponse<RegulatoryTrackerNotificationSetting>(response)
}

export async function fetchRegulatoryTrackerNotificationRecipientsClient(): Promise<
  RegulatoryTrackerNotificationRecipientOption[]
> {
  const response = await fetch('/api/v1/regulatory-documents/notification-recipients', {
    cache: 'no-store',
  })

  return parseApiResponse<RegulatoryTrackerNotificationRecipientOption[]>(response)
}

export async function fetchRegulatoryTrackerNotificationStatusClient(): Promise<RegulatoryTrackerNotificationStatus> {
  const response = await fetch('/api/v1/regulatory-documents/notification-status', {
    cache: 'no-store',
  })
  return parseApiResponse<RegulatoryTrackerNotificationStatus>(response)
}
