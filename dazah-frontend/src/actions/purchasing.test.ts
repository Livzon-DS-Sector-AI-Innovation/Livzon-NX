import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getServerToken: vi.fn().mockResolvedValue('server-token'),
  revalidatePath: vi.fn(),
}))

vi.mock('@/lib/auth', () => ({
  getServerToken: mocks.getServerToken,
  getAuthHeaders: vi.fn(async () => {
    const token = await mocks.getServerToken()
    return { ...(token ? { Authorization: `Bearer ${token}` } : {}),
      'Content-Type': 'application/json', 'X-Dazah-Page-Path': '/purchasing/request/hardware',
    }
  }),
}))
vi.mock('@/lib/server-api', () => ({
  getServerApiBaseUrl: () => 'http://backend.test',
}))
vi.mock('next/cache', () => ({ revalidatePath: mocks.revalidatePath }))

import {
  extractProcurementContract,
  getContractTemplateLayout,
  recallContractGroupMessage,
  updateSupplierProfile,
  uploadContractTemplate,
  checkHardwarePlanStock,
  createProcurementContractLedger,
  deleteProcurementContractLedger,
  generateProcurementContract,
  saveProcurementContractLedger,
  syncProcurementContractLedger,
  testProcurementContractLedger,
  deletePurchaseRequest,
  downloadHardwarePlanResult,
  downloadFillReview,
  generateMaterialPriceFill,
  importSupplierTable,
  importPriceHistory,
  previewPriceHistoryImport,
  importPurchaseRequestTable,
  saveProcurementMaterialSource,
  syncProcurementMaterialSource,
  testProcurementMaterialSource,
} from './purchasing'

const payload = {
  source_url: 'https://feishu.cn/base/app-token?table=table-id',
}

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

