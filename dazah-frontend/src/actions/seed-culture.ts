'use server'

import { revalidatePath } from 'next/cache'
import { getAuthHeaders } from '@/lib/auth'
import type { PersonMonthlyRow, SeedCultureRecord, SeedCultureCreate, SeedCultureUpdate } from '@/types/seed-culture'
import type { ApiResponse } from '@/types/production'
import type { components } from '@/types/generated/schema'

const API_BASE = process.env.API_BASE_URL || 'http://localhost:8000'

async function fetchApi<T>(endpoint: string, options?: RequestInit): Promise<ApiResponse<T>> {
  const authHeaders = await getAuthHeaders()
  const { headers: optHeaders, ...restOptions } = options || {}
  const response = await fetch(`${API_BASE}${endpoint}`, {
    headers: { ...authHeaders, ...optHeaders },
    ...restOptions,
  })
  return response.json()
}

export async function getSeedCultures(params: { page?: number; page_size?: number; batch_no?: string; product_name?: string } = {}) {
  const sp = new URLSearchParams()
  if (params.page) sp.set('page', String(params.page))
  if (params.page_size) sp.set('page_size', String(params.page_size))
  if (params.batch_no) sp.set('batch_no', params.batch_no)
  if (params.product_name) sp.set('product_name', params.product_name)
  const qs = sp.toString()
  return fetchApi<SeedCultureRecord[]>(`/api/v1/production/seed-cultures${qs ? `?${qs}` : ''}`)
}

export async function getSeedMaterialTrace(lotNo: string, page: number) {
  const sp = new URLSearchParams({ lot_no: lotNo, page: String(page) })
  return fetchApi<components['schemas']['SeedMaterialTraceItem'][]>(
    `/api/v1/production/seed-cultures/material-trace?${sp}`,
  )
}

export async function createSeedCulture(data: SeedCultureCreate) {
  const res = await fetchApi<SeedCultureRecord>('/api/v1/production/seed-cultures', {
    method: 'POST', body: JSON.stringify(data),
  })
  revalidatePath('/production/batches/workshop/101-1')
  return res
}

export async function updateSeedCulture(id: string, data: SeedCultureUpdate) {
  const res = await fetchApi<SeedCultureRecord>(`/api/v1/production/seed-cultures/${id}`, {
    method: 'PUT', body: JSON.stringify(data),
  })
  revalidatePath('/production/batches/workshop/101-1')
  return res
}

export async function deleteSeedCulture(id: string) {
  const res = await fetchApi<null>(`/api/v1/production/seed-cultures/${id}`, { method: 'DELETE' })
  revalidatePath('/production/batches/workshop/101-1')
  return res
}

export async function getPersonMonthly(params: { month: string; product_name?: string }) {
  const sp = new URLSearchParams({ month: params.month })
  if (params.product_name) sp.set('product_name', params.product_name)
  return fetchApi<PersonMonthlyRow[]>(`/api/v1/production/seed-cultures/person-monthly?${sp.toString()}`)
}

// ── 菌种排产（从发酵排产 Excel 的配/传行解析） ──

export interface SeedScheduleTask {
  id: string
  product_name: string
  task_date: string
  task_type: 'media' | 'transfer' | 'inoculation'
  label: string
  batch_no: string
  quantity: number | null
}

export async function getSeedSchedule(productName: string) {
  const sp = new URLSearchParams({ product_name: productName })
  return fetchApi<SeedScheduleTask[]>(`/api/v1/production/seed-culture-schedule?${sp.toString()}`)
}

export async function generateSeedSchedule(productName: string) {
  const res = await fetchApi<{ created: number; kept_done: number }>(
    '/api/v1/production/seed-culture-schedule/generate',
    { method: 'POST', body: JSON.stringify({ product_name: productName }) },
  )
  revalidatePath('/production/batches/workshop/101-1')
  return res
}
