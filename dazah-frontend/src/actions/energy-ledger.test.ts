import { afterEach, describe, expect, it, vi } from 'vitest'

vi.mock('next/cache', () => ({ revalidatePath: vi.fn() }))
vi.mock('@/lib/auth', () => ({ getAuthHeaders: vi.fn(async () => ({ 'Content-Type': 'application/json' })) }))
vi.mock('@/lib/api/energy-ledger', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/api/energy-ledger')>(),
  ledgerRequest: vi.fn(),
}))

import { revalidatePath } from 'next/cache'
import { getAuthHeaders } from '@/lib/auth'
import { EnergyLedgerRequestError, ledgerRequest } from '@/lib/api/energy-ledger'
import * as actions from './energy-ledger'
const { previewLedgerImport } = actions

afterEach(() => { vi.clearAllMocks(); vi.unstubAllGlobals() })

describe('energy import server action', () => {
  it('sends the selected date boundaries as query parameters and preserves the file', async () => {
    vi.mocked(ledgerRequest).mockResolvedValue({ id: 'batch', status: 'preview', payload: {} })
    const data = new FormData()
    data.set('year', '2026'); data.set('start_date', '2026-06-27'); data.set('end_date', '2026-07-19')
    data.set('file', new Blob(['workbook']), 'energy.xlsx')
    expect((await previewLedgerImport(data)).ok).toBe(true)
    expect(ledgerRequest).toHaveBeenCalledWith('/imports/preview?year=2026&start_date=2026-06-27&end_date=2026-07-19', { method: 'POST', body: data }, { 'X-Dazah-Page-Path': '/energy/reports' })
    expect(data.get('file')).toBeInstanceOf(Blob)
    expect(data.has('start_date')).toBe(false)
  })
  it('returns a structured failure without losing the selected date boundaries', async () => {
    vi.mocked(ledgerRequest).mockRejectedValue(new Error('offline'))
    const data = new FormData(); data.set('year', '2026'); data.set('end_date', '2026-07-19')
    expect((await previewLedgerImport(data)).ok).toBe(false)
    expect(ledgerRequest).toHaveBeenCalledWith('/imports/preview?year=2026&end_date=2026-07-19', expect.anything(), { 'X-Dazah-Page-Path': '/energy/reports' })
  })
  it('uses the workbook import default range when the page sends file and year', async () => {
    vi.mocked(ledgerRequest).mockResolvedValue({ id: 'batch', status: 'preview', payload: {} })
    const data = new FormData()
    data.set('year', '2026')
    data.set('file', new Blob(['workbook']), 'energy.xlsx')
    expect((await previewLedgerImport(data)).ok).toBe(true)
    expect(ledgerRequest).toHaveBeenCalledWith('/imports/preview?year=2026', { method: 'POST', body: data }, { 'X-Dazah-Page-Path': '/energy/reports' })
  })
})

describe('energy mutation contracts', () => {
  it('retains the original entry permission context when saving from a report cell', async () => {
    vi.mocked(ledgerRequest).mockResolvedValue({ items: [] })
    const payload = { dataset: '饮用水码', reading_date: '2026-07-01', draft: false, reason: '', values: [{ point_id: 'p1', version: 0, value: '0' }] }
    await actions.saveDirectReadings(payload)
    expect(ledgerRequest).toHaveBeenCalledWith('/input-readings', { method: 'PUT', body: JSON.stringify(payload) }, { 'Content-Type': 'application/json', 'X-Dazah-Page-Path': '/energy/reports' })
  })
  const cases: { name: string; invoke: () => Promise<unknown>; path: string; method: string; payload: unknown }[] = [
    { name: 'bot configuration', invoke: () => actions.saveLedgerBot({ definition: { enabled: false, app_id: '', base_url: '' }, version: 2 }), path: '/bot-config', method: 'PUT', payload: { definition: { enabled: false, app_id: '', base_url: '' }, version: 2 } },
    { name: 'notification retry', invoke: () => actions.retryLedgerNotification('notice/1'), path: '/notification-runs/notice%2F1/retry', method: 'POST', payload: {} },
    { name: 'import confirmation', invoke: () => actions.confirmLedgerImport('batch/1'), path: '/imports/batch%2F1/confirm', method: 'POST', payload: { reason: '通过能源报表导入 Excel' } },
  ]
  it.each(cases)('$name preserves its payload, authentication and invalidates the energy layout', async ({ invoke, path, method, payload }) => {
    vi.mocked(ledgerRequest).mockResolvedValue({ id: 'saved' })
    expect(await invoke()).toEqual({ ok: true, data: { id: 'saved' } })
    expect(ledgerRequest).toHaveBeenCalledWith(path, { method, body: JSON.stringify(payload) }, { 'Content-Type': 'application/json', ...(path.startsWith('/imports/') ? { 'X-Dazah-Page-Path': '/energy/reports' } : {}) })
    expect(revalidatePath).toHaveBeenCalledWith('/energy', 'layout')
  })
  it.each([new EnergyLedgerRequestError('版本已变化，请刷新'), new Error('internal connection detail')])('keeps public failures and hides internal failures without invalidating data', async error => {
    vi.mocked(ledgerRequest).mockRejectedValue(error)
    const result = await actions.saveDirectReadings({ dataset: '电量', reading_date: '2026-10-20', draft: false, reason: '', values: [{ point_id: 'p1', value: '0', version: 0 }] })
    expect(result).toEqual({ ok: false, message: error instanceof EnergyLedgerRequestError ? error.message : '请求未完成，请稍后重试；本次输入已保留' })
    expect(revalidatePath).not.toHaveBeenCalled()
  })
})

