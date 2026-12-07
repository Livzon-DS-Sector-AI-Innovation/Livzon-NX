import { renderToStaticMarkup } from 'react-dom/server'
import type { ReactNode } from 'react'
import { expect, it, vi } from 'vitest'
import QualityHomePage from './page'
import DeviationLedgerPage from './deviations/ledger/page'

vi.mock('@/components/quality', () => {
  throw new Error('These routes should load only their own quality components')
})
vi.mock('@/components/quality/QualityLanding', () => ({ QualityLanding: () => <h1>质量管理</h1> }))
vi.mock('@/components/quality/DeviationPage', () => ({ DeviationPage: () => <h1>偏差台账</h1> }))
vi.mock('@/components/quality/QualityQueryProvider', () => ({
  QualityQueryProvider: ({ children }: { children: ReactNode }) => <section>{children}</section>,
}))

it('renders the quality home and wraps the ledger in its query provider', () => {
  expect(renderToStaticMarkup(<QualityHomePage />)).toBe('<h1>质量管理</h1>')
  expect(renderToStaticMarkup(<DeviationLedgerPage />)).toBe('<section><h1>偏差台账</h1></section>')
})
