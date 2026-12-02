'use server'

import { revalidatePath } from 'next/cache'
import { z } from 'zod'
import { serverActionResult } from '@/lib/server-action-result'
import { getUserErrorMessage, uncertainWriteMessage, UserFacingError } from '@/lib/user-error'
import type { components } from '@/types/generated/schema'
import { registrationProjectLedgerSheets } from '@/lib/registration-project-ledger'
import {
  fetchAuthorizationFdaServer,
  fetchAuthorizationLedgerServer,
  requestAuthorizationWrite,
  ServerApiError,
  serverApiPost,
  serverApiPut,
  serverApiDelete,
  serverApiPostFormData,
  serverApiGet,
} from '@/lib/api/server/registration'
import {
  AuthorizationFdaEntryInput,
  AuthorizationFdaEntryUpdateInput,
  AuthorizationLedgerMainCreateInput,
  AuthorizationLedgerMainUpdateInput,
  AuthorizationLedgerUpdateCreateInput,
  AuthorizationLedgerUpdateUpdateInput,
  AuthorizationLetterCreateInput,
  AuthorizationLetter,
  CertificateEntryInput,
  CertificateWorkbookImportResult,
  DeclarationProgressEntryInput,
  DeclarationProgressWorkbookImportResult,
  CertificateReminderSettingInput,
  CertificateReminderTestInput,
  CertificateReminderTestResult,
  FeeEntryCreate,
  FeeEntryUpdate,
  InspectionContactCreate,
  InspectionContactUpdate,
  KnowledgeArticle,
  KnowledgeArticleCreate,
  KnowledgeArticleUpdate,
  KnowledgeCategoryCreate,
  KnowledgeCategoryUpdate,
  KnowledgeCommentCreate,
  KnowledgeCommentUpdate,
  ProjectLedgerEntryInput,
  ProjectLedgerWorkbookImportResult,
  ProductInfo,
  ReferenceStandardListItem,
  SupplementaryReplyListItem,
} from '@/types/registration'

type PaginatedServerResult<T> = {
  code: number
  message: string
  data: T[]
  meta?: { page?: number; page_size?: number; total?: number }
}

function appendOptionalFormValues(formData: FormData, values: Record<string, unknown>) {
  Object.entries(values).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') formData.append(key, String(value))
  })
}

export async function fetchReferenceStandardsServer(params?: {
  drug_name?: string
  page?: number
  page_size?: number
}): Promise<PaginatedServerResult<ReferenceStandardListItem>> {
  const search = new URLSearchParams()
  if (params?.drug_name) search.set('drug_name', params.drug_name)
  search.set('page', String(params?.page || 1))
  search.set('page_size', String(params?.page_size || 20))
  return serverApiGet<ReferenceStandardListItem[]>(`/api/v1/registration/reference-standards?${search}`)
}

export async function fetchAuthorizationLettersServer(params: {
  page: number
  page_size: number
}): Promise<PaginatedServerResult<AuthorizationLetter>> {
  const search = new URLSearchParams({
    page: String(params.page),
    page_size: String(params.page_size),
  })
  return serverApiGet<AuthorizationLetter[]>(
    `/api/v1/registration/authorization-letters?${search}`,
  )
}

function readAuthorizationRows<T>(name: string, read: () => Promise<T[]>, fallback: string) {
  return serverActionResult(name, async () => {
    try {
      const rows = await read()
      if (!Array.isArray(rows)) throw new Error('Invalid authorization list')
      return rows
    } catch (error) {
      if (error instanceof ServerApiError) {
        throw new UserFacingError(getUserErrorMessage(undefined, fallback, error.status))
      }
      throw error
    }
  }, fallback)
}

export async function readAuthorizationFdaRecords() {
  return readAuthorizationRows(
    'readAuthorizationFdaRecords', fetchAuthorizationFdaServer, '暂时无法加载 FDA 授权，请稍后重试'
  )
}

export async function readAuthorizationLedgerRecords() {
  return readAuthorizationRows(
    'readAuthorizationLedgerRecords',
    async () => {
      const rows = await fetchAuthorizationLedgerServer()
      if (!authorizationLedgerRows.safeParse(rows).success) {
        throw new Error('Invalid grouped authorization ledger')
      }
      return rows
    },
    '暂时无法加载市场授权台账，请稍后重试'
  )
}

