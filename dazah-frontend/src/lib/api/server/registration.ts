import { requireActionResponse, type BusinessErrorMessages } from '@/lib/server-action-result'
import type { paths } from '@/types/generated/schema'
import {
  AuthorizationFdaRecord,
  CertificateReminderRecipientOption,
  CertificateReminderSetting,
  CertificateSheetDetail,
  CertificateWorkbookOverview,
  DeclarationProgressSheetDetail,
  DeclarationProgressWorkbookOverview,
  FeeDashboard,
  FeeEntry,
  InspectionContact,
  KnowledgeArticleDetail,
  KnowledgeArticleListItem,
  KnowledgeCategory,
  KnowledgeOverview,
  ProjectLedgerSheetDetail,
  ProjectLedgerWorkbookOverview,
  ProjectOverview,
} from '@/types/registration'
import { getAuthHeaders } from '@/lib/auth'

const API_BASE_URL =
  process.env.API_BASE_URL || 'http://dazah-backend-app-1:8000'
const REGISTRATION_SERVER_REQUEST_TIMEOUT_MS = 15000

/** 服务端读取 auth_token cookie，供请求后端时携带 Bearer 认证头 */
async function getAuthHeadersForServer(): Promise<Record<string, string> | undefined> {
  return getAuthHeaders()
}

interface ApiEnvelope<T> {
  code: number
  message: string
  data: T
  meta?: {
    page?: number
    page_size?: number
    total?: number
  }
}

/** 后端请求失败（非 2xx）抛出的错误，携带 HTTP 状态码供调用方做降级分支。 */
export class ServerApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ServerApiError'
    this.status = status
  }
}

async function serverApiFetch<T>(path: string): Promise<ApiEnvelope<T>> {
  const controller = new AbortController()
  const timeoutId = setTimeout(() => controller.abort(), REGISTRATION_SERVER_REQUEST_TIMEOUT_MS)

  let response: Response
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      cache: 'no-store',
      signal: controller.signal,
      headers: await getAuthHeadersForServer(),
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new Error(`请求超时（>${Math.floor(REGISTRATION_SERVER_REQUEST_TIMEOUT_MS / 1000)}秒）`)
    }
    throw error
  } finally {
    clearTimeout(timeoutId)
  }

  if (!response.ok) {
    const errorText = await response.text().catch(() => '')
    throw new ServerApiError(
      errorText || `请求失败: ${response.status} ${response.statusText}`,
      response.status
    )
  }

  return (await response.json()) as ApiEnvelope<T>
}

export async function serverApiGet<T>(path: string): Promise<ApiEnvelope<T>> {
  return serverApiFetch<T>(path)
}

// 统一的写操作响应处理：错误抛出 + 解包 envelope.data（空响应返回 null）
async function handleServerApiResponse<T>(response: Response): Promise<T | null> {
  if (!response.ok) {
    const errorText = await response.text().catch(() => '')
    throw new Error(errorText || `请求失败: ${response.status} ${response.statusText}`)
  }

  const text = await response.text()
  if (!text) return null
  const json = JSON.parse(text)
  return json.data ?? json
}

export async function serverApiPost<T>(path: string, body: unknown): Promise<T | null> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(await getAuthHeadersForServer()),
    },
    body: JSON.stringify(body),
  })

  return handleServerApiResponse<T>(response)
}

export async function serverApiPut<T>(path: string, body: unknown): Promise<T | null> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: 'PUT',
    headers: {
      'Content-Type': 'application/json',
      ...(await getAuthHeadersForServer()),
    },
    body: JSON.stringify(body),
  })

  return handleServerApiResponse<T>(response)
}

export async function serverApiDelete<T>(path: string): Promise<T | null> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: 'DELETE',
    headers: await getAuthHeadersForServer(),
  })

  return handleServerApiResponse<T>(response)
}

export async function serverApiPostFormData<T>(
  path: string,
  formData: FormData,
  businessMessages?: BusinessErrorMessages,
): Promise<T | null> {
  const headers = new Headers(await getAuthHeadersForServer())
  headers.delete('Content-Type')
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: 'POST',
    headers,
    body: formData,
  })

  if (businessMessages) await requireActionResponse(response, businessMessages)
  return handleServerApiResponse<T>(response)
}

