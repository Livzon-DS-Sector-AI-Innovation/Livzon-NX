/* @vitest-environment happy-dom */
/**
 * 采购设置页 Tab 容器：两个区块用标签页切换，权限上下文透传。
 */
/* eslint-disable @typescript-eslint/no-explicit-any */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { App } from 'antd'
import { ProcurementSettingsTabs } from './ProcurementSettingsTabs'

const mocks = vi.hoisted(() => ({
  sourceClient: vi.fn((props: Record<string, unknown>) => (
    <div data-testid="source">{props.initialLoadFailed ? 'failed' : 'source-ok'}</div>
  )),
  priceImport: vi.fn(() => <div data-testid="price-import">price-import</div>),
  ledgerSettings: vi.fn((props: Record<string, unknown>) => (
    <div data-testid="ledger-settings">
      {props.initialLedgerLoadFailed ? 'ledger-failed' : 'ledger-ok'}
    </div>
  )),
}))

vi.mock('./ProcurementMaterialSourceSettingsClient', () => ({
  ProcurementMaterialSourceSettingsClient: (props: Record<string, unknown>) =>
    mocks.sourceClient(props),
}))
vi.mock('./ProcurementPriceImportSettings', () => ({
  ProcurementPriceImportSettings: () => mocks.priceImport(),
}))
vi.mock('./ProcurementSupplierImportSettings', () => ({
  ProcurementSupplierImportSettings: () => <div>supplier-import</div>,
}))
vi.mock('./ProcurementContractTemplateSettings', () => ({
  ProcurementContractTemplateSettings: () => <div>contract-template</div>,
}))
vi.mock('./ProcurementContractLedgerSettings', () => ({
  ProcurementContractLedgerSettings: (props: Record<string, unknown>) =>
    mocks.ledgerSettings(props),
}))

let container: HTMLDivElement
let root: Root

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

function mockResizeObserver() {
  if (!('ResizeObserver' in globalThis)) {
    ;(globalThis as any).ResizeObserver = class {
      observe() {}
      unobserve() {}
      disconnect() {}
    }
  }
}

function render() {
  act(() => {
    root.render(
      <App>
        <ProcurementSettingsTabs
          initialConfig={null}
          initialLoadFailed={false}
          initialLedgerConfig={null}
          initialLedgerLoadFailed={false}
        />
      </App>,
    )
  })
}

beforeAll(() => {
  mockMatchMedia()
  mockResizeObserver()
})

beforeEach(() => {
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

describe('ProcurementSettingsTabs', () => {
  it('limits delegated users to supplier imports and contract templates', () => {
    act(() => root.render(<App><ProcurementSettingsTabs importsOnly /></App>))
    const tabs = Array.from(container.querySelectorAll<HTMLElement>('[role="tab"]'))
    expect(tabs.map((tab) => tab.textContent)).toEqual(['供应商资料', '合同模板'])
    expect(container.textContent).toContain('supplier-import')
    act(() => tabs[1].click())
    expect(container.textContent).toContain('contract-template')
    expect(container.querySelector('[data-testid="source"]')).toBeNull()
    expect(container.querySelector('[data-testid="ledger-settings"]')).toBeNull()
    expect(container.querySelector('[data-testid="price-import"]')).toBeNull()
  })

  it('renders the source tab by default with its props', () => {
    render()
    expect(mocks.sourceClient).toHaveBeenCalledWith({
      initialConfig: null,
      initialLoadFailed: false,
    })
    const text = container.textContent ?? ''
    expect(text).toContain('物料数据源')
    expect(text).toContain('历史价格导入')
    expect(text).toContain('合同台账')
    expect(text).toContain('source-ok')
    // 第二个标签未激活时不渲染其内容
    expect(container.querySelector('[data-testid="price-import"]')).toBeNull()
  })

  it('switches to the price import tab on click', async () => {
    render()
    const labels = Array.from(
      container.querySelectorAll('.ant-tabs-tab'),
    )
    const importLabel = labels.find((item) =>
      item.textContent?.includes('历史价格导入'),
    )
    expect(importLabel).not.toBeUndefined()
    await act(async () => {
      importLabel!.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1 }))
      await Promise.resolve()
    })
    expect(container.querySelector('[data-testid="price-import"]')).not.toBeNull()
  })

  it('switches to the contract ledger tab on click', async () => {
    render()
    const labels = Array.from(container.querySelectorAll('.ant-tabs-tab'))
    const ledgerLabel = labels.find((item) => item.textContent?.includes('合同台账'))
    expect(ledgerLabel).not.toBeUndefined()
    await act(async () => {
      ledgerLabel!.dispatchEvent(new MouseEvent('click', { bubbles: true, detail: 1 }))
      await Promise.resolve()
    })
    expect(container.querySelector('[data-testid="ledger-settings"]')).not.toBeNull()
    expect(mocks.ledgerSettings).toHaveBeenCalledWith({
      initialConfig: null,
      initialLoadFailed: false,
    })
  })
})
