import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getAuthHeaders: vi.fn().mockResolvedValue({
    'Content-Type': 'application/json',
  }),
}))

vi.mock('@/lib/auth', () => ({ getAuthHeaders: mocks.getAuthHeaders }))
vi.mock('@/lib/server-api', () => ({
  getServerApiBaseUrl: () => 'http://backend.test',
}))

import { requestLivzonTaskTool } from './livzon-task'

describe('Livzon task actions', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('sends tool requests through the Agent control endpoint', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          data: { ok: true, operation: 'quality.list_deviations' },
        }),
        { status: 200 },
      ),
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await requestLivzonTaskTool({
      operation: 'quality.list_deviations',
      params: {},
    })

    expect(result).toEqual({
      ok: true,
      operation: 'quality.list_deviations',
    })
    expect(fetchMock).toHaveBeenCalledWith(
      'http://backend.test/api/v1/agent/control/tools/execute',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          operation: 'quality.list_deviations',
          params: {},
        }),
      }),
    )
  })

  it('surfaces control-plane rejection without a second request', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ message: '当前助手控制面仅允许查询' }), {
        status: 403,
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(requestLivzonTaskTool({
      operation: 'agent.set_automation_enabled',
      params: {},
      body: { automation_id: 'task-1', enabled: false },
    })).rejects.toThrow('当前助手控制面仅允许查询')
    expect(fetchMock).toHaveBeenCalledOnce()
  })
})
