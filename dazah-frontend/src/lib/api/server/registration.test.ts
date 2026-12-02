import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getAuthHeaders: vi.fn().mockResolvedValue({
    'Content-Type': 'application/json',
    Authorization: 'Bearer server-token',
    'X-Dazah-Page-Path': '/registration/authorization-letter',
  }),
}))

vi.mock('@/lib/auth', () => ({ getAuthHeaders: mocks.getAuthHeaders }))

import { ServerApiError, serverApiGet, serverApiPost, serverApiPostFormData } from './registration'
import { readAuthorizationLedgerRecords } from '@/actions/registration'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

describe('registration server api client', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('posts to the backend with the server auth cookie and unwraps data', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ code: 200, message: 'ok', data: { sent: true } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      serverApiPost<{ sent: boolean }>('/certificates/reminder/test', {
        recipient_ids: ['ou-1'],
      }),
    ).resolves.toEqual({ sent: true })
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/certificates/reminder/test')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>).Authorization).toBe(
      'Bearer server-token',
    )
    expect((init.headers as Record<string, string>)['X-Dazah-Page-Path']).toBe(
      '/registration/authorization-letter',
    )
    expect(init.body).toBe(JSON.stringify({ recipient_ids: ['ou-1'] }))
  })

  it('gets the raw envelope from the backend', async () => {
    const envelope = {
      code: 200,
      message: 'ok',
      data: { items: [] },
      meta: { total: 0 },
    }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(envelope)))

    await expect(serverApiGet('/certificates/ledger?page=1')).resolves.toEqual(
      envelope,
    )
  })

  it('rejects a flat market ledger row instead of displaying a group without updates', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({
      code: 200,
      message: 'success',
      data: [{
        id: '7ded8c26-c0ff-48c5-ad4e-34fddf146acd',
        product_name: '测试产品',
        authorization_file_name: '测试授权书',
        authorization_date: '2026-01-01',
      }],
    }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(readAuthorizationLedgerRecords()).resolves.toMatchObject({
      ok: false, message: '暂时无法加载市场授权台账，请稍后重试',
      reference: expect.any(String),
    })
  })

  it('keeps grouped market ledger records and active child data', async () => {
    const row = {
      id: '7ded8c26-c0ff-48c5-ad4e-34fddf146acd',
      product_name: '测试产品',
      authorization_file_name: '测试授权书',
      updates: [{
        id: '80fce5b4-6812-4b80-81e0-2e1ad49f5d46',
        sort_order: 1,
        remarks: '测试更新',
      }],
    }
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({
      code: 200,
      message: 'success',
      data: [row],
      meta: { summary: {
        total_main_records: 1, total_update_records: 1, total_products: 1,
        total_markets: 0, submitted_main_records: 0, pending_main_records: 0,
      } },
    }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(readAuthorizationLedgerRecords()).resolves.toEqual({ ok: true, data: [row] })
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toContain('/api/v1/registration/authorization-letters/ledger')
    expect(new Headers(init.headers).get('authorization')).toBe('Bearer server-token')
  })

  it('lets fetch set the multipart boundary and maps the registered business error', async () => {
    const request = vi.fn().mockResolvedValue(jsonResponse({
      message: 'internal workbook error',
      detail: { error_code: 'INVALID_WORKBOOK' },
    }, 422))
    vi.stubGlobal('fetch', request)
    const form = new FormData()
    form.set('file', new Blob(['fixture']), 'workbook.xlsx')

    await expect(serverApiPostFormData('/certificates/import', form, {
      422: { INVALID_WORKBOOK: '请核对工作簿模板' },
    })).rejects.toThrow('请核对工作簿模板')
    const [, init] = request.mock.calls[0] as [string, RequestInit]
    const headers = new Headers(init.headers)
    expect(headers.has('content-type')).toBe(false)
    expect(headers.get('authorization')).toBe('Bearer server-token')
    expect(init.body).toBe(form)
  })

  it('throws ServerApiError on get failures and plain Error on post failures', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('证书提醒配置缺失', { status: 400 })),
    )
    await expect(serverApiPost('/certificates/reminder/test', {})).rejects.toThrow(
      '证书提醒配置缺失',
    )
    await expect(serverApiGet('/certificates/reminder/test')).rejects.toThrow(
      ServerApiError,
    )
  })
})