describe('Feishu entry card mutations', () => {
  it.each(['reports', 'settings'] as const)('retries the original card update with the %s page context', async page => {
    vi.mocked(getAuthHeaders).mockResolvedValueOnce({ Authorization: 'Bearer test' })
    const id = '00000000-0000-4000-8000-000000000002'
    const data = { id, status: 'completed', receipt_status: 'pending' }
    const fetcher = vi.fn().mockResolvedValue(Response.json({ data }))
    vi.stubGlobal('fetch', fetcher)
    expect(await actions.retryEnergyEntryCardReceipt(id, page)).toEqual({ ok: true, data })
    expect(fetcher).toHaveBeenCalledWith(expect.stringContaining(`/api/v1/energy/entry-card-receipts/${id}/retry`), {
      method: 'POST', cache: 'no-store',
      headers: { Authorization: 'Bearer test', 'X-Dazah-Page-Path': `/energy/${page}` },
    })
  })

  it('rejects a retired page context before sending a receipt retry', async () => {
    const fetcher = vi.fn()
    vi.stubGlobal('fetch', fetcher)
    const result = await Reflect.apply(actions.retryEnergyEntryCardReceipt, undefined, [
      '00000000-0000-4000-8000-000000000002', 'entry',
    ])
    expect(result).toMatchObject({ ok: false, message: '当前页面不支持重试填报回执' })
    expect(fetcher).not.toHaveBeenCalled()
  })

  it('sends the selected recipient and rejects malformed recipient IDs locally', async () => {
    vi.mocked(getAuthHeaders).mockResolvedValueOnce({ Authorization: 'Bearer test' })
      .mockResolvedValueOnce({ Authorization: 'Bearer test' })
    const data = { id: 'card', status: 'pending' }
    const fetcher = vi.fn().mockResolvedValue(Response.json({ data }))
    vi.stubGlobal('fetch', fetcher)
    const payload = {
      dataset: '电量', reading_date: '2026-11-26',
      recipient_id: '00000000-0000-4000-8000-000000000002',
    } as const
    expect(await actions.sendEnergyEntryCard({ ...payload, recipient_id: 'invalid' })).toMatchObject({ ok: false })
    expect(fetcher).not.toHaveBeenCalled()
    expect(await actions.sendEnergyEntryCard(payload)).toEqual({ ok: true, data })
    expect(fetcher).toHaveBeenCalledWith(expect.stringContaining('/api/v1/energy/entry-card-sends'), {
      method: 'POST', cache: 'no-store', body: JSON.stringify(payload),
      headers: { Authorization: 'Bearer test', 'X-Dazah-Page-Path': '/energy/settings' },
    })
  })

  it('writes independent schedules with the authenticated settings grant', async () => {
    vi.mocked(getAuthHeaders).mockResolvedValueOnce({ Authorization: 'Bearer test' })
    const data = { version: 2, schedules: [], people: [] }
    const fetcher = vi.fn().mockResolvedValue(Response.json({ data }))
    vi.stubGlobal('fetch', fetcher)
    const payload = { version: 1, schedules: [
      { dataset: '空气码', recipient_id: '00000000-0000-4000-8000-000000000001', send_time: '07:40', previous_day: true },
      { dataset: '电量', assignments: [
        { recipient_id: '00000000-0000-4000-8000-000000000002', point_ids: ['00000000-0000-4000-8000-000000000003'] },
      ], send_time: '09:00', previous_day: false },
    ] } satisfies Parameters<typeof actions.saveEnergyEntryCardSettings>[0]
    expect(await actions.saveEnergyEntryCardSettings(payload)).toEqual({ ok: true, data })
    expect(fetcher).toHaveBeenCalledWith(expect.stringContaining('/api/v1/energy/entry-card-settings'), {
      method: 'PUT', cache: 'no-store', body: JSON.stringify(payload),
      headers: { Authorization: 'Bearer test', 'X-Dazah-Page-Path': '/energy/settings' },
    })
  })

  it('validates and forwards template changes without dates', async () => {
    const draft = { version: 3, schedules: [{ dataset: '电量', previous_day: false }],
      template: { name: '早班', field_month: '2027-01-01', action: 'delete' } } satisfies Parameters<typeof actions.saveEnergyEntryCardSettings>[0]
    const fetcher = vi.fn().mockResolvedValue(Response.json({ data: { version: 4 } }))
    vi.stubGlobal('fetch', fetcher)
    vi.mocked(getAuthHeaders).mockResolvedValueOnce({ Authorization: 'Bearer test' }).mockResolvedValueOnce({ Authorization: 'Bearer test' })
    expect(await actions.saveEnergyEntryCardSettings({ ...draft, template: { ...draft.template, name: ' ' } })).toMatchObject({ ok: false })
    expect(fetcher).not.toHaveBeenCalled()
    expect(await actions.saveEnergyEntryCardSettings(draft)).toMatchObject({ ok: true })
    expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual(draft)
  })

  it('forwards complete monthly schedules and named applications', async () => {
    const fetcher = vi.fn().mockImplementation(async () => Response.json({ data: { version: 4 } }))
    vi.stubGlobal('fetch', fetcher)
    for (let i = 0; i < 3; i++) vi.mocked(getAuthHeaders).mockResolvedValueOnce({ Authorization: 'Bearer test' })
    const row = { dataset: '电量', recipient_id: '00000000-0000-4000-8000-000000000002', previous_day: false, send_time: '08:00' } as const
    const draft = { version: 3, schedules: Array.from({ length: 31 }, () => row),
      template: { name: '轮班', field_month: '2027-01-01', action: 'save' as const } }
    expect(await actions.saveEnergyEntryCardSettings({ ...draft, schedules: [row] })).toMatchObject({ ok: false })
    expect(fetcher).not.toHaveBeenCalled()
    expect(await actions.saveEnergyEntryCardSettings(draft)).toMatchObject({ ok: true })
    expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual(draft)
    const apply = { version: 4, schedules: [row], apply_template: '轮班', send_dates: ['2027-01-02'] }
    expect(await actions.saveEnergyEntryCardSettings(apply)).toMatchObject({ ok: true })
    expect(JSON.parse(fetcher.mock.calls[1][1].body)).toEqual(apply)
  })

  it('passes dated scheduling through the authenticated settings action', async () => {
    vi.mocked(getAuthHeaders)
      .mockResolvedValueOnce({ Authorization: 'Bearer test' })
      .mockResolvedValueOnce({ Authorization: 'Bearer test' })
    const fetcher = vi.fn().mockResolvedValue(Response.json({ data: { version: 3 } }))
    vi.stubGlobal('fetch', fetcher)
    const draft = { version: 2, send_dates: ['2027-02-01', '2027-02-03'], restore_default: true,
      schedules: [{ dataset: '电量', previous_day: false }] } satisfies Parameters<typeof actions.saveEnergyEntryCardSettings>[0]
    expect(await actions.saveEnergyEntryCardSettings({ ...draft, send_dates: ['2027-02-29'] })).toMatchObject({ ok: false })
    expect(fetcher).not.toHaveBeenCalled()
    expect(await actions.saveEnergyEntryCardSettings(draft)).toMatchObject({ ok: true })
    expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual(draft)
  })

  it('reports an unavailable Feishu recipient without requiring a page grant', async () => {
    vi.mocked(getAuthHeaders).mockResolvedValueOnce({ Authorization: 'Bearer test' })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(
      { detail: { error_code: 'ENERGY_ENTRY_CARD_RECIPIENT_INVALID' } }, { status: 422 },
    )))
    expect(await actions.saveEnergyEntryCardSettings({ version: 1, schedules: [] })).toEqual({
      ok: false,
      message: '请选择账号已启用且已绑定飞书用户 ID 的收件人',
    })
  })

  it('directs users to refresh the page after a schedule version conflict', async () => {
    vi.mocked(getAuthHeaders).mockResolvedValueOnce({ Authorization: 'Bearer test' })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(
      { detail: { error_code: 'ENERGY_ENTRY_CARD_SETTINGS_CHANGED' } }, { status: 409 },
    )))
    expect(await actions.saveEnergyEntryCardSettings({ version: 1, schedules: [] })).toEqual({
      ok: false,
      message: '填报计划已被修改，请刷新页面后重新编辑并保存',
    })
  })

  it('validates the submit date and maps a known rejection without leaking response data', async () => {
    vi.mocked(getAuthHeaders).mockResolvedValueOnce({ Authorization: 'Bearer test' })
      .mockResolvedValueOnce({ Authorization: 'Bearer test' })
    const fetcher = vi.fn().mockResolvedValue(Response.json(
      { detail: { error_code: 'ENERGY_ENTRY_CARD_BOT_DISABLED' }, message: 'upstream details' }, { status: 409 },
    ))
    vi.stubGlobal('fetch', fetcher)
    expect(await actions.sendEnergyEntryCard({ dataset: '电量', reading_date: '2026-02-30' })).toMatchObject({ ok: false })
    expect(fetcher).not.toHaveBeenCalled()
    expect(await actions.sendEnergyEntryCard({ dataset: '电量', reading_date: '2026-11-26' }))
      .toEqual({ ok: false, message: '请先启用能源飞书机器人' })
    expect(fetcher).toHaveBeenCalledWith(expect.stringContaining('/api/v1/energy/entry-card-sends'), expect.objectContaining({ method: 'POST' }))
  })
})

