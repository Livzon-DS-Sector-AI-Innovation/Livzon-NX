/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from 'antd'
import { clearProductionAuthForTest, setProductionAdminForTest } from '@/test/production-auth'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const actions = vi.hoisted(() => ({ getBatches: vi.fn() }))
vi.mock('@/actions/production', () => actions)
vi.mock('@/components/production/StatinBatchViewFromUrl', () => ({
  default: ({ product }: { product: string }) => <div>发酵实绩 {product}</div>,
}))

import LovastatinPage from './page'

const BATCHES = [
  { id: 'b1', batch_no: 'BG-2026-01', product_name: '洛伐他汀', product_code: 'BG', status: 'in_progress' },
]

describe('LovastatinPage (data)', () => {
  let root: ReturnType<typeof createRoot>
  let container: HTMLElement
  beforeEach(() => {
    actions.getBatches.mockResolvedValue({ code: 200, message: 'success', data: BATCHES })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })
  afterEach(() => {
    act(() => root.unmount())
    clearProductionAuthForTest()
    container?.remove()
    vi.clearAllMocks()
  })
  it('shows fermentation first for authorized users and still provides the registry tab', async () => {
    setProductionAdminForTest()
    await act(async () => root.render(<App><LovastatinPage /></App>))
    expect(container.textContent).toContain('发酵实绩 LV')
    expect(actions.getBatches).not.toHaveBeenCalled()
    const registry = [...container.querySelectorAll<HTMLElement>('[role="tab"]')]
      .find(tab => tab.textContent === '批次台账')
    expect(registry).toBeDefined()
    await act(async () => registry!.click())
    expect(actions.getBatches).toHaveBeenCalled()
  })

  it('renders the product data page', async () => {
    act(() => root.render(<App><LovastatinPage /></App>))
    await act(async () => { await new Promise((r) => setTimeout(r, 60)) })
    expect(actions.getBatches).toHaveBeenCalled()
    expect(container.textContent || '').toContain('洛伐他汀')
  })
})
