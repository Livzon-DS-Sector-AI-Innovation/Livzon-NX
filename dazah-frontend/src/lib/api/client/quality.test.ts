import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  fetchAnomalyAnalysisStatus,
  fetchQualityPersonDirectory,
  fetchQualityPersonOptions,
  searchQualityPersonOptions,
  fetchValidationFormLinks,
  fetchValidationPersonOptions,
  fetchFeishuValidations,
  fetchAnomalyDashboard,
  fetchAnomalyReportFields,
  fetchAnomalyReportRecords,
  fetchAnomalyReportShareLinks,
  fetchAnomalyReportYears,
  fetchQcValidationFields,
  fetchQcValidationRecords,
  fetchQcValidationShareLinks,
  fetchQcValidationYears,
  fetchChangeActionPlanDueStatus,
  fetchOotLimitProductExport,
  fetchOotLimitProductsExportAll,
} from './quality'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

describe('annual validation ledger', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('reads the selected annual snapshot through the list endpoint', async () => {
    const rows = [{ record_id: 'val-2026', title: '年度设备确认' }]
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ data: rows, meta: { total: 1 } }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchFeishuValidations({ year: 2026, keyword: '', status: null })).resolves.toEqual({ items: rows, total: 1 })
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith('/api/v1/quality/feishu/validations?year=2026')
  })

  it('reports invalid date ranges from the ledger endpoint', async () => {
    const message = '起草时间的开始日期不能晚于结束日期'
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ message }, 422)))
    await expect(fetchFeishuValidations({
      drafted_at_from: '2026-03-01',
      drafted_at_to: '2026-02-01',
    })).rejects.toThrow(message)
  })
})

describe('quality settings recipient search', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('searches the HR-backed directory with a trimmed name and bounded limit', async () => {
    const people = [{ open_id: 'ou_hr', name: '张三', department: 'QA' }]
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ data: people }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(searchQualityPersonOptions(' 张三 ', 20)).resolves.toEqual(people)
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/person-options?keyword=%E5%BC%A0%E4%B8%89&limit=20',
    )
  })

  it('returns no candidates for an unmatched name', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ data: [] })))
    await expect(searchQualityPersonOptions('不存在')).resolves.toEqual([])
  })

  it('preserves permission and unsynced-directory errors', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ message: '无权限查询人员' }, 403)))
    await expect(searchQualityPersonOptions('张')).rejects.toThrow('无权限查询人员')
  })
})

describe('quality client - qc validation', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('fetches qc validation years from data envelope', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({
        code: 200,
        data: { years: [{ year: 2026, status: 'in_progress' }] },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchQcValidationYears()).resolves.toEqual([
      { year: 2026, status: 'in_progress' },
    ])
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/quality/validation-qc/years')
  })

  it('returns empty years when data missing', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ code: 200 })))
    await expect(fetchQcValidationYears()).resolves.toEqual([])
  })

  it('fetches qc validation fields with year query', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, data: { fields: [{ field_name: '检验项目' }] } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchQcValidationFields(2026)).resolves.toEqual({
      fields: [{ field_name: '检验项目' }],
    })
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/validation-qc/fields?year=2026',
    )
  })

  it('fetches qc validation records with keyword and pagination params', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, data: { items: [], total: 0 } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      fetchQcValidationRecords(2026, { keyword: '含量', page: 2, page_size: 10 }),
    ).resolves.toEqual({ items: [], total: 0 })
    const url = String(fetchMock.mock.calls[0][0])
    expect(url).toContain('/api/v1/quality/validation-qc/records?')
    expect(url).toContain('year=2026')
    expect(url).toContain('keyword=%E5%90%AB%E9%87%8F')
    expect(url).toContain('page=2')
    expect(url).toContain('page_size=10')
  })

  it('builds share links via POST', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({
        code: 200,
        data: { record_share_links: { 'rec-1': 'https://feishu.example/r1' } },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      fetchQcValidationShareLinks(2026, ['rec-1']),
    ).resolves.toEqual({ 'rec-1': 'https://feishu.example/r1' })
    const [, init] = fetchMock.mock.calls[0]
    expect(init?.method).toBe('POST')
    expect(JSON.parse(String(init?.body))).toEqual({
      fields: { record_ids: ['rec-1'] },
    })
  })

  it('throws parseError on failure responses', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ detail: '服务不可用' }, 500)))
    await expect(fetchQcValidationRecords(2026)).rejects.toThrow('服务不可用')
  })
})

