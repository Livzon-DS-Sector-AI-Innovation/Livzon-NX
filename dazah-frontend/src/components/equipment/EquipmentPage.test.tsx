/* @vitest-environment happy-dom */

import { act, type ComponentProps, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth'

import { useEquipmentStore } from '@/stores/equipment'
import type { Equipment, EquipmentListResponse, EquipmentStatistics } from '@/types/equipment'
import { EquipmentPage } from './EquipmentPage'

const api = vi.hoisted(() => ({
  fetchCategoriesClient: vi.fn(), fetchLocationsClient: vi.fn(), fetchDepartmentsClient: vi.fn(),
  fetchEquipmentStatisticsClient: vi.fn(), fetchEquipmentsClient: vi.fn(),
  fetchEquipmentQrcodePdf: vi.fn(), message: { success: vi.fn(), error: vi.fn() },
}))
const children = vi.hoisted(() => ({ table: vi.fn(), repair: vi.fn() }))

vi.mock('@/lib/api/equipment-client', () => api)
vi.mock('@/lib/api/client/equipmentQrcode', () => api)
vi.mock('antd', async () => {
  const { createElement } = await import('react')
  return {
    App: { useApp: () => ({ message: api.message }) },
    Button: ({ children, onClick }: { children?: ReactNode; onClick?: () => void }) =>
      createElement('button', { onClick }, children),
  }
})
vi.mock('@ant-design/icons', () => ({ QrcodeOutlined: () => null, ReloadOutlined: () => null }))
vi.mock('@/components/shared/PlatformNotice', () => ({ default: ({ title }: { title: string }) => <div role="alert">{title}</div> }))
vi.mock('./EquipmentTable', () => ({ EquipmentTable: children.table }))
vi.mock('./EquipmentDrawer', () => ({ EquipmentDrawer: () => null }))
vi.mock('./RepairDrawer', () => ({ RepairDrawer: children.repair }))

function ledger(id: string): EquipmentListResponse {
  return { items: [{ id, name: id, equipment_no: id, importance: '高' } as Equipment], total: 100, page: 1, page_size: 20 }
}

function statistics(total: number): EquipmentStatistics {
  return { total, by_status: { 在用: total, 备用: 0, 维修中: 0, 停用: 0, 报废: 0 }, by_category: {}, by_location: {} }
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((complete) => { resolve = complete })
  return { promise, resolve }
}

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  useAuthStore.getState().setUser({ id: 'equipment-admin', name: '设备管理员', role: 'admin' })
  vi.resetAllMocks()
  useEquipmentStore.setState(useEquipmentStore.getInitialState())
  api.fetchCategoriesClient.mockResolvedValue([])
  api.fetchLocationsClient.mockResolvedValue([])
  api.fetchDepartmentsClient.mockResolvedValue([])
  api.fetchEquipmentsClient.mockResolvedValue(ledger('client-row'))
  api.fetchEquipmentStatisticsClient.mockResolvedValue(statistics(9))
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  useAuthStore.getState().clearUser()
  host.remove()
})

async function renderPage(overrides: Partial<ComponentProps<typeof EquipmentPage>> = {}) {
  await act(async () => root.render(<EquipmentPage workshopCode="201-1"
    initialLedger={ledger('server-row')} initialStatistics={statistics(3)} initialDepartments={[]} {...overrides} />))
}

const table = () => children.table.mock.calls.at(-1)![0]
const button = (name: string) => [...host.querySelectorAll('button')].find((item) => item.textContent?.includes(name))!

it('renders a successful server snapshot without repeating the list, statistics or empty departments reads', async () => {
  await renderPage()
  expect(table()).toMatchObject({ equipments: [{ id: 'server-row' }], total: 100, loading: false, page: 1, pageSize: 20 })
  expect(button('总数').textContent).toContain('3')
  expect(api.fetchEquipmentsClient).not.toHaveBeenCalled()
  expect(api.fetchEquipmentStatisticsClient).not.toHaveBeenCalled()
  expect(api.fetchDepartmentsClient).not.toHaveBeenCalled()
  expect(api.fetchCategoriesClient).toHaveBeenCalledOnce()
  expect(api.fetchLocationsClient).toHaveBeenCalledOnce()
  expect(children.repair.mock.calls.at(-1)?.[0].equipments).toEqual([
    { id: 'server-row', equipment_no: 'server-row', name: 'server-row', importance: '高' },
  ])
})

