'use server'

import { getServerApiBaseUrl } from '@/lib/server-api'
import { revalidatePath } from 'next/cache'
import { getAuthHeaders } from '@/lib/auth'
import { requireActionResponse, serverActionResult } from '@/lib/server-action-result'
import { uncertainWriteMessage } from '@/lib/user-error'
import { ResearchProjectCreate, ResearchProjectUpdate } from '@/types/rd'
import type { ResearchProjectFilters, ResearchProjectListResponse, RouteFilters, RouteListResponse } from '@/types/rd'
import type { PilotWorkflow, PilotWorkflowFilters, PilotWorkflowListResponse } from '@/types/pilot-workflow'

const API_BASE_URL = getServerApiBaseUrl()

async function actionFetch<T>(url: string, options?: RequestInit): Promise<T | null> {
  const response = await fetch(url, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...options?.headers,
      ...await getAuthHeaders(),
    },
  })
  if (!response.ok) {
    const errorBody = await response.text().catch(() => '')
    let errorMessage = `请求失败: ${response.status} ${response.statusText}`
    try {
      const errorJson = JSON.parse(errorBody)
      if (errorJson.message) errorMessage = errorJson.message
    } catch {}
    throw new Error(errorMessage)
  }
  if (response.status === 204) return null
  const result = await response.json()
  return result.data
}

export async function createResearchProject(data: ResearchProjectCreate) {
  const result = await actionFetch(`${API_BASE_URL}/api/v1/research/projects`, {
    method: 'POST',
    body: JSON.stringify(data),
  })
  revalidatePath('/rd')
  return result
}

export async function updateResearchProject(projectId: string, data: ResearchProjectUpdate) {
  const result = await actionFetch(`${API_BASE_URL}/api/v1/research/projects/${encodeURIComponent(projectId)}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
  revalidatePath('/rd')
  return result
}

export async function deleteResearchProject(projectId: string) {
  await actionFetch(`${API_BASE_URL}/api/v1/research/projects/${encodeURIComponent(projectId)}`, {
    method: 'DELETE',
  })
  revalidatePath('/rd')
}

// ===== Pilot Workflow Server Actions =====

export async function createPilotWorkflow(data: {
  product_name: string
  scale_up_ratio: number
  equipment_type: string
  equipment_volume: number
  project_id?: string
  input_context?: Record<string, unknown>
}) {
  const result = await actionFetch(`${API_BASE_URL}/api/v1/research/pilot/workflow`, {
    method: 'POST',
    body: JSON.stringify(data),
  })
  revalidatePath('/rd/pilot-workflow')
  return result
}

export async function startPilotWorkflow(workflowId: string) {
  const result = await actionFetch(`${API_BASE_URL}/api/v1/research/pilot/workflow/${encodeURIComponent(workflowId)}/start`, {
    method: 'POST',
  })
  revalidatePath(`/rd/pilot-workflow/${workflowId}`)
  revalidatePath('/rd/pilot-workflow')
  return result
}

export async function approvePilotWorkflowStep(workflowId: string) {
  return pilotWorkflowWrite('approve', '中试步骤确认', workflowId)
}

function pilotWorkflowWrite(operation: 'approve' | 'upload', label: string, workflowId: string, formData?: FormData) {
  return serverActionResult(`research.pilotWorkflow.${operation}`, async (): Promise<unknown> => {
    const id = encodeURIComponent(workflowId)
    const headers = { ...await getAuthHeaders() }
    if (formData) delete headers['Content-Type']
    const response = await fetch(`${API_BASE_URL}/api/v1/research/pilot/workflow/${id}/${operation}`, {
      method: 'POST',
      headers,
      body: formData,
    })
    await requireActionResponse(response)
    const payload = await response.json()
    revalidatePath(`/rd/pilot-workflow/${id}`)
    if (operation === 'approve') revalidatePath('/rd/pilot-workflow')
    return payload.data
  }, uncertainWriteMessage(label))
}

export async function uploadPilotWorkflowDocument(workflowId: string, file: File) {
  const formData = new FormData()
  formData.append('file', file)

  return pilotWorkflowWrite('upload', '中试文档上传', workflowId, formData)
}

export async function deletePilotWorkflow(workflowId: string) {
  await actionFetch(`${API_BASE_URL}/api/v1/research/pilot/workflow/${encodeURIComponent(workflowId)}`, {
    method: 'DELETE',
  })
  revalidatePath('/rd/pilot-workflow')
}

// ─── Server-side fetch functions (for Server Components) ───

async function readList<T>(path: string, params: URLSearchParams) {
  const response = await fetch(`${API_BASE_URL}/api/v1/research/${path}?${params}`, {
    headers: await getAuthHeaders(), cache: 'no-store',
  })
  await requireActionResponse(response)
  const { data, meta } = await response.json()
  if (!Array.isArray(data) || !Number.isInteger(meta?.total) ||
    !Number.isInteger(meta.page) || !Number.isInteger(meta.page_size)) {
    throw new Error('研发列表响应格式错误')
  }
  const items: T[] = data
  return { items, total: Number(meta.total), page: Number(meta.page), page_size: Number(meta.page_size) }
}

export async function fetchResearchProjects(params: ResearchProjectFilters = {}): Promise<ResearchProjectListResponse> {
  const searchParams = new URLSearchParams()
  if (params.keyword) searchParams.set('keyword', params.keyword)
  if (params.status) searchParams.set('status', params.status)
  searchParams.set('page', String(params.page || 1))
  searchParams.set('page_size', String(params.page_size || 20))

  return readList<ResearchProjectListResponse['items'][number]>('projects', searchParams)
}

export async function fetchRoutes(params: RouteFilters = {}): Promise<RouteListResponse> {
  const searchParams = new URLSearchParams()
  if (params.project_id) searchParams.set('project_id', params.project_id)
  if (params.status) searchParams.set('status', params.status)
  if (params.keyword) searchParams.set('keyword', params.keyword)
  searchParams.set('page', String(params.page || 1))
  searchParams.set('page_size', String(params.page_size || 20))

  return readList<RouteListResponse['items'][number]>('routes', searchParams)
}

export async function fetchPilotWorkflows(params: PilotWorkflowFilters = {}): Promise<PilotWorkflowListResponse> {
  const searchParams = new URLSearchParams()
  if (params.status) searchParams.set('status', params.status)
  if (params.keyword) searchParams.set('keyword', params.keyword)
  searchParams.set('page', String(params.page || 1))
  searchParams.set('page_size', String(params.page_size || 20))

  return readList<PilotWorkflowListResponse['items'][number]>('pilot/workflow', searchParams)
}

export async function fetchPilotWorkflow(workflowId: string): Promise<PilotWorkflow> {
  const res = await fetch(`${API_BASE_URL}/api/v1/research/pilot/workflow/${encodeURIComponent(workflowId)}`, {
    headers: await getAuthHeaders(),
    cache: 'no-store',
  })
  if (!res.ok) throw new Error('获取中试工作流详情失败')
  const json = await res.json()
  return json.data
}
