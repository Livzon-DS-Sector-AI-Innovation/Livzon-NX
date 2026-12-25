import { afterEach, describe, expect, it, vi } from 'vitest'
import { DAILY_USAGE_DATASET, QUALITY_LABELS, fetchWorkbookHistory, fetchEnergyWorkbookExport, formatAmount, ledgerRequest, reportQuery, resolveLedgerAction, workbookDatasetName } from './energy-ledger'

afterEach(() => vi.unstubAllGlobals())

describe('energy entry precision and draft submissions', () => {
  it('labels source formula failures distinctly from blank source values', () => {
    expect(QUALITY_LABELS.source_formula_error).toBe('原表公式需核对')
    expect(QUALITY_LABELS.source_blank).toBe('原表空白')
    expect(QUALITY_LABELS.source_field_missing).toBe('本月缺少对应业务字段')
    expect(QUALITY_LABELS.source_formula_cycle).toBe('原表循环引用')
    expect(QUALITY_LABELS.source_date_conflict).toBe('引用日期需核对')
    expect(QUALITY_LABELS.negative_usage).toBe('用量为负，需核对')
  })
  it('resolves existing daily summary links to the daily usage report', () => {
    expect(workbookDatasetName('日总量')).toBe(DAILY_USAGE_DATASET)
    expect(workbookDatasetName('日用量')).toBe(DAILY_USAGE_DATASET)
    expect(workbookDatasetName('电量')).toBe('电量')
  })
  it('labels missing data and a fully observed zero denominator distinctly', () => {
    expect(QUALITY_LABELS.missing_reading).toBe('待补数')
    expect(QUALITY_LABELS.missing_dependency).toBe('待补数')
    expect(QUALITY_LABELS.not_applicable).toBe('不适用')
  })
  it('labels reviewed exceptions as pending confirmation', () => { expect(QUALITY_LABELS.pending_review).toBe('待确认') })
  it('shows structured Server Action errors in production without relying on thrown server errors', async () => {
    await expect(resolveLedgerAction(Promise.resolve({ ok: false, message: '数据已被其他人修改，请刷新' }))).rejects.toThrow('数据已被其他人修改')
    expect(await resolveLedgerAction(Promise.resolve({ ok: true, data: 0 }))).toBe(0)
  })
  it('distinguishes missing from zero and keeps significant digits', () => {
    expect(formatAmount(null)).toBe('—')
    expect(formatAmount('0E-8')).toBe('0')
    expect(formatAmount('10.1000')).toBe('10.1')
    expect(formatAmount('100')).toBe('100')
  })
  it('serializes filters without dropping numeric zero', () => {
    expect(reportQuery({ start_date: '2026-07-01', workshop: '101车间', page: 0, category: undefined })).toBe('start_date=2026-07-01&workshop=101%E8%BD%A6%E9%97%B4&page=0')
  })
  it('encodes a cell history query without splitting sheet names', async () => {
    const request = vi.fn().mockResolvedValue(Response.json({ data: { original: { status: 'source_blank' }, changes: [] } }))
    vi.stubGlobal('fetch', request)
    await expect(fetchWorkbookHistory({ dataset: 'A&B', column: 3, day: '2026-12-01' })).resolves.toMatchObject({ changes: [] })
    expect(request.mock.calls[0][0]).toContain('/reporting/workbook/history?dataset=A%26B&column=3&day=2026-12-01')
  })
  it('returns useful authorization errors without swallowing them', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ message: '无权填写该原始数据' }), { status: 403 })))
    await expect(ledgerRequest('/input-readings')).rejects.toThrow('无权填写该原始数据')
  })
  it.each([500, 502])('handles plain-text server errors without leaking their content (%s)', async status => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('Internal Server Error', { status })))
    await expect(ledgerRequest('/reporting')).rejects.toThrow(`能源服务暂不可用（${status}），请稍后重试`)
  })
  it('handles malformed successful responses as an energy service error', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>upstream page</html>', { status: 200 })))
    await expect(ledgerRequest('/reporting')).rejects.toThrow('能源服务返回格式异常，请稍后重试')
  })
  it('downloads the selected workbook in report page context and rejects forbidden exports', async () => {
    const fetch = vi.fn().mockResolvedValueOnce(new Response(new Uint8Array([80, 75]), {
      headers: { 'Content-Type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' },
    })).mockResolvedValueOnce(new Response(null, { status: 403 }))
    vi.stubGlobal('fetch', fetch)
    const params = { year: 2026, month: 7, dataset: '电量' }
    expect(new Uint8Array(await fetchEnergyWorkbookExport(params))).toEqual(new Uint8Array([80, 75]))
    expect(fetch).toHaveBeenCalledWith('/api/v1/energy/reporting/workbook/export?year=2026&month=7&dataset=%E7%94%B5%E9%87%8F', {
      headers: { 'X-Dazah-Page-Path': '/energy/reports' }, cache: 'no-store',
    })
    await expect(fetchEnergyWorkbookExport(params)).rejects.toThrow('权限')
  })
})