it('keeps the ledger visible to query-only users and hides export and write controls', async () => {
  useAuthStore.getState().setUser({
    id: 'ledger-reader', name: '台账查询员', role: 'user',
    page_permissions: [{
      page_key: 'equipment:assets', module_code: 'equipment', permissions: ['access', 'query'],
      data_scope: { scope_type: 'not_applicable' }, source: 'role',
    }],
  })
  await renderPage()
  expect(table()).toMatchObject({ equipments: [{ id: 'server-row' }] })
  expect(host.textContent).not.toContain('导出设备码')
  expect(children.repair).not.toHaveBeenCalled()
})

it('applies retained filters without presenting the unfiltered server result', async () => {
  useEquipmentStore.setState({ keyword: '反应釜', selectedCategory: 'cat', selectedLocation: 'loc', departmentFilter: 'dept', statusFilter: '在用' })
  const loading = deferred<EquipmentListResponse>()
  api.fetchEquipmentsClient.mockReturnValueOnce(loading.promise)
  await renderPage()

  expect(table()).toMatchObject({ equipments: [], loading: true })
  expect(api.fetchEquipmentsClient).toHaveBeenCalledExactlyOnceWith({
    workshop: '201-1', keyword: '反应釜', category_id: 'cat', location_id: 'loc', department_id: 'dept', status: '在用',
    page: 1, page_size: 20,
  }, expect.any(AbortSignal))
  await act(async () => loading.resolve(ledger('filtered-row')))
  expect(table()).toMatchObject({ equipments: [{ id: 'filtered-row' }], loading: false })
  expect(api.fetchEquipmentStatisticsClient).not.toHaveBeenCalled()
})

it('controls pagination and returns to the first page once per filter change', async () => {
  await renderPage()
  await act(async () => table().onPageChange(3, 50))
  expect(table()).toMatchObject({ page: 1, pageSize: 50 })
  expect(api.fetchEquipmentsClient).toHaveBeenLastCalledWith(expect.objectContaining({ page: 1, page_size: 50 }), expect.any(AbortSignal))

  await act(async () => table().onPageChange(2, 50))
  expect(table()).toMatchObject({ page: 2, pageSize: 50 })
  await act(async () => useEquipmentStore.getState().setKeyword('新筛选'))
  expect(table()).toMatchObject({ page: 1, pageSize: 50 })
  expect(api.fetchEquipmentsClient.mock.calls.map(([filters]) => [filters.keyword, filters.page, filters.page_size])).toEqual([
    [undefined, 1, 50], [undefined, 2, 50], ['新筛选', 1, 50],
  ])
  expect(api.fetchEquipmentStatisticsClient).not.toHaveBeenCalled()
})

it('discards responses for another workshop even when its transport ignores cancellation', async () => {
  const oldLedger = deferred<EquipmentListResponse>()
  const oldStatistics = deferred<EquipmentStatistics>()
  api.fetchEquipmentsClient.mockReturnValueOnce(oldLedger.promise).mockResolvedValueOnce(ledger('new-row'))
  api.fetchEquipmentStatisticsClient.mockReturnValueOnce(oldStatistics.promise).mockResolvedValueOnce(statistics(9))
  await renderPage({ initialLedger: null, initialStatistics: null })
  await renderPage({ workshopCode: '201-2', initialLedger: null, initialStatistics: null })

  expect(api.fetchEquipmentsClient.mock.calls[0][1].aborted).toBe(true)
  expect(api.fetchEquipmentStatisticsClient.mock.calls[0][1].aborted).toBe(true)
  await act(async () => { oldLedger.resolve(ledger('old-row')); oldStatistics.resolve(statistics(99)) })
  expect(table()).toMatchObject({ equipments: [{ id: 'new-row' }], loading: false })
  expect(button('总数').textContent).toBe('总数9')
})

