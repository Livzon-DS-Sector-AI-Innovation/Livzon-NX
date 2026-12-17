import { afterEach, expect, it, vi } from 'vitest'

vi.mock('@/lib/server-api', () => ({ getServerApiBaseUrl: () => 'http://backend.test' }))
vi.mock('@/lib/auth', () => ({ getAuthHeaders: async () => ({ 'Content-Type': 'application/json' }) }))

import { checkScheduleBatchNumbers } from './schedule-batch-number-check'

afterEach(() => vi.unstubAllGlobals())

it('submits the original draft as form data under the scheduling page context', async () => {
  const form = new FormData()
  form.set('file', new Blob(['example']), 'draft.xlsx')
  const data = { findings: [] }
  const fetchMock = vi.fn(async () => Response.json({ code: 200, data }))
  vi.stubGlobal('fetch', fetchMock)

  await expect(checkScheduleBatchNumbers(form)).resolves.toEqual({ ok: true, data })
  const headers = new Headers({ 'X-Dazah-Page-Key': 'production:plan:scheduling' })
  expect(fetchMock).toHaveBeenCalledWith('http://backend.test/api/v1/production/schedule-excel/batch-number-check', {
    method: 'POST', headers, body: form, cache: 'no-store',
  })
})

it('maps an unreadable Excel draft to a message that tells users what to do', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({
    detail: { error_code: 'SCHEDULE_DRAFT_UNREADABLE', message: 'internal parsing error' },
  }, { status: 422 })))

  await expect(checkScheduleBatchNumbers(new FormData())).resolves.toEqual({
    ok: false, message: '无法读取排产草稿，请重新导出 Excel 后再试。',
  })
})
