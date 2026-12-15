'use server'

import { getServerApiBaseUrl } from '@/lib/server-api'
import { revalidatePath } from 'next/cache'
import { getAuthHeaders } from '@/lib/auth'
import {
  ActionRequestError,
  requireActionResponse,
  serverActionResult,
  type BusinessErrorMessages,
  type ServerActionResult,
} from '@/lib/server-action-result'
import { readBusinessErrorCode, uncertainWriteMessage } from '@/lib/user-error'
import type { components } from '@/types/generated/schema'
import type {
  ContractGenerateRequest,
  HardwarePlanCheckApiResponse,
  InvoiceRecognitionRecordDeleteResponse,
  InvoiceRecognitionResponse,
  MaterialPriceFillPreviewApiResponse,
  ContractLedgerConfigApiResponse,
  ContractLedgerEntryApiResponse,
  ContractLedgerProbeApiResponse,
  ContractLedgerSyncApiResponse,
  MaterialSourceConfigApiResponse,
  MaterialSourceConfigUpsert,
  MaterialSourceProbeApiResponse,
  MaterialSourceSyncApiResponse,
  PurchaseApprovalRequest,
  PurchaseRequestApiResponse,
  PurchaseRequestCreate,
  PurchaseRequestDeleteResponse,
  PlanReviewPreviewApiResponse,
  PriceImportPreviewApiResponse,
  PriceImportResult,
  PriceImportResultApiResponse,
  PurchaseRequestImportResponse,
  PurchaseRequestUpdate,
  SupplierImportResponse,
} from '@/types/purchasing'

const API_BASE = getServerApiBaseUrl()

async function procurementHeaders(json = false): Promise<Record<string, string>> {
  const headers = await getAuthHeaders()
  if (!json) delete headers['Content-Type']
  return headers
}

export async function recognizeInvoicePdf(
  formData: FormData
): Promise<InvoiceRecognitionResponse> {
  const headers = await procurementHeaders()

  const response = await fetch(`${API_BASE}/api/v1/procurement/invoices/recognize`, {
    method: 'POST',
    headers,
    body: formData,
    cache: 'no-store',
  })

  return parseJsonResponse<InvoiceRecognitionResponse>(response, '发票识别失败')
}

type ProcurementErrorCode = components['schemas']['ProcurementErrorCode']

function procurementWrite<T>(
  operation: string,
  label: string,
  path: string,
  refreshPath: string,
  body?: FormData | string,
  businessMessages?: BusinessErrorMessages,
) {
  return serverActionResult(`procurement.${operation}`, async (): Promise<T> => {
    const response = await fetch(`${API_BASE}/api/v1/procurement${path}`, {
      method: 'POST',
      headers: await procurementHeaders(typeof body === 'string'),
      body,
      cache: 'no-store',
    })
    await requireActionResponse(response, businessMessages)
    const payload = await response.json()
    revalidatePath(refreshPath)
    return payload
  }, uncertainWriteMessage(label))
}

function invalidTableMessage(message: string) {
  const codes = { PROCUREMENT_IMPORT_TABLE_INVALID: message } satisfies Partial<Record<ProcurementErrorCode, string>>
  return { 422: codes }
}

export async function importSupplierTable(formData: FormData) {
  return procurementWrite<SupplierImportResponse>(
    'supplier.import', '供应商清单导入', '/suppliers/import', '/purchasing/supplier', formData,
    invalidTableMessage('无法读取供应商清单，请核对表头和数据后重新上传'),
  )
}

export async function importPurchaseRequestTable(formData: FormData) {
  return procurementWrite<PurchaseRequestImportResponse>(
    'purchaseRequest.import', '采购申请导入', '/purchase-requests/import', '/purchasing', formData,
    invalidTableMessage('无法读取采购申请表格，请使用有效的采购申请模板重新上传'),
  )
}

export async function deleteInvoiceRecognitionRecord(
  recordId: string
): Promise<InvoiceRecognitionRecordDeleteResponse> {
  const headers = await procurementHeaders()

  const response = await fetch(
    `${API_BASE}/api/v1/procurement/invoices/recognition-records/${recordId}`,
    {
      method: 'DELETE',
      headers,
      cache: 'no-store',
    }
  )

  return parseJsonResponse<InvoiceRecognitionRecordDeleteResponse>(
    response,
    '识别记录删除失败'
  )
}

