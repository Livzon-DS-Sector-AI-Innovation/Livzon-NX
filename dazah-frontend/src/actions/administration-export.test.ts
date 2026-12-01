import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getAuthHeaders: vi.fn().mockResolvedValue({
    Authorization: 'Bearer test-token',
  }),
}))

vi.mock('@/lib/auth', () => ({ getAuthHeaders: mocks.getAuthHeaders }))
vi.mock('@/lib/server-api', () => ({
  serverApiUrl: (path: string) => `http://backend.test${path}`,
}))

import { exportMirrorDatasetAction } from './administration'

function exportResponse(body: ArrayBuffer, status = 200, disposition = '') {
  return new Response(body, {
    status,
    headers: disposition ? { 'content-disposition': disposition } : {},
  })
}

describe('exportMirrorDatasetAction', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('直连后端导出并按 content-disposition 解析文件名', async () => {
    const bytes = new Uint8Array([1, 2, 3]).buffer
    const fetchMock = vi.fn(() =>
      exportResponse(
        bytes,
        200,
        "attachment; filename*=UTF-8''%E5%AF%BC%E5%87%BA.xlsx",
      ),
    )
    vi.stubGlobal('fetch', fetchMock)

    const result = await exportMirrorDatasetAction(
      'administration',
      'seals',
      'bind-1',
      'xlsx',
      {
        columns: ['c1', 'c2'],
        sort_field: 'f1',
        sort_direction: 'desc',
        filters: [
          { field_id: 'd1', operator: 'gte', value: '2026-11-20' },
        ],
      },
    )

    expect(result.filename).toBe('导出.xlsx')
    expect(Buffer.from(result.base64, 'base64')).toEqual(
      Buffer.from([1, 2, 3]),
    )
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toContain('/administration/page-data/seals/bind-1/export?')
    expect(url).toContain('format=xlsx')
    expect(url).toContain('columns=c1')
    expect(url).toContain('sort_field=f1')
    expect(url).toContain('filter_field=d1')
    expect(init.headers).toMatchObject({
      Authorization: 'Bearer test-token',
      'X-Dazah-Page-Key': 'seals',
    })
  })

  it('无列与筛选时省略对应参数并回退默认文件名', async () => {
    const fetchMock = vi.fn(() => exportResponse(new ArrayBuffer(0)))
    vi.stubGlobal('fetch', fetchMock)

    const result = await exportMirrorDatasetAction(
      'administration',
      'seals',
      'bind-1',
      'pdf',
      {},
    )
    expect(result.filename).toBe('export.pdf')
    const [url] = fetchMock.mock.calls[0] as unknown as [string]
    expect(url).toContain('format=pdf')
    expect(url).not.toContain('columns=')
    expect(url).not.toContain('filter_field=')
  })

  it('失败时透出后端 message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Response(JSON.stringify({ message: '导出超限' }), { status: 413 })),
    )
    await expect(
      exportMirrorDatasetAction('administration', 'seals', 'b', 'xlsx', {}),
    ).rejects.toThrow('导出超限')
  })

  it('失败且响应体非 JSON 时给可读的通用错误', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Response('oops', { status: 502 })),
    )
    await expect(
      exportMirrorDatasetAction('administration', 'seals', 'b', 'xlsx', {}),
    ).rejects.toThrow('导出失败（502）')
  })
})