export async function requestAuthorizationWrite(
  method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown,
): Promise<unknown> {
  const response = await fetch(`${API_BASE_URL}/api/v1/registration/authorization-letters${path}`, {
    method,
    headers: await getAuthHeadersForServer(),
    cache: 'no-store',
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(REGISTRATION_SERVER_REQUEST_TIMEOUT_MS),
  })
  await requireActionResponse(response)

  const envelope: unknown = await response.json()
  if (!envelope || typeof envelope !== 'object' || !('code' in envelope) ||
      envelope.code !== response.status || !('data' in envelope)) {
    throw new Error('Invalid authorization write response')
  }
  return envelope.data
}

const AUTHORIZATION_LEDGER_PATH = '/api/v1/registration/authorization-letters/ledger'
type AuthorizationLedgerRead = paths[typeof AUTHORIZATION_LEDGER_PATH]['get']
type AuthorizationLedgerQuery = NonNullable<AuthorizationLedgerRead['parameters']['query']>
type AuthorizationLedgerRows = AuthorizationLedgerRead['responses'][200]['content']['application/json']['data']

export async function fetchAuthorizationLedgerServer(
  params?: AuthorizationLedgerQuery,
): Promise<AuthorizationLedgerRows> {
  const searchParams = new URLSearchParams()
  if (params?.product_name) searchParams.set('product_name', params.product_name)
  if (params?.market_name) searchParams.set('market_name', params.market_name)
  if (params?.status) searchParams.set('status', params.status)
  if (params?.keyword) searchParams.set('keyword', params.keyword)

  const suffix = searchParams.size ? `?${searchParams.toString()}` : ''
  const result = await serverApiFetch<AuthorizationLedgerRows>(
    `${AUTHORIZATION_LEDGER_PATH}${suffix}`
  )
  return result.data
}

export async function fetchAuthorizationFdaServer(params?: {
  product_name?: string
  keyword?: string
}): Promise<AuthorizationFdaRecord[]> {
  const searchParams = new URLSearchParams()
  if (params?.product_name) searchParams.set('product_name', params.product_name)
  if (params?.keyword) searchParams.set('keyword', params.keyword)

  const suffix = searchParams.size ? `?${searchParams.toString()}` : ''
  const result = await serverApiFetch<AuthorizationFdaRecord[]>(
    `/api/v1/registration/authorization-letters/fda${suffix}`
  )

  return result.data
}

export async function fetchCertificateWorkbookOverviewServer(): Promise<CertificateWorkbookOverview> {
  const result = await serverApiFetch<CertificateWorkbookOverview>(
    '/api/v1/registration/certificate-management/overview'
  )

  const data = result.data && typeof result.data === 'object' && !Array.isArray(result.data)
    ? result.data as Partial<CertificateWorkbookOverview>
    : {}
  return {
    workbook_name: data.workbook_name || '药政证书台账',
    updated_at: data.updated_at || null,
    total_records: data.total_records || 0,
    sheet_count: data.sheet_count || 0,
    issuer_count: data.issuer_count || 0,
    product_count: data.product_count || 0,
    expired_count: data.expired_count || 0,
    due_90_count: data.due_90_count || 0,
    total_pages: data.total_pages || 0,
    sheet_summaries: Array.isArray(data.sheet_summaries) ? data.sheet_summaries : [],
    upcoming_expirations: Array.isArray(data.upcoming_expirations) ? data.upcoming_expirations : [],
    recent_issued: Array.isArray(data.recent_issued) ? data.recent_issued : [],
  }
}

export async function fetchCertificateReminderSettingsServer(): Promise<CertificateReminderSetting> {
  const result = await serverApiFetch<CertificateReminderSetting>(
    '/api/v1/registration/certificate-management/reminder-settings'
  )

  const data = result.data && typeof result.data === 'object' && !Array.isArray(result.data)
    ? result.data as Partial<CertificateReminderSetting>
    : {}
  return {
    is_enabled: data.is_enabled ?? false,
    reminder_days: data.reminder_days || 90,
    recipient_open_id: data.recipient_open_id || null,
    recipient_name: data.recipient_name || null,
    recipient_department: data.recipient_department || null,
    pending_count: data.pending_count || 0,
    header_template: data.header_template ?? null,
    footer_template: data.footer_template ?? null,
  }
}

export async function fetchCertificateReminderRecipientsServer(): Promise<
  CertificateReminderRecipientOption[]
> {
  const result = await serverApiFetch<CertificateReminderRecipientOption[]>(
    '/api/v1/registration/certificate-management/reminder-recipients'
  )

  return result.data
}

export async function fetchCertificateSheetDetailServer(
  sheetKey: string
): Promise<CertificateSheetDetail> {
  const result = await serverApiFetch<CertificateSheetDetail>(
    `/api/v1/registration/certificate-management/sheets/${encodeURIComponent(sheetKey)}`
  )

  return result.data
}

