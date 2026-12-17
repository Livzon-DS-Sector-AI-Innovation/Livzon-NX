import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getAuthHeaders: vi.fn().mockResolvedValue({
    Authorization: 'Bearer test-token',
    'Content-Type': 'application/json',
  }),
  getServerApiBaseUrl: vi.fn(() => 'http://backend.test'),
  revalidatePath: vi.fn(),
}))

vi.mock('@/lib/auth', () => ({ getAuthHeaders: mocks.getAuthHeaders }))
vi.mock('@/lib/server-api', () => ({
  getServerApiBaseUrl: mocks.getServerApiBaseUrl,
}))
vi.mock('next/cache', () => ({ revalidatePath: mocks.revalidatePath }))

import { downloadPlanReview, previewPlanReview } from './purchasing'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

function previewPayload() {
  return {
    code: 200,
    message: 'success',
    data: { file_name: '申购单.xlsx', rows: [], counts: { skip: 0, ok: 0, warn: 0, bad: 0 } },
    meta: null,
  }
}

describe('plan review actions', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('预审：直连后端并透传 FormData', async () => {
    const fetchMock = vi.fn(() => jsonResponse(previewPayload()))
    vi.stubGlobal('fetch', fetchMock)
    const formData = new FormData()
    formData.append('file', new File([new Uint8Array(3)], '申购单.xlsx'))

    const result = await previewPlanReview(formData)
    expect(result.ok).toBe(true)
    if (result.ok) {
      expect(result.data.code).toBe(200)
      expect(result.data.data.file_name).toBe('申购单.xlsx')
    }
    const [url, init] = fetchMock.mock.calls[0] as unknown as [
      string,
      RequestInit,
    ]
    expect(url).toContain(
      '/api/v1/procurement/material-prices/plan-review/preview',
    )
    expect(init.method).toBe('POST')
    expect(init.body).toBe(formData)
  })

  it('预审：413 业务错误映射为可读提示', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        jsonResponse(
          { code: 'REQUEST_BODY_TOO_LARGE', message: 'too large' },
          413,
        ),
      ),
    )
    const result = await previewPlanReview(new FormData())
    expect(result.ok).toBe(false)
    if (!result.ok) {
      expect(result.message).toContain('文件过大')
    }
  })

  it('下载：解析 content-disposition 文件名并返回 base64', async () => {
    const fetchMock = vi.fn(
      () =>
        new Response(new ArrayBuffer(4), {
          status: 200,
          headers: {
            'content-disposition':
              "attachment; filename*=UTF-8''%E9%A2%84%E5%AE%A1.xlsx",
          },
        }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const outcome = await downloadPlanReview(new FormData())
    expect(outcome).toMatchObject({ ok: true, filename: '预审.xlsx' })
    if (outcome.ok) {
      expect(outcome.base64).toBe(Buffer.from(new ArrayBuffer(4)).toString('base64'))
    }
    expect(
      (fetchMock.mock.calls[0] as unknown as [string] | undefined)?.[0],
    ).toContain('plan-review/download')
  })

  it('下载：失败响应透出后端 message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => jsonResponse({ message: '表格解析失败' }, 422)),
    )
    const outcome = await downloadPlanReview(new FormData())
    expect(outcome).toEqual({ ok: false, message: '表格解析失败' })
  })

  it('下载：失败响应非 JSON 时回退状态行文案', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Response('oops', { status: 502, statusText: 'Bad Gateway' })),
    )
    const outcome = await downloadPlanReview(new FormData())
    expect(outcome).toEqual({
      ok: false,
      message: '预审回填表下载失败: 502 Bad Gateway',
    })
  })
})
