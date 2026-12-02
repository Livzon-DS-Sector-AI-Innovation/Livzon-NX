/* @vitest-environment happy-dom */
/** 物料价格计划查询合并页：页签切换渲染价格查询与计划库存核对两个子页，支持 ?tab=plan 深链。 */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { App } from 'antd'
import { MaterialPricePlanClient } from './MaterialPricePlanClient'

const mocks = vi.hoisted(() => ({
  MaterialPriceClient: vi.fn(),
  HardwarePlanCheckClient: vi.fn(),
}))

vi.mock('./MaterialPriceClient', () => ({
  MaterialPriceClient: mocks.MaterialPriceClient,
}))
vi.mock('./HardwarePlanCheckClient', () => ({
  HardwarePlanCheckClient: mocks.HardwarePlanCheckClient,
}))

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

function mockMatchMedia() {
  window.matchMedia =
    window.matchMedia ??
    ((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    }))
}

let container: HTMLDivElement
let root: Root

beforeAll(() => {
  mockMatchMedia()
  if (!('ResizeObserver' in globalThis)) {
    Object.defineProperty(globalThis, 'ResizeObserver', {
      value: ResizeObserverStub,
      configurable: true,
      writable: true,
    })
  }
})

beforeEach(() => {
  mocks.MaterialPriceClient.mockReset().mockReturnValue(
    <div>price-query-pane</div>,
  )
  mocks.HardwarePlanCheckClient.mockReset().mockReturnValue(
    <div>plan-check-pane</div>,
  )
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})

afterEach(() => {
  act(() => {
    root.unmount()
  })
  container.remove()
})

function render(props?: { initialTab?: string }) {
  act(() => {
    root.render(
      <App>{<MaterialPricePlanClient {...(props ?? {})} />}</App>,
    )
  })
}

async function flush(times = 3) {
  for (let index = 0; index < times; index += 1) {
    await act(async () => {
      await Promise.resolve()
    })
  }
}

describe('MaterialPricePlanClient', () => {
  it('renders the price query pane by default', async () => {
    render()
    await flush()

    expect(container.textContent).toContain('价格查询')
    expect(container.textContent).toContain('计划库存核对')
    expect(container.textContent).toContain('price-query-pane')
    expect(container.textContent).not.toContain('plan-check-pane')
    expect(mocks.MaterialPriceClient).toHaveBeenCalledTimes(1)
    expect(mocks.HardwarePlanCheckClient).not.toHaveBeenCalled()
  })

  it('switches to the plan check pane through the tab', async () => {
    render()
    await flush()

    const tab = Array.from(container.querySelectorAll('.ant-tabs-tab')).find(
      (item) => item.textContent?.includes('计划库存核对'),
    )
    expect(tab).not.toBeNull()
    act(() => {
      tab?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await flush()

    expect(container.textContent).toContain('plan-check-pane')
    expect(mocks.HardwarePlanCheckClient).toHaveBeenCalledTimes(1)
  })

  it('opens the plan check pane directly through the initialTab prop', async () => {
    render({ initialTab: 'plan' })
    await flush()

    expect(mocks.HardwarePlanCheckClient).toHaveBeenCalled()
    // antd Tabs 保留已挂载的隐藏页签，价格查询组件会随重渲染再次执行
    expect(container.textContent).toContain('plan-check-pane')
  })
})