export async function fetchProductsServer(): Promise<ProductInfo[]> {
  const result = await serverApiGet<ProductInfo[]>(
    '/api/v1/registration/authorization-letters/products',
  )
  return result.data
}

export async function generateReferenceStandard(formData: FormData, data: Record<string, unknown>) {
  appendOptionalFormValues(formData, data)
  try {
    await serverApiPostFormData('/api/v1/registration/reference-standards/generate', formData)
    revalidatePath('/registration/reference-standard')
    return { success: true, message: '对照物质说明表生成成功' }
  } catch (error) {
    return { success: false, message: error instanceof Error ? error.message : '生成失败' }
  }
}

export async function deleteReferenceStandardAction(id: string) {
  const result = await serverApiDelete(`/api/v1/registration/reference-standards/${id}`)
  revalidatePath('/registration/reference-standard')
  return result
}

export async function fetchSupplementaryRepliesServer(params?: {
  drug_name?: string
  page?: number
  page_size?: number
}): Promise<PaginatedServerResult<SupplementaryReplyListItem>> {
  const search = new URLSearchParams()
  if (params?.drug_name) search.set('drug_name', params.drug_name)
  search.set('page', String(params?.page || 1))
  search.set('page_size', String(params?.page_size || 20))
  return serverApiGet<SupplementaryReplyListItem[]>(`/api/v1/registration/supplementary-replies?${search}`)
}

export async function generateSupplementaryReply(formData: FormData, data: Record<string, unknown>) {
  appendOptionalFormValues(formData, data)
  try {
    await serverApiPostFormData('/api/v1/registration/supplementary-replies/generate', formData)
    revalidatePath('/registration/supplementary-reply')
    return { success: true, message: '发补回复文档生成成功' }
  } catch (error) {
    return { success: false, message: error instanceof Error ? error.message : '生成失败' }
  }
}

export async function deleteSupplementaryReplyAction(id: string) {
  const result = await serverApiDelete(`/api/v1/registration/supplementary-replies/${id}`)
  revalidatePath('/registration/supplementary-reply')
  return result
}

export async function generateAuthorizationLetter(
  formData: FormData,
  data: AuthorizationLetterCreateInput
): Promise<{ success: boolean; message: string; data?: { message?: string } | null }> {
  try {
    // 构建 multipart/form-data
    const submitData = new FormData()
    submitData.append('template', formData.get('template') as File)
    submitData.append('product_name', data.product_name)
    submitData.append('registration_number', data.registration_number)
    submitData.append('preparation_unit', data.preparation_unit)
    submitData.append('preparation_name', data.preparation_name)
    submitData.append('administration_route', data.administration_route)
    if (data.remarks) {
      submitData.append('remarks', data.remarks)
    }
    const replacements = formData.get('replacements')
    if (replacements) {
      submitData.append('replacements', replacements as string)
    }

    const result = await serverApiPostFormData<{ message?: string }>(
      '/api/v1/registration/authorization-letters/generate',
      submitData
    )
    revalidatePath('/registration')
    return {
      success: true,
      message: result?.message || '授权书生成成功',
      data: result,
    }
  } catch (error) {
    return {
      success: false,
      message: error instanceof Error ? error.message : '生成授权书失败',
    }
  }
}

export async function deleteAuthorizationLetter(id: string) {
  const result = await serverApiDelete(`/api/v1/registration/authorization-letters/${id}`)
  revalidatePath('/registration')
  return result
}