export async function deleteInvoiceRecognitionRecords(
  recordIds: string[]
): Promise<InvoiceRecognitionRecordDeleteResponse> {
  const headers = await procurementHeaders(true)

  const response = await fetch(
    `${API_BASE}/api/v1/procurement/invoices/recognition-records/batch-delete`,
    {
      method: 'POST',
      headers,
      body: JSON.stringify({ ids: recordIds }),
      cache: 'no-store',
    }
  )

  return parseJsonResponse<InvoiceRecognitionRecordDeleteResponse>(
    response,
    '识别记录删除失败'
  )
}

export async function createPurchaseRequest(
  payload: PurchaseRequestCreate
): Promise<PurchaseRequestApiResponse> {
  const response = await procurementJsonFetch<PurchaseRequestApiResponse>(
    '/api/v1/procurement/purchase-requests',
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
    '采购申请保存失败'
  )
  revalidatePath('/purchasing')
  return response
}

export async function updatePurchaseRequest(
  requestId: string,
  payload: PurchaseRequestUpdate
): Promise<PurchaseRequestApiResponse> {
  const response = await procurementJsonFetch<PurchaseRequestApiResponse>(
    `/api/v1/procurement/purchase-requests/${requestId}`,
    {
      method: 'PUT',
      body: JSON.stringify(payload),
    },
    '采购申请更新失败'
  )
  revalidatePath('/purchasing')
  return response
}

export async function submitPurchaseRequest(requestId: string) {
  const codes = {
    PROCUREMENT_SUBMIT_ITEMS_MISSING: '请至少添加一条采购明细后重新提交',
    PROCUREMENT_SUBMIT_AMOUNT_MISMATCH: '明细金额与数量乘以单价不一致，请核对后重新提交',
  } satisfies Partial<Record<ProcurementErrorCode, string>>
  return procurementWrite<PurchaseRequestApiResponse>(
    'purchaseRequest.submit', '采购申请提交', `/purchase-requests/${encodeURIComponent(requestId)}/submit`,
    '/purchasing', '{}', { 422: codes },
  )
}

export async function deletePurchaseRequest(
  requestId: string
): Promise<PurchaseRequestDeleteResponse> {
  const response = await procurementJsonFetch<PurchaseRequestDeleteResponse>(
    `/api/v1/procurement/purchase-requests/${requestId}`,
    {
      method: 'DELETE',
    },
    '采购申请删除失败'
  )
  revalidatePath('/purchasing')
  return response
}

const staleApprovalMessage = '采购申请已变更，本次审批未保存，请关闭弹窗并刷新后重新核对'

export async function approvePurchaseRequest(requestId: string, payload: PurchaseApprovalRequest) {
  const codes = {
    PROCUREMENT_APPROVAL_ALREADY_SIGNED: '你已完成本轮会签，请由另一名有审批权限的人员处理',
    PROCUREMENT_APPROVAL_STALE: staleApprovalMessage,
  } satisfies Partial<Record<ProcurementErrorCode, string>>
  return procurementWrite<PurchaseRequestApiResponse>(
    'purchaseRequest.approve', '采购审批通过', `/purchase-requests/${encodeURIComponent(requestId)}/approve`,
    '/purchasing', JSON.stringify(payload), { 409: codes },
  )
}

export async function rejectPurchaseRequest(requestId: string, payload: PurchaseApprovalRequest) {
  const codes = {
    PROCUREMENT_APPROVAL_STALE: staleApprovalMessage,
  } satisfies Partial<Record<ProcurementErrorCode, string>>
  return procurementWrite<PurchaseRequestApiResponse>(
    'purchaseRequest.reject', '采购审批驳回', `/purchase-requests/${encodeURIComponent(requestId)}/reject`,
    '/purchasing', JSON.stringify(payload), { 409: codes },
  )
}

export type ContractGenerateActionResult =
  | {
      ok: true
      filename: string
      contentType: string
      base64: string
      recordId?: string
      ledgerStatus?: string
      ledgerMessage?: string
    }
  | {
      ok: false
      message: string
    }

