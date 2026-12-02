/* @vitest-environment happy-dom */

import { afterEach, describe, expect, it, vi } from 'vitest'
import { UserFacingError } from '@/lib/user-error'

import { fetchPermissions } from './client/admin'
import { fetchDepartments } from './client/hr'
import { fetchModuleInfo } from './client/registration'
import { fetchRegulatoryTrackerAnalysisJobClient, fetchRegulatoryTrackerSummaryClient, fetchRegulatoryTrackerSyncStatusClient } from './client/regulatoryTracker'
import { fetchProductQualityProducts } from './client/quality'
import { fetchWarehousePageFeishuConfigs } from './client/warehouse'

describe('migrated browser API clients', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('keeps the six migrated client domains under their application proxies', async () => {
    const fetchMock = vi.fn().mockImplementation(async () =>
      new Response(JSON.stringify({ data: [] }), { status: 200 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await fetchPermissions()
    await fetchDepartments({ page: 1, page_size: 10 })
    await fetchProductQualityProducts()
    await fetchModuleInfo()
    await fetchRegulatoryTrackerSummaryClient()
    await fetchWarehousePageFeishuConfigs()

    const urls = fetchMock.mock.calls.map(([url]) => String(url))
    expect(urls).toEqual([
      '/api/v1/identity/admin/permissions',
      '/api/v1/hr/departments?page=1&page_size=10',
      '/api/v1/quality/product-quality-standards',
      '/api/v1/registration/',
      '/api/v1/regulatory-tracker/summary',
      '/api/v1/warehouse/page-feishu-configs',
    ])
  })

  it('reads regulatory analysis status using the requested document and job', async () => {
    const result = { job_id: 'job/1', status: 'running', stats: null }
    const fetchMock = vi.fn().mockResolvedValue(Response.json({ data: result }))
    vi.stubGlobal('fetch', fetchMock)
    const { signal } = new AbortController()

    await expect(fetchRegulatoryTrackerAnalysisJobClient('document/1', 'job/1', signal))
      .resolves.toEqual(result)
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      '/api/v1/regulatory-documents/document%2F1/analysis-jobs/job%2F1',
      { cache: 'no-store', signal },
    )
  })

  it('polls the requested regulatory sync and stops on an expired receipt', async () => {
    const result = { job_id: 'sync/1', status: 'running', result: null }
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json({ data: result }))
      .mockResolvedValueOnce(new Response(null, { status: 404 }))
    vi.stubGlobal('fetch', fetchMock)
    const { signal } = new AbortController()

    await expect(fetchRegulatoryTrackerSyncStatusClient('sync/1', signal)).resolves.toEqual(result)
    await expect(fetchRegulatoryTrackerSyncStatusClient('sync/2', signal)).resolves.toBeNull()
    expect(fetchMock).toHaveBeenNthCalledWith(
      1, '/api/v1/regulatory-documents/sync/status?jobId=sync%2F1', { cache: 'no-store', signal },
    )
    expect(fetchMock).toHaveBeenNthCalledWith(
      2, '/api/v1/regulatory-documents/sync/status?jobId=sync%2F2', { cache: 'no-store', signal },
    )
  })

  it.each([
    [401, '登录已失效，请重新登录'],
    [403, '没有执行此操作的权限，请联系管理员'],
    [422, '填写内容有误，请检查后重试'],
  ])('reports a terminal regulatory sync response for HTTP %i', async (code, message) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      Response.json({ detail: 'internal diagnostic' }, { status: code }),
    ))
    const { signal } = new AbortController()
    const request = fetchRegulatoryTrackerSyncStatusClient('sync-1', signal)
    await expect(request).rejects.toBeInstanceOf(UserFacingError)
    await expect(request).rejects.toThrow(message)
  })

  it.each([408, 429, 503])('keeps HTTP %i retryable for regulatory sync', async (code) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: code })))
    const { signal } = new AbortController()
    await expect(fetchRegulatoryTrackerSyncStatusClient('sync-1', signal))
      .rejects.not.toBeInstanceOf(UserFacingError)
  })

  it.each([
    { code: 429, hint: '15', delay: 15_000 },
    { code: 503, hint: 'Wed, 02 Dec 2026 03:14:21 GMT', delay: 21_000 },
    { code: 503, hint: 'Wednesday, 02-Dec-26 03:14:21 GMT', delay: 21_000 },
    { code: 503, hint: 'Wed Dec  2 03:14:21 2026', delay: 21_000 },
  ])('returns the regulatory sync retry delay for HTTP $code', async ({ code, hint, delay }) => {
    const clock = vi.spyOn(Date, 'now').mockReturnValue(Date.UTC(2026, 11, 2, 3, 14, 0))
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(null, { status: code, headers: { 'Retry-After': hint } }),
    ))
    try {
      await expect(fetchRegulatoryTrackerSyncStatusClient('sync-1', new AbortController().signal))
        .resolves.toEqual({ retryAfterMs: delay })
    } finally {
      clock.mockRestore()
    }
  })

  it.each(['later', '1.5', '-30', 'Mon 49', 'Wed, 02 Dec 2026 03:13:00 GMT'])(
    'uses the default retry path for unusable Retry-After %s', async (hint) => {
      const clock = vi.spyOn(Date, 'now').mockReturnValue(Date.UTC(2026, 11, 2, 3, 14, 0))
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
        new Response(null, { status: 503, headers: { 'Retry-After': hint } }),
      ))
      try {
        await expect(fetchRegulatoryTrackerSyncStatusClient('sync-1', new AbortController().signal))
          .rejects.toThrow('服务暂时不可用，请稍后重试')
      } finally {
        clock.mockRestore()
      }
    },
  )
})