const authorizationId = z.guid()
const authorizationReceipt = z.object({ id: authorizationId })
const ledgerMainReceipt = authorizationReceipt.extend({ updates: z.array(authorizationReceipt) })
const authorizationLedgerRows = z.array(ledgerMainReceipt.extend({
  product_name: z.string(),
  authorization_file_name: z.string(),
  updates: z.array(authorizationReceipt.extend({ sort_order: z.number().int() })),
}))
const ledgerUpdateInput = z.strictObject({
  authorization_date: z.string().max(64).nullish(),
  handler: z.string().max(128).nullish(),
  remarks: z.string().nullish(),
})
const ledgerMainFields = {
  market_name: z.string().max(128).nullish(),
  source_sequence: z.string().max(64).nullish(),
  quality_standard: z.string().max(128).nullish(),
  company_name: z.string().max(512).nullish(),
  country: z.string().max(128).nullish(),
  customer_code: z.string().max(128).nullish(),
  purpose: z.string().nullish(),
  status: z.string().max(64).nullish(),
}
const productName = z.string().min(1).max(128)
const fileName = z.string().min(1).max(512)
const ledgerMainCreateInput = z.strictObject({
  ...ledgerMainFields,
  product_name: productName,
  authorization_file_name: fileName,
  initial_update: ledgerUpdateInput,
})
const ledgerMainUpdateInput = z.strictObject({
  ...ledgerMainFields,
  product_name: productName.nullish(),
  authorization_file_name: fileName.nullish(),
})
const fdaCompanyName = z.string().min(1).max(512)
const fdaFields = {
  source_sequence: z.int().positive().nullish(),
  address: z.string().nullish(),
  reference_number: z.string().max(128).nullish(),
  loa_date: z.string().max(128).nullish(),
  submission_date: z.string().max(128).nullish(),
  referenced_sections: z.string().max(256).nullish(),
}
const fdaCreateInput = z.object({ ...fdaFields, product_name: productName, company_name: fdaCompanyName })
const fdaUpdateInput = z.object({ ...fdaFields, product_name: productName.nullish(), company_name: fdaCompanyName.nullish() })

function authorizationInput<T>(schema: z.ZodType<T>, input: unknown): T {
  const parsed = schema.safeParse(input)
  if (!parsed.success) throw new UserFacingError('填写内容有误，请检查后重试')
  return parsed.data
}

function authorizationWrite<T>(
  operation: string, method: Parameters<typeof requestAuthorizationWrite>[0],
  path: () => string, receipt: z.ZodType<T>, body?: () => unknown,
) {
  return serverActionResult(`registration.authorization.${operation}`, async () => {
    return receipt.parse(await requestAuthorizationWrite(method, path(), body?.()))
  }, uncertainWriteMessage(operation))
}

export async function createAuthorizationLedgerMain(data: AuthorizationLedgerMainCreateInput) {
  return authorizationWrite('市场授权新增', 'POST', () => '/ledger/mains', ledgerMainReceipt,
    () => authorizationInput(ledgerMainCreateInput, data))
}

export async function createAuthorizationLedgerUpdate(
  mainId: string,
  data: AuthorizationLedgerUpdateCreateInput
) {
  return authorizationWrite('市场授权更新子行新增', 'POST',
    () => `/ledger/mains/${authorizationInput(authorizationId, mainId)}/updates`, authorizationReceipt,
    () => authorizationInput(ledgerUpdateInput, data))
}

export async function updateAuthorizationLedgerMain(
  id: string,
  data: AuthorizationLedgerMainUpdateInput
) {
  return authorizationWrite('市场授权主记录更新', 'PATCH',
    () => `/ledger/mains/${authorizationInput(authorizationId, id)}`, ledgerMainReceipt,
    () => authorizationInput(ledgerMainUpdateInput, data))
}

export async function updateAuthorizationLedgerUpdate(
  id: string,
  data: AuthorizationLedgerUpdateUpdateInput
) {
  return authorizationWrite('市场授权更新子行保存', 'PATCH',
    () => `/ledger/updates/${authorizationInput(authorizationId, id)}`, authorizationReceipt,
    () => authorizationInput(ledgerUpdateInput, data))
}

export async function deleteAuthorizationLedgerMain(id: string) {
  return authorizationWrite('市场授权主记录删除', 'DELETE',
    () => `/ledger/mains/${authorizationInput(authorizationId, id)}`, z.null())
}

export async function deleteAuthorizationLedgerUpdate(id: string) {
  return authorizationWrite('市场授权更新子行删除', 'DELETE',
    () => `/ledger/updates/${authorizationInput(authorizationId, id)}`, z.null())
}

export async function createAuthorizationFdaEntry(data: AuthorizationFdaEntryInput) {
  return authorizationWrite('FDA授权新增', 'POST', () => '/fda', authorizationReceipt,
    () => authorizationInput(fdaCreateInput, data))
}

export async function updateAuthorizationFdaEntry(
  id: string,
  data: AuthorizationFdaEntryUpdateInput
) {
  return authorizationWrite('FDA授权更新', 'PUT',
    () => `/fda/${authorizationInput(authorizationId, id)}`, authorizationReceipt,
    () => authorizationInput(fdaUpdateInput, data))
}

export async function deleteAuthorizationFdaEntry(id: string) {
  return authorizationWrite('FDA授权删除', 'DELETE',
    () => `/fda/${authorizationInput(authorizationId, id)}`, z.null())
}