describe('document catalog page context', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('passes the documents page key when loading departments and entries', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => jsonResponse({ data: [] }))
    vi.stubGlobal('fetch', fetchMock)
    const { fetchDocumentDepartments, fetchDocumentEntries } = await import('./quality')

    await expect(fetchDocumentDepartments()).resolves.toEqual([])
    await expect(fetchDocumentEntries({ page: 2 })).resolves.toEqual({ items: [], total: 0 })
    expect(fetchMock).toHaveBeenNthCalledWith(1, '/api/v1/quality/document-departments', {
      headers: { 'X-Dazah-Page-Key': 'quality:documents' },
    })
    expect(fetchMock).toHaveBeenNthCalledWith(2, '/api/v1/quality/document-entries?page=2', {
      headers: { 'X-Dazah-Page-Key': 'quality:documents' },
    })
  })
})

describe('quality client - finished product anomaly', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('fetches anomaly report years from data envelope', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({
        code: 200,
        data: { years: [{ year: 2026, status: 'in_progress' }] },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchAnomalyReportYears()).resolves.toEqual([
      { year: 2026, status: 'in_progress' },
    ])
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/finished-product-anomaly/years'
    )
  })

  it('fetches anomaly dashboard with and without year query', async () => {
    const dashboard = { year: 2026, totals: { records: 3 } }
    const fetchMock = vi
      .fn()
      .mockImplementation(() => Promise.resolve(jsonResponse({ code: 200, data: dashboard })))
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchAnomalyDashboard(2026)).resolves.toEqual(dashboard)
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/finished-product-anomaly/dashboard?year=2026'
    )

    await expect(fetchAnomalyDashboard()).resolves.toEqual(dashboard)
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/v1/quality/finished-product-anomaly/dashboard'
    )
  })

  it('encodes anomaly analysis job id in status query', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, data: { job_id: 'job 1', status: 'running' } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchAnomalyAnalysisStatus('job 1')).resolves.toEqual({
      job_id: 'job 1',
      status: 'running',
    })
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/finished-product-anomaly/analysis/status?job_id=job%201'
    )
  })

  it('fetches anomaly report fields with year query', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, data: { fields: [{ field_name: '异常描述' }] } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchAnomalyReportFields(2026)).resolves.toEqual({
      fields: [{ field_name: '异常描述' }],
    })
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/finished-product-anomaly/fields?year=2026'
    )
  })

  it('fetches anomaly report records with keyword and pagination params', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, data: { items: [], total: 0 } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      fetchAnomalyReportRecords(2026, { keyword: '色度', page: 2, page_size: 20 })
    ).resolves.toEqual({ items: [], total: 0 })
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/finished-product-anomaly/records?year=2026&keyword=%E8%89%B2%E5%BA%A6&page=2&page_size=20'
    )
  })

  it('posts record ids and returns share link map', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({
        code: 200,
        data: { record_share_links: { 'rec-1': 'https://feishu/rec-1' } },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      fetchAnomalyReportShareLinks(2026, ['rec-1'])
    ).resolves.toEqual({ 'rec-1': 'https://feishu/rec-1' })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe(
      '/api/v1/quality/finished-product-anomaly/records/share-links?year=2026'
    )
    expect(init.method).toBe('POST')
    expect(JSON.parse(init.body)).toEqual({ fields: { record_ids: ['rec-1'] } })
  })

  it('returns empty share link map when data missing', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse({ code: 200 }))
    )
    await expect(fetchAnomalyReportShareLinks(2026, [])).resolves.toEqual({})
  })
})

describe('quality client - person directory and validation form links', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('fetches person directory from person-options endpoint', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, data: [{ open_id: 'ou_1', name: '张三' }] })
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchQualityPersonDirectory()).resolves.toEqual([
      { open_id: 'ou_1', name: '张三' },
    ])
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/quality/person-options?limit=1000')
  })

  it('falls back to empty list when directory data missing', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ code: 200 })))
    await expect(fetchQualityPersonDirectory()).resolves.toEqual([])
  })

  it('builds validation person-options query with trimmed keyword', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, data: [{ id: 'ou_1', name: ' 李四 ' }] })
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchValidationPersonOptions(' 李四 ')).resolves.toEqual([
      { id: 'ou_1', name: ' 李四 ' },
    ])
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/validations/person-options?keyword=%E6%9D%8E%E5%9B%9B&limit=500'
    )
  })

  it('omits keyword param when blank and respects custom limit', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ code: 200, data: [] }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchValidationPersonOptions('   ', 10)).resolves.toEqual([])
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/validations/person-options?limit=10'
    )
  })

  it('reads validation form links from years envelope', async () => {
    const years = [{ year: 2026, form_url: 'https://form', table_configured: true }]
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, data: { years } })
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchValidationFormLinks()).resolves.toEqual(years)
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/feishu/validations/form-links'
    )
  })

  it('returns empty form links when years missing', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse({ code: 200 })))
    await expect(fetchValidationFormLinks()).resolves.toEqual([])
  })
})

