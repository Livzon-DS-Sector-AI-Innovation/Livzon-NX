import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getAuthHeaders: vi.fn().mockResolvedValue({
    'Content-Type': 'application/json',
    Authorization: 'Bearer test-token',
  }),
  revalidatePath: vi.fn(),
}))

vi.mock('@/lib/auth', () => ({ getAuthHeaders: mocks.getAuthHeaders }))
vi.mock('next/cache', () => ({ revalidatePath: mocks.revalidatePath }))

import {
  createFermentationRecord,
  deleteFermentationRecord,
  getFermentationRecord,
  getFermentationRecords,
  getFa450BatchActuals,
  getFa450WorkbookSnapshot,
  saveFa450BatchLink,
  saveFa450Connection,
  setFa450WorkbookSchedule,
  syncFa450Workbook,
  testFa450Connection,
  updateFermentationRecord,
  updateFermentationStatus,
} from './fermentation'

const API_BASE = process.env.API_BASE_URL || 'http://localhost:8000'
const REVALIDATE = '/production/batches/workshop/103'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

describe('fermentation actions', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('lists fermentation records with query params', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, message: 'success', data: [] }),)
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      getFermentationRecords({ product_name: 'FA', batch_no: 'FA-001', status: 'running' }),
    ).resolves.toMatchObject({ code: 200 })

    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation?product_name=FA&batch_no=FA-001&status=running`,
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: 'Bearer test-token' }),
      }),
    )
  })

  it('fetches a single fermentation record', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, message: 'success', data: { id: 'rec-1' } }),)
    vi.stubGlobal('fetch', fetchMock)

    await expect(getFermentationRecord('rec-1')).resolves.toMatchObject({
      code: 200,
    })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation/rec-1`,
      expect.anything(),
    )
  })

  it('creates a fermentation record and revalidates', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, message: 'success', data: { id: 'rec-new' } }),)
    vi.stubGlobal('fetch', fetchMock)

    const payload = { batch_no: 'FA-002', product_name: 'FA', entry_date: '2026-07-01', fermenter: 'F-1' }
    await expect(createFermentationRecord(payload)).resolves.toMatchObject({ code: 200 })

    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation`,
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify(payload),
        headers: expect.objectContaining({ Authorization: 'Bearer test-token' }),
      }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith(REVALIDATE)
  })

  it('updates a fermentation record and revalidates', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, message: 'success', data: { id: 'rec-1' } }),)
    vi.stubGlobal('fetch', fetchMock)

    await expect(updateFermentationRecord('rec-1', { status: 'done' })).resolves.toMatchObject({
      code: 200,
    })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation/rec-1`,
      expect.objectContaining({ method: 'PUT' }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith(REVALIDATE)
  })

  it('updates a fermentation status and revalidates', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, message: 'success', data: { id: 'rec-1' } }),)
    vi.stubGlobal('fetch', fetchMock)

    await expect(updateFermentationStatus('rec-1', 'done')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation/rec-1/status`,
      expect.objectContaining({ method: 'PUT', body: JSON.stringify({ status: 'done' }) }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith(REVALIDATE)
  })

  it('deletes a fermentation record and revalidates', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, message: 'success', data: null }),)
    vi.stubGlobal('fetch', fetchMock)

    await expect(deleteFermentationRecord('rec-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation/rec-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith(REVALIDATE)
  })
})

describe('FA 450 workbook actions', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('uses the workshop page context for actuals, versions, and batch links', async () => {
    const fetchMock = vi.fn(async () => Response.json({ code: 200, data: {} }))
    vi.stubGlobal('fetch', fetchMock)
    const source = `${API_BASE}/api/v1/production/fa/450-fermentation`
    const headers = expect.objectContaining({ 'X-Dazah-Page-Key': 'production:batches:workshop-103:ws103-phenylalanine' })
    const config = { url: 'https://example.feishu.cn/sheets/sample', app_id: 'cli_example' }
    const link = { system_batch: 'FA-2603-1', source_batch: null }

    await getFa450BatchActuals()
    await getFa450WorkbookSnapshot('old/version')
    await saveFa450Connection(config)
    await syncFa450Workbook()
    await saveFa450BatchLink(link)
    const schedule = { auto_sync: true, version: 'version' }
    await setFa450WorkbookSchedule(schedule)
    await testFa450Connection(config)
    expect(fetchMock).toHaveBeenNthCalledWith(7, source + '/source/test', expect.objectContaining({
      method: 'POST', headers, body: JSON.stringify(config),
    }))
    expect(fetchMock).toHaveBeenNthCalledWith(6, source + '/source', expect.objectContaining({
      method: 'PUT', headers, body: JSON.stringify(schedule),
    }))

    expect(fetchMock).toHaveBeenNthCalledWith(1, source + '/actuals', expect.objectContaining({ headers }))
    expect(fetchMock).toHaveBeenNthCalledWith(2, source + '/source?version=old%2Fversion',
      expect.objectContaining({ headers, cache: 'no-store' }))
    expect(fetchMock).toHaveBeenNthCalledWith(3, source + '/source', expect.objectContaining({
      method: 'PUT', headers, body: JSON.stringify(config),
    }))
    expect(fetchMock).toHaveBeenNthCalledWith(4, source + '/source/sync', expect.objectContaining({ method: 'POST', headers }))
    expect(fetchMock).toHaveBeenNthCalledWith(5, source + '/source/batch-link', expect.objectContaining({
      method: 'PUT', headers, body: JSON.stringify(link),
    }))
  })

  it('does not submit an incomplete sync configuration', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await expect(syncFa450Workbook({ url: ' ', app_id: 'cli_example' })).rejects.toThrow('请填写链接和应用')
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
