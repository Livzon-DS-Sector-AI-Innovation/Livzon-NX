import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getAuthHeaders: vi.fn().mockResolvedValue({
    'Content-Type': 'application/json',
    Authorization: 'Bearer test-token',
  }),
  revalidatePath: vi.fn(),
}))

vi.mock('@/lib/auth', () => ({ getAuthHeaders: mocks.getAuthHeaders }))
vi.mock('next/cache', () => ({ revalidatePath: mocks.revalidatePath }))

import type {
  ScheduleAnomalyInput,
  ScheduleAnomalyUpdateInput,
} from '@/types/production'
import { BatchStatus, OperationType, ProcessSpecStatus } from '@/types/production'
import {
  getBatches,
  getStatinFermentationDetails,
  getMvFermentationDetails,
  getMvWorkbookSnapshot,
  getLvWorkbookSnapshot,
  saveMvWorkbookConnection,
  updateMvIntegrity,
  setMvWorkbookSchedule,
  syncMvWorkbook,
  syncLvWorkbook,
  getBatch,
  createBatch,
  updateBatch,
  updateBatchStatus,
  deleteBatch,
  getBatchMaterials,
  addBatchMaterial,
  updateBatchMaterial,
  deleteBatchMaterial,
  getPlans,
  getPlan,
  createPlan,
  updatePlan,
  deletePlan,
  getProcessSpecs,
  getProcessSpec,
  createProcessSpec,
  updateProcessSpec,
  deleteProcessSpec,
  getProcessSteps,
  createProcessStep,
  updateProcessStep,
  deleteProcessStep,
  getProcessParameters,
  createProcessParameter,
  updateProcessParameter,
  deleteProcessParameter,
  getProductionRecords,
  createProductionRecord,
  updateProductionRecord,
  deleteProductionRecord,
  getMaterialBalance,
  calculateMaterialBalance,
  getFermentationRecords,
  getFermentationRecord,
  createFermentationRecord,
  updateFermentationRecord,
  updateFermentationStatus,
  deleteFermentationRecord,
  uploadScheduleExcel,
  getScheduleExcelArchives,
  getScheduleExcelArchive,
  deleteScheduleExcelArchive,
  getFermentationBoard,
  markTankMaintenance,
  removeTankMaintenance,
  getScheduleValidation,
  getScheduleConstraints,
  saveScheduleConstraints,
  generateScheduleDraft,
  exportScheduleDraft,
  getScheduleDraftRecords,
  getScheduleDraftRecord,
  deleteScheduleDraftRecord,
  downloadScheduleDraftRecordFile,
  getFermentationBatchActuals,
  upsertFermentationBatchActual,
  deleteFermentationBatchActual,
  setFermentationMonthCapacity,
  getPlanMonthlySummary,
  syncScheduleFromFeishu,
  getScheduleFeishuSyncConfig,
  listScheduleFeishuSyncSheets,
  saveScheduleFeishuSyncConfig,
  saveScheduleFeishuConnection,
  testScheduleFeishuConnection,
  syncScheduleFeishuConnection,
  getScheduleFeishuConnectionStatus,
  getScheduleAnomalies,
  createScheduleAnomaly,
  updateScheduleAnomaly,
  voidScheduleAnomaly,
  getDailyReport,
  getTankBatchHistory,
  archiveDailyReport,
  getScheduleDailySummary,
  getScheduleTodos,
  dismissScheduleNote,
  restoreScheduleNote,
  dismissScheduleChange,
  restoreScheduleChange,
} from './production'

const API_BASE = process.env.API_BASE_URL || 'http://localhost:8000'

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