describe('quality client - oot limit notice export', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('exports single product notice with disposition filename', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(new Blob(['docx-bytes']), {
        status: 200,
        headers: {
          'content-disposition':
            "attachment; filename=notice.docx; filename*=UTF-8''%E5%91%8A%E7%9F%A5%E5%8D%95.docx",
        },
      })
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await fetchOotLimitProductExport('product-1')
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/oos-oot/oot-limit-products/product-1/export'
    )
    expect(result.filename).toBe('告知单.docx')
    expect(result.blob.size).toBeGreaterThan(0)
  })

  it('exports all notices as zip with fallback filename', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(new Blob(['zip-bytes']), { status: 200 })
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await fetchOotLimitProductsExportAll()
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/oos-oot/oot-limit-products/export/all'
    )
    expect(result.filename).toBe('OOT限度告知单.zip')
    expect(result.blob.size).toBeGreaterThan(0)
  })

  it('surfaces backend error message when nothing to export', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ detail: '暂无可导出的OOT限度产品' }, 404)
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchOotLimitProductsExportAll()).rejects.toThrow(
      '暂无可导出的OOT限度产品'
    )
  })

  it('fetches inspection materials and falls back to empty list', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, data: [{ entity_code: 'qc_solid_ys001', name: '固体物料' }] }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const { fetchInspectionMaterials } = await import('./quality')
    await expect(fetchInspectionMaterials()).resolves.toEqual([
      { entity_code: 'qc_solid_ys001', name: '固体物料' },
    ])
    expect(fetchMock).toHaveBeenCalledWith('/api/v1/quality/inspection/materials')

    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 500 }))
    await expect(fetchInspectionMaterials()).resolves.toEqual([])
    vi.unstubAllGlobals()
  })

  it('fetches the instrument profile and surfaces backend errors', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, data: { matched_code: 'E1' } }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const { fetchInstrumentProfile } = await import('./quality')
    await expect(fetchInstrumentProfile('r1')).resolves.toEqual({ matched_code: 'E1' })
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/instruments/equipment/r1/profile',
    )
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse({ message: '档案不存在' }, 404)),
    )
    await expect(fetchInstrumentProfile('r1')).rejects.toThrow('档案不存在')
    vi.unstubAllGlobals()
  })

  it('previews and confirms an instrument workbook import', async () => {
    const fetchMock = vi.fn().mockImplementation(async () =>
      jsonResponse({ code: 200, data: { create_count: 1, update_count: 0 } }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const { confirmInstrumentImport, previewInstrumentImport } = await import('./quality')
    const file = new File(['x'], 'instruments.xlsx', {
      type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    })
    await expect(previewInstrumentImport(file)).resolves.toEqual({
      create_count: 1,
      update_count: 0,
    })
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/instruments/equipment/import/preview',
      expect.objectContaining({ method: 'POST' }),
    )
    await expect(confirmInstrumentImport(file)).resolves.toEqual({
      create_count: 1,
      update_count: 0,
    })
    expect(fetchMock).toHaveBeenLastCalledWith(
      '/api/v1/quality/instruments/equipment/import/confirm',
      expect.objectContaining({ method: 'POST' }),
    )
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse({ message: '文件解析失败' }, 400)),
    )
    await expect(previewInstrumentImport(file)).rejects.toThrow('文件解析失败')
    vi.unstubAllGlobals()
  })
})

describe('quality client - person options', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('filters person options by departments and tolerates non-array input', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, data: [{ open_id: 'ou_1', name: '张三' }] }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchQualityPersonOptions(['QC', 'AI创新部'])).resolves.toEqual([
      { open_id: 'ou_1', name: '张三' },
    ])
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/quality/person-options?limit=1000&departments=QC%2CAI%E5%88%9B%E6%96%B0%E9%83%A8',
    )

    // 契约测试用字符串填充参数时不应崩溃，且不带 departments 参数
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(jsonResponse({ code: 200, data: [] })),
    )
    await expect(
      fetchQualityPersonOptions('demo' as unknown as string[]),
    ).resolves.toEqual([])
    const url = String(vi.mocked(fetch).mock.calls[0][0])
    expect(url).toBe('/api/v1/quality/person-options?limit=1000')
  })
})

describe('飞书 CAPA 台账客户端退休', () => {
  it('不再导出 fetchFeishuCapas', async () => {
    const qualityClient = await import('./quality')
    expect(
      (qualityClient as Record<string, unknown>).fetchFeishuCapas,
    ).toBeUndefined()
  })
})

describe('变更行动计划到期状态客户端', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('fetchChangeActionPlanDueStatus 带 lead_days 请求并返回 data', async () => {
    const payload = { code: 200, data: { overdue: 3, dueSoon: 5 } }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(payload)))
    const result = await fetchChangeActionPlanDueStatus(7)
    expect(result).toEqual(payload.data)
    expect(String(vi.mocked(fetch).mock.calls[0][0])).toBe(
      '/api/v1/quality/change-action-plans/due-status?lead_days=7',
    )
  })
})
