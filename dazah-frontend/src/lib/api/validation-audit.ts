// Validation Audit — client-side API calls (relative paths, proxied by Next.js)

import type {
  ValidationAuditDetailResult,
  ValidationAuditTaskListResponse,
  ValidationAuditTaskListParams,
} from '@/types/validation-audit'
import { getUserErrorMessage, UserFacingError } from '@/lib/user-error'

const BASE = '/api/v1/registration/validation-audit'

export async function fetchValidationAuditTasks(
  params?: ValidationAuditTaskListParams
): Promise<ValidationAuditTaskListResponse> {
  const searchParams = new URLSearchParams()
  if (params?.product_name) searchParams.set('product_name', params.product_name)
  if (params?.source_company) searchParams.set('source_company', params.source_company)
  if (params?.status) searchParams.set('status', params.status)
  searchParams.set('page', String(params?.page || 1))
  searchParams.set('page_size', String(params?.page_size || 20))

  const res = await fetch(`${BASE}/tasks?${searchParams.toString()}`, {
    cache: 'no-store',
  })
  if (!res.ok) throw new Error('获取审核任务列表失败')
  return res.json()
}

export async function fetchValidationAuditDetail(taskId: string): Promise<ValidationAuditDetailResult> {
  const res = await fetch(`${BASE}/tasks/${encodeURIComponent(taskId)}/detail`, {
    cache: 'no-store',
  })
  if (!res.ok) throw new UserFacingError(getUserErrorMessage(undefined, '暂时无法刷新审核详情，请稍后重试', res.status))
  return res.json()
}
