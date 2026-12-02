import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  cookies: vi.fn().mockResolvedValue({
    get: vi.fn().mockReturnValue({ value: 'registration-action-token' }),
  }),
  revalidatePath: vi.fn(),
}))

vi.mock('next/headers', () => ({
  cookies: mocks.cookies,
  headers: vi.fn().mockResolvedValue(new Headers()),
}))
vi.mock('next/cache', () => ({ revalidatePath: mocks.revalidatePath }))

import {
  createAuthorizationFdaEntry,
  updateAuthorizationFdaEntry,
  deleteAuthorizationFdaEntry,
  deleteAuthorizationLetter,
  deleteReferenceStandardAction,
  deleteSupplementaryReplyAction,
  createAuthorizationLedgerMain,
  createAuthorizationLedgerUpdate,
  createCertificateEntry,
  createDeclarationProgressEntry,
  createDeclarationProgressSubRecord,
  createFeeEntry,
  createInspectionContact,
  createKnowledgeArticle,
  createKnowledgeCategory,
  createKnowledgeComment,
  createProjectLedgerEntry,
  createProjectLedgerSubRecord,
  deleteAuthorizationLedgerMain,
  deleteAuthorizationLedgerUpdate,
  deleteCertificateEntry,
  deleteDeclarationProgressEntry,
  deleteFeeEntry,
  deleteInspectionContact,
  deleteKnowledgeArticle,
  deleteKnowledgeCategory,
  deleteKnowledgeComment,
  deleteKnowledgeAttachment,
  deleteProjectLedgerEntry,
  generateAttachmentSummary,
  generateAuthorizationLetter,
  generateReferenceStandard,
  generateSupplementaryReply,
  extractArticleFromFile,
  importCertificateWorkbook,
  importDeclarationProgressWorkbook,
  importProjectLedgerWorkbook,
  updateAuthorizationLedgerMain,
  updateAuthorizationLedgerUpdate,
  updateCertificateEntry,
  updateCertificateReminderSettings,
  updateDeclarationProgressEntry,
  updateFeeEntry,
  updateInspectionContact,
  updateKnowledgeArticle,
  updateKnowledgeCategory,
  updateKnowledgeComment,
  updateProjectLedgerEntry,
  uploadKnowledgeAttachment,
  fetchProductsServer,
  fetchSupplementaryRepliesServer,
} from './registration'

function response(data: unknown = { ok: true }): Response {
  return new Response(JSON.stringify({ code: 200, message: 'ok', data }), {
    status: 200,
    headers: { 'content-type': 'application/json' },
  })
}