export async function generateProcurementContract(
  payload: ContractGenerateRequest
): Promise<ContractGenerateActionResult> {
  const headers = await procurementHeaders(true)

  const response = await fetch(`${API_BASE}/api/v1/procurement/contracts/generate`, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
    cache: 'no-store',
  })

  if (!response.ok) {
    let message = '合同生成失败'
    try {
      const errorBody = await response.json()
      message = errorBody.detail || errorBody.message || message
    } catch {
      message = `${message}: ${response.status} ${response.statusText}`
    }
    return { ok: false, message }
  }

  const contentType =
    response.headers.get('content-type') ||
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
  const filename =
    parseDownloadFilename(response.headers.get('content-disposition')) || '采购合同.docx'
  const arrayBuffer = await response.arrayBuffer()

  return {
    ok: true,
    filename,
    contentType,
    base64: Buffer.from(arrayBuffer).toString('base64'),
    recordId: response.headers.get('x-contract-record-id') || undefined,
    ledgerStatus: response.headers.get('x-contract-ledger-status') || undefined,
    ledgerMessage: decodeLedgerMessage(response.headers.get('x-contract-ledger-message')),
  }
}

function decodeLedgerMessage(value: string | null) {
  if (!value) return undefined
  try {
    return decodeURIComponent(value)
  } catch {
    return value
  }
}

export type MaterialPriceFillDownload =
  | { ok: true; filename: string; contentType: string; base64: string; filledCount: number }
  | { ok: false; message: string }

export async function previewMaterialPriceFill(
  formData: FormData,
): Promise<MaterialPriceFillPreviewApiResponse> {
  const headers = await procurementHeaders()
  const response = await fetch(
    `${API_BASE}/api/v1/procurement/material-prices/fill/preview`,
    {
      method: 'POST',
      headers,
      body: formData,
      cache: 'no-store',
    },
  )
  return parseJsonResponse<MaterialPriceFillPreviewApiResponse>(
    response,
    '表格解析失败',
  )
}

export async function generateMaterialPriceFill(
  formData: FormData,
): Promise<MaterialPriceFillDownload> {
  const headers = await procurementHeaders()
  const response = await fetch(
    `${API_BASE}/api/v1/procurement/material-prices/fill`,
    {
      method: 'POST',
      headers,
      body: formData,
      cache: 'no-store',
    },
  )

  if (!response.ok) {
    let message = '表格补价失败'
    try {
      const errorBody = await response.json()
      message = errorBody.detail || errorBody.message || message
    } catch {
      message = `${message}: ${response.status} ${response.statusText}`
    }
    return { ok: false, message }
  }

  const filename =
    parseDownloadFilename(response.headers.get('content-disposition')) ||
    '补价结果.xlsx'
  const filledCount = Number(response.headers.get('x-filled-count') || 0)
  const contentType = response.headers.get('content-type') || 'application/octet-stream'
  const arrayBuffer = await response.arrayBuffer()

  return {
    ok: true,
    filename,
    contentType,
    base64: Buffer.from(arrayBuffer).toString('base64'),
    filledCount: Number.isFinite(filledCount) ? filledCount : 0,
  }
}

export type FillReviewDownload =
  | { ok: true; filename: string; contentType: string; base64: string; filledCount: number }
  | { ok: false; message: string }

export async function downloadFillReview(
  formData: FormData,
): Promise<FillReviewDownload> {
  const headers = await procurementHeaders()
  const response = await fetch(
    `${API_BASE}/api/v1/procurement/material-prices/fill-review`,
    {
      method: 'POST',
      headers,
      body: formData,
      cache: 'no-store',
    },
  )

  if (!response.ok) {
    let message = '生成失败'
    try {
      const errorBody = await response.json()
      message = errorBody.detail || errorBody.message || message
    } catch {
      message = `${message}: ${response.status} ${response.statusText}`
    }
    return { ok: false, message }
  }

  const filename =
    parseDownloadFilename(response.headers.get('content-disposition')) ||
    '补价预审结果.xlsx'
  const filledCount = Number(response.headers.get('x-filled-count') || 0)
  const contentType = response.headers.get('content-type') || 'application/octet-stream'
  const arrayBuffer = await response.arrayBuffer()

  return {
    ok: true,
    filename,
    contentType,
    base64: Buffer.from(arrayBuffer).toString('base64'),
    filledCount: Number.isFinite(filledCount) ? filledCount : 0,
  }
}

