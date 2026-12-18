/* @vitest-environment happy-dom */

import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  fetchContractLedger,
  fetchContractLedgerConfig,
  fetchInvoiceRecognitionRecords,
  fetchMaterialCatalog,
  fetchMaterialOptions,
} from './purchasing'

describe('purchasing API client', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
  })

  it('fetches material options and the material catalog through the client fetch helper', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ code: 200, message: 'success', data: [] }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ code: 200, message: 'success', data: [] }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        }),
      )
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchMaterialOptions({ keyword: '钢', limit: 20 })).resolves.toMatchObject({
      code: 200,
    })
    await expect(fetchMaterialCatalog({ page: 1, page_size: 20 })).resolves.toMatchObject({
      code: 200,
    })

    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      '/api/v1/procurement/material-options?keyword=%E9%92%A2&limit=20',
      expect.objectContaining({ cache: 'no-store' }),
    )
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      '/api/v1/procurement/material-catalog?page=1&page_size=20',
      expect.objectContaining({ cache: 'no-store' }),
    )
  })

  it('reads the invoice envelope once from the configured server with request headers', async () => {
    vi.stubGlobal('window', undefined)
    vi.stubEnv('API_BASE_URL', 'http://trusted.test:8000/')
    const payload = { code: 200, message: 'success', data: { items: [] } }
    const fetchMock = vi.fn().mockResolvedValue(Response.json(payload))
    vi.stubGlobal('fetch', fetchMock)
    const headers = { 'X-Dazah-Page-Key': 'purchasing:invoice-recognition' }

    await expect(fetchInvoiceRecognitionRecords({ page: 2 }, headers)).resolves.toEqual(payload)
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      'http://trusted.test:8000/api/v1/procurement/invoices/recognition-records?page=2',
      expect.objectContaining({ cache: 'no-store', headers }),
    )
  })

  it('reads invoices through the same-origin proxy in a browser', async () => {
    const payload = { code: 200, message: 'success', data: { items: [] } }
    const fetchMock = vi.fn().mockResolvedValue(Response.json(payload))
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchInvoiceRecognitionRecords({ page: 2 }, { 'X-Dazah-Page-Key': 'server-only' }))
      .resolves.toEqual(payload)
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      '/api/v1/procurement/invoices/recognition-records?page=2',
      expect.objectContaining({ cache: 'no-store' }),
    )
    expect(fetchMock.mock.calls[0][1].headers).toBeUndefined()
  })

  it('reads the contract ledger config and filtered rows', async () => {
    const payload = { code: 200, message: 'success', data: [] }
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json(payload))
      .mockResolvedValueOnce(Response.json(payload))
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchContractLedgerConfig()).resolves.toMatchObject({ code: 200 })
    await expect(fetchContractLedger({
      year: 2024,
      all_years: false,
      contract_name: '黄豆',
      page: 1,
    })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      '/api/v1/procurement/contract-ledger-config',
      expect.objectContaining({ cache: 'no-store' }),
    )
    expect(String(fetchMock.mock.calls[1][0])).toContain('/api/v1/procurement/contract-ledger?')
  })
})