export async function createCertificateEntry(data: CertificateEntryInput) {
  const result = await serverApiPost('/api/v1/registration/certificate-management/entries', data)
  revalidatePath('/registration/certificate-management')
  revalidatePath(`/registration/certificate-management/${data.sheet_key}`)
  return result
}

export async function updateCertificateEntry(
  id: string,
  sheetKey: string,
  data: Partial<CertificateEntryInput>
) {
  const result = await serverApiPut(
    `/api/v1/registration/certificate-management/entries/${id}`,
    data
  )
  revalidatePath('/registration/certificate-management')
  revalidatePath(`/registration/certificate-management/${sheetKey}`)
  return result
}

export async function deleteCertificateEntry(id: string, sheetKey: string) {
  const result = await serverApiDelete(
    `/api/v1/registration/certificate-management/entries/${id}`
  )
  revalidatePath('/registration/certificate-management')
  revalidatePath(`/registration/certificate-management/${sheetKey}`)
  return result
}

export async function updateCertificateReminderSettings(
  data: CertificateReminderSettingInput
) {
  const result = await serverApiPut(
    '/api/v1/registration/certificate-management/reminder-settings',
    data
  )
  revalidatePath('/registration/certificate-management')
  revalidatePath('/registration/settings')
  return result
}

export async function testCertificateReminderSettings(
  data: CertificateReminderTestInput
) {
  return serverApiPost<CertificateReminderTestResult>(
    '/api/v1/registration/certificate-management/reminder-settings/test',
    data
  )
}

const certificateReminderDispatches = '/api/v1/registration/certificate-management/reminder-dispatches'
const reviewNote = z.string().trim().min(1).max(500)
const reminderReviewSchema = z.discriminatedUnion('outcome', [
  z.object({ outcome: z.literal('sent'), note: reviewNote, message_id: z.string().min(4).max(128).regex(/^om_\S+$/) }),
  z.object({ outcome: z.literal('not_sent'), note: reviewNote }),
])

export async function fetchCertificateReminderDispatches(page: number) {
  return serverActionResult('读取证书提醒待核对批次', async () => {
    if (!Number.isInteger(page) || page < 1 || page > 1_000_000) {
      throw new UserFacingError('页码无效')
    }
    const result = await serverApiGet<components['schemas']['CertificateReminderDispatchReviewPage']>(
      `${certificateReminderDispatches}?page=${page}`,
    )
    return result.data
  }, '待核对批次加载失败，请重试')
}

export async function reviewCertificateReminderDispatch(dispatchId: string, input: unknown) {
  return serverActionResult('记录证书提醒核对结果', async () => {
    const id = z.string().uuid().safeParse(dispatchId)
    const review = reminderReviewSchema.safeParse(input)
    if (!id.success || !review.success) throw new UserFacingError('请填写有效的核对信息')
    return serverApiPost<components['schemas']['CertificateReminderReviewResult']>(
      `${certificateReminderDispatches}/${id.data}/review`,
      review.data,
    )
  })
}

const workbookErrorMessages = {
  REGISTRATION_WORKBOOK_UNREADABLE: '无法读取工作簿，请用 Excel 打开并另存为 .xlsx 后重新上传',
  REGISTRATION_WORKBOOK_TEMPLATE_MISMATCH: '工作簿与台账模板不匹配，请使用对应模板并保留子表名称和表头',
  REGISTRATION_WORKBOOK_CERTIFICATE_NAME_REQUIRED: '工作簿中有记录缺少证照名称，请补齐后重新导入',
} satisfies Record<components['schemas']['RegistrationWorkbookErrorCode'], string>

async function importRegistrationWorkbook<T>(
  ledger: string,
  operation: string,
  formData: FormData,
  sheetPaths: readonly string[] = [],
) {
  return serverActionResult(
    operation,
    async () => {
      const data = await serverApiPostFormData<T>(
        `/api/v1/registration/${ledger}/workbook/import`,
        formData,
        { 422: workbookErrorMessages },
      )
      revalidatePath(`/registration/${ledger}`)
      for (const path of sheetPaths) revalidatePath(path)
      return data
    },
    uncertainWriteMessage(operation),
  )
}

export async function importCertificateWorkbook(formData: FormData) {
  return importRegistrationWorkbook<CertificateWorkbookImportResult>(
    'certificate-management',
    '药政证书台账导入',
    formData,
  )
}

