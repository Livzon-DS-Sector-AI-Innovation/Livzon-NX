'use server'

import { revalidatePath } from 'next/cache'
import { getAuthHeaders } from '@/lib/auth'
import type {
  Batch,
  BatchMaterial,
  ProductionPlan,
  ProcessSpec,
  ProcessStep,
  ProcessParameter,
  ProductionRecord,
  MaterialBalance,
  FermentationRecord,
  BatchFormData,
  BatchMaterialFormData,
  ProductionPlanFormData,
  ProcessSpecFormData,
  ProcessStepFormData,
  ProcessParameterFormData,
  ProductionRecordFormData,
  FermentationFormData,
  FermentationQueryParams,
  BatchQueryParams,
  PlanQueryParams,
  PlanMonthlySummary,
  ProcessSpecQueryParams,
  ApiResponse,
  ScheduleExcelArchive,
  ScheduleValidationReport,
  ScheduleConstraintSettings,
  ScheduleDraftParams,
  ScheduleDraftResult,
  ScheduleDraftRecord,
  ScheduleAnomalyInput,
  ScheduleAnomalyRecord,
  ScheduleAnomalyUpdateInput,
  ScheduleDailyOverview,
  ScheduleTodos,
  FermentationBatchActual,
  FermentationBatchActualFormData,
  ProductionSummary,
  SalesPlanDetail,
} from '@/types/production'

const API_BASE = process.env.API_BASE_URL || 'http://localhost:8000'

// ============ Helper Functions ============

async function fetchApi<T>(
  endpoint: string,
  options?: RequestInit
): Promise<ApiResponse<T>> {
  const authHeaders = await getAuthHeaders()
  const { headers: optHeaders, ...restOptions } = options || {}
  const response = await fetch(`${API_BASE}${endpoint}`, {
    headers: {
      ...authHeaders,
      ...optHeaders,
    },
    ...restOptions,
  })
  return response.json()
}

// ============ Batch Actions ============

export async function getBatches(params: BatchQueryParams = {}) {
  const searchParams = new URLSearchParams()
  if (params.page) searchParams.set('page', String(params.page))
  if (params.page_size) searchParams.set('page_size', String(params.page_size))
  if (params.status) searchParams.set('status', params.status)
  if (params.product_code) searchParams.set('product_code', params.product_code)
  if (params.batch_no) searchParams.set('batch_no', params.batch_no)

  const queryString = searchParams.toString()
  const endpoint = `/api/v1/production/batches${queryString ? `?${queryString}` : ''}`
  return fetchApi<Batch[]>(endpoint)
}

export async function getBatch(id: string) {
  return fetchApi<Batch>(`/api/v1/production/batches/${id}`)
}

export async function createBatch(data: BatchFormData) {
  const response = await fetchApi<Batch>('/api/v1/production/batches', {
    method: 'POST',
    body: JSON.stringify(data),
  })
  revalidatePath('/production/batches')
  return response
}

