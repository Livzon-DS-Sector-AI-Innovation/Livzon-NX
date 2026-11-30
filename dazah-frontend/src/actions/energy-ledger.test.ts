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
    expect(ledgerRequest).toHaveBeenCalledWith('/imports/preview?year=2026&start_date=2026-06-27&end_date=2026-07-19', { method: 'POST', body: data }, { 'X-Dazah-Page-Path': '/energy/settings' })
    expect(data.get('file')).toBeInstanceOf(Blob)
    expect(data.has('start_date')).toBe(false)
  })
  it('returns a structured failure without losing the selected date boundaries', async () => {
    vi.mocked(ledgerRequest).mockRejectedValue(new Error('offline'))
    const data = new FormData(); data.set('year', '2026'); data.set('end_date', '2026-07-19')
    expect((await previewLedgerImport(data)).ok).toBe(false)
    expect(ledgerRequest).toHaveBeenCalledWith('/imports/preview?year=2026&end_date=2026-07-19', expect.anything(), { 'X-Dazah-Page-Path': '/energy/settings' })
  })
})

describe('energy mutation contracts', () => {
  it('retains the original entry permission context when saving from a report cell', async () => {
    vi.mocked(ledgerRequest).mockResolvedValue({ items: [] })
    const payload = { dataset: '饮用水码', reading_date: '2026-07-01', draft: false, reason: '', values: [{ point_id: 'p1', version: 0, value: '0' }] }
    await actions.saveDirectReadings(payload)
    expect(ledgerRequest).toHaveBeenCalledWith('/input-readings', { method: 'PUT', body: JSON.stringify(payload) }, { 'Content-Type': 'application/json', 'X-Dazah-Page-Path': '/energy/entry' })
  })
  const cases: { name: string; invoke: () => Promise<unknown>; path: string; method: string; payload: unknown }[] = [
    { name: 'bot configuration', invoke: () => actions.saveLedgerBot({ definition: { enabled: false, app_id: '', base_url: '' }, version: 2 }), path: '/bot-config', method: 'PUT', payload: { definition: { enabled: false, app_id: '', base_url: '' }, version: 2 } },
    { name: 'notification retry', invoke: () => actions.retryLedgerNotification('notice/1'), path: '/notification-runs/notice%2F1/retry', method: 'POST', payload: {} },
    { name: 'import confirmation', invoke: () => actions.confirmLedgerImport('batch/1', { mappings: [{ sheet: '电量', column: 2, point_id: 'meter-1' }], reason: '核对映射' }), path: '/imports/batch%2F1/confirm', method: 'POST', payload: { mappings: [{ sheet: '电量', column: 2, point_id: 'meter-1' }], reason: '核对映射' } },
    { name: 'template draft', invoke: () => actions.prepareLedgerImport('batch/1'), path: '/imports/batch%2F1/prepare', method: 'POST', payload: {} },
    { name: 'usage review', invoke: () => actions.saveUsageReviews({ reviews: [{ dataset: '冰水量', column: 14, periods: [] }], reason: '复核' }), path: '/usage-reviews', method: 'PUT', payload: { reviews: [{ dataset: '冰水量', column: 14, periods: [] }], reason: '复核' } },
  ]
  it.each(cases)('$name preserves its payload, authentication and invalidates the energy layout', async ({ invoke, path, method, payload }) => {
    vi.mocked(ledgerRequest).mockResolvedValue({ id: 'saved' })
    expect(await invoke()).toEqual({ ok: true, data: { id: 'saved' } })
    expect(ledgerRequest).toHaveBeenCalledWith(path, { method, body: JSON.stringify(payload) }, { 'Content-Type': 'application/json', ...(path.startsWith('/imports/') || path.startsWith('/usage-reviews') ? { 'X-Dazah-Page-Path': '/energy/settings' } : {}) })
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
  it('writes independent schedules with the authenticated settings grant', async () => {
    vi.mocked(getAuthHeaders).mockResolvedValueOnce({ Authorization: 'Bearer test' })
    const data = { version: 2, schedules: [], people: [] }
    const fetcher = vi.fn().mockResolvedValue(Response.json({ data }))
    vi.stubGlobal('fetch', fetcher)
    const schedules = [
      { dataset: '空气码', recipient_id: '00000000-0000-4000-8000-000000000001', send_time: '07:40', previous_day: true },
      { dataset: '电量', recipient_id: '00000000-0000-4000-8000-000000000002', send_time: '09:00', previous_day: false },
    ] as const
    const payload = { version: 1, schedules: [...schedules] }
    expect(await actions.saveEnergyEntryCardSettings(payload)).toEqual({ ok: true, data })
    expect(fetcher).toHaveBeenCalledWith(expect.stringContaining('/api/v1/energy/entry-card-settings'), {
      method: 'PUT', cache: 'no-store', body: JSON.stringify(payload),
      headers: { Authorization: 'Bearer test', 'X-Dazah-Page-Path': '/energy/settings' },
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
