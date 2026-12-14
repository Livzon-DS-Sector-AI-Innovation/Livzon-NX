/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth'
import EquipmentProductionHistory from './EquipmentProductionHistory'

const actions = vi.hoisted(() => ({
  getStatinFermentationDetails: vi.fn(),
  getMvWorkbookSnapshot: vi.fn(),
  getLvWorkbookSnapshot: vi.fn(),
}))
vi.mock('@/actions/production', () => actions)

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
      root.render(<EquipmentProductionHistory equipmentName="301B" onClose={() => {}} />)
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
  } finally {
    act(() => root.unmount())
    useAuthStore.setState({ user: original })
  }
})