describe('production actions', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('returns only the current product’s schedule connection state', async () => {
    const ready = {
      product_name: '霉酚酸',
      sync_target: 'schedule_excel',
      app_id: 'cli_fixture',
      bitable_app_token: 'demo-workbook',
      table_id: 'demo-sheet',
      app_secret_configured: true,
      is_active: true,
      updated_at: '2026-12-10T10:00:00+08:00',
    }
    const activeOther = { ...ready, product_name: '多拉菌素' }
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ code: 200, data: [
        activeOther,
        { ...ready, sync_target: 'production_plan' },
        ready,
      ] }))
      .mockResolvedValueOnce(jsonResponse({ code: 200, data: [activeOther] }))
      .mockResolvedValueOnce(jsonResponse({ code: 200, data: [{ ...ready, product_name: 'MC', is_active: false }] }))
      .mockResolvedValueOnce(jsonResponse({ code: 200, data: [{ ...ready, table_id: '' }] }))
      .mockResolvedValueOnce(jsonResponse({ code: 403 }, 403))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getScheduleFeishuConnectionStatus('霉酚酸', 'MC')).resolves.toEqual({
      kind: 'configured', updatedAt: ready.updated_at,
    })
    for (const kind of ['unconfigured', 'disabled', 'incomplete', 'unavailable']) {
      await expect(getScheduleFeishuConnectionStatus('霉酚酸', 'MC')).resolves.toEqual({ kind })
    }
    expect(fetchMock).toHaveBeenCalledWith(`${API_BASE}/api/v1/production/feishu-configs`, expect.objectContaining({
      headers: expect.objectContaining({
        Authorization: 'Bearer test-token',
        'X-Dazah-Page-Key': 'production:plan:scheduling',
      }),
      cache: 'no-store',
    }))
  })

  it('binds Feishu schedule writes to the scheduling page and the selected product', async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(jsonResponse({ code: 200 })))
    vi.stubGlobal('fetch', fetchMock)
    const config = {
      product_name: '霉酚酸',
      app_id: 'cli_fixture',
      app_secret: 'fixture-secret',
      bitable_app_token: 'fixture-workbook',
      table_id: 'MCSheet',
    }
    const configId = '10000000-0000-4000-8000-000000000001'

    await saveScheduleFeishuConnection(config)
    await testScheduleFeishuConnection(config)
    await syncScheduleFeishuConnection(configId)
    expect(fetchMock.mock.calls.map(([url, options]) => [url, options.method])).toEqual([
      [`${API_BASE}/api/v1/production/feishu/schedule/config`, 'POST'],
      [`${API_BASE}/api/v1/production/feishu/schedule/config/test`, 'POST'],
      [`${API_BASE}/api/v1/production/feishu/schedule/${configId}/sync`, 'POST'],
    ])
    for (const [, options] of fetchMock.mock.calls) {
      expect(options.headers).toMatchObject({
        Authorization: 'Bearer test-token',
        'X-Dazah-Page-Key': 'production:plan:scheduling',
      })
      if (options.body) {
        expect(JSON.parse(options.body)).toMatchObject({ ...config, sync_target: 'schedule_excel' })
      }
    }
    fetchMock.mockClear()
    await expect(syncScheduleFeishuConnection('../other')).rejects.toThrow('排产同步配置无效')
    await expect(saveScheduleFeishuConnection({ ...config, table_id: '' })).rejects.toThrow('工作表信息')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('passes an empty secret to the server for a saved schedule without a link', async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(jsonResponse({ code: 200 })))
    vi.stubGlobal('fetch', fetchMock)
    const saved = {
      product_name: '洛伐他汀', app_id: 'fixture-app', app_secret: '',
      bitable_app_token: 'workbook', table_id: 'sheet', source_url: '',
    }
    await testScheduleFeishuConnection(saved)
    await saveScheduleFeishuConnection(saved)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    for (const [, options] of fetchMock.mock.calls) {
      expect(JSON.parse(options.body)).toMatchObject(saved)
    }
  })

  it('lists batches with query params', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, message: 'success', data: [] }),)
    vi.stubGlobal('fetch', fetchMock)

    await expect(getBatches({ page: 1, page_size: 20, status: BatchStatus.IN_PROGRESS })).resolves.toMatchObject({
      code: 200,
    })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/batches?page=1&page_size=20&status=in_progress`,
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: 'Bearer test-token' }),
      }),
    )
  })

  it('fetches a single batch by id', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'b-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getBatch('b-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/batches/b-1`,
      expect.anything(),
    )
  })

  it('creates a batch and revalidates', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'b-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    const payload = { batch_no: 'B001', product_code: 'FA' }
    await expect(createBatch(payload)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/batches`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify(payload) }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/batches')
  })

  it('updates a batch and its status', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'b-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(updateBatch('b-1', { notes: '完成' })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/batches/b-1`,
      expect.objectContaining({ method: 'PUT' }),
    )

    await expect(updateBatchStatus('b-1', 'completed')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/batches/b-1/status`,
      expect.objectContaining({ method: 'PUT', body: JSON.stringify({ status: 'completed' }) }),
    )
  })

  it('deletes a batch', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(deleteBatch('b-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/batches/b-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/batches')
  })

  it('lists batch materials and adds one', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: [] }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getBatchMaterials('b-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/batches/b-1/materials`,
      expect.anything(),
    )

    const payload = { material_code: 'M01', batch_no: 'B001' }
    await expect(addBatchMaterial('b-1', payload)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/batches/b-1/materials`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify(payload) }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/batches/b-1')
  })

  it('lists plans with query params', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: [] }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getPlans({ page: 1 })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/plans?page=1`,
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: 'Bearer test-token' }),
      }),
    )
  })

  it('creates a plan with revalidation', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'p-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    const payload = { product_name: '洛伐他汀', workshop: 'WS-1' }
    await expect(createPlan(payload)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/plans`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify(payload) }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/plan')
  })

  it('lists process specs with query params', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: [] }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getProcessSpecs({ status: ProcessSpecStatus.EFFECTIVE })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/process-specs?status=effective`,
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: 'Bearer test-token' }),
      }),
    )
  })

  it('creates a process spec with revalidation', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'ps-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    const payload = { spec_code: 'S-001', product_code: 'FA', spec_name: '无菌工艺', version: 'v1' }
    await expect(createProcessSpec(payload)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/process-specs`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify(payload) }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/process')
  })

  it('creates a process step and revalidates its spec', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'st-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    const payload = { spec_id: 'ps-1', step_no: 1, step_name: '消毒' }
    await expect(createProcessStep(payload)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/steps`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify(payload) }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/process/ps-1')
  })

  it('creates a process parameter and revalidates', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'prm-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(createProcessParameter({ step_id: 'st-1', param_name: '温度' })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/parameters`,
      expect.objectContaining({ method: 'POST' }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/process')
  })

  it('lists production records for a batch', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: [] }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getProductionRecords('b-1', 1, 50)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/batches/b-1/records?page=1&page_size=50`,
      expect.anything(),
    )
  })

  it('creates a production record and revalidates', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'r-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(createProductionRecord({ batch_id: 'b-1', record_no: 'R-001', operation_type: 'material_add' as OperationType })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/records`,
      expect.objectContaining({ method: 'POST' }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/records')
  })

  it('gets material balance and calculates it', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: {} }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getMaterialBalance('b-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/batches/b-1/balance`,
      expect.anything(),
    )

    await expect(calculateMaterialBalance('b-1', 96.0)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/batches/b-1/balance/calculate?min_balance_rate=96`,
      expect.objectContaining({ method: 'POST' }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/balance')
  })

  it('lists fermentation records with query params', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: [] }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getFermentationRecords({ fermenter: 'F-1' })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation?fermenter=F-1`,
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: 'Bearer test-token' }),
      }),
    )
  })

  it('creates a fermentation record and revalidates', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'fr-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    const payload = { batch_no: 'B001', fermenter: 'F-1', entry_date: '2026-07-01' }
    await expect(createFermentationRecord(payload)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify(payload) }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/fermentation')
  })

  it('updates a fermentation record and its status', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'fr-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(updateFermentationRecord('fr-1', { status: 'running' })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation/fr-1`,
      expect.objectContaining({ method: 'PUT' }),
    )

    await expect(updateFermentationStatus('fr-1', 'running')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation/fr-1/status`,
      expect.objectContaining({ method: 'PUT', body: JSON.stringify({ status: 'running' }) }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/fermentation')
  })

  it('deletes a fermentation record', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(deleteFermentationRecord('fr-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation/fr-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/fermentation')
  })

  // ── coverage: 补充尚未被断言的分支 ──
  it('fetches a single fermentation record', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'fr-1' } }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(getFermentationRecord('fr-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation/fr-1`,
      expect.anything(),
    )
  })

  it('updates and deletes a batch material', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(updateBatchMaterial('m-1', { material_name: '葡萄糖' })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/materials/m-1`,
      expect.objectContaining({ method: 'PUT' }),
    )
    await expect(deleteBatchMaterial('m-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/materials/m-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
  })

  it('gets a single plan and updates/deletes it', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'p-1' } }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(getPlan('p-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(`${API_BASE}/api/v1/production/plans/p-1`, expect.anything())

    await expect(updatePlan('p-1', { product_name: '洛伐他汀' })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/plans/p-1`,
      expect.objectContaining({ method: 'PUT' }),
    )
    await expect(deletePlan('p-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/plans/p-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/plan')
  })

  it('gets a single process spec and updates/deletes it', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'ps-1' } }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(getProcessSpec('ps-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(`${API_BASE}/api/v1/production/process-specs/ps-1`, expect.anything())

    await expect(updateProcessSpec('ps-1', { version: 'v2' })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/process-specs/ps-1`,
      expect.objectContaining({ method: 'PUT' }),
    )
    await expect(deleteProcessSpec('ps-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/process-specs/ps-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/process')
  })

  it('fetches process steps and updates/deletes a step', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: [] }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(getProcessSteps('ps-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(`${API_BASE}/api/v1/production/process-specs/ps-1/steps`, expect.anything())

    await expect(updateProcessStep('st-1', { step_name: '消毒' })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/steps/st-1`,
      expect.objectContaining({ method: 'PUT' }),
    )
    await expect(deleteProcessStep('st-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/steps/st-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
  })

  it('fetches process parameters and updates/deletes a parameter', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: [] }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(getProcessParameters('st-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(`${API_BASE}/api/v1/production/steps/st-1/parameters`, expect.anything())

    await expect(updateProcessParameter('prm-1', { param_name: '温度' })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/parameters/prm-1`,
      expect.objectContaining({ method: 'PUT' }),
    )
    await expect(deleteProcessParameter('prm-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/parameters/prm-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
  })

  it('updates and deletes a production record', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
    vi.stubGlobal('fetch', fetchMock)
    await expect(updateProductionRecord('r-1', { remarks: '完成' })).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/records/r-1`,
      expect.objectContaining({ method: 'PUT' }),
    )
    await expect(deleteProductionRecord('r-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/records/r-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
  })

  it('uploads a schedule excel archive with multipart body and no JSON content type', async () => {
    const fetchMock = vi.fn(
      (_input: RequestInfo | URL, _init?: RequestInit) =>
        jsonResponse({ code: 200, data: { id: 'arc-1' } }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const formData = new FormData()
    formData.append('file', new Blob(['excel'], { type: 'application/vnd.ms-excel' }), 'plan.xlsx')

    await expect(uploadScheduleExcel(formData)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-excel?product=FA`,
      expect.objectContaining({ method: 'POST', body: formData }),
    )
    const headers = fetchMock.mock.calls[0][1]?.headers as Record<string, string>
    expect(headers.Authorization).toBe('Bearer test-token')
    expect(headers['Content-Type']).toBeUndefined()
  })

  it('lists schedule excel archives with pagination params', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: [] }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getScheduleExcelArchives(2, 20)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-excel?page=2&page_size=20&product=FA`,
      expect.anything(),
    )

    await expect(getScheduleExcelArchives()).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${API_BASE}/api/v1/production/schedule-excel?page=1&page_size=50&product=FA`,
      expect.anything(),
    )
  })

  it('fetches a schedule excel archive by id', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'arc-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getScheduleExcelArchive('arc-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-excel/arc-1`,
      expect.anything(),
    )
  })

  it('deletes a schedule excel archive', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(deleteScheduleExcelArchive('arc-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-excel/arc-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
  })

  it('gets the schedule validation report for an archive', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { issues: [] } }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getScheduleValidation('arc-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-excel/arc-1/validation`,
      expect.anything(),
    )
  })

  it('gets the schedule constraints by product', async () => {
    const fetchMock = vi.fn(() =>
      jsonResponse({ code: 200, data: { product_code: 'FA' } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(getScheduleConstraints('FA')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-constraints?product=FA`,
      expect.anything(),
    )
  })

  it('saves schedule constraints with a JSON body', async () => {
    const fetchMock = vi.fn(() =>
      jsonResponse({ code: 200, data: { product_code: 'FA' } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      saveScheduleConstraints(
        {
          product_code: 'FA',
          standard_cycle_hours: 61,
          cycle_tolerance_hours: 4,
          max_cycle_hours: 72,
          turnaround_hours: 8,
          monthly_dump_target: 26,
        },
        'FA',
      ),
    ).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-constraints?product=FA`,
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          standard_cycle_hours: 61,
          cycle_tolerance_hours: 4,
          max_cycle_hours: 72,
          turnaround_hours: 8,
          monthly_dump_target: 26,
        }),
      }),
    )
  })

  it('generates a schedule draft with instruction params', async () => {
    const fetchMock = vi.fn(() =>
      jsonResponse({ code: 200, data: { days: [], summary: {}, validation: {} } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(
      generateScheduleDraft({
        period_start: '2026-11-27',
        period_end: '2026-12-26',
        skip_dates: ['2026-12-05'],
        tank_blocks: [
          { tank_no: '302A', from_date: '2026-12-01', to_date: '2026-12-05' },
        ],
      }),
    ).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-drafts/generate`,
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          period_start: '2026-11-27',
          period_end: '2026-12-26',
          batch_start_no: null,
          skip_dates: ['2026-12-05'],
          tank_blocks: [
            { tank_no: '302A', from_date: '2026-12-01', to_date: '2026-12-05' },
          ],
        }),
      }),
    )
  })

  it('exports the schedule draft excel as bytes with filename', async () => {
    const fetchMock = vi.fn(
      () =>
        new Response(new Uint8Array([1, 2, 3]), {
          status: 200,
          headers: {
            'content-type':
              'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'content-disposition':
              "attachment; filename*=utf-8''FA%E6%8E%92%E4%BA%A7%E8%8D%89%E7%A8%BF.xlsx",
          },
        }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const file = await exportScheduleDraft({})
    expect(file.filename).toBe('FA排产草稿.xlsx')
    expect(file.bytes.byteLength).toBe(3)
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-drafts/export`,
      expect.objectContaining({ method: 'POST' }),
    )
  })

  it('falls back to the default filename without a starred disposition', async () => {
    const fetchMock = vi.fn(
      () => new Response(new Uint8Array([9]), { status: 200 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const file = await exportScheduleDraft({})
    expect(file.filename).toBe('FA排产草稿.xlsx')
    expect(file.bytes.byteLength).toBe(1)
  })

  it('throws the backend message when the draft export fails', async () => {
    const fetchMock = vi.fn(() =>
      jsonResponse({ message: '排产约束缺失' }, 500),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(exportScheduleDraft({})).rejects.toThrow('排产约束缺失')
  })

  it('keeps the default export hint for non-JSON failures', async () => {
    const fetchMock = vi.fn(
      () => new Response('Internal Server Error', { status: 502 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(exportScheduleDraft({})).rejects.toThrow('导出失败')
  })

  it('lists and fetches schedule draft records', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: [] }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getScheduleDraftRecords(2, 5)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-drafts/records?page=2&page_size=5`,
      expect.anything(),
    )
    await expect(getScheduleDraftRecord('rec-9')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-drafts/records/rec-9`,
      expect.anything(),
    )
  })

  it('deletes a schedule draft record via DELETE', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(deleteScheduleDraftRecord('rec-9')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-drafts/records/rec-9`,
      expect.objectContaining({ method: 'DELETE' }),
    )
  })

  it('returns null when the record file was never exported', async () => {
    const fetchMock = vi.fn(() => new Response(null, { status: 404 }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(downloadScheduleDraftRecordFile('rec-9')).resolves.toBeNull()
  })

  it('throws for a failed record file download', async () => {
    const fetchMock = vi.fn(() => new Response(null, { status: 500 }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(downloadScheduleDraftRecordFile('rec-9')).rejects.toThrow(
      '下载草稿文件失败',
    )
  })

  it('downloads a record file parsing the starred filename', async () => {
    const fetchMock = vi.fn(
      () =>
        new Response(new Uint8Array([4, 5]), {
          status: 200,
          headers: {
            'content-disposition':
              "attachment; filename*=utf-8''FA%E6%8E%92%E4%BA%A7%E8%8D%89%E7%A8%BF.xlsx",
          },
        }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const file = await downloadScheduleDraftRecordFile('rec-9')
    expect(file?.filename).toBe('FA排产草稿.xlsx')
    expect(file?.bytes.byteLength).toBe(2)
  })

  it('marks tank maintenance with an optional recovery date', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(markTankMaintenance('302A', '染菌检查', '2026-10-13')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/tank-maintenance`,
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          tank_no: '302A',
          reason: '染菌检查',
          expected_recovery_date: '2026-10-13',
        }),
      }),
    )
  })

  it('fetches the fermentation board without caching', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { tanks: [] } }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getFermentationBoard()).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation-board?product=FA`,
      expect.objectContaining({ cache: 'no-store' }),
    )
  })

  it('marks and removes tank maintenance', async () => {
    const fetchMock = vi.fn(
      (_input: RequestInfo | URL, _init?: RequestInit) =>
        jsonResponse({ code: 200, data: null }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(markTankMaintenance('F-1', '搅拌桨检修')).resolves.toMatchObject({ code: 200 })
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe(`${API_BASE}/api/v1/production/tank-maintenance`)
    expect(init?.method).toBe('POST')
    expect(JSON.parse(init?.body as string)).toEqual({ tank_no: 'F-1', reason: '搅拌桨检修', expected_recovery_date: null })
    expect(((init?.headers ?? {}) as Record<string, string>)['Content-Type']).toBe('application/json')

    await expect(removeTankMaintenance('m-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${API_BASE}/api/v1/production/tank-maintenance/m-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
  })

  it('lists fermentation batch actuals with auth header', async () => {
    const fetchMock = vi.fn(() =>
      jsonResponse({ code: 200, data: [{ id: 'a-1', batch_no: 'FA26231' }] }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const res = await getFermentationBatchActuals()
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation-batch-actuals?product=FA`,
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: 'Bearer test-token' }),
      }),
    )
    expect(res.data?.[0]?.batch_no).toBe('FA26231')
  })

  it('upserts a fermentation batch actual with normalized payload', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: { id: 'a-1' } }))
    vi.stubGlobal('fetch', fetchMock)

    const res = await upsertFermentationBatchActual({
      batch_no: 'FA26230',
      dump_date: '2026-09-07',
      yield_kg: 30500,
      remark: null,
    })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation-batch-actuals?product=FA`,
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          batch_no: 'FA26230',
          dump_date: '2026-09-07',
          yield_kg: 30500,
          remark: null,
        }),
      }),
    )
    expect(res.code).toBe(200)
  })

  it('surfaces a stale batch conflict without retrying the write', async () => {
    const request = vi.fn(async () => Response.json({}, { status: 409 }))
    vi.stubGlobal('fetch', request)
    const res = await upsertFermentationBatchActual({ batch_no: 'FA26231', expected_version: 'new', yield_kg: null })
    expect(res.code).toBe(409)
    expect(res.message).toContain('已更新')
    expect(request).toHaveBeenCalledTimes(1)
    expect(request).toHaveBeenCalledWith(expect.any(String), expect.objectContaining({
      body: expect.stringContaining('"expected_version":"new"'),
    }))
  })

  it('deletes a fermentation batch actual by id', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(deleteFermentationBatchActual('a-1')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation-batch-actuals/a-1`,
      expect.objectContaining({ method: 'DELETE' }),
    )
  })

  it('sets the fermentation month planned capacity', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: null }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(setFermentationMonthCapacity(930000)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/fermentation-month-capacity?product=FA`,
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ planned_capacity_kg: 930000 }),
      }),
    )
  })

  it('fetches the plan monthly summary for a month', async () => {
    const fetchMock = vi.fn(() => jsonResponse({ code: 200, data: [] }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(getPlanMonthlySummary('2026-09')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/plans/monthly-summary?month=2026-09`,
      expect.anything(),
    )
  })

  it('syncs the DR schedule from feishu via POST', async () => {
    const fetchMock = vi.fn(() =>
      jsonResponse({ code: 200, data: { id: 'arc-1', file_name: '飞书排产同步.xlsx' } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const res = await syncScheduleFromFeishu('DR')

    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-excel/feishu-sync?product=DR`,
      expect.objectContaining({ method: 'POST' }),
    )
    expect(res.code).toBe(200)
    expect(res.data.file_name).toBe('飞书排产同步.xlsx')
  })

  it('reads the saved feishu sync config', async () => {
    const fetchMock = vi.fn(() =>
      jsonResponse({
        code: 200,
        data: { app_id: 'cli_test', spreadsheet_token: 'sheet-token', sheet_id: 'EIOdfH' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const res = await getScheduleFeishuSyncConfig()

    expect(fetchMock).toHaveBeenCalledWith(
      `${API_BASE}/api/v1/production/schedule-excel/feishu-sync/config`,
      expect.anything(),
    )
    expect(res.data.app_id).toBe('cli_test')
    expect(res.data.sheet_id).toBe('EIOdfH')
  })

  it('lists feishu sync sheets with app credential params', async () => {
    const fetchMock = vi.fn(
      (_input: RequestInfo | URL, _init?: RequestInit) =>
        jsonResponse({
          code: 200,
          data: {
            spreadsheet_token: 'sheet-token',
            sheets: [{ sheet_id: 'EIOdfH', title: '2026.11.22' }],
          },
        }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const res = await listScheduleFeishuSyncSheets(
      'https://xxx.feishu.cn/sheets/sheet-token',
      'cli_test',
      'secret-1',
    )

    const calledUrl = String(fetchMock.mock.calls[0]?.[0])
    expect(calledUrl).toContain('/feishu-sync/sheets?')
    expect(calledUrl).toContain('app_id=cli_test')
    expect(calledUrl).toContain('app_secret=secret-1')
    expect(res.data.sheets).toHaveLength(1)
  })

  it('saves the feishu sync config with app credentials and sheet selection', async () => {
    const fetchMock = vi.fn(
      (_input: RequestInfo | URL, _init?: RequestInit) =>
        jsonResponse({ code: 200, data: { spreadsheet_token: 'sheet-token', sheet_id: 'EIOdfH' } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const res = await saveScheduleFeishuSyncConfig(
      'cli_test',
      'https://xxx.feishu.cn/sheets/sheet-token',
      'EIOdfH',
      'secret-1',
    )

    const [url, init] = fetchMock.mock.calls[0] ?? []
    expect(String(url)).toContain('/feishu-sync/config')
    expect(init?.method).toBe('POST')
    const body = JSON.parse(String(init?.body))
    expect(body).toEqual({
      app_id: 'cli_test',
      spreadsheet: 'https://xxx.feishu.cn/sheets/sheet-token',
      sheet_id: 'EIOdfH',
      app_secret: 'secret-1',
    })
    expect(res.code).toBe(200)
  })

  it('omits the secret when saving the feishu sync config without one', async () => {
    const fetchMock = vi.fn(
      (_input: RequestInfo | URL, _init?: RequestInit) =>
        jsonResponse({ code: 200, data: { spreadsheet_token: 'sheet-token', sheet_id: 'EIOdfH' } }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await saveScheduleFeishuSyncConfig('cli_test', 'sheet-token', 'EIOdfH')

    const [url, init] = fetchMock.mock.calls[0] ?? []
    expect(String(url)).toContain('/feishu-sync/config')
    expect(JSON.parse(String(init?.body)).app_secret).toBe('')
  })
})

describe('schedule anomaly, daily summary and to-do actions', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  function stubFetch() {
    const fetchMock = vi.fn<typeof fetch>(async () =>
      jsonResponse({ code: 200, message: 'success', data: { id: 'a1' } }),
    )
    vi.stubGlobal('fetch', fetchMock)
    return fetchMock
  }

  it('lists schedule anomalies with every filter and does not revalidate', async () => {
    const fetchMock = stubFetch()

    await expect(
      getScheduleAnomalies({
        product: 'FA',
        page: 2,
        page_size: 50,
        batch_no: 'FA26314',
        anomaly_type: 'reduced',
        date_from: '2026-11-01',
        date_to: '2026-11-30',
        include_voided: true,
      }),
    ).resolves.toMatchObject({ code: 200 })
    const [url, init] = fetchMock.mock.calls[0] ?? []
    expect(url).toBe(
      `${API_BASE}/api/v1/production/schedule-anomalies?product=FA&page=2&page_size=50&batch_no=FA26314&anomaly_type=reduced&date_from=2026-11-01&date_to=2026-11-30&include_voided=true`,
    )
    expect(((init?.headers ?? {}) as Record<string, string>).Authorization).toBe(
      'Bearer test-token',
    )
    expect(mocks.revalidatePath).not.toHaveBeenCalled()
  })

  it('leaves the filters that were not set out of the anomaly list request', async () => {
    const fetchMock = stubFetch()

    await getScheduleAnomalies({ product: 'DR' })

    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      `${API_BASE}/api/v1/production/schedule-anomalies?product=DR`,
    )
  })

  it('creates, updates and voids a schedule anomaly, revalidating the page each time', async () => {
    const fetchMock = stubFetch()

    const input: ScheduleAnomalyInput = {
      product_code: 'FA',
      event_date: '2026-12-05',
      anomaly_type: 'reduced',
      reason: '303A异常，5号减一批',
    }
    await expect(createScheduleAnomaly(input)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${API_BASE}/api/v1/production/schedule-anomalies`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify(input) }),
    )

    const patch: ScheduleAnomalyUpdateInput = {
      event_date: '2026-12-05',
      anomaly_type: 'reduced',
      reason: '改过的原因',
    }
    await expect(updateScheduleAnomaly('a1', patch)).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${API_BASE}/api/v1/production/schedule-anomalies/a1`,
      expect.objectContaining({ method: 'PATCH', body: JSON.stringify(patch) }),
    )

    await expect(voidScheduleAnomaly('a1', '登记重复')).resolves.toMatchObject({
      code: 200,
    })
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${API_BASE}/api/v1/production/schedule-anomalies/a1/void`,
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ void_reason: '登记重复' }),
      }),
    )
    expect(mocks.revalidatePath).toHaveBeenCalledTimes(3)
    expect(mocks.revalidatePath).toHaveBeenCalledWith('/production/anomalies')
  })

  it('uses history grants for report revisions, tank history and data status filters', async () => {
    const fetchMock = stubFetch()
    await getDailyReport('2026-09-20', 'LV', 1)
    await archiveDailyReport({ day: '2026-09-20', products: 'LV', digest: 'a'.repeat(64), expected_version: 0, reason: '' })
    await getTankBatchHistory('LV', '301B')
    await getScheduleDailySummary({ product: 'LV', data_status: '待核对' })
    expect(fetchMock.mock.calls[0][0]).toContain('/daily-reports?day=2026-09-20&products=LV&version=1')
    expect(fetchMock.mock.calls[1][0]).toContain('/daily-reports/archive')
    expect(fetchMock.mock.calls[2][0]).toContain('ferment_tank_no=301B')
    for (const call of fetchMock.mock.calls.slice(0, 3)) {
      expect(call[1]).toMatchObject({ headers: { 'X-Dazah-Page-Key': 'production:anomalies' } })
    }
    expect(decodeURIComponent(String(fetchMock.mock.calls[3][0]))).toContain('data_status=待核对')
  })

  it('fetches the daily summary for a product and date range', async () => {
    const fetchMock = stubFetch()

    await expect(
      getScheduleDailySummary({
        product: 'FA',
        date_from: '2026-12-01',
        date_to: '2026-12-31',
        batch_no: 'MV-26087/088', only_pending: true, hide_blank: true,
      }),
    ).resolves.toMatchObject({ code: 200 })
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      `${API_BASE}/api/v1/production/schedule-anomalies/daily?product=FA&date_from=2026-12-01&date_to=2026-12-31&batch_no=MV-26087%2F088&only_pending=true&hide_blank=true`,
    )
    expect(mocks.revalidatePath).not.toHaveBeenCalled()
  })

  it('searches tank history without sending a date range', async () => {
    const fetchMock = stubFetch()
    await getScheduleDailySummary({ product: 'MC', tank_no: 'A304' })
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      `${API_BASE}/api/v1/production/schedule-anomalies/daily?product=MC&tank_no=A304`,
    )
  })

  it('sends separate seed and fermentation tank filters', async () => {
    const fetchMock = stubFetch()
    await getScheduleDailySummary({ product: 'FA', seed_tank_no: '201A', ferment_tank_no: '304A' })
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      `${API_BASE}/api/v1/production/schedule-anomalies/daily?product=FA&seed_tank_no=201A&ferment_tank_no=304A`,
    )
  })

  it('lists the to-do items of a product', async () => {
    const fetchMock = stubFetch()

    await expect(getScheduleTodos('FA')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      `${API_BASE}/api/v1/production/schedule-todos?product=FA`,
    )
  })

  it('dismisses and restores a note, then dismisses and restores a change', async () => {
    const fetchMock = stubFetch()

    await expect(
      dismissScheduleNote({ product: 'FA', note_key: '9f2c', text: '303A异常' }),
    ).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${API_BASE}/api/v1/production/schedule-todos/notes/dismiss`,
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ product_code: 'FA', note_key: '9f2c', text: '303A异常' }),
      }),
    )

    await expect(restoreScheduleNote('FA', '9f2c')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${API_BASE}/api/v1/production/schedule-todos/notes/9f2c/restore?product=FA`,
      expect.objectContaining({ method: 'POST' }),
    )

    await expect(dismissScheduleChange('FA', 'c-7')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${API_BASE}/api/v1/production/schedule-todos/changes/c-7/dismiss?product=FA`,
      expect.objectContaining({ method: 'POST' }),
    )

    await expect(restoreScheduleChange('FA', 'c-7')).resolves.toMatchObject({ code: 200 })
    expect(fetchMock).toHaveBeenLastCalledWith(
      `${API_BASE}/api/v1/production/schedule-todos/changes/c-7/restore?product=FA`,
      expect.objectContaining({ method: 'POST' }),
    )
    // 四个写操作各刷新一次页面
    expect(mocks.revalidatePath).toHaveBeenCalledTimes(4)
  })
})


describe('statin workbook actions', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('queries the correct product and keeps batch and version filters', async () => {
    const fetchMock = vi.fn(async () => Response.json({ code: 200, data: {} }))
    vi.stubGlobal('fetch', fetchMock)
    const root = `${API_BASE}/api/v1/production`
    const options = expect.objectContaining({ cache: 'no-store',
      headers: expect.objectContaining({ 'X-Dazah-Page-Key': 'production:overview' }) })

    await getStatinFermentationDetails('LV', { include_history: true, batch_no: 'LV-7/8' })
    await getMvFermentationDetails()
    await getLvWorkbookSnapshot('version/old')
    await getMvWorkbookSnapshot('version/new')

    expect(fetchMock).toHaveBeenNthCalledWith(1, root + '/lv/fermentation/details?include_history=true&batch_no=LV-7%2F8', options)
    expect(fetchMock).toHaveBeenNthCalledWith(2, root + '/mv/fermentation/details', options)
    expect(fetchMock).toHaveBeenNthCalledWith(3, root + '/lv/fermentation/source?version=version%2Fold', options)
    expect(fetchMock).toHaveBeenNthCalledWith(4, root + '/mv/fermentation/source?version=version%2Fnew', options)
  })

  it('sends integrity edits, sync setup and per-product sync to their own endpoints', async () => {
    const fetchMock = vi.fn(async () => Response.json({ code: 200, data: {} }))
    vi.stubGlobal('fetch', fetchMock)
    const root = `${API_BASE}/api/v1/production`
    const config = { url: 'https://example.feishu.cn/sheets/sample', app_id: 'cli_example' }
    const version = '00000000-0000-0000-0000-000000000001'
    const schedule = { auto_sync: false, version }
    const link = { action: 'integrity_link' as const, version, revision: 2, source_batch: 'MV-26089', system_batch: null }

    await saveMvWorkbookConnection(config)
    await updateMvIntegrity(link)
    await setMvWorkbookSchedule(schedule)
    await syncMvWorkbook()
    await syncLvWorkbook(config)

    for (const [index, payload] of [config, link, schedule].entries()) {
      expect(fetchMock).toHaveBeenNthCalledWith(index + 1, root + '/mv/fermentation/source',
        expect.objectContaining({ method: 'PUT', body: JSON.stringify(payload) }))
    }
    expect(fetchMock).toHaveBeenNthCalledWith(4, root + '/mv/fermentation/source/sync',
      expect.objectContaining({ method: 'POST', body: undefined }))
    expect(fetchMock).toHaveBeenNthCalledWith(5, root + '/lv/fermentation/source/sync',
      expect.objectContaining({ method: 'POST', body: JSON.stringify(config) }))
    await expect(setMvWorkbookSchedule({ auto_sync: true, version: 'old' })).rejects.toThrow('请刷新原表版本')
    await expect(syncMvWorkbook({ url: '', app_id: 'cli_example' })).rejects.toThrow('请填写链接和应用')
    await expect(syncLvWorkbook({ url: ' ', app_id: 'cli_example' })).rejects.toThrow('请填写链接和应用')
    expect(fetchMock).toHaveBeenCalledTimes(5)
  })
})
