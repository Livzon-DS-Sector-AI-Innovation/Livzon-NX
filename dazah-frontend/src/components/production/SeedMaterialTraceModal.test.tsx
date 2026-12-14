/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { getSeedMaterialTrace } from '@/actions/seed-culture'
import SeedMaterialTraceModal from './SeedMaterialTraceModal'

vi.mock('@/actions/seed-culture', () => ({ getSeedMaterialTrace: vi.fn() }))

it('opens the existing downstream trace and shows a date conflict without hiding it', async () => {
  const source = {
    seed_record_id: 'seed-test',
    seed_batch_no: 'DR-DEMO/01',
    prepare_date: '2026-12-10',
    materials: ['葡萄糖'],
    status: 'date_conflict' as const,
    fermentation_batch_no: 'DR-DEMO/01',
    received_date: '2026-12-08',
  }
  const query = vi.mocked(getSeedMaterialTrace)
  query.mockResolvedValueOnce({ code: 200, message: 'success', data: [source], meta: { total: 1 } })
  query.mockResolvedValueOnce({ code: 403, message: 'forbidden', data: [] })
  const container = document.createElement('div')
  document.body.append(container)
  const root = createRoot(container)
  try {
    await act(async () => root.render(<SeedMaterialTraceModal onClose={() => undefined} />))
    const field = document.querySelector<HTMLInputElement>('input[aria-label="原料批号"]')
    expect(field).not.toBeNull()
    await act(async () => {
      if (!field) throw new Error('找不到原料批号输入框')
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(field, ' TEST/01 ')
      field.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const button = [...document.querySelectorAll('button')].find(
      (element) => element.textContent?.replace(/\s/g, '') === '查询',
    )
    if (!button) throw new Error('找不到查询按钮')
    await act(async () => button.click())
    expect(query).toHaveBeenCalledWith('TEST/01', 1)
    expect(document.body.textContent).toContain('日期待核对')
    expect(document.body.textContent).toContain('2026-12-08')
    expect(document.querySelector('a')?.getAttribute('href')).toBe(
      '/production/batches/workshop/201-3/traceability?stage=fermentation&batch_no=DR-DEMO%2F01',
    )
    await act(async () => button.click())
    expect(document.body.textContent).toContain('暂无原料批号追溯的查询权限')
    expect(document.querySelector('a')).toBeNull()
  } finally {
    await act(async () => root.unmount())
    container.remove()
  }
})