describe('procurement actions', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('keeps the server workbook type and attachment name when generating prices', async () => {
    const contentType = 'application/vnd.ms-excel.sheet.macroEnabled.12'
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('workbook', {
      headers: {
        'content-type': contentType,
        'content-disposition': `attachment; filename*=utf-8''${encodeURIComponent('补价_申购表.xlsm')}`,
        'x-filled-count': '2',
      },
    })))

    await expect(generateMaterialPriceFill(new FormData())).resolves.toMatchObject({
      ok: true,
      filename: '补价_申购表.xlsm',
      contentType,
      filledCount: 2,
    })
  })

  it('tests and saves the material source through authenticated backend calls', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({ code: 200, message: 'success', data: { status: 'success' } }),
      )
      .mockResolvedValueOnce(
        jsonResponse({ code: 200, message: 'success', data: { id: 'config-1' } }),
      )
    vi.stubGlobal('fetch', fetchMock)

    await expect(testProcurementMaterialSource(payload)).resolves.toMatchObject({ code: 200 })
    await expect(saveProcurementMaterialSource(payload)).resolves.toMatchObject({ code: 200 })

    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      'http://backend.test/api/v1/procurement/material-source-config/test',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify(payload),
        headers: expect.objectContaining({ Authorization: 'Bearer server-token',
          'X-Dazah-Page-Path': '/purchasing/request/hardware',
        }),
      }),
    )
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      'http://backend.test/api/v1/procurement/material-source-config',
      expect.objectContaining({ method: 'PUT', body: JSON.stringify(payload) }),
    )
    expect(mocks.revalidatePath.mock.calls).toEqual([
      ['/purchasing'],
      ['/purchasing/settings'],
    ])
  })

  it('imports a purchase request table with an auth header and revalidates', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({
        code: 200,
        message: 'success',
        data: { file_name: '申请.xlsx', total_sheets: 1, imported_requests: [], failed_rows: [] },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const formData = new FormData()
    formData.append('file', new File(['bytes'], '申请.xlsx'))
    await expect(importPurchaseRequestTable(formData)).resolves.toMatchObject({ ok: true, data: { code: 200 } })

    expect(fetchMock).toHaveBeenCalledWith(
      'http://backend.test/api/v1/procurement/purchase-requests/import',
      expect.objectContaining({
        method: 'POST',
        body: formData,
        headers: expect.objectContaining({ Authorization: 'Bearer server-token' }),
      }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/purchasing')
  })

  it('imports without an auth header when no server token exists', async () => {
    mocks.getServerToken.mockResolvedValueOnce(null)
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, message: 'success', data: null }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(importPurchaseRequestTable(new FormData())).resolves.toMatchObject({ ok: true, data: { code: 200 } })

    const headers = fetchMock.mock.calls[0][1].headers as HeadersInit
    expect(headers).not.toHaveProperty('Authorization')
  })

  it('deletes a request and syncs the material source with revalidation', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({ code: 200, message: 'success', data: { success_count: 1, fail_count: 0 } }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          code: 200,
          message: 'success',
          data: { synced_count: 12, deactivated_count: 0 },
        }),
      )
    vi.stubGlobal('fetch', fetchMock)

    await expect(deletePurchaseRequest('req-1')).resolves.toMatchObject({ code: 200 })
    await expect(syncProcurementMaterialSource()).resolves.toMatchObject({ code: 200 })

    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      'http://backend.test/api/v1/procurement/purchase-requests/req-1',
      expect.objectContaining({ method: 'DELETE' }),
    )
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      'http://backend.test/api/v1/procurement/material-source-config/sync',
      expect.objectContaining({ method: 'POST', body: JSON.stringify({}) }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/purchasing')
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/purchasing/material-library')
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/purchasing/settings')
  })

  function planData() {
    return { total_rows: 2, group_count: 1, rows: [] }
  }

  it('checks a hardware plan by forwarding the file without a JSON content type', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, message: 'success', data: planData() }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const formData = new FormData()
    formData.append('file', new File(['bytes'], '计划.xlsx'))

    await expect(checkHardwarePlanStock(formData)).resolves.toEqual({
      ok: true,
      data: { code: 200, message: 'success', data: planData() },
    })

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('http://backend.test/api/v1/procurement/hardware-plan/check')
    expect(init.method).toBe('POST')
    expect(init.body).toBe(formData)
    expect(init.cache).toBe('no-store')
    expect(init.headers).toMatchObject({
      Authorization: 'Bearer server-token',
      'X-Dazah-Page-Path': '/purchasing/request/hardware',
    })
    expect(init.headers).not.toHaveProperty('Content-Type')
    // 只读核对，不触发任何缓存失效
    expect(mocks.revalidatePath).not.toHaveBeenCalled()
  })

  it('downloads the hardware plan result as base64', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(new Uint8Array([1, 2, 3]), {
        status: 200,
        headers: {
          'content-type':
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
          'content-disposition':
            "attachment; filename*=utf-8''%E6%A0%B8%E5%AF%B9_12%E6%9C%88.xlsx",
        },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const formData = new FormData()
    formData.append('file', new File(['bytes'], '计划.xlsx'))

    await expect(downloadHardwarePlanResult(formData)).resolves.toEqual({
      ok: true,
      filename: '核对_12月.xlsx',
      base64: Buffer.from([1, 2, 3]).toString('base64'),
    })

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('http://backend.test/api/v1/procurement/hardware-plan/result')
    expect(init.method).toBe('POST')
    expect(init.body).toBe(formData)
    expect(init.headers).not.toHaveProperty('Content-Type')
    expect(mocks.revalidatePath).not.toHaveBeenCalled()
  })

  it('returns the failure message when the result download fails', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse(
          {
            code: 422,
            message: 'upstream',
            detail: { error_code: 'PROCUREMENT_IMPORT_TABLE_INVALID' },
          },
          422,
        ),
      ),
    )

    await expect(downloadHardwarePlanResult(new FormData())).resolves.toEqual({
      ok: false,
      message: '无法读取五金计划表格，请确认为有效的 xlsx 或 xls 文件',
    })
  })

  it('falls back to the status text when the download failure has no code', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('bad gateway', { status: 502 })),
    )

    await expect(downloadHardwarePlanResult(new FormData())).resolves.toMatchObject({
      ok: false,
    })
  })

  it.each([
    [
      422,
      'PROCUREMENT_HARDWARE_PLAN_UNRECOGNIZED',
      '无法识别表格结构，请检查表头是否包含物料编码、物料描述和数量',
    ],
    [
      422,
      'PROCUREMENT_IMPORT_TABLE_INVALID',
      '无法读取五金计划表格，请确认为有效的 xlsx 或 xls 文件',
    ],
    [
      503,
      'PROCUREMENT_HARDWARE_STOCK_NOT_SYNCED',
      '仓储五金库存尚未同步，请先在仓储模块完成五金库存同步',
    ],
    [
      503,
      'PROCUREMENT_HARDWARE_PLAN_AI_UNAVAILABLE',
      'AI 服务尚未配置，无法识别该表格的表头',
    ],
  ])('maps a %s response with code %s to its safe message', async (status, code, message) => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse(
          { code: status, message: 'upstream detail', detail: { error_code: code } },
          status,
        ),
      ),
    )

    await expect(checkHardwarePlanStock(new FormData())).resolves.toEqual({
      ok: false,
      message,
    })
  })

  it.each([
    [413, '文件过大，请缩小文件后重试'],
    [429, '操作过于频繁，请稍后重试'],
  ])('uses the shared status message for a %s without a business code', async (status, message) => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse({ code: status, message: 'upstream detail' }, status),
      ),
    )

    await expect(checkHardwarePlanStock(new FormData())).resolves.toEqual({
      ok: false,
      message,
    })
  })

  it.each([
    [
      503,
      () => jsonResponse({ code: 503, message: 'upstream', detail: { error_code: 'OTHER' } }, 503),
    ],
    [200, () => jsonResponse({ code: 200, message: 'success', data: null })],
    [502, () => new Response('bad gateway', { status: 502 })],
  ])('returns a referenced fallback for an unusable %s response', async (_status, respond) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(respond()))

    await expect(checkHardwarePlanStock(new FormData())).resolves.toEqual({
      ok: false,
      message: '库存核对未完成，请稍后重试',
      reference: expect.any(String),
    })
  })

  it('returns a referenced fallback when the backend is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('fetch failed')))

    await expect(checkHardwarePlanStock(new FormData())).resolves.toEqual({
      ok: false,
      message: '库存核对未完成，请稍后重试',
      reference: expect.any(String),
    })
  })

  it('previews price history import and returns the parsed payload', async () => {
    const body = {
      code: 200,
      message: 'success',
      data: {
        file_name: '2024.xlsx',
        total_records: 2,
        sheets: [],
        skipped_sheets: [],
        ai_used: false,
        estimated_new: 2,
        estimated_update: 0,
      },
    }
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(body))
    vi.stubGlobal('fetch', fetchMock)
    const formData = new FormData()
    formData.append('file', new File(['bytes'], '2024.xlsx'))

    await expect(previewPriceHistoryImport(formData)).resolves.toMatchObject({
      ok: true,
      data: body,
    })

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe(
      'http://backend.test/api/v1/procurement/material-prices/history-import/preview',
    )
    expect(init.method).toBe('POST')
    expect(init.body).toBe(formData)
    expect(init.headers).not.toHaveProperty('Content-Type')
  })

  it('surfaces preview recognition failures with the policy message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse(
          {
            detail: { error_code: 'PROCUREMENT_IMPORT_TABLE_INVALID' },
            message: '未能识别',
          },
          422,
        ),
      ),
    )
    const result = await previewPriceHistoryImport(new FormData())
    expect(result.ok).toBe(false)
    if (!result.ok) {
      expect(result.message).toContain('无法从表格中识别出价格数据')
    }
  })

  it('imports price history with the confirmed sheet plan', async () => {
    const body = {
      code: 200,
      message: 'success',
      data: {
        file_name: '2024.xlsx',
        total_records: 3,
        inserted: 1,
        updated: 2,
        anomaly_flagged: true,
        ai_used: false,
        sheets: [],
        skipped_sheets: [],
      },
    }
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(body))
    vi.stubGlobal('fetch', fetchMock)
    const formData = new FormData()
    formData.append('sheet_plan', '[]')

    await expect(importPriceHistory(formData)).resolves.toMatchObject({
      ok: true,
      result: { inserted: 1, updated: 2 },
    })

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe(
      'http://backend.test/api/v1/procurement/material-prices/history-import',
    )
    expect(init.method).toBe('POST')
  })

  it('maps ai-unavailable import failures to a friendly message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse(
          {
            code: 503,
            detail: { error_code: 'PROCUREMENT_PRICE_IMPORT_AI_UNAVAILABLE' },
          },
          503,
        ),
      ),
    )
    const outcome = await importPriceHistory(new FormData())
    expect(outcome.ok).toBe(false)
    if (!outcome.ok) {
      expect(outcome.message).toContain('AI 服务尚未配置')
    }
  })

  it('maps generic import failures to the backend message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse({ message: '导入确认参数格式不正确' }, 422),
      ),
    )
    const outcome = await importPriceHistory(new FormData())
    expect(outcome.ok).toBe(false)
    if (!outcome.ok) {
      expect(outcome.message).toBe('导入确认参数格式不正确')
    }
  })

  it('creates a contract ledger row and refreshes the summary', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse({
          code: 200,
          message: 'ok',
          data: { id: 'row-1', contract_name: '活性炭' },
        }),
      ),
    )
    const response = await createProcurementContractLedger({
      signed_on: '2024-03-02',
      contract_name: '活性炭',
      contract_number: 'HT-2',
    })
    expect(response.code).toBe(200)
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/purchasing/contract-summary')
  })

  it('deletes a contract ledger row after the caller confirms', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse({ code: 200, message: '合同已从飞书台账删除', data: { id: 'row-1' } }),
      ),
    )
    const response = await deleteProcurementContractLedger('row-1')
    expect(response.code).toBe(200)
    expect(String(vi.mocked(fetch).mock.calls[0]?.[0])).toContain(
      '/api/v1/procurement/contract-ledger/row-1',
    )
    expect(vi.mocked(fetch).mock.calls[0]?.[1]).toMatchObject({ method: 'DELETE' })
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/purchasing/contract-summary')
  })

  it('tests, saves, and starts a contract ledger sync', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn()
        .mockResolvedValueOnce(jsonResponse({ code: 200, message: 'ok', data: { sheets: [] } }))
        .mockResolvedValueOnce(jsonResponse({ code: 200, message: 'ok', data: { id: 'cfg' } }))
        .mockResolvedValueOnce(jsonResponse({ code: 200, message: 'ok', data: { config: { id: 'cfg' } } })),
    )
    await expect(testProcurementContractLedger('https://example.feishu.cn/sheets/t')).resolves.toMatchObject({ code: 200 })
    await expect(saveProcurementContractLedger('https://example.feishu.cn/sheets/t')).resolves.toMatchObject({ code: 200 })
    await expect(syncProcurementContractLedger()).resolves.toMatchObject({ code: 200 })
  })

  it('decodes the ledger message on a generated contract', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(new Uint8Array([1, 2]), {
          status: 200,
          headers: {
            'content-type': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            'x-contract-ledger-status': 'failed',
            'x-contract-ledger-message': '%E5%86%99%E5%85%A5%E5%A4%B1%E8%B4%A5%',
          },
        }),
      ),
    )
    const result = await generateProcurementContract({
      contract_name: '活性炭',
      contract_number: 'HT-2',
    } as never)
    expect(result.ok).toBe(true)
    if (result.ok) {
      expect(result.ledgerStatus).toBe('failed')
      expect(result.ledgerMessage).toBe('%E5%86%99%E5%85%A5%E5%A4%B1%E8%B4%A5%')
    }
  })

  it('reads a contract template layout and uploads a template', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ code: 200, message: 'ok', data: { fill_count: 2, blocks: [] } }))
      .mockResolvedValueOnce(jsonResponse({ code: 200, message: '合同模板已保存' }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(getContractTemplateLayout('fixed-assets')).resolves.toMatchObject({ code: 200 })
    const formData = new FormData()
    await expect(uploadContractTemplate('hardware', formData)).resolves.toMatchObject({ ok: true })
    expect(String(fetchMock.mock.calls[0][0])).toContain('/contract-templates/fixed-assets/layout')
    expect(String(fetchMock.mock.calls[1][0])).toContain('/contract-templates/hardware')
  })

  it('extracts a bid and reports the backend message when recognition fails', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({
        code: 200,
        data: {
          draft: { items: [] },
          questions: [{ field: 'pay', prompt: '付款方式' }],
          supplier_id: 's1',
          supplier_name: '科隆',
          author_letter: 'Q',
          awards: [{ supplier_name: '科隆', items: [] }],
        },
      }))
      .mockResolvedValueOnce(jsonResponse({ message: '标书里没有报价' }, 422))
      .mockResolvedValueOnce(new Response('not-json', { status: 500 })))
    const ok = await extractProcurementContract(new FormData())
    expect(ok.ok).toBe(true)
    if (ok.ok) {
      expect(ok.supplierName).toBe('科隆')
      expect(ok.authorLetter).toBe('Q')
      expect(ok.questions).toHaveLength(1)
    }
    await expect(extractProcurementContract(new FormData())).resolves.toMatchObject({
      ok: false,
      message: '标书里没有报价',
    })
    await expect(extractProcurementContract(new FormData())).resolves.toMatchObject({
      ok: false,
      message: '标书识别失败: 500',
    })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ detail: '订单号不能为空' }, 422)))
    await expect(extractProcurementContract(new FormData())).resolves.toMatchObject({
      ok: false,
      message: '订单号不能为空',
    })
  })

  it('recalls the group message and saves a supplier profile', async () => {
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse({ code: 200, message: '已撤回' }))
      .mockResolvedValueOnce(jsonResponse({ message: '群里没有可撤回的流水消息' }, 400))
      .mockResolvedValueOnce(jsonResponse({ code: 200, message: 'ok', data: { id: 's1' } })))
    await expect(recallContractGroupMessage()).resolves.toEqual({ ok: true })
    await expect(recallContractGroupMessage()).resolves.toMatchObject({
      ok: false,
      message: '群里没有可撤回的流水消息',
    })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('nope', { status: 500 })))
    await expect(recallContractGroupMessage()).resolves.toMatchObject({
      ok: false,
      message: '撤回群消息失败: 500',
    })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ code: 200, message: 'ok', data: { id: 's1' } })))
    await expect(updateSupplierProfile('s1', { supplier_name: '科隆' })).resolves.toMatchObject({ ok: true })
  })

  it('imports a supplier table without cleaning and reports fill failures', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ code: 200, message: 'ok', data: { created_count: 1 } })))
    await expect(importSupplierTable(new FormData(), false)).resolves.toMatchObject({ ok: true })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('bad', { status: 500, statusText: 'ERR' })))
    await expect(generateMaterialPriceFill(new FormData())).resolves.toMatchObject({ ok: false })
    await expect(downloadFillReview(new FormData())).resolves.toMatchObject({ ok: false })
  })
})