export async function fetchProjectLedgerWorkbookServer(): Promise<ProjectLedgerWorkbookOverview> {
  const result = await serverApiFetch<ProjectLedgerWorkbookOverview>(
    '/api/v1/registration/project-ledger/overview'
  )

  return result.data
}

export async function fetchProjectLedgerSheetDetailServer(
  sheetKey: string
): Promise<ProjectLedgerSheetDetail> {
  const result = await serverApiFetch<ProjectLedgerSheetDetail>(
    `/api/v1/registration/project-ledger/sheets/${encodeURIComponent(sheetKey)}`
  )

  return result.data
}

export async function fetchProjectOverviewServer(): Promise<ProjectOverview> {
  const result = await serverApiFetch<ProjectOverview>(
    '/api/v1/registration/project/overview'
  )

  return result.data
}

export async function fetchDeclarationProgressWorkbookServer(): Promise<DeclarationProgressWorkbookOverview> {
  const result = await serverApiFetch<DeclarationProgressWorkbookOverview>(
    '/api/v1/registration/declaration-progress/overview'
  )

  return result.data
}

export async function fetchDeclarationProgressSheetDetailServer(
  sheetKey: string
): Promise<DeclarationProgressSheetDetail> {
  const result = await serverApiFetch<DeclarationProgressSheetDetail>(
    `/api/v1/registration/declaration-progress/sheets/${encodeURIComponent(sheetKey)}`
  )

  return result.data
}

// ─ Fee API ────────────────────────────────────────────────────────────

export async function fetchFeeDashboardServer(yearFrom?: number): Promise<FeeDashboard> {
  const params = yearFrom ? `?year_from=${yearFrom}` : ''
  const result = await serverApiFetch<FeeDashboard>(
    `/api/v1/registration/fees/dashboard${params}`
  )
  const data = result.data && typeof result.data === 'object' && !Array.isArray(result.data)
    ? result.data as Partial<FeeDashboard>
    : {}
  return {
    total_records: data.total_records || 0,
    total_amount: data.total_amount || '0',
    pending_amount: data.pending_amount || '0',
    paid_amount: data.paid_amount || '0',
    fee_type_summaries: Array.isArray(data.fee_type_summaries) ? data.fee_type_summaries : [],
    payment_status_summaries: Array.isArray(data.payment_status_summaries) ? data.payment_status_summaries : [],
    year_summaries: Array.isArray(data.year_summaries) ? data.year_summaries : [],
    year_fee_type_summaries: Array.isArray(data.year_fee_type_summaries) ? data.year_fee_type_summaries : [],
    agency_summaries: Array.isArray(data.agency_summaries) ? data.agency_summaries : [],
    inspection_contact_count: data.inspection_contact_count || 0,
  }
}

export async function fetchFeeEntriesServer(yearFrom?: number): Promise<FeeEntry[]> {
  const params = yearFrom ? `?year_from=${yearFrom}` : ''
  const result = await serverApiFetch<FeeEntry[]>(
    `/api/v1/registration/fees/entries${params}`
  )
  return result.data
}

export async function fetchInspectionContactsServer(): Promise<InspectionContact[]> {
  const result = await serverApiFetch<InspectionContact[]>(
    '/api/v1/registration/fees/inspection-contacts'
  )
  return result.data
}

// ── Knowledge API ──────────────────────────────────────────────────────

export async function fetchKnowledgeOverviewServer(): Promise<KnowledgeOverview> {
  const result = await serverApiFetch<KnowledgeOverview>(
    '/api/v1/registration/knowledge/overview'
  )
  return result.data
}

export async function fetchKnowledgeCategoriesServer(): Promise<KnowledgeCategory[]> {
  const result = await serverApiFetch<KnowledgeCategory[]>(
    '/api/v1/registration/knowledge/categories'
  )
  return result.data
}

export async function fetchKnowledgeArticlesServer(): Promise<KnowledgeArticleListItem[]> {
  const result = await serverApiFetch<KnowledgeArticleListItem[]>(
    '/api/v1/registration/knowledge/articles'
  )
  return result.data
}

export async function fetchKnowledgeArticleDetailServer(articleId: string): Promise<KnowledgeArticleDetail> {
  const result = await serverApiFetch<KnowledgeArticleDetail>(
    `/api/v1/registration/knowledge/articles/${articleId}`
  )
  return result.data
}
