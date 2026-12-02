import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getAuthHeaders: vi.fn().mockResolvedValue({ Authorization: 'Bearer test-token' }),
  revalidatePath: vi.fn(),
}))

vi.mock('@/lib/auth', () => ({ getAuthHeaders: mocks.getAuthHeaders }))
vi.mock('next/cache', () => ({ revalidatePath: mocks.revalidatePath }))

import { approveCapa, createCapa, createDeviation, deleteDeviation, deleteFeishuValidationRecordsAction, submitCapa } from './quality'

const API_BASE = process.env.API_BASE_URL || 'http://localhost:8000'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

describe('quality actions', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('reports every distinct validation deletion outcome without replaying an uncertain write', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ code: 200, data: null }))
      .mockResolvedValueOnce(jsonResponse({ message: '上游错误正文' }, 403))
      .mockRejectedValueOnce(new Error('synthetic network failure'))
    vi.stubGlobal('fetch', fetchMock)

    await expect(deleteFeishuValidationRecordsAction(
      ['rec1', 'rec2', 'rec2', 'rec3'], 'process_validation', 2026,
    )).resolves.toEqual({
      ok: true,
      data: {
        deletedIds: ['rec1'],
        issues: [
          { recordId: 'rec2', outcome: 'failed', message: '没有执行此操作的权限，请联系管理员' },
          { recordId: 'rec3', outcome: 'unknown', message: '暂未确认删除结果，请先查看业务记录后再决定是否重试' },
        ],
      },
    })
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(
      ['rec1', 'rec2', 'rec3'].map(
        (id) => `${API_BASE}/api/v1/quality/feishu/validations/${id}?validation_type=process_validation&year=2026`,
      ),
    )
    for (const [, options] of fetchMock.mock.calls) {
      expect(options).toMatchObject({
        method: 'DELETE',
        headers: { Authorization: 'Bearer test-token' },
        redirect: 'error',
      })
    }
    expect(mocks.revalidatePath).toHaveBeenCalledExactlyOnceWith('/quality/validation')
  })

  it('rejects invalid delete inputs and unauthenticated calls before contacting the backend', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    await expect(deleteFeishuValidationRecordsAction(['.'])).resolves.toMatchObject({ ok: false })
    await expect(deleteFeishuValidationRecordsAction(['rec1'], 'missing')).resolves.toMatchObject({ ok: false })
    await expect(deleteFeishuValidationRecordsAction(['rec1'], undefined, 1900)).resolves.toMatchObject({ ok: false })
    mocks.getAuthHeaders.mockResolvedValueOnce({})
    await expect(deleteFeishuValidationRecordsAction(['rec1'])).resolves.toEqual({
      ok: false,
      message: '登录已失效，请重新登录',
    })
    expect(fetchMock).not.toHaveBeenCalled()
    expect(mocks.revalidatePath).not.toHaveBeenCalled()
  })

  it('creates a deviation', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'dv-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    const payload = { title: '含量偏差', severity: 'major' }
    await createDeviation(payload as never)
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/quality/deviations`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify(payload) }),
    )
  })

  it('deletes a deviation', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
    vi.stubGlobal('fetch', fetchMock)

    await deleteDeviation('dv-1')
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/quality/deviations/dv-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
  })

  it('creates a capa and revalidates', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'capa-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    const payload = { title: '设备校准', capa_content: '更换传感器' }
    await createCapa(payload as never)
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/quality/capas`,
      expect.objectContaining({ method: 'POST' }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalled()
  })

  it('submits a capa', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
    vi.stubGlobal('fetch', fetchMock)

    await submitCapa('capa-1')
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/quality/capas/capa-1/submit`,
      expect.objectContaining({ method: 'POST' }),
    )
  })

  it('approves a capa with payload', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
    vi.stubGlobal('fetch', fetchMock)

    const payload = { approved: true, comment: '同意' }
    await approveCapa('capa-1', payload as never)
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/quality/capas/capa-1/'),
      expect.objectContaining({ method: 'POST' }),
    )
  })
})