it('cancels a superseded filter read and preserves the latest rows and loading state', async () => {
  const earlier = deferred<EquipmentListResponse>()
  const latest = deferred<EquipmentListResponse>()
  api.fetchEquipmentsClient.mockReturnValueOnce(earlier.promise).mockReturnValueOnce(latest.promise)
  await renderPage()
  await act(async () => useEquipmentStore.getState().setKeyword('旧'))
  await act(async () => useEquipmentStore.getState().setKeyword('新'))
  await act(async () => earlier.resolve(ledger('old')))
  expect(table()).toMatchObject({ equipments: [], loading: true })
  await act(async () => latest.resolve(ledger('new')))
  expect(table()).toMatchObject({ equipments: [{ id: 'new' }], loading: false })
})

it('retries failed statistics without querying the successful ledger again', async () => {
  api.fetchEquipmentStatisticsClient.mockRejectedValueOnce(new Error('private detail'))
  await renderPage({ initialStatistics: null })
  expect(host.querySelector('[role="alert"]')?.textContent).toContain('暂时无法读取设备统计')
  expect(button('总数').textContent).toContain('—')
  expect(table()).toMatchObject({ equipments: [{ id: 'server-row' }] })
  await act(async () => button('重试统计').click())
  expect(api.fetchEquipmentStatisticsClient).toHaveBeenCalledTimes(2)
  expect(api.fetchEquipmentsClient).not.toHaveBeenCalled()
  expect(button('总数').textContent).toBe('总数9')
})

it('retries an unavailable ledger without asking for successful statistics again', async () => {
  api.fetchEquipmentsClient.mockRejectedValueOnce(new Error('private detail'))
  await renderPage({ initialLedger: null })
  expect(table()).toMatchObject({ equipments: [], loading: false })
  expect(host.querySelector('[role="alert"]')?.textContent).toContain('暂时无法读取设备台账')
  await act(async () => button('重试台账').click())
  expect(api.fetchEquipmentsClient).toHaveBeenCalledTimes(2)
  expect(api.fetchEquipmentStatisticsClient).not.toHaveBeenCalled()
  expect(table()).toMatchObject({ equipments: [{ id: 'client-row' }] })
})

it('reloads the first ledger page and statistics after a write', async () => {
  await renderPage()
  await act(async () => table().onPageChange(2, 20))
  await act(async () => table().onRefresh())
  expect(table()).toMatchObject({ page: 1, equipments: [{ id: 'client-row' }] })
  expect(api.fetchEquipmentsClient.mock.calls.map(([filters]) => filters.page)).toEqual([2, 1])
  expect(api.fetchEquipmentStatisticsClient).toHaveBeenCalledOnce()
})

it('clears all active ledger filters', async () => {
  useEquipmentStore.setState({ keyword: '泵', departmentFilter: 'dept', statusFilter: '在用' })
  await renderPage()
  await act(async () => button('重置筛选').click())
  expect(useEquipmentStore.getState()).toMatchObject({ keyword: '', departmentFilter: null, statusFilter: '' })
  expect(table()).toMatchObject({ page: 1, equipments: [{ id: 'server-row' }] })
})

it('exports a QR PDF for the selected workshop and reports failures', async () => {
  api.fetchEquipmentQrcodePdf.mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('导出超时，请重试'))
  await renderPage({ workshopCode: '201-2' })
  await act(async () => button('导出设备码').click())
  expect(api.fetchEquipmentQrcodePdf).toHaveBeenCalledWith('201-2')
  expect(api.message.success).toHaveBeenCalledOnce()
  await act(async () => button('导出设备码').click())
  expect(api.message.error).toHaveBeenCalledWith('导出超时，请重试')
})