export async function updateBatch(id: string, data: Partial<BatchFormData>) {
  const response = await fetchApi<Batch>(`/api/v1/production/batches/${id}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
  revalidatePath('/production/batches')
  return response
}

export async function updateBatchStatus(id: string, status: string) {
  const response = await fetchApi<Batch>(`/api/v1/production/batches/${id}/status`, {
    method: 'PUT',
    body: JSON.stringify({ status }),
  })
  revalidatePath('/production/batches')
  return response
}

export async function deleteBatch(id: string) {
  const response = await fetchApi<null>(`/api/v1/production/batches/${id}`, {
    method: 'DELETE',
  })
  revalidatePath('/production/batches')
  return response
}

// ============ Batch Material Actions ============

export async function getBatchMaterials(batchId: string) {
  return fetchApi<BatchMaterial[]>(`/api/v1/production/batches/${batchId}/materials`)
}

export async function addBatchMaterial(batchId: string, data: BatchMaterialFormData) {
  const response = await fetchApi<BatchMaterial>(`/api/v1/production/batches/${batchId}/materials`, {
    method: 'POST',
    body: JSON.stringify(data),
  })
  revalidatePath(`/production/batches/${batchId}`)
  return response
}

export async function updateBatchMaterial(id: string, data: Partial<BatchMaterialFormData>) {
  return fetchApi<BatchMaterial>(`/api/v1/production/materials/${id}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
}

export async function deleteBatchMaterial(id: string) {
  return fetchApi<null>(`/api/v1/production/materials/${id}`, {
    method: 'DELETE',
  })
}

// ============ Production Plan Actions ============

// 生产汇总：五产线发酵/提炼关键指标（date 默认今天，按扎帐周期取数）
export async function getProductionSummary(date?: string) {
  const query = date ? `?date=${date}` : ''
  return fetchApi<ProductionSummary>(
    `/api/v1/production/production-summary${query}`,
  )
}

export async function getPlans(params: PlanQueryParams = {}) {
  const searchParams = new URLSearchParams()
  if (params.page) searchParams.set('page', String(params.page))
  if (params.page_size) searchParams.set('page_size', String(params.page_size))
  if (params.product_name) searchParams.set('product_name', params.product_name)
  if (params.workshop) searchParams.set('workshop', params.workshop)
  if (params.month) searchParams.set('month', params.month)

  const queryString = searchParams.toString()
  const endpoint = `/api/v1/production/plans${queryString ? `?${queryString}` : ''}`
  return fetchApi<ProductionPlan[]>(endpoint)
}

export async function getPlanMonthlySummary(month: string) {
  const endpoint = `/api/v1/production/plans/monthly-summary?month=${encodeURIComponent(month)}`
  return fetchApi<PlanMonthlySummary[]>(endpoint)
}

// ============ Sales Plan (产销计划 · 销售计划执行表) ============

export async function getSalesPlanDetails(
  params: {
    page?: number
    page_size?: number
    product_name?: string
    month?: string
  } = {},
) {
  const searchParams = new URLSearchParams()
  if (params.page) searchParams.set('page', String(params.page))
  if (params.page_size) searchParams.set('page_size', String(params.page_size))
  if (params.product_name)
    searchParams.set('product_name', params.product_name)
  if (params.month) searchParams.set('month', params.month)
  const query = searchParams.toString()
  return fetchApi<SalesPlanDetail[]>(
    `/api/v1/production/sales-plan-details${query ? `?${query}` : ''}`,
  )
}

export async function getPlan(id: string) {
  return fetchApi<ProductionPlan>(`/api/v1/production/plans/${id}`)
}

export async function createPlan(data: ProductionPlanFormData) {
  const response = await fetchApi<ProductionPlan>('/api/v1/production/plans', {
    method: 'POST',
    body: JSON.stringify(data),
  })
  revalidatePath('/production/plan')
  return response
}

export async function updatePlan(id: string, data: Partial<ProductionPlanFormData>) {
  const response = await fetchApi<ProductionPlan>(`/api/v1/production/plans/${id}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
  revalidatePath('/production/plan')
  return response
}

export async function deletePlan(id: string) {
  const response = await fetchApi<null>(`/api/v1/production/plans/${id}`, {
    method: 'DELETE',
  })
  revalidatePath('/production/plan')
  return response
}

// ============ Process Spec Actions ============

export async function getProcessSpecs(params: ProcessSpecQueryParams = {}) {
  const searchParams = new URLSearchParams()
  if (params.page) searchParams.set('page', String(params.page))
  if (params.page_size) searchParams.set('page_size', String(params.page_size))
  if (params.status) searchParams.set('status', params.status)
  if (params.product_code) searchParams.set('product_code', params.product_code)

  const queryString = searchParams.toString()
  const endpoint = `/api/v1/production/process-specs${queryString ? `?${queryString}` : ''}`
  return fetchApi<ProcessSpec[]>(endpoint)
}

export async function getProcessSpec(id: string) {
  return fetchApi<ProcessSpec>(`/api/v1/production/process-specs/${id}`)
}

export async function createProcessSpec(data: ProcessSpecFormData) {
  const response = await fetchApi<ProcessSpec>('/api/v1/production/process-specs', {
    method: 'POST',
    body: JSON.stringify(data),
  })
  revalidatePath('/production/process')
  return response
}

export async function updateProcessSpec(id: string, data: Partial<ProcessSpecFormData>) {
  const response = await fetchApi<ProcessSpec>(`/api/v1/production/process-specs/${id}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
  revalidatePath('/production/process')
  return response
}

export async function deleteProcessSpec(id: string) {
  const response = await fetchApi<null>(`/api/v1/production/process-specs/${id}`, {
    method: 'DELETE',
  })
  revalidatePath('/production/process')
  return response
}

// ============ Process Step Actions ============

export async function getProcessSteps(specId: string) {
  return fetchApi<ProcessStep[]>(`/api/v1/production/process-specs/${specId}/steps`)
}

export async function createProcessStep(data: ProcessStepFormData & { spec_id: string }) {
  const response = await fetchApi<ProcessStep>('/api/v1/production/steps', {
    method: 'POST',
    body: JSON.stringify(data),
  })
  revalidatePath(`/production/process/${data.spec_id}`)
  return response
}

export async function updateProcessStep(id: string, data: Partial<ProcessStepFormData>) {
  return fetchApi<ProcessStep>(`/api/v1/production/steps/${id}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
}

export async function deleteProcessStep(id: string) {
  return fetchApi<null>(`/api/v1/production/steps/${id}`, {
    method: 'DELETE',
  })
}

// ============ Process Parameter Actions ============

export async function getProcessParameters(stepId: string) {
  return fetchApi<ProcessParameter[]>(`/api/v1/production/steps/${stepId}/parameters`)
}

export async function createProcessParameter(data: ProcessParameterFormData & { step_id: string }) {
  const response = await fetchApi<ProcessParameter>('/api/v1/production/parameters', {
    method: 'POST',
    body: JSON.stringify(data),
  })
  revalidatePath(`/production/process`)
  return response
}

export async function updateProcessParameter(id: string, data: ProcessParameterFormData) {
  const response = await fetchApi<ProcessParameter>(`/api/v1/production/parameters/${id}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
  revalidatePath(`/production/process`)
  return response
}

export async function deleteProcessParameter(id: string) {
  return fetchApi<null>(`/api/v1/production/parameters/${id}`, {
    method: 'DELETE',
  })
}

// ============ Production Record Actions ============

export async function getProductionRecords(batchId: string, page = 1, pageSize = 100) {
  return fetchApi<ProductionRecord[]>(
    `/api/v1/production/batches/${batchId}/records?page=${page}&page_size=${pageSize}`
  )
}

export async function createProductionRecord(data: ProductionRecordFormData & { batch_id: string }) {
  const response = await fetchApi<ProductionRecord>('/api/v1/production/records', {
    method: 'POST',
    body: JSON.stringify(data),
  })
  revalidatePath(`/production/records`)
  return response
}

export async function updateProductionRecord(id: string, data: Partial<ProductionRecordFormData>) {
  return fetchApi<ProductionRecord>(`/api/v1/production/records/${id}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
}

export async function deleteProductionRecord(id: string) {
  return fetchApi<null>(`/api/v1/production/records/${id}`, {
    method: 'DELETE',
  })
}

// ============ Material Balance Actions ============

export async function getMaterialBalance(batchId: string) {
  return fetchApi<MaterialBalance>(`/api/v1/production/batches/${batchId}/balance`)
}

export async function calculateMaterialBalance(batchId: string, minBalanceRate = 95.0) {
  const response = await fetchApi<MaterialBalance>(
    `/api/v1/production/batches/${batchId}/balance/calculate?min_balance_rate=${minBalanceRate}`,
    { method: 'POST' }
  )
  revalidatePath(`/production/balance`)
  return response
}

// ============ Fermentation Record Actions ============

export async function getFermentationRecords(params: FermentationQueryParams = {}) {
  const searchParams = new URLSearchParams()
  if (params.page) searchParams.set('page', String(params.page))
  if (params.page_size) searchParams.set('page_size', String(params.page_size))
  if (params.product_name) searchParams.set('product_name', params.product_name)
  if (params.batch_no) searchParams.set('batch_no', params.batch_no)
  if (params.status) searchParams.set('status', params.status)
  if (params.fermenter) searchParams.set('fermenter', params.fermenter)

  const queryString = searchParams.toString()
  const endpoint = `/api/v1/production/fermentation${queryString ? `?${queryString}` : ''}`
  return fetchApi<FermentationRecord[]>(endpoint, { cache: 'no-store' })
}

export async function getFermentationRecord(id: string) {
  return fetchApi<FermentationRecord>(`/api/v1/production/fermentation/${id}`)
}

export async function createFermentationRecord(data: FermentationFormData) {
  const body = JSON.stringify(data)
  const response = await fetchApi<FermentationRecord>('/api/v1/production/fermentation', {
    method: 'POST',
    body,
  })
  revalidatePath('/production/fermentation')
  return response
}

export async function updateFermentationRecord(id: string, data: Partial<FermentationFormData>) {
  const response = await fetchApi<FermentationRecord>(`/api/v1/production/fermentation/${id}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  })
  revalidatePath('/production/fermentation')
  return response
}

export async function updateFermentationStatus(id: string, status: string) {
  const response = await fetchApi<FermentationRecord>(`/api/v1/production/fermentation/${id}/status`, {
    method: 'PUT',
    body: JSON.stringify({ status }),
  })
  revalidatePath('/production/fermentation')
  return response
}

export async function deleteFermentationRecord(id: string) {
  const response = await fetchApi<null>(`/api/v1/production/fermentation/${id}`, {
    method: 'DELETE',
  })
  revalidatePath('/production/fermentation')
  return response
}
// ============ 排产计划 Excel 存档 Actions ============

export interface UploadScheduleExcelOptions {
  /** 以新文件修正「今天之前」的历史列（需 production:schedule-archive 权限） */
  allowHistoryFix?: boolean
  /** 历史修正原因（修正时后端必填） */
  historyFixReason?: string
}

export async function uploadScheduleExcel(
  formData: FormData,
  product = 'FA',
  options?: UploadScheduleExcelOptions,
) {
  if (options?.allowHistoryFix) {
    formData.append('allow_history_fix', 'true')
  }
  if (options?.historyFixReason) {
    formData.append('history_fix_reason', options.historyFixReason)
  }
  const authHeaders = await getAuthHeaders()
  // multipart boundary 必须由运行时生成，剔除通用 JSON Content-Type
  delete authHeaders['Content-Type']
  const response = await fetch(
    `${API_BASE}/api/v1/production/schedule-excel?product=${encodeURIComponent(product)}`,
    {
      method: 'POST',
      headers: authHeaders,
      body: formData,
    },
  )
  return response.json()
}

/** 从飞书排产表同步生成 DR 排产存档（与 Excel 上传等价的存档管道） */
export async function syncScheduleFromFeishu(product = 'DR') {
  const authHeaders = await getAuthHeaders()
  const response = await fetch(
    `${API_BASE}/api/v1/production/schedule-excel/feishu-sync?product=${encodeURIComponent(product)}`,
    {
      method: 'POST',
      headers: authHeaders,
    },
  )
  return response.json()
}

/** 读取排产飞书同步配置（当前表格 token 与选定工作表） */
export async function getScheduleFeishuSyncConfig() {
  const authHeaders = await getAuthHeaders()
  const response = await fetch(
    `${API_BASE}/api/v1/production/schedule-excel/feishu-sync/config`,
    { headers: authHeaders },
  )
  return response.json()
}

/** 读取排产飞书表格的工作表列表（供同步设置下拉选择；凭据可选覆盖） */
export async function listScheduleFeishuSyncSheets(
  spreadsheet: string,
  appId?: string,
  appSecret?: string,
) {
  const authHeaders = await getAuthHeaders()
  const params = new URLSearchParams({ spreadsheet: encodeURIComponent(spreadsheet) })
  if (appId) params.set('app_id', appId)
  if (appSecret) params.set('app_secret', appSecret)
  const response = await fetch(
    `${API_BASE}/api/v1/production/schedule-excel/feishu-sync/sheets?${params.toString()}`,
    { headers: authHeaders },
  )
  return response.json()
}

/** 保存排产飞书同步配置（应用凭据 + 表格 token + 选定工作表） */
export async function saveScheduleFeishuSyncConfig(
  appId: string,
  spreadsheet: string,
  sheetId: string,
  appSecret?: string,
) {
  const authHeaders = await getAuthHeaders()
  const response = await fetch(
    `${API_BASE}/api/v1/production/schedule-excel/feishu-sync/config`,
    {
      method: 'POST',
      headers: { ...authHeaders, 'Content-Type': 'application/json' },
      body: JSON.stringify({
        app_id: appId,
        spreadsheet,
        sheet_id: sheetId,
        app_secret: appSecret || '',
      }),
    },
  )
  return response.json()
}

export async function getScheduleExcelArchives(
  page = 1,
  pageSize = 50,
  product = 'FA',
) {
  const queryString = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
    product,
  }).toString()
  return fetchApi<ScheduleExcelArchive[]>(
    `/api/v1/production/schedule-excel?${queryString}`,
  )
}