const hardwarePlanMessages: BusinessErrorMessages = {
  422: {
    PROCUREMENT_IMPORT_TABLE_INVALID: '无法读取五金计划表格，请确认为有效的 xlsx 或 xls 文件',
    PROCUREMENT_HARDWARE_PLAN_UNRECOGNIZED:
      '无法识别表格结构，请检查表头是否包含物料编码、物料描述和数量',
  },
  503: {
    PROCUREMENT_HARDWARE_STOCK_NOT_SYNCED:
      '仓储五金库存尚未同步，请先在仓储模块完成五金库存同步',
    PROCUREMENT_HARDWARE_PLAN_AI_UNAVAILABLE: 'AI 服务尚未配置，无法识别该表格的表头',
  },
}

function isHardwarePlanCheckResponse(
  value: unknown,
): value is HardwarePlanCheckApiResponse {
  if (typeof value !== 'object' || value === null) return false
  const response = value as Record<string, unknown>
  const data = response.data
  if (response.code !== 200 || typeof data !== 'object' || data === null) {
    return false
  }
  const result = data as Record<string, unknown>
  return (
    Array.isArray(result.rows) &&
    typeof result.total_rows === 'number' &&
    typeof result.group_count === 'number'
  )
}

export async function checkHardwarePlanStock(
  formData: FormData,
): Promise<ServerActionResult<HardwarePlanCheckApiResponse>> {
  return serverActionResult(
    'procurement.hardwarePlan.check',
    async (): Promise<HardwarePlanCheckApiResponse> => {
      const response = await fetch(
        `${API_BASE}/api/v1/procurement/hardware-plan/check`,
        {
          method: 'POST',
          headers: await procurementHeaders(false),
          body: formData,
          cache: 'no-store',
        },
      )
      await requireActionResponse(response, hardwarePlanMessages)
      const payload: unknown = await response.json()
      if (!isHardwarePlanCheckResponse(payload)) {
        throw new ActionRequestError(502, '库存核对结果无法解析')
      }
      return payload
    },
    '库存核对未完成，请稍后重试',
  )
}

export type HardwarePlanDownload =
  | { ok: true; filename: string; base64: string }
  | { ok: false; message: string }

export async function downloadHardwarePlanResult(
  formData: FormData,
): Promise<HardwarePlanDownload> {
  const headers = await procurementHeaders(false)
  const response = await fetch(
    `${API_BASE}/api/v1/procurement/hardware-plan/result`,
    {
      method: 'POST',
      headers,
      body: formData,
      cache: 'no-store',
    },
  )
  if (!response.ok) {
    let message = '核对结果下载失败'
    try {
      const errorBody = await response.json()
      // 已识别的业务错误码映射成安全文案；其余用后端 message 或状态兜底
      const code = readBusinessErrorCode(errorBody)
      const mapped =
        code && hardwarePlanMessages[response.status]
          ? hardwarePlanMessages[response.status]![code]
          : undefined
      message = mapped ?? errorBody.message ?? message
    } catch {
      message = `${message}: ${response.status} ${response.statusText}`
    }
    return { ok: false, message }
  }

  const filename =
    parseDownloadFilename(response.headers.get('content-disposition')) ||
    '核对结果.xlsx'
  const arrayBuffer = await response.arrayBuffer()
  return {
    ok: true,
    filename,
    base64: Buffer.from(arrayBuffer).toString('base64'),
  }
}

export async function testProcurementMaterialSource(
  payload: MaterialSourceConfigUpsert,
): Promise<MaterialSourceProbeApiResponse> {
  return procurementJsonFetch<MaterialSourceProbeApiResponse>(
    '/api/v1/procurement/material-source-config/test',
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
    '物料数据源测试失败',
  )
}

export async function saveProcurementMaterialSource(
  payload: MaterialSourceConfigUpsert,
): Promise<MaterialSourceConfigApiResponse> {
  const response = await procurementJsonFetch<MaterialSourceConfigApiResponse>(
    '/api/v1/procurement/material-source-config',
    {
      method: 'PUT',
      body: JSON.stringify(payload),
    },
    '物料数据源保存失败',
  )
  revalidatePath('/purchasing')
  revalidatePath('/purchasing/settings')
  return response
}

export async function createProcurementContractLedger(payload: {
  signed_on: string
  contract_name: string
  counterparty?: string
  contract_number: string
  total_amount?: string
  amount_excluding_tax?: string
  signer?: string
  remark?: string
}): Promise<ContractLedgerEntryApiResponse> {
  const response = await procurementJsonFetch<ContractLedgerEntryApiResponse>(
    '/api/v1/procurement/contract-ledger',
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
    '新建合同失败',
  )
  revalidatePath('/purchasing/contract-summary')
  return response
}

