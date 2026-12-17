/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth'
import EquipmentProductionHistory from './EquipmentProductionHistory'

const actions = vi.hoisted(() => ({
  getStatinFermentationDetails: vi.fn(),
  getTankBatchHistory: vi.fn().mockResolvedValue({ code: 200, data: { batches: [], days: [] } }),
  getMvWorkbookSnapshot: vi.fn(),
  getLvWorkbookSnapshot: vi.fn(),
}))
vi.mock('@/actions/equipment', () => ({ getEquipmentHistoryOrders: vi.fn().mockResolvedValue({ items: [], total: 0 }), getHistoryRepairs: vi.fn().mockResolvedValue({ items: [{ id: '1', fault_desc: '示例检修' }], total: 1 }) }))
vi.mock('@/actions/production', () => actions)
vi.mock('@/actions/fermentation', () => ({
  getFa450BatchActuals: async () => ({ code: 200, data: [
    { batch_no: 'FA26322', discharge_tank: '304A', dump_date: '2026-12-09', yield_kg: 34588.99 },
    { batch_no: 'FA26321', discharge_tank: '303A', dump_date: '2026-12-08', yield_kg: 36825.52 },
  ] }),
  getFa450WorkbookSnapshot: async () => ({ code: 200, data: { rows: [] } }),
}))

it('shows only exact 103 equipment matches and links the batch with its usage clearly labeled', async () => {
  const root = createRoot(document.createElement('div'))
  const original = useAuthStore.getState().user
  try {
    useAuthStore.setState({ user: { id: 'operator', name: '测试', role: 'admin' } })
    actions.getStatinFermentationDetails.mockImplementation(async (product: string) => ({
      code: 200, data: { batches: product === 'LV' ? [{
        batch_no: 'LV-26089', members: [{ batch_no: 'LV-26089', fermenter: '301B2' }],
      }] : [{
        batch_no: 'MV-26089', members: [{ batch_no: 'MV-26089', fermenter: '304B' }],
      }] },
    }))
    actions.getMvWorkbookSnapshot.mockResolvedValue({ code: 200, data: {
      rows: [{ batch: 'MV-26089', section: 'summary', row: 5, values: { U: '301B' } }],
    } })
    actions.getLvWorkbookSnapshot.mockResolvedValue({ code: 200, data: { rows: [] } })
    await act(async () => {
      root.render(<EquipmentProductionHistory equipmentName="301B" equipmentId="a" onClose={() => {}} />)
    })
    const history = document.querySelector('[role="dialog"]')
    expect(actions.getStatinFermentationDetails).toHaveBeenCalledWith('MV', { include_history: true })
    expect(actions.getStatinFermentationDetails).toHaveBeenCalledWith('LV', { include_history: true })
    expect(history?.querySelector('input[placeholder="生产开始日期"]')).not.toBeNull()
    expect(history?.querySelector('[aria-label="产品"]')).not.toBeNull()
    expect(history?.textContent).toContain('飞书实绩')
    const batch = history?.querySelector('a[href*="MV-26089"]')
    expect(batch?.getAttribute('href')).toBe('/production/batches/data/mevastatin?batch=MV-26089')
    expect(batch?.closest('tr')?.textContent).toContain('待核对')
    expect(history?.textContent).not.toContain('LV-26089')
    const tabs = [...document.querySelectorAll<HTMLElement>('[role="tab"]')]
    await act(async () => tabs.find(t => t.textContent === '设备检修记录')!.click())
    expect(history?.textContent).toContain('示例检修')
    await act(async () => tabs.find(t => t.textContent?.includes('旧工单'))!.click())
    expect(history?.textContent).toContain('该设备暂无检修工单')
  } finally {
    act(() => root.unmount())
    useAuthStore.setState({ user: original })
  }
})

it('shows registered FA output under the exact planned tank without counting it as Feishu use', async () => {
  const root = createRoot(document.createElement('div'))
  const original = useAuthStore.getState().user
  try {
    useAuthStore.setState({ user: { id: 'operator', name: '测试', role: 'admin' } })
    await act(async () => {
      root.render(<EquipmentProductionHistory equipmentName="304A" onClose={() => {}} />)
    })
    const dialog = document.querySelector('[role="dialog"]')
    const batch = dialog?.querySelector('a[href*="FA26322"]')
    expect(batch?.getAttribute('href')).toBe('/production/batches/workshop/103/phenylalanine?batch=FA26322')
    const row = batch?.closest('tr')?.textContent
    expect(row).toContain('排产罐号')
    expect(row).toContain('34,588.99')
    expect(row).not.toContain('飞书实绩')
    expect(dialog?.textContent).not.toContain('FA26321')
    expect(dialog?.textContent).toContain('实绩 0 批')
    expect(dialog?.textContent).toContain('平台登记 1 批')
    expect(dialog?.querySelector('a[href*="tank=304A"]')).toBeTruthy()
  } finally {
    act(() => root.unmount())
    useAuthStore.setState({ user: original })
  }
})

it('keeps FA workbook queries behind workshop permissions', async () => {
  const root = createRoot(document.createElement('div'))
  const original = useAuthStore.getState().user
  try {
    useAuthStore.setState({ user: null })
    await act(async () => root.render(<EquipmentProductionHistory equipmentName="304A" onClose={() => {}} />))
    const dialog = document.querySelector('[role="dialog"]')
    expect(dialog?.textContent).toContain('没有 103 车间发酵记录的查询权限')
    expect(dialog?.textContent).not.toContain('FA26322')
  } finally {
    act(() => root.unmount())
    useAuthStore.setState({ user: original })
  }
})
