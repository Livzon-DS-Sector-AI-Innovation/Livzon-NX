import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  cookies: vi.fn().mockResolvedValue({
    get: vi.fn().mockReturnValue({ value: 'regulatory-token' }),
  }),
  revalidatePath: vi.fn(),
}))

vi.mock('next/headers', () => ({
  cookies: mocks.cookies,
  headers: vi.fn().mockResolvedValue(new Headers({
    'X-Dazah-Operation-ID': 'fixture-operation',
    'X-Dazah-Page-Path': '/registration/settings',
  })),
}))
vi.mock('next/cache', () => ({ revalidatePath: mocks.revalidatePath }))

import {
  analyzeRegulatoryDocument,
  fetchRegulatoryNotificationDispatches,
  manualSyncRegulatoryTracker,
  markDocumentRead,
  reviewRegulatoryNotificationDispatch,
  saveRegulatoryTrackerNotificationSettings,
  testRegulatoryTrackerNotificationSettings,
} from './regulatory-tracker'

const DISPATCH_ID = '655ce95f-ee1e-46ff-976b-15eaaccb7416'

describe('regulatory tracker server actions', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('keeps the read write on the tracker endpoint', async () => {
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(async () =>
        new Response(JSON.stringify({ data: { id: 'doc-1' } }), { status: 200 }),
      )
    vi.stubGlobal('fetch', fetchMock)

    await expect(markDocumentRead('doc/1')).resolves.toEqual({ id: 'doc-1' })
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/regulatory-documents/doc%2F1/read'),
      expect.objectContaining({ method: 'PATCH', headers: expect.objectContaining({ 'X-Dazah-Operation-ID': 'fixture-operation' }) }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/registration/regulation')
  })

  it('presents transport failures for the page actions', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => new Response('上游法规服务不可用', { status: 503 }))
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    vi.stubGlobal('fetch', fetchMock)
    try {
      await expect(markDocumentRead('doc-1')).rejects.toThrow('上游法规服务不可用')
      await expect(analyzeRegulatoryDocument(DISPATCH_ID)).resolves.toMatchObject({ ok: false })
      await expect(manualSyncRegulatoryTracker()).resolves.toMatchObject({ ok: false })
      expect(fetchMock.mock.calls.some(([url]) => String(url).includes('recentDays=7'))).toBe(true)
    } finally { log.mockRestore() }
  })

  it('validates the ledger actions and receives the analysis job receipt', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url.includes('doc-empty')) return new Response(null, { status: 204 })
      if (url.includes('/analyze')) return Response.json({ data: { job_id: DISPATCH_ID } }, { status: 202 })
      return Response.json({ data: { job_id: DISPATCH_ID, status: 'running', message: '已有任务', max_wait_ms: 4_500 } })
    })
    vi.stubGlobal('fetch', fetchMock)
    await expect(analyzeRegulatoryDocument('invalid')).resolves.toMatchObject({ ok: false })
    await expect(manualSyncRegulatoryTracker(400)).resolves.toMatchObject({ ok: false })
    expect(fetchMock).not.toHaveBeenCalled()
    await expect(markDocumentRead('doc-empty')).resolves.toBeNull()
    mocks.revalidatePath.mockClear()
    await expect(analyzeRegulatoryDocument(DISPATCH_ID)).resolves.toEqual({
      ok: true, data: { job_id: DISPATCH_ID },
    })
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining(`/api/v1/regulatory-documents/${DISPATCH_ID}/analyze`),
      expect.objectContaining({ method: 'POST' }),
    )
    expect(mocks.revalidatePath).not.toHaveBeenCalled()
    await expect(manualSyncRegulatoryTracker(14)).resolves.toEqual({
      ok: true, data: { job_id: DISPATCH_ID, status: 'running', message: '已有任务', max_wait_ms: 4_500 },
    })
  })

  it('validates trial inputs and posts the notification settings test payload', async () => {
    const fixture = { sent: true, recipient_name: '测试接收人', detail: '已试发' }
    const fetchMock = vi.fn(async () => Response.json({ data: fixture }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(testRegulatoryTrackerNotificationSettings({
      recipient_open_id: ' ', header_template: '格式',
    })).resolves.toMatchObject({ ok: false })
    expect(fetchMock).not.toHaveBeenCalled()
    await expect(testRegulatoryTrackerNotificationSettings({
      recipient_open_id: 'ou-1', header_template: '法规更新 {count}',
    })).resolves.toEqual({ ok: true, data: fixture })
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/regulatory-documents/notification-settings/test'),
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ header_template: '法规更新 {count}', recipient_open_id: 'ou-1' }),
      }),
    )
  })

  it('validates settings and saves with the established registration settings context', async () => {
    const data = {
      is_enabled: true, recent_days: 7, recipient_open_id: 'ou-fixture',
      schedule_time: '10:00', pending_count: 3,
    }
    const fetchMock = vi.fn(async () => Response.json({ data }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(saveRegulatoryTrackerNotificationSettings({
      is_enabled: true, recent_days: 7, recipient_open_id: null,
    })).resolves.toMatchObject({ ok: false })
    expect(fetchMock).not.toHaveBeenCalled()
    await expect(saveRegulatoryTrackerNotificationSettings({
      is_enabled: true, recent_days: 7, recipient_open_id: ' ou-fixture ',
    })).resolves.toEqual({ ok: true, data })
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/regulatory-documents/notification-settings'),
      expect.objectContaining({
        method: 'PUT',
        body: JSON.stringify({ is_enabled: true, recent_days: 7, recipient_open_id: 'ou-fixture' }),
        headers: expect.objectContaining({ 'X-Dazah-Page-Path': '/registration/settings' }),
      }),
    )
  })

  it('loads review history with the registration settings grant context', async () => {
    const fetchMock = vi.fn(async () => Response.json({ data: { items: [], total: 0 } }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(fetchRegulatoryNotificationDispatches(0, 'reviewed')).resolves.toMatchObject({ ok: false })
    expect(fetchMock).not.toHaveBeenCalled()
    await expect(fetchRegulatoryNotificationDispatches(2, 'reviewed')).resolves.toEqual({
      ok: true, data: { items: [], total: 0 },
    })
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining('/api/v1/registration/regulatory-notification-dispatches?page=2&status=reviewed'),
      expect.objectContaining({
        cache: 'no-store',
        headers: expect.objectContaining({
          Authorization: 'Bearer regulatory-token', 'X-Dazah-Page-Path': '/registration/settings',
        }),
      }),
    )
  })

  it('validates review evidence and maps the stable conflict response', async () => {
    const fetchMock = vi.fn(async () => Response.json({
      detail: { error_code: 'REGULATORY_NOTIFICATION_ALREADY_HANDLED' },
      message: 'raw provider response',
    }, { status: 409 }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(reviewRegulatoryNotificationDispatch(DISPATCH_ID, {
      outcome: 'sent', note: '已核对', message_id: 'invalid',
    })).resolves.toMatchObject({ ok: false })
    expect(fetchMock).not.toHaveBeenCalled()
    await expect(reviewRegulatoryNotificationDispatch(DISPATCH_ID, {
      outcome: 'sent', note: ' 已核对 ', message_id: 'om_fixture',
    })).resolves.toEqual({ ok: false, message: '本批次已有处理结果，请返回列表查看核对记录' })
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining(`/api/v1/registration/regulatory-notification-dispatches/${DISPATCH_ID}/review`),
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ outcome: 'sent', note: '已核对', message_id: 'om_fixture' }),
      }),
    )
  })
})