export async function deleteProcurementContractLedger(
  rowId: string,
): Promise<ContractLedgerEntryApiResponse> {
  const response = await procurementJsonFetch<ContractLedgerEntryApiResponse>(
    `/api/v1/procurement/contract-ledger/${rowId}`,
    { method: 'DELETE' },
    '删除合同失败',
  )
  revalidatePath('/purchasing/contract-summary')
  return response
}

export async function testProcurementContractLedger(
  sourceUrl: string,
): Promise<ContractLedgerProbeApiResponse> {
  return procurementJsonFetch<ContractLedgerProbeApiResponse>(
    '/api/v1/procurement/contract-ledger-config/test',
    {
      method: 'POST',
      body: JSON.stringify({ source_url: sourceUrl }),
    },
    '合同台账连接测试失败',
  )
}

export async function saveProcurementContractLedger(
  sourceUrl: string,
): Promise<ContractLedgerConfigApiResponse> {
  const response = await procurementJsonFetch<ContractLedgerConfigApiResponse>(
    '/api/v1/procurement/contract-ledger-config',
    {
      method: 'PUT',
      body: JSON.stringify({ source_url: sourceUrl }),
    },
    '合同台账保存失败',
  )
  revalidatePath('/purchasing/settings')
  revalidatePath('/purchasing/contract-summary')
  return response
}

export async function syncProcurementContractLedger(): Promise<ContractLedgerSyncApiResponse> {
  const response = await procurementJsonFetch<ContractLedgerSyncApiResponse>(
    '/api/v1/procurement/contract-ledger-config/sync',
    {
      method: 'POST',
      body: JSON.stringify({}),
    },
    '合同台账同步失败',
  )
  revalidatePath('/purchasing/contract-summary')
  revalidatePath('/purchasing/settings')
  return response
}

export async function syncProcurementMaterialSource(): Promise<MaterialSourceSyncApiResponse> {
  const response = await procurementJsonFetch<MaterialSourceSyncApiResponse>(
    '/api/v1/procurement/material-source-config/sync',
    {
      method: 'POST',
      body: JSON.stringify({}),
    },
    '采购物料数据同步失败',
  )
  revalidatePath('/purchasing/material-library')
  revalidatePath('/purchasing/settings')
  return response
}

function parseDownloadFilename(contentDisposition: string | null) {
  if (!contentDisposition) return null

  const utf8Match = contentDisposition.match(/filename\*=utf-8''([^;]+)/i)
  if (utf8Match?.[1]) {
    return decodeURIComponent(utf8Match[1])
  }

  const asciiMatch = contentDisposition.match(/filename="?([^";]+)"?/i)
  return asciiMatch?.[1] ?? null
}

async function procurementJsonFetch<T extends { code: number; message: string }>(
  path: string,
  options: RequestInit,
  fallbackMessage: string
): Promise<T> {
  const headers = await procurementHeaders(true)

  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
    cache: 'no-store',
  })
  return parseJsonResponse<T>(response, fallbackMessage)
}

async function parseJsonResponse<T extends { code: number; message: string }>(
  response: Response,
  fallbackMessage: string
): Promise<T> {
  try {
    const body = await response.json()
    if (response.ok && typeof body?.code === 'number') {
      return body
    }

    return {
      code: typeof body?.code === 'number' ? body.code : response.status,
      message: body?.message || body?.detail || fallbackMessage,
      data: body?.data ?? null,
      meta: body?.meta ?? null,
    } as unknown as T
  } catch {
    return {
      code: response.status,
      message: `${fallbackMessage}: ${response.status} ${response.statusText}`,
      data: null,
      meta: null,
    } as unknown as T
  }
}

const priceHistoryImportMessages: BusinessErrorMessages = {
  413: {
    REQUEST_BODY_TOO_LARGE: '历史价格表格不能超过 25MB，请拆分后再导入',
  },
  422: {
    PROCUREMENT_IMPORT_TABLE_INVALID:
      '无法从表格中识别出价格数据，请确认表头包含物料编码和单价列',
  },
  429: {
    PROCUREMENT_IMPORT_TABLE_INVALID: 'AI 服务繁忙，请稍后重试',
  },
  502: {
    AI_PROVIDER_ERROR: 'AI 服务调用失败，请稍后重试',
  },
  503: {
    PROCUREMENT_PRICE_IMPORT_AI_UNAVAILABLE: 'AI 服务尚未配置，无法识别该表格的表头',
  },
}

