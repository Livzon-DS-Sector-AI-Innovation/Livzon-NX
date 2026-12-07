import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getAuthHeaders: vi.fn().mockResolvedValue({
    Authorization: 'Bearer test-token',
    'Content-Type': 'application/json',
  }),
  revalidatePath: vi.fn(),
}))

vi.mock('@/lib/auth', () => ({ getAuthHeaders: mocks.getAuthHeaders }))
vi.mock('next/cache', () => ({ revalidatePath: mocks.revalidatePath }))

import * as safety from './safety'

const PERMIT_PAGE_KEY = 'safety:ops-safety:work-permits'

function jsonResponse(body: unknown, status = 200) {
  return Promise.resolve(
    new Response(JSON.stringify(body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    }),
  )
}

async function capture(
  fn: () => Promise<unknown>,
): Promise<[string, RequestInit | undefined]> {
  const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
  vi.stubGlobal('fetch', fetchMock)
  await fn()
  const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
  return [url, init]
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

describe('作业票台账 actions（妙搭只读镜像）', () => {
  it('列表：查询参数（snake_case）与页面键', async () => {
    const [url, init] = await capture(() =>
      safety.getWorkPermits({
        page: 2,
        pageSize: 10,
        permitType: 'DH',
        status: 'pending',
        keyword: '动火',
        createdFrom: '2026-12-01',
        createdTo: '2026-12-03',
      }),
    )
    expect(url).toContain('/api/v1/safety/work-permits?')
    expect(url).toContain('page=2')
    expect(url).toContain('page_size=10')
    expect(url).toContain('permit_type=DH')
    expect(url).toContain('status=pending')
    expect(url).toContain('keyword=')
    expect(url).toContain('created_from=2026-12-01')
    expect(url).toContain('created_to=2026-12-03')
    expect((init?.headers as Record<string, string>)['X-Dazah-Page-Key']).toBe(
      PERMIT_PAGE_KEY,
    )
  })

  it('统计与详情：端点与页面键', async () => {
    const [statsUrl, statsInit] = await capture(() => safety.getWorkPermitStats())
    expect(statsUrl).toContain('/api/v1/safety/work-permits/stats')
    expect((statsInit?.headers as Record<string, string>)['X-Dazah-Page-Key']).toBe(
      PERMIT_PAGE_KEY,
    )

    const [detailUrl] = await capture(() => safety.getWorkPermitDetail('p-1'))
    expect(detailUrl).toContain('/api/v1/safety/work-permits/p-1')
  })

  it('手动同步：POST mirror-sync 并刷新页面', async () => {
    const [url, init] = await capture(() => safety.syncMiaoPermits())
    expect(url).toContain('/api/v1/safety/work-permits/mirror-sync')
    expect(init?.method).toBe('POST')
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/safety/work-permits')
  })

  it('旧写操作已全部移除（迁移妙搭后平台只读）', () => {
    const removed = [
      'createWorkPermit',
      'updateWorkPermit',
      'deleteWorkPermit',
      'submitWorkPermit',
      'approveWorkPermitNode',
      'rejectWorkPermitNode',
      'verifyWorkPermit',
      'acceptWorkPermit',
      'reassignWorkPermitNode',
      'cancelWorkPermit',
      'addWorkPermitGasAnalysis',
      'addWorkPermitRelation',
      'getWorkPermitSettings',
      'updateWorkPermitSettings',
      'getApproverConfigs',
      'upsertApproverConfig',
      'getWorkPermitMeta',
    ]
    for (const name of removed) {
      expect(
        (safety as unknown as Record<string, unknown>)[name],
        `${name} 应已删除`,
      ).toBeUndefined()
    }
  })
})