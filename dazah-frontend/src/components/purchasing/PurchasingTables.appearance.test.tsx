/* @vitest-environment happy-dom */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from 'antd'
import { expect, it, vi } from 'vitest'
import { ContractLedgerClient } from './ContractLedgerClient'
import { SupplierManagementClient } from './SupplierManagementClient'

vi.mock('@/actions/purchasing', () => ({}))
vi.mock('@/lib/api/purchasing', () => ({}))
vi.mock('next/navigation', () => ({
  usePathname: () => '/purchasing/supplier',
  useRouter: () => ({ replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}))

it('updates both purchasing table headers and empty rows when switching themes', async () => {
  const stylesheet = document.createElement('style')
  stylesheet.textContent = readFileSync(resolve('src/app/globals.css'), 'utf8').replace(/^@import.*$/gm, '')
  document.head.append(stylesheet)
  const host = document.createElement('div')
  document.body.append(host)
  const root = createRoot(host)
  const html = document.documentElement
  const previous = html.dataset.theme
  try {
    await act(async () => root.render(
      <App>
        <SupplierManagementClient initialRecords={[]} initialTotal={0} initialColumns={[]} />
        <ContractLedgerClient initialResponse={null} />
      </App>,
    ))
    for (const mode of ['light', 'dark', 'light']) {
      html.dataset.theme = mode
      const palette = getComputedStyle(html)
      for (const selector of ['.supplier-sheet-table', '.contract-ledger-table']) {
        const header = host.querySelector(selector + ' thead th')
        const empty = host.querySelector(selector + ' .ant-table-placeholder > td')
        if (!header || !empty) throw new Error(`Missing table cells in ${selector}`)
        expect(getComputedStyle(header).backgroundColor).toBe(palette.getPropertyValue('--color-surface-soft'))
        expect(getComputedStyle(header).color).toBe(palette.getPropertyValue('--color-charcoal'))
        expect(getComputedStyle(empty).backgroundColor).toBe(palette.getPropertyValue('--color-canvas'))
      }
    }
  } finally {
    await act(async () => root.unmount())
    host.remove()
    stylesheet.remove()
    if (previous === undefined) delete html.dataset.theme
    else html.dataset.theme = previous
  }
})
