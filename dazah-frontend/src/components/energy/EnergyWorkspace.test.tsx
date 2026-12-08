/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, expect, it, vi } from 'vitest'
import { App, ConfigProvider, theme } from 'antd'
import EnergyOverviewPage from '@/app/(dashboard)/energy/page'
import EnergyReportsPage from '@/app/(dashboard)/energy/reports/page'
import EnergySettingsPage from '@/app/(dashboard)/energy/settings/page'
const access = vi.hoisted(() => ({ query: true, entry: true, period: 'month=7', dashboardMounts: 0 }))
vi.mock('./EnergyQueryProvider', () => ({ EnergyQueryProvider: ({ children }: { children: React.ReactNode }) => children }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (state: { hasPagePermission: (key: string) => boolean }) => boolean) => selector({ hasPagePermission: key => key === 'energy:reports' ? access.query : access.entry }) }))
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(access.period) }))
vi.mock('./EnergyDashboard', async () => {
  const { useEffect } = await import('react')
  return { EnergyDashboard: () => {
    useEffect(() => { access.dashboardMounts += 1 }, [])
    return <><h3>能源仪表盘</h3><p>能源仪表盘内容</p></>
  } }
})
vi.mock('./EnergySettingsClient', () => ({ EnergySettingsClient: ({ options }: { options?: { is_manager: boolean } }) => <p>配置管理：{String(options?.is_manager)}</p> }))
vi.mock('./EnergyReportsClient', () => ({ EnergyReportsClient: () => <><h3>能源报表</h3><p>报表内容</p></> }))
vi.mock('@/lib/api/energy-ledger', () => ({ ledgerRequest: vi.fn(async () => ({ is_manager: true, people: [] })) }))
import { ledgerRequest } from '@/lib/api/energy-ledger'
let root: Root | undefined
let client: QueryClient | undefined
afterEach(async () => { await act(async () => root?.unmount()); root = undefined; client?.clear(); document.body.replaceChildren(); vi.clearAllMocks(); access.query = true; access.entry = true; access.period = 'month=7'; access.dashboardMounts = 0 })
async function mount(node: React.ReactNode) {
  const host = document.createElement('div'); document.body.append(host); root = createRoot(host)
  await act(async () => root?.render(node))
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)) })
}
it.each([
  { Page: EnergyOverviewPage, title: '能源仪表盘', content: '能源仪表盘内容' },
  { Page: EnergyReportsPage, title: '能源报表', content: '报表内容' },
  { Page: EnergySettingsPage, title: '配置管理', content: '配置管理：true' },
])('renders $title with its options and route content', async ({ Page, title, content }) => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  await mount(<QueryClientProvider client={client}><Page /></QueryClientProvider>)
  expect(document.querySelector('h3')?.textContent).toBe(title)
  expect(document.body.textContent).toContain(content)
  expect(ledgerRequest).toHaveBeenCalledWith('/ledger-options')
})

it('keeps the overview usable when the options request fails and retries on demand', async () => {
  vi.mocked(ledgerRequest).mockRejectedValueOnce(new Error('选项加载失败'))
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  await mount(<QueryClientProvider client={client}><EnergyOverviewPage /></QueryClientProvider>)
  expect(document.body.textContent).toContain('选项加载失败')
  expect(document.body.textContent).toContain('能源仪表盘内容')
  const retry = [...document.querySelectorAll('button')].find(button => button.textContent?.replace(/\s/g, '') === '重试')
  expect(retry).toBeDefined()
  await act(async () => {
    retry?.click()
    await vi.waitFor(() => expect(client?.getQueryState(['energy-ledger', 'options'])?.status).toBe('success'))
  })
  expect(document.body.textContent).not.toContain('选项加载失败')
  expect(ledgerRequest).toHaveBeenCalledTimes(2)
})

it.each([false, true])('removes the original-entry page and ledger tabs (dark=%s)', async dark => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  await mount(<QueryClientProvider client={client}><ConfigProvider theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm }}><App><EnergyReportsPage /></App></ConfigProvider></QueryClientProvider>)
  expect(document.querySelector('h3')?.textContent).toBe('能源报表')
  expect(document.querySelector('nav[aria-label="能源报表操作"]')).toBeNull()
  expect(document.body.textContent).not.toContain('原始数据填写')
})
it('keeps the dashboard mounted when its year or month changes', async () => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const provider = client
  const content = () => <QueryClientProvider client={provider}><EnergyOverviewPage /></QueryClientProvider>
  await mount(content())
  expect(access.dashboardMounts).toBe(1)
  access.period = 'year=2025&month=9'
  await act(async () => root?.render(content()))
  expect(access.dashboardMounts).toBe(1)
  expect(document.querySelectorAll('h3')).toHaveLength(1)
})