describe('monthly workbook server actions', () => {
  it('requires authentication before creating a report and validates the selected month', async () => {
    const fetcher = vi.fn()
    vi.stubGlobal('fetch', fetcher)
    expect(await actions.createEnergyWorkbook({ year: 2026, month: 7, name: '本月产量' })).toMatchObject({ ok: false })
    vi.mocked(getAuthHeaders).mockResolvedValueOnce({ Authorization: 'Bearer test' })
    expect(await actions.createEnergyWorkbook({ year: 2026, month: 13, name: '本月产量' })).toMatchObject({ ok: false })
    expect(fetcher).not.toHaveBeenCalled()
  })

  it('shows the server correction requirement when a source changed during editing', async () => {
    vi.mocked(getAuthHeaders).mockResolvedValueOnce({ Authorization: 'Bearer test' })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({ detail: { error_code: 'ENERGY_WORKBOOK_REASON' } }, { status: 422 })))
    const result = await actions.saveEnergyWorkbook({
      year: 2026, month: 7, dataset: '电量', version: 1, reason: '', cells: [{ day: 1, column: 2, input: null }],
    })
    expect(result).toMatchObject({ ok: false, message: expect.stringContaining('必须填写更正原因') })
  })

  it('sends the formula and version with the report operation page context', async () => {
    vi.mocked(getAuthHeaders).mockResolvedValueOnce({ Authorization: 'Bearer test' })
    const fetcher = vi.fn().mockResolvedValue(Response.json({ detail: { error_code: 'ENERGY_WORKBOOK_STALE' } }, { status: 409 }))
    vi.stubGlobal('fetch', fetcher)
    const payload = {
      year: 2026, month: 7, dataset: '本月产量', reason: '核对后更正', version: 2,
      cells: [{ day: 2, column: 3, input: { kind: 'formula' as const, content: '=B3*2' } }],
    }
    expect(await actions.saveEnergyWorkbook(payload)).toMatchObject({ ok: false, message: expect.stringContaining('报表已被修改') })
    expect(fetcher).toHaveBeenCalledWith(expect.stringContaining('/api/v1/energy/reporting/workbook'), expect.objectContaining({
      method: 'PUT', headers: { Authorization: 'Bearer test', 'X-Dazah-Page-Path': '/energy/reports' },
      body: expect.stringContaining('"content":"=B3*2"'),
    }))
  })
})
