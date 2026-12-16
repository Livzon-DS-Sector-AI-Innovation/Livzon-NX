import { afterEach, expect, it, vi } from 'vitest'

vi.mock('@/lib/auth', () => ({
  getAuthHeaders: async () => ({ Authorization: 'Bearer test-only', 'Content-Type': 'application/json' }),
}))
vi.mock('next/cache', () => ({ revalidatePath: vi.fn() }))

import { confirmBatchArchive } from './production'
import { confirmDowntimeImpact, createDowntime } from './downtime'

afterEach(() => vi.unstubAllGlobals())

const id = '11111111-1111-4111-8111-111111111111'

it('uses the history permission context and sends the archived digest', async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ code: 200, data: { version: 1 } }))
  vi.stubGlobal('fetch', fetcher)
  const form = { product: 'MV', batch_no: 'MV-29999', digest: 'a'.repeat(64), expected_version: 0, reason: '', missing_reason: '' }
  await expect(confirmBatchArchive(form)).resolves.toMatchObject({ data: { version: 1 } })
  expect(fetcher.mock.calls[0][0]).toContain('/production/batch-archives')
  expect(fetcher.mock.calls[0][1]).toMatchObject({
    method: 'POST', headers: { 'X-Dazah-Page-Key': 'production:anomalies' }, body: JSON.stringify(form),
  })
  await expect(confirmBatchArchive({ ...form, digest: '' })).resolves.toMatchObject({ code: 422 })
  expect(fetcher).toHaveBeenCalledTimes(1)
})

it('sends revision and zero loss through the equipment page permission context', async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ code: 200, data: { revision: 2 } }))
  vi.stubGlobal('fetch', fetcher)
  const body = { product: 'MV', batch_no: 'MV-29999', outcome: 'moved' as const, note: '确认换罐',
    loss_kg: 0, expected_revision: 1 }
  await expect(confirmDowntimeImpact(id, body)).resolves.toMatchObject({ ok: true, data: { revision: 2 } })
  expect(fetcher.mock.calls[0][1]).toMatchObject({
    method: 'PUT', headers: { 'X-Dazah-Page-Key': 'equipment:summary' }, body: JSON.stringify(body),
  })
  await expect(createDowntime({ equipment_id: '', reason: '检修', started_at: '2026-01-01T10:00:00+08:00' }))
    .resolves.toMatchObject({ ok: false })
  expect(fetcher).toHaveBeenCalledTimes(1)
})