export async function createProjectLedgerEntry(data: ProjectLedgerEntryInput) {
  const result = await serverApiPost('/api/v1/registration/project-ledger/entries', data)
  revalidatePath('/registration/project-ledger')
  revalidatePath(`/registration/project-ledger/${data.sheet_key}`)
  return result
}

export async function updateProjectLedgerEntry(
  recordId: string,
  data: ProjectLedgerEntryInput
) {
  const result = await serverApiPut(
    `/api/v1/registration/project-ledger/entries/${recordId}`,
    data
  )
  revalidatePath('/registration/project-ledger')
  revalidatePath(`/registration/project-ledger/${data.sheet_key}`)
  return result
}

export async function createProjectLedgerSubRecord(
  recordId: string,
  data: ProjectLedgerEntryInput
) {
  const result = await serverApiPost(
    `/api/v1/registration/project-ledger/entries/${recordId}/sub-records`,
    data
  )
  revalidatePath('/registration/project-ledger')
  revalidatePath(`/registration/project-ledger/${data.sheet_key}`)
  return result
}

export async function deleteProjectLedgerEntry(recordId: string, sheetKey: string) {
  const result = await serverApiDelete(
    `/api/v1/registration/project-ledger/entries/${recordId}`
  )
  revalidatePath('/registration/project-ledger')
  revalidatePath(`/registration/project-ledger/${sheetKey}`)
  return result
}

export async function importProjectLedgerWorkbook(formData: FormData) {
  return importRegistrationWorkbook<ProjectLedgerWorkbookImportResult>(
    'project-ledger',
    '申报台账导入',
    formData,
    registrationProjectLedgerSheets.map((sheet) => sheet.path),
  )
}

export async function createDeclarationProgressEntry(data: DeclarationProgressEntryInput) {
  const result = await serverApiPost(
    '/api/v1/registration/declaration-progress/entries',
    data
  )
  revalidatePath('/registration/declaration-progress')
  revalidatePath(`/registration/declaration-progress/${data.sheet_key}`)
  return result
}

export async function updateDeclarationProgressEntry(
  recordId: string,
  data: DeclarationProgressEntryInput
) {
  const result = await serverApiPut(
    `/api/v1/registration/declaration-progress/entries/${recordId}`,
    data
  )
  revalidatePath('/registration/declaration-progress')
  revalidatePath(`/registration/declaration-progress/${data.sheet_key}`)
  return result
}

export async function createDeclarationProgressSubRecord(
  recordId: string,
  data: DeclarationProgressEntryInput
) {
  const result = await serverApiPost(
    `/api/v1/registration/declaration-progress/entries/${recordId}/sub-records`,
    data
  )
  revalidatePath('/registration/declaration-progress')
  revalidatePath(`/registration/declaration-progress/${data.sheet_key}`)
  return result
}

export async function deleteDeclarationProgressEntry(recordId: string, sheetKey: string) {
  const result = await serverApiDelete(
    `/api/v1/registration/declaration-progress/entries/${recordId}`
  )
  revalidatePath('/registration/declaration-progress')
  revalidatePath(`/registration/declaration-progress/${sheetKey}`)
  return result
}

export async function importDeclarationProgressWorkbook(formData: FormData) {
  return importRegistrationWorkbook<DeclarationProgressWorkbookImportResult>(
    'declaration-progress',
    '申报进度台账导入',
    formData,
  )
}

// ── Fee actions ────────────────────────────────────────────────────────

export async function createFeeEntry(data: FeeEntryCreate) {
  const result = await serverApiPost(
    '/api/v1/registration/fees/entries',
    data
  )
  revalidatePath('/registration/fees')
  revalidatePath('/registration/fees/ledger')
  revalidatePath('/registration/fees/contacts')
  return result
}

export async function updateFeeEntry(id: string, data: FeeEntryUpdate) {
  const result = await serverApiPut(
    `/api/v1/registration/fees/entries/${id}`,
    data
  )
  revalidatePath('/registration/fees')
  revalidatePath('/registration/fees/ledger')
  return result
}

export async function deleteFeeEntry(id: string) {
  const result = await serverApiDelete(
    `/api/v1/registration/fees/entries/${id}`
  )
  revalidatePath('/registration/fees')
  revalidatePath('/registration/fees/ledger')
  return result
}