export async function getScheduleExcelArchive(id: string) {
  return fetchApi<ScheduleExcelArchive>(
    `/api/v1/production/schedule-excel/${id}`,
  )
}

export async function deleteScheduleExcelArchive(id: string) {
  const response = await fetch(
    `${API_BASE}/api/v1/production/schedule-excel/${id}`,
    {
      method: 'DELETE',
      headers: await getAuthHeaders(),
    },
  )
  return response.json()
}

// ============ 排产校验 Actions（当前仅 FA） ============

export async function getScheduleValidation(archiveId: string) {
  return fetchApi<ScheduleValidationReport>(
    `/api/v1/production/schedule-excel/${archiveId}/validation`,
  )
}

export async function getScheduleConstraints(product = 'FA') {
  return fetchApi<ScheduleConstraintSettings>(
    `/api/v1/production/schedule-constraints?product=${encodeURIComponent(product)}`,
  )
}

export async function saveScheduleConstraints(
  settings: ScheduleConstraintSettings,
  product = 'FA',
) {
  const response = await fetch(
    `${API_BASE}/api/v1/production/schedule-constraints?product=${encodeURIComponent(product)}`,
    {
      method: 'POST',
      headers: { ...(await getAuthHeaders()), 'Content-Type': 'application/json' },
      body: JSON.stringify({
        standard_cycle_hours: settings.standard_cycle_hours ?? null,
        cycle_tolerance_hours: settings.cycle_tolerance_hours ?? null,
        max_cycle_hours: settings.max_cycle_hours ?? null,
        turnaround_hours: settings.turnaround_hours ?? null,
        monthly_dump_target: settings.monthly_dump_target ?? null,
      }),
    },
  )
  return response.json()
}