export async function previewPriceHistoryImport(
  formData: FormData,
): Promise<ServerActionResult<PriceImportPreviewApiResponse>> {
  return serverActionResult(
    'procurement.priceHistory.preview',
    async (): Promise<PriceImportPreviewApiResponse> => {
      const response = await fetch(
        `${API_BASE}/api/v1/procurement/material-prices/history-import/preview`,
        {
          method: 'POST',
          headers: await procurementHeaders(false),
          body: formData,
          cache: 'no-store',
        },
      )
      await requireActionResponse(response, priceHistoryImportMessages)
      return parseJsonResponse<PriceImportPreviewApiResponse>(
        response,
        '历史价格解析失败',
      )
    },
    '历史价格解析未完成，请稍后重试',
  )
}

export type PriceHistoryImportOutcome =
  | { ok: true; result: PriceImportResult }
  | { ok: false; message: string }

export async function importPriceHistory(
  formData: FormData,
): Promise<PriceHistoryImportOutcome> {
  const headers = await procurementHeaders(false)
  const response = await fetch(
    `${API_BASE}/api/v1/procurement/material-prices/history-import`,
    {
      method: 'POST',
      headers,
      body: formData,
      cache: 'no-store',
    },
  )
  if (!response.ok) {
    let message = '历史价格导入失败'
    try {
      const errorBody = await response.json()
      message =
        errorBody?.detail?.error_code === 'PROCUREMENT_PRICE_IMPORT_AI_UNAVAILABLE'
          ? 'AI 服务尚未配置，无法识别该表格的表头'
          : errorBody.message || errorBody.detail || message
    } catch {
      message = `${message}: ${response.status} ${response.statusText}`
    }
    return { ok: false, message }
  }
  const body = (await response.json()) as PriceImportResultApiResponse
  return { ok: true, result: body.data }
}


const planReviewMessages: BusinessErrorMessages = {
  413: { REQUEST_BODY_TOO_LARGE: '申购单表格不能超过 20MB，请拆分后再预审' },
  422: { PROCUREMENT_IMPORT_TABLE_INVALID: '无法识别物料编码列和物料名称列，请检查表头' },
}

export async function previewPlanReview(
  formData: FormData,
): Promise<ServerActionResult<PlanReviewPreviewApiResponse>> {
  return serverActionResult(
    'procurement.planReview.preview',
    async (): Promise<PlanReviewPreviewApiResponse> => {
      const response = await fetch(
        `${API_BASE}/api/v1/procurement/material-prices/plan-review/preview`,
        {
          method: 'POST',
          headers: await procurementHeaders(false),
          body: formData,
          cache: 'no-store',
        },
      )
      await requireActionResponse(response, planReviewMessages)
      return parseJsonResponse<PlanReviewPreviewApiResponse>(
        response,
        '申购单预审失败',
      )
    },
    '申购单预审未完成，请稍后重试',
  )
}

export type PlanReviewDownloadOutcome =
  | { ok: true; filename: string; base64: string }
  | { ok: false; message: string }

export async function downloadPlanReview(
  formData: FormData,
): Promise<PlanReviewDownloadOutcome> {
  const headers = await procurementHeaders(false)
  const response = await fetch(
    `${API_BASE}/api/v1/procurement/material-prices/plan-review/download`,
    {
      method: 'POST',
      headers,
      body: formData,
      cache: 'no-store',
    },
  )
  if (!response.ok) {
    let message = '预审回填表下载失败'
    try {
      const errorBody = await response.json()
      message = errorBody?.message || errorBody?.detail || message
    } catch {
      message = `${message}: ${response.status} ${response.statusText}`
    }
    return { ok: false, message }
  }
  const filename =
    parseDownloadFilename(response.headers.get('content-disposition')) ||
    '预审回填.xlsx'
  const arrayBuffer = await response.arrayBuffer()
  return {
    ok: true,
    filename,
    base64: Buffer.from(arrayBuffer).toString('base64'),
  }
}