// ── Knowledge actions ──────────────────────────────────────────────────

export async function createKnowledgeCategory(data: KnowledgeCategoryCreate) {
  const result = await serverApiPost(
    '/api/v1/registration/knowledge/categories',
    data
  )
  revalidatePath('/registration/knowledge')
  return result
}

export async function updateKnowledgeCategory(id: string, data: KnowledgeCategoryUpdate) {
  const result = await serverApiPut(
    `/api/v1/registration/knowledge/categories/${id}`,
    data
  )
  revalidatePath('/registration/knowledge')
  return result
}

export async function deleteKnowledgeCategory(id: string) {
  const result = await serverApiDelete(
    `/api/v1/registration/knowledge/categories/${id}`
  )
  revalidatePath('/registration/knowledge')
  return result
}

export async function createKnowledgeArticle(data: KnowledgeArticleCreate): Promise<KnowledgeArticle | null> {
  const result = await serverApiPost<KnowledgeArticle>(
    '/api/v1/registration/knowledge/articles',
    data
  )
  revalidatePath('/registration/knowledge')
  return result
}

export async function updateKnowledgeArticle(id: string, data: KnowledgeArticleUpdate) {
  const result = await serverApiPut(
    `/api/v1/registration/knowledge/articles/${id}`,
    data
  )
  revalidatePath('/registration/knowledge')
  return result
}

export async function deleteKnowledgeArticle(id: string) {
  const result = await serverApiDelete(
    `/api/v1/registration/knowledge/articles/${id}`
  )
  revalidatePath('/registration/knowledge')
  return result
}

// ── Inspection contact actions ─────────────────────────────────────────

export async function createInspectionContact(data: InspectionContactCreate) {
  const result = await serverApiPost(
    '/api/v1/registration/fees/inspection-contacts',
    data
  )
  revalidatePath('/registration/fees')
  revalidatePath('/registration/fees/contacts')
  return result
}

export async function updateInspectionContact(id: string, data: InspectionContactUpdate) {
  const result = await serverApiPut(
    `/api/v1/registration/fees/inspection-contacts/${id}`,
    data
  )
  revalidatePath('/registration/fees')
  revalidatePath('/registration/fees/contacts')
  return result
}

export async function deleteInspectionContact(id: string) {
  const result = await serverApiDelete(
    `/api/v1/registration/fees/inspection-contacts/${id}`
  )
  revalidatePath('/registration/fees')
  revalidatePath('/registration/fees/contacts')
  return result
}

// ── Knowledge comment actions ──────────────────────────────────────────

export async function createKnowledgeComment(articleId: string, data: KnowledgeCommentCreate) {
  const result = await serverApiPost(
    `/api/v1/registration/knowledge/articles/${articleId}/comments`,
    data
  )
  revalidatePath(`/registration/knowledge/${articleId}`)
  return result
}

export async function updateKnowledgeComment(id: string, data: KnowledgeCommentUpdate) {
  const result = await serverApiPut(
    `/api/v1/registration/knowledge/comments/${id}`,
    data
  )
  revalidatePath('/registration/knowledge')
  return result
}

export async function deleteKnowledgeComment(id: string, articleId: string) {
  const result = await serverApiDelete(
    `/api/v1/registration/knowledge/comments/${id}`
  )
  revalidatePath(`/registration/knowledge/${articleId}`)
  return result
}

export async function generateAttachmentSummary(attachmentId: string, articleId: string) {
  const result = await serverApiPost(
    `/api/v1/registration/knowledge/attachments/${attachmentId}/summarize`,
    {}
  )
  revalidatePath(`/registration/knowledge/${articleId}`)
  return result
}

export async function uploadKnowledgeAttachment(articleId: string, formData: FormData) {
  const result = await serverApiPostFormData(
    `/api/v1/registration/knowledge/articles/${articleId}/attachments`,
    formData
  )
  revalidatePath(`/registration/knowledge/${articleId}`)
  return result
}

export async function deleteKnowledgeAttachment(attachmentId: string, articleId: string) {
  const result = await serverApiDelete(
    `/api/v1/registration/knowledge/attachments/${attachmentId}`
  )
  revalidatePath(`/registration/knowledge/${articleId}`)
  return result
}

export async function extractArticleFromFile(formData: FormData) {
  const result = await serverApiPostFormData(
    '/api/v1/registration/knowledge/articles/extract',
    formData
  )
  return result
}
