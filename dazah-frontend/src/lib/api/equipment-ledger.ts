import { ActionRequestError, requireActionResponse } from '@/lib/server-action-result'
import type { DepartmentOption, Equipment, EquipmentListResponse, EquipmentStatistics } from '@/types/equipment'

export const EQUIPMENT_LEDGER_PAGE_SIZE = 20
export const EQUIPMENT_DEPARTMENTS_PATH = '/api/v1/equipment/departments'

export interface EquipmentLedgerFilters {
  workshop?: string
  category_id?: string | null
  location_id?: string | null
  department_id?: string | null
  status?: string
  keyword?: string
  page?: number
  page_size?: number
}

export function equipmentLedgerPath(filters: EquipmentLedgerFilters = {}): string {
  const params = new URLSearchParams()
  for (const key of ['workshop', 'category_id', 'location_id', 'department_id', 'status', 'keyword'] as const) {
    const value = filters[key]
    if (value) params.set(key, value)
  }
  params.set('page', String(filters.page && filters.page > 0 ? filters.page : 1))
  params.set('page_size', String(filters.page_size && filters.page_size > 0 ? filters.page_size : EQUIPMENT_LEDGER_PAGE_SIZE))
  return `/api/v1/equipment/equipments?${params}`
}

export function equipmentStatisticsPath(workshop?: string): string {
  return '/api/v1/equipment/equipments/statistics' + (workshop ? `?workshop=${encodeURIComponent(workshop)}` : '')
}

export async function readEquipmentLedger(response: Response): Promise<EquipmentListResponse> {
  await requireActionResponse(response)
  const body: { data?: Equipment[]; meta?: Partial<Omit<EquipmentListResponse, 'items'>> } | null = await response.json()
  if (!Array.isArray(body?.data)) throw new ActionRequestError(502, '设备台账响应无效')
  return {
    items: body.data,
    total: body.meta?.total ?? body.data.length,
    page: body.meta?.page ?? 1,
    page_size: body.meta?.page_size ?? EQUIPMENT_LEDGER_PAGE_SIZE,
  }
}

export async function readEquipmentStatistics(response: Response): Promise<EquipmentStatistics> {
  await requireActionResponse(response)
  const body: { data?: EquipmentStatistics } | null = await response.json()
  if (!body?.data || !Number.isFinite(body.data.total) || !body.data.by_status) {
    throw new ActionRequestError(502, '设备统计响应无效')
  }
  return body.data
}

export async function readEquipmentDepartments(response: Response): Promise<DepartmentOption[]> {
  await requireActionResponse(response)
  const body: { data?: DepartmentOption[] } | null = await response.json()
  if (!Array.isArray(body?.data)) throw new ActionRequestError(502, '归属部门响应无效')
  return body.data
}
