import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  actionFetch: vi.fn().mockResolvedValue({ id: 'change-1' }),
  revalidatePath: vi.fn(),
}))

vi.mock('next/cache', () => ({ revalidatePath: mocks.revalidatePath }))
vi.mock('./quality-shared', async (importOriginal) => ({
  ...await importOriginal<typeof import('./quality-shared')>(),
  API_BASE_URL: 'http://backend.test',
  actionFetch: mocks.actionFetch,
}))

import { confirmChangeImport, createChange, deleteChange, deleteChangeActionPlan, previewChangeImport, syncChangeActionPlanToFeishu } from './quality-change'
import { qualityImportErrorMessages } from './quality-shared'

describe('quality change server actions', () => {
  afterEach(() => vi.clearAllMocks())

  it('uses the Word import error contract for preview and confirmation', async () => {
    const form = new FormData()
    await previewChangeImport(form)
    await confirmChangeImport(form, true, false)

    expect(mocks.actionFetch).toHaveBeenNthCalledWith(
      1, 'http://backend.test/api/v1/quality/changes/import/preview?change_type=technical',
      { method: 'POST', body: form }, qualityImportErrorMessages,
    )
    expect(mocks.actionFetch).toHaveBeenNthCalledWith(
      2, 'http://backend.test/api/v1/quality/changes/import/confirm?skip_duplicates=true&update_existing=false&change_type=technical',
      { method: 'POST', body: form }, qualityImportErrorMessages,
    )
  })

  it('routes create and delete operations through the quality API', async () => {
    await createChange({ title: '变更评估' } as never)
    await deleteChange('change-1')

    expect(mocks.actionFetch).toHaveBeenNthCalledWith(
      1,
      'http://backend.test/api/v1/quality/changes',
      expect.objectContaining({ method: 'POST' }),
    )
    expect(mocks.actionFetch).toHaveBeenNthCalledWith(
      2,
      'http://backend.test/api/v1/quality/changes/change-1',
      expect.objectContaining({ method: 'DELETE' }),
    )
  })

  it('returns the confirmed local delete and separate Feishu outcome', async () => {
    const planId = 'c520204c-a49e-41bb-a513-dd78dabf381f'
    const result = { success: true, feishu_status: 'unknown' }
    mocks.actionFetch.mockResolvedValueOnce(result)

    await expect(deleteChangeActionPlan(planId)).resolves.toEqual({ ok: true, data: result })
    expect(mocks.actionFetch).toHaveBeenCalledExactlyOnceWith(
      `http://backend.test/api/v1/quality/change-action-plans/${planId}`,
      { method: 'DELETE', redirect: 'error' },
      {},
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/quality/change/action-plans')
  })

  it('shows a failed Feishu write even when the action receives a plan', async () => {
    const planId = 'c520204c-a49e-41bb-a513-dd78dabf381f'
    const failed = { id: planId, sync_status: 'failed', sync_error: '飞书写入待核对' }
    mocks.actionFetch.mockResolvedValueOnce(failed)
    await expect(syncChangeActionPlanToFeishu(planId)).resolves.toEqual({
      ok: false,
      message: failed.sync_error,
    })
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/quality/change/action-plans')

    const synced = { id: planId, sync_status: 'synced' }
    mocks.actionFetch.mockResolvedValueOnce(synced)
    await expect(syncChangeActionPlanToFeishu(planId)).resolves.toEqual({ ok: true, data: synced })
  })

  it('rejects an invalid change plan identifier before sending a delete', async () => {
    await expect(deleteChangeActionPlan('invalid')).resolves.toEqual({
      ok: false,
      message: '变更计划编号无效',
    })
    expect(mocks.actionFetch).not.toHaveBeenCalled()
  })

  it('treats an older local-only confirmation as a remote outcome to verify', async () => {
    mocks.actionFetch.mockResolvedValueOnce({ success: true })
    await expect(deleteChangeActionPlan('c520204c-a49e-41bb-a513-dd78dabf381f')).resolves.toEqual({
      ok: true,
      data: { success: true, feishu_status: 'unknown' },
    })
  })
})