describe('registration migration server-action contracts', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('keeps upstream write bodies private and distinguishes rejected writes from uncertain receipts', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response('{"detail":"上游内部信息"}', { status: 403 }))
      .mockResolvedValueOnce(new Response('{"detail":"提交结果未知"}', { status: 503 }))
      .mockResolvedValueOnce(new Response('{"code":201,"data":{}}', { status: 201 }))
      .mockRejectedValueOnce(new TypeError('fetch failed'))
    vi.stubGlobal('fetch', fetchMock)
    const body = { product_name: '产品A', company_name: '客户A' }

    await expect(createAuthorizationFdaEntry(body)).resolves.toEqual({
      ok: false, message: '没有执行此操作的权限，请联系管理员',
    })
    for (let i = 0; i < 3; i += 1) {
      await expect(createAuthorizationFdaEntry(body)).resolves.toMatchObject({
        ok: false,
        message: '暂未确认FDA授权新增结果，请先查看业务记录后再决定是否重试',
        reference: expect.any(String),
      })
    }
    expect(fetchMock).toHaveBeenCalledTimes(4)
    expect(mocks.revalidatePath).not.toHaveBeenCalled()
  })

  it('validates authorization input before sending a request', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    const validationFailure = { ok: false, message: '填写内容有误，请检查后重试' }
    await expect(createAuthorizationFdaEntry({ product_name: 'A', company_name: 'B', source_sequence: 0 }))
      .resolves.toEqual(validationFailure)
    await expect(deleteAuthorizationLedgerMain('invalid/record')).resolves.toEqual(validationFailure)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('covers authorization, ledger, certificate, declaration, fee and knowledge writes', async () => {
    const mainId = '59a94f60-06c9-4601-9c43-ee78592ef97a'
    const updateId = 'cdf6f557-2295-4a9e-9c53-8137e33801a3'
    const fdaId = '9bacb08a-e64a-41ed-9c57-e49db1aeb1a6'
    const main = { id: mainId, updates: [{ id: updateId }] }
    const fda = { id: fdaId }
    const update = { id: updateId }
    const fetchMock = vi.fn().mockImplementation(async () => response())
      .mockResolvedValueOnce(response(main))
      .mockResolvedValueOnce(response(update))
      .mockResolvedValueOnce(response(main))
      .mockResolvedValueOnce(response(update))
      .mockResolvedValueOnce(response(null))
      .mockResolvedValueOnce(response(null))
      .mockResolvedValueOnce(response(fda))
      .mockResolvedValueOnce(response(fda))
      .mockResolvedValueOnce(response(null))
    vi.stubGlobal('fetch', fetchMock)
    const data = {} as never

    await expect(createAuthorizationLedgerMain({ product_name: '产品A', authorization_file_name: '文件A', initial_update: {} }))
      .resolves.toEqual({ ok: true, data: main })
    await expect(createAuthorizationLedgerUpdate(mainId, {})).resolves.toEqual({ ok: true, data: update })
    await expect(updateAuthorizationLedgerMain(mainId, { status: '已递交' })).resolves.toEqual({ ok: true, data: main })
    await expect(updateAuthorizationLedgerUpdate(updateId, {})).resolves.toEqual({ ok: true, data: update })
    await expect(deleteAuthorizationLedgerMain(mainId)).resolves.toEqual({ ok: true, data: null })
    await expect(deleteAuthorizationLedgerUpdate(updateId)).resolves.toEqual({ ok: true, data: null })
    await expect(createAuthorizationFdaEntry({ product_name: '产品A', company_name: '客户A', source_sequence: 12 }))
      .resolves.toEqual({ ok: true, data: fda })
    await expect(updateAuthorizationFdaEntry(fdaId, {})).resolves.toEqual({ ok: true, data: fda })
    await expect(deleteAuthorizationFdaEntry(fdaId)).resolves.toEqual({ ok: true, data: null })
    expect(fetchMock.mock.calls.slice(0, 9).map(([url, init]) => [new URL(url).pathname, init.method])).toEqual([
      ['/api/v1/registration/authorization-letters/ledger/mains', 'POST'],
      [`/api/v1/registration/authorization-letters/ledger/mains/${mainId}/updates`, 'POST'],
      [`/api/v1/registration/authorization-letters/ledger/mains/${mainId}`, 'PATCH'],
      [`/api/v1/registration/authorization-letters/ledger/updates/${updateId}`, 'PATCH'],
      [`/api/v1/registration/authorization-letters/ledger/mains/${mainId}`, 'DELETE'],
      [`/api/v1/registration/authorization-letters/ledger/updates/${updateId}`, 'DELETE'],
      ['/api/v1/registration/authorization-letters/fda', 'POST'],
      [`/api/v1/registration/authorization-letters/fda/${fdaId}`, 'PUT'],
      [`/api/v1/registration/authorization-letters/fda/${fdaId}`, 'DELETE'],
    ])
    expect(JSON.parse(fetchMock.mock.calls[6][1].body)).toHaveProperty('source_sequence', 12)
    expect(mocks.revalidatePath).not.toHaveBeenCalled()

    await deleteReferenceStandardAction('standard-1')
    await generateSupplementaryReply(new FormData(), { product_name: '产品A' })
    await deleteSupplementaryReplyAction('reply-1')

    await createCertificateEntry({ sheet_key: 'domestic-gmp' } as never)
    await updateCertificateEntry('certificate-1', 'domestic-gmp', data)
    await deleteCertificateEntry('certificate-1', 'domestic-gmp')
    await importCertificateWorkbook(new FormData())
    await updateCertificateReminderSettings({ enabled: true } as never)

    await createProjectLedgerEntry({ sheet_key: 'domestic-standalone-review' } as never)
    await updateProjectLedgerEntry('project-1', { sheet_key: 'domestic-standalone-review' } as never)
    await createProjectLedgerSubRecord('project-1', { sheet_key: 'domestic-standalone-review' } as never)
    await deleteProjectLedgerEntry('project-1', 'domestic-standalone-review')
    await importProjectLedgerWorkbook(new FormData())

    await createDeclarationProgressEntry({ sheet_key: 'gmp-projects' } as never)
    await updateDeclarationProgressEntry('declaration-1', { sheet_key: 'gmp-projects' } as never)
    await createDeclarationProgressSubRecord('declaration-1', { sheet_key: 'gmp-projects' } as never)
    await deleteDeclarationProgressEntry('declaration-1', 'gmp-projects')
    await importDeclarationProgressWorkbook(new FormData())

    await createFeeEntry(data)
    await updateFeeEntry('fee-1', data)
    await deleteFeeEntry('fee-1')
    await createInspectionContact(data)
    await updateInspectionContact('contact-1', data)
    await deleteInspectionContact('contact-1')

    await createKnowledgeCategory(data)
    await updateKnowledgeCategory('category-1', data)
    await deleteKnowledgeCategory('category-1')
    await createKnowledgeArticle(data)
    await updateKnowledgeArticle('article-1', data)
    await deleteKnowledgeArticle('article-1')
    await createKnowledgeComment('article-1', data)
    await updateKnowledgeComment('comment-1', data)
    await deleteKnowledgeComment('comment-1', 'article-1')
    await generateAttachmentSummary('attachment-1', 'article-1')
    await uploadKnowledgeAttachment('article-1', new FormData())
    await deleteKnowledgeAttachment('attachment-1', 'article-1')
    await extractArticleFromFile(new FormData())

    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/authorization-letters/ledger/mains'))).toBe(true)
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/certificate-management/workbook/import'))).toBe(true)
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/knowledge/articles/article-1/attachments'))).toBe(true)
    expect(fetchMock.mock.calls.every(([, init]) => {
      return new Headers(init?.headers).get('Authorization') === 'Bearer registration-action-token'
    })).toBe(true)
  })

  it('covers registration generation catches and protected delete/list failures', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => new Response(JSON.stringify({ detail: '无权限执行注册操作' }), {
      status: 403,
      headers: { 'content-type': 'application/json' },
    }))
    vi.stubGlobal('fetch', fetchMock)
    const formData = new FormData()
    formData.append('template', new File(['template'], 'template.docx'))
    const input = {
      product_name: '产品A', registration_number: 'REG-1', preparation_unit: '机构A',
      preparation_name: '张三', administration_route: '口服', remarks: '备注',
    } as never

    await expect(fetchProductsServer()).rejects.toThrow()
    await expect(fetchSupplementaryRepliesServer({ drug_name: '产品A', page: 2, page_size: 5 })).rejects.toThrow()
    await expect(deleteReferenceStandardAction('standard-1')).rejects.toThrow()
    await expect(deleteSupplementaryReplyAction('reply-1')).rejects.toThrow()
    await expect(deleteAuthorizationLetter('letter-1')).rejects.toThrow()
    await expect(generateReferenceStandard(formData, { product_name: '产品A' })).resolves.toMatchObject({ success: false })
    await expect(generateSupplementaryReply(formData, { product_name: '产品A' })).resolves.toMatchObject({ success: false })
    await expect(generateAuthorizationLetter(formData, input)).resolves.toMatchObject({ success: false })
    expect(fetchMock).toHaveBeenCalled()
  })
})
