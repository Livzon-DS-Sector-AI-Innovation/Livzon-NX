import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  revalidatePath: vi.fn(),
}))

vi.mock('next/cache', () => ({ revalidatePath: mocks.revalidatePath }))
vi.mock('next/headers', () => ({
  cookies: vi.fn(async () => ({ get: vi.fn(() => undefined) })),
  headers: vi.fn(async () => new Headers()),
}))

import {
  deleteAuthorizationLetter,
  fetchAuthorizationLettersServer,
  fetchCertificateReminderDispatches,
  fetchProductsServer,
  fetchReferenceStandardsServer,
  generateReferenceStandard,
  reviewCertificateReminderDispatch,
} from './registration'

const API_BASE = process.env.API_BASE_URL || 'http://dazah-backend-app-1:8000'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

describe('registration actions', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('fetches authorization letters server-side', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { items: [], total: 0 } }))
    vi.stubGlobal('fetch', fetchMock)

    await fetchAuthorizationLettersServer({ page: 1, page_size: 20 })
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/registration/authorization-letters'),
      expect.anything(),
    )
  })

  it('fetches products server-side', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: [] }))
    vi.stubGlobal('fetch', fetchMock)

    const res = await fetchProductsServer()
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/registration/authorization-letters/products'),
      expect.anything(),
    )
    expect(res).toEqual([])
  })

  it('fetches reference standards server-side with params', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { items: [], total: 0 } }))
    vi.stubGlobal('fetch', fetchMock)

    await fetchReferenceStandardsServer({ page: 2, page_size: 10 })
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('page=2'),
      expect.anything(),
    )
  })

  it('deletes an authorization letter', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
    vi.stubGlobal('fetch', fetchMock)

    await deleteAuthorizationLetter('al-1')
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/registration/authorization-letters/al-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
  })

  it('generates a reference standard document', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'rs-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    await generateReferenceStandard(new FormData(), { drug_name: '霉酚酸' } as never)
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/registration/reference-standards/generate'),
      expect.objectContaining({ method: 'POST' }),
    )
  })

  it('requests the pending certificate dispatch page and returns the response data', async () => {
    const data = { items: [], total: 0 }
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data }))
    vi.stubGlobal('fetch', fetchMock)

    expect(await fetchCertificateReminderDispatches(2)).toEqual({ ok: true, data })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/registration/certificate-management/reminder-dispatches?page=2`,
      expect.objectContaining({ cache: 'no-store' }),
    )
  })

  it('requires a UUID, a supported result, and valid evidence before submitting a review', async () => {
    const dispatchId = 'f55ce95f-ee1e-46ff-976b-15eaaccb7416'
    const data = { dispatch_id: dispatchId, outcome: 'sent', record_count: 2 }
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data }))
    vi.stubGlobal('fetch', fetchMock)

    const sent = { outcome: 'sent', note: '  凭飞书消息确认  ', message_id: 'om_review' }
    expect(await reviewCertificateReminderDispatch('invalid', sent)).toMatchObject({ ok: false })
    expect(await reviewCertificateReminderDispatch(dispatchId, { ...sent, message_id: '' })).toMatchObject({ ok: false })
    expect(await reviewCertificateReminderDispatch(dispatchId, { outcome: 'not_sent', note: ' ' })).toMatchObject({ ok: false })
    expect(await reviewCertificateReminderDispatch(dispatchId, { ...sent, outcome: 'retry' })).toMatchObject({ ok: false })
    expect(fetchMock).not.toHaveBeenCalled()

    expect(await reviewCertificateReminderDispatch(dispatchId, sent)).toEqual({ ok: true, data })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/registration/certificate-management/reminder-dispatches/${dispatchId}/review`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ ...sent, note: '凭飞书消息确认' }) }),
    )
  })
})
