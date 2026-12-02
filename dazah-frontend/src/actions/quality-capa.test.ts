import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  actionFetch: vi.fn().mockResolvedValue({ ok: true }),
  revalidatePath: vi.fn(),
}))

vi.mock('next/cache', () => ({ revalidatePath: mocks.revalidatePath }))
vi.mock('./quality-shared', async (importOriginal) => ({
  ...await importOriginal<typeof import('./quality-shared')>(),
  API_BASE_URL: 'http://backend.test',
  actionFetch: mocks.actionFetch,
}))

import {
  addExecutionTrack, batchDeleteCapas, confirmCapaImport, createCapaPlanTrack,
  deleteCapaPlanTrack, deleteExecutionTrack, previewCapaImport, submitEvaluation,
  syncCapaPlanTrackToFeishu, syncCapaPlanTracksFromFeishu, updateCapa, updateCapaPlanTrack,
} from './quality-capa'
import { qualityImportErrorMessages } from './quality-shared'

describe('quality CAPA server actions', () => {
  afterEach(() => vi.clearAllMocks())

  it('uses the Word import error contract for preview and confirmation', async () => {
    const form = new FormData()
    await previewCapaImport(form)
    await confirmCapaImport(form, true, false)

    expect(mocks.actionFetch).toHaveBeenNthCalledWith(
      1, 'http://backend.test/api/v1/quality/capas/import/preview',
      { method: 'POST', body: form }, qualityImportErrorMessages,
    )
    expect(mocks.actionFetch).toHaveBeenNthCalledWith(
      2, 'http://backend.test/api/v1/quality/capas/import/confirm?skip_duplicates=true&update_existing=false',
      { method: 'POST', body: form }, qualityImportErrorMessages,
    )
  })

  it('saves the ledger fields through the local endpoint only', async () => {
    const saved = { success: true }
    mocks.actionFetch.mockResolvedValueOnce(saved)
    expect(await updateCapa('capa-1', { capa_content: '更新措施' })).toEqual(saved)
    expect(mocks.actionFetch).toHaveBeenCalledTimes(1)
    expect(mocks.actionFetch).toHaveBeenCalledWith(
      'http://backend.test/api/v1/quality/capas/capa-1',
      { method: 'PUT', body: JSON.stringify({ capa_content: '更新措施' }) },
    )
  })

  it('batch deletes through the local batch-delete endpoint', async () => {
    mocks.actionFetch.mockResolvedValueOnce({ deleted: 2, failed_ids: [] })
    expect(await batchDeleteCapas(['capa-1', 'capa-2'])).toEqual({ deleted: 2, failed: [] })
    expect(mocks.actionFetch).toHaveBeenCalledWith(
      'http://backend.test/api/v1/quality/capas/batch-delete',
      { method: 'POST', body: JSON.stringify({ ids: ['capa-1', 'capa-2'] }) },
    )
  })

  it('creates, updates and deletes plans through the local tracking endpoints', async () => {
    await createCapaPlanTrack({ capa_code: 'CAPA-1', plan_content: '新计划' })
    await updateCapaPlanTrack('plan-1', { plan_content: '修改计划' })
    await deleteCapaPlanTrack('plan-1')

    expect(mocks.actionFetch.mock.calls.map(([url, request]) => [url, request.method])).toEqual([
      ['http://backend.test/api/v1/quality/capa-plan-tracks', 'POST'],
      ['http://backend.test/api/v1/quality/capa-plan-tracks/plan-1', 'PUT'],
      ['http://backend.test/api/v1/quality/capa-plan-tracks/plan-1', 'DELETE'],
    ])
  })

  it('returns the CAPA plan pull receipt and supports older receipt counts', async () => {
    mocks.actionFetch.mockResolvedValueOnce({ synced: 3, failed: 1 })
    expect(await syncCapaPlanTracksFromFeishu()).toEqual({
      ok: true,
      data: {
        synced: 3, failed: 1, conflicts: 0, skipped_deleted: 0,
        skipped_unchanged: 0, skipped_unversioned: 0,
      },
    })
    expect(mocks.actionFetch).toHaveBeenCalledWith(
      'http://backend.test/api/v1/quality/capa-plan-tracks/sync-from-feishu',
      { method: 'POST', redirect: 'error' },
      {},
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/quality/capas/plans')
  })

  it('reports a missing CAPA plan pull receipt as an uncertain result', async () => {
    mocks.actionFetch.mockResolvedValueOnce(undefined)
    expect(await syncCapaPlanTracksFromFeishu()).toMatchObject({ ok: false })
    expect(mocks.revalidatePath).not.toHaveBeenCalled()
  })

  it('requires a receipt before reporting a confirmed CAPA plan write', async () => {
    mocks.actionFetch.mockResolvedValueOnce({ record_id: 'rec-plan' })
    expect(await syncCapaPlanTrackToFeishu('plan')).toMatchObject({ ok: false })
    expect(mocks.revalidatePath).not.toHaveBeenCalled()

    const receipt = { record_id: 'rec-plan', table_id: 'tbl-plan' }
    mocks.actionFetch.mockResolvedValueOnce(receipt)
    expect(await syncCapaPlanTrackToFeishu('plan')).toEqual({ ok: true, data: receipt })
    expect(mocks.actionFetch).toHaveBeenLastCalledWith(
      'http://backend.test/api/v1/quality/feishu-sync/capa-plan-tracks/plan',
      { method: 'POST', redirect: 'error' },
      {},
    )
  })

  it('uses the migrated execution and evaluation endpoints', async () => {
    await addExecutionTrack('capa-1', { result: '完成' })
    await deleteExecutionTrack('capa-1', 2)
    await submitEvaluation('capa-1', { effective: true })

    expect(mocks.actionFetch).toHaveBeenNthCalledWith(
      1,
      'http://backend.test/api/v1/quality/capas/capa-1/add-execution-track',
      expect.objectContaining({ method: 'POST' }),
    )
    expect(mocks.actionFetch).toHaveBeenNthCalledWith(
      2,
      'http://backend.test/api/v1/quality/capas/capa-1/delete-execution-track?index=2',
      expect.objectContaining({ method: 'POST' }),
    )
    expect(mocks.actionFetch).toHaveBeenNthCalledWith(
      3,
      'http://backend.test/api/v1/quality/capas/capa-1/submit-evaluation',
      expect.objectContaining({ method: 'POST' }),
    )
  })
})