// ============ 自动排产草稿 Actions（当前仅 FA） ============

export async function generateScheduleDraft(params: ScheduleDraftParams) {
  return fetchApi<ScheduleDraftResult>(
    '/api/v1/production/schedule-drafts/generate',
    {
      method: 'POST',
      body: JSON.stringify({
        period_start: params.period_start ?? null,
        period_end: params.period_end ?? null,
        batch_start_no: params.batch_start_no ?? null,
        skip_dates: params.skip_dates ?? [],
        tank_blocks: params.tank_blocks ?? [],
      }),
    },
  )
}

/** 导出草稿 Excel：服务端生成字节流，浏览器侧用 lib/download.ts 下载 */
export async function exportScheduleDraft(
  params: ScheduleDraftParams,
): Promise<{ bytes: ArrayBuffer; filename: string }> {
  const response = await fetch(
    `${API_BASE}/api/v1/production/schedule-drafts/export`,
    {
      method: 'POST',
      headers: { ...(await getAuthHeaders()), 'Content-Type': 'application/json' },
      body: JSON.stringify({
        period_start: params.period_start ?? null,
        period_end: params.period_end ?? null,
        batch_start_no: params.batch_start_no ?? null,
        skip_dates: params.skip_dates ?? [],
        tank_blocks: params.tank_blocks ?? [],
      }),
    },
  )
  if (!response.ok) {
    let message = '导出失败'
    try {
      const payload = await response.json()
      message = payload?.message || payload?.detail || message
    } catch {
      // 非 JSON 响应沿用默认提示
    }
    throw new Error(message)
  }
  const disposition = response.headers.get('content-disposition')
  const star = disposition?.match(/filename\*=(?:UTF-8|utf-8)''([^;]+)/)
  const filename = star
    ? decodeURIComponent(star[1].replace(/"/g, ''))
    : `FA排产草稿.xlsx`
  return { bytes: await response.arrayBuffer(), filename }
}

export async function getScheduleDraftRecords(page = 1, pageSize = 20) {
  return fetchApi<ScheduleDraftRecord[]>(
    `/api/v1/production/schedule-drafts/records?page=${page}&page_size=${pageSize}`,
  )
}

export async function getScheduleDraftRecord(id: string) {
  return fetchApi<ScheduleDraftRecord>(
    `/api/v1/production/schedule-drafts/records/${id}`,
  )
}

export async function deleteScheduleDraftRecord(id: string) {
  const response = await fetch(
    `${API_BASE}/api/v1/production/schedule-drafts/records/${id}`,
    {
      method: 'DELETE',
      headers: await getAuthHeaders(),
    },
  )
  return response.json()
}

/** 下载历史记录导出的 Excel 原件（浏览器侧触发下载） */
export async function downloadScheduleDraftRecordFile(
  id: string,
): Promise<{ bytes: ArrayBuffer; filename: string } | null> {
  const response = await fetch(
    `${API_BASE}/api/v1/production/schedule-drafts/records/${id}/file`,
    { headers: await getAuthHeaders() },
  )
  if (response.status === 404) return null
  if (!response.ok) throw new Error('下载草稿文件失败')
  const disposition = response.headers.get('content-disposition')
  const star = disposition?.match(/filename\*=(?:UTF-8|utf-8)''([^;]+)/)
  const plain = disposition?.match(/filename="?([^";]+)"?/)
  const filename = star
    ? decodeURIComponent(star[1].replace(/"/g, ''))
    : plain?.[1] || 'FA排产草稿.xlsx'
  return { bytes: await response.arrayBuffer(), filename }
}

// ============ 发酵车间看板 Actions ============

export async function getFermentationBoard(date?: string, product = 'FA') {
  const params = new URLSearchParams({ product })
  if (date) params.set('date', date)
  const response = await fetch(
    `${API_BASE}/api/v1/production/fermentation-board?${params.toString()}`,
    { headers: await getAuthHeaders(), cache: 'no-store' },
  )
  return response.json()
}

// ============ FL 氟苯尼考看板 Actions ============

export async function getFlBoard(month?: string) {
  const params = new URLSearchParams()
  if (month) params.set('month', month)
  const qs = params.toString()
  const response = await fetch(
    `${API_BASE}/api/v1/production/fl-board${qs ? `?${qs}` : ''}`,
    { headers: await getAuthHeaders(), cache: 'no-store' },
  )
  return response.json()
}

export async function markTankMaintenance(
  tankNo: string,
  reason: string,
  expectedRecoveryDate?: string | null,
) {
  const response = await fetch(
    `${API_BASE}/api/v1/production/tank-maintenance`,
    {
      method: 'POST',
      headers: { ...(await getAuthHeaders()), 'Content-Type': 'application/json' },
      body: JSON.stringify({
        tank_no: tankNo,
        reason,
        expected_recovery_date: expectedRecoveryDate ?? null,
      }),
    },
  )
  return response.json()
}

export async function removeTankMaintenance(itemId: string) {
  const response = await fetch(
    `${API_BASE}/api/v1/production/tank-maintenance/${itemId}`,
    { method: 'DELETE', headers: await getAuthHeaders() },
  )
  return response.json()
}

// ============ Fermentation Batch Actuals ============

export async function getFermentationBatchActuals(
  periodStart?: string,
  periodEnd?: string,
  product = 'FA',
): Promise<ApiResponse<FermentationBatchActual[]>> {
  const params = new URLSearchParams()
  if (periodStart) params.set('period_start', periodStart)
  if (periodEnd) params.set('period_end', periodEnd)
  params.set('product', product)
  const qs = params.toString()
  const response = await fetch(
    `${API_BASE}/api/v1/production/fermentation-batch-actuals${qs ? `?${qs}` : ''}`,
    { headers: await getAuthHeaders() },
  )
  return response.json()
}

export async function upsertFermentationBatchActual(
  data: FermentationBatchActualFormData,
  product = 'FA',
): Promise<ApiResponse<FermentationBatchActual>> {
  const response = await fetch(
    `${API_BASE}/api/v1/production/fermentation-batch-actuals?product=${encodeURIComponent(product)}`,
    {
      method: 'POST',
      headers: { ...(await getAuthHeaders()), 'Content-Type': 'application/json' },
      // 仅透传调用方显式给出的字段：后端按显式字段做部分更新与工段权限校验
      body: JSON.stringify({
        batch_no: data.batch_no,
        ...(data.dump_date !== undefined
          ? { dump_date: data.dump_date || null }
          : {}),
        ...(data.inoculated_at !== undefined
          ? { inoculated_at: data.inoculated_at || null }
          : {}),
        ...(data.dumped_at !== undefined
          ? { dumped_at: data.dumped_at || null }
          : {}),
        ...(data.yield_kg !== undefined ? { yield_kg: data.yield_kg ?? null } : {}),
        ...(data.extract_kg !== undefined
          ? { extract_kg: data.extract_kg ?? null }
          : {}),
        ...(data.remark !== undefined ? { remark: data.remark || null } : {}),
      }),
    },
  )
  return response.json()
}

export async function deleteFermentationBatchActual(itemId: string) {
  const response = await fetch(
    `${API_BASE}/api/v1/production/fermentation-batch-actuals/${itemId}`,
    { method: 'DELETE', headers: await getAuthHeaders() },
  )
  return response.json()
}

export async function setFermentationMonthCapacity(
  plannedCapacityKg: number | null,
  product = 'FA',
) {
  const response = await fetch(
    `${API_BASE}/api/v1/production/fermentation-month-capacity?product=${encodeURIComponent(product)}`,
    {
      method: 'POST',
      headers: { ...(await getAuthHeaders()), 'Content-Type': 'application/json' },
      body: JSON.stringify({ planned_capacity_kg: plannedCapacityKg }),
    },
  )
  return response.json()
}

// ============ Production Line Status (产线停产状态) ============

export async function getProductionLineStatus() {
  const response = await fetch(
    `${API_BASE}/api/v1/production/production-line-status`,
    { headers: await getAuthHeaders() },
  )
  return response.json()
}

export async function setProductionLineStatus(
  halted: boolean,
  product: string,
  reason?: string,
) {
  const response = await fetch(
    `${API_BASE}/api/v1/production/production-line-status?product=${encodeURIComponent(product)}`,
    {
      method: 'POST',
      headers: { ...(await getAuthHeaders()), 'Content-Type': 'application/json' },
      body: JSON.stringify({ halted, reason: reason?.trim() || undefined }),
    },
  )
  return response.json()
}

export interface LineHaltEvent {
  product_code: string
  halted: boolean
  reason: string | null
  operator_name: string | null
  created_at: string | null
}

export async function getLineHaltEvents(product?: string, limit = 20) {
  const params = new URLSearchParams()
  if (product) params.set('product', product)
  params.set('limit', String(limit))
  const response = await fetch(
    `${API_BASE}/api/v1/production/production-line-status/events?${params.toString()}`,
    { headers: await getAuthHeaders() },
  )
  return response.json()
}

// ============ Board Preferences Actions（按账户持久化的看板个人偏好） ============

export interface ProductionBoardPreferences {
  /** 平均单产口径：true=含中试（总产量÷大罐批数）false=不含中试（大罐批均值） */
  avg_pilot_incl: boolean
  /** 含中试模式下的平均线标签后缀；空串=无后缀 */
  avg_note: string
}

export async function getProductionBoardPreferences() {
  return fetchApi<ProductionBoardPreferences>(
    '/api/v1/production/board-preferences',
  )
}

export async function saveProductionBoardPreferences(
  pref: ProductionBoardPreferences,
) {
  return fetchApi<ProductionBoardPreferences>(
    '/api/v1/production/board-preferences',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(pref),
    },
  )
}

// ============ 排产异常记录 ============

export interface ScheduleAnomalyQueryParams {
  product: string
  page?: number
  page_size?: number
  batch_no?: string
  anomaly_type?: string
  date_from?: string
  date_to?: string
  /** 是否包含已作废记录（默认不含） */
  include_voided?: boolean
}

export async function getScheduleAnomalies(params: ScheduleAnomalyQueryParams) {
  const searchParams = new URLSearchParams()
  searchParams.set('product', params.product)
  if (params.page) searchParams.set('page', String(params.page))
  if (params.page_size) searchParams.set('page_size', String(params.page_size))
  if (params.batch_no) searchParams.set('batch_no', params.batch_no)
  if (params.anomaly_type) searchParams.set('anomaly_type', params.anomaly_type)
  if (params.date_from) searchParams.set('date_from', params.date_from)
  if (params.date_to) searchParams.set('date_to', params.date_to)
  if (params.include_voided) searchParams.set('include_voided', 'true')
  return fetchApi<ScheduleAnomalyRecord[]>(
    `/api/v1/production/schedule-anomalies?${searchParams.toString()}`,
  )
}

export async function createScheduleAnomaly(data: ScheduleAnomalyInput) {
  const response = await fetchApi<ScheduleAnomalyRecord>(
    '/api/v1/production/schedule-anomalies',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    },
  )
  revalidatePath('/production/anomalies')
  return response
}

/** 修改异常登记：产品不可改，其余字段整体替换 */
export async function updateScheduleAnomaly(
  id: string,
  data: ScheduleAnomalyUpdateInput,
) {
  const response = await fetchApi<ScheduleAnomalyRecord>(
    `/api/v1/production/schedule-anomalies/${id}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    },
  )
  revalidatePath('/production/anomalies')
  return response
}

/** 作废异常登记：保留记录与作废原因，不做物理删除 */
export async function voidScheduleAnomaly(id: string, voidReason: string) {
  const response = await fetchApi<ScheduleAnomalyRecord>(
    `/api/v1/production/schedule-anomalies/${id}/void`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ void_reason: voidReason }),
    },
  )
  revalidatePath('/production/anomalies')
  return response
}

// ============ 排产按日期汇总 ============

export interface ScheduleDailyQueryParams {
  batch_no?: string
  tank_no?: string
  seed_tank_no?: string
  ferment_tank_no?: string
  only_pending?: boolean
  hide_blank?: boolean
  product: string
  /** YYYY-MM-DD */
  date_from?: string
  /** YYYY-MM-DD，起止日期都省略时查询全部历史 */
  date_to?: string
}

export async function getScheduleDailySummary(params: ScheduleDailyQueryParams) {
  const searchParams = new URLSearchParams()
  searchParams.set('product', params.product)
  if (params.date_from) searchParams.set('date_from', params.date_from)
  if (params.date_to) searchParams.set('date_to', params.date_to)
  if (params.batch_no) searchParams.set('batch_no', params.batch_no)
  if (params.tank_no) searchParams.set('tank_no', params.tank_no)
  if (params.seed_tank_no) searchParams.set('seed_tank_no', params.seed_tank_no)
  if (params.ferment_tank_no) searchParams.set('ferment_tank_no', params.ferment_tank_no)
  if (params.only_pending) searchParams.set('only_pending', 'true')
  if (params.hide_blank) searchParams.set('hide_blank', 'true')
  return fetchApi<ScheduleDailyOverview>(
    `/api/v1/production/schedule-anomalies/daily?${searchParams.toString()}`,
  )
}

// ============ 排产待处理事项 ============

/** 当前产品的待确认减批备注、待补录原因的变动、待补录的进罐（处理过的不再返回） */
export async function getScheduleTodos(product: string) {
  return fetchApi<ScheduleTodos>(
    `/api/v1/production/schedule-todos?product=${encodeURIComponent(product)}`,
  )
}

/** 忽略一条减批备注：同一条备注不再出现在待确认里（可以从已忽略里恢复） */
export async function dismissScheduleNote(input: {
  product: string
  note_key: string
  text: string
}) {
  const response = await fetchApi<null>(
    '/api/v1/production/schedule-todos/notes/dismiss',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        product_code: input.product,
        note_key: input.note_key,
        text: input.text,
      }),
    },
  )
  revalidatePath('/production/anomalies')
  return response
}

/** 把忽略掉的备注放回待确认 */
export async function restoreScheduleNote(product: string, noteKey: string) {
  const response = await fetchApi<null>(
    `/api/v1/production/schedule-todos/notes/${noteKey}/restore?product=${encodeURIComponent(product)}`,
    { method: 'POST' },
  )
  revalidatePath('/production/anomalies')
  return response
}

/** 把一处排产变动标记为不用处理：变动照常留痕，只是不再提示补录原因 */
export async function dismissScheduleChange(product: string, changeId: string) {
  const response = await fetchApi<null>(
    `/api/v1/production/schedule-todos/changes/${changeId}/dismiss?product=${encodeURIComponent(product)}`,
    { method: 'POST' },
  )
  revalidatePath('/production/anomalies')
  return response
}

/** 撤销「不用处理」标记：这处变动重新进入待处理 */
export async function restoreScheduleChange(product: string, changeId: string) {
  const response = await fetchApi<null>(
    `/api/v1/production/schedule-todos/changes/${changeId}/restore?product=${encodeURIComponent(product)}`,
    { method: 'POST' },
  )
  revalidatePath('/production/anomalies')
  return response
}
