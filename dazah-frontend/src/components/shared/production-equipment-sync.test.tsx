/* @vitest-environment happy-dom */

import { App, ConfigProvider, theme } from 'antd'
import { updateSource } from '@/actions/feishu-sync'
import SyncSettingsButton from '@/components/production/SyncSettingsButton'
import { syncAccess } from '@/lib/feishu-sync-dashboard'
import SourceSchedule from './SourceSchedule'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { authorizedPages, businessLink, latestRecord, matchingSources, readSources, type Source } from '@/lib/feishu-sync-dashboard'
import { useAuthStore } from '@/stores/auth'
import ProductionSyncPage from '@/app/(dashboard)/production/feishu-sync/page'
import FeishuSyncDashboard from './FeishuSyncDashboard'

vi.mock('@/actions/feishu-sync', () => ({ updateSource: vi.fn() }))
vi.mock('@/actions/production-yield-cards', () => ({ getYieldRecords: vi.fn(), runYieldCommand: vi.fn() }))

const sample: Source = { automatic: true, event_only: false, name: '多拉菌素', category: '排产计划', code: 'DR', page: 'production:plan:scheduling',
  state: 'archived', cadence: '每 10 分钟', records: [{ label: '排产快照', at: null, result: 'archived', rows: 5 }] }
const admin = { id: 'admin', role: 'admin', name: 'test' }
afterEach(() => {
  vi.unstubAllGlobals()
  useAuthStore.getState().clearUser()
})

it('separates modules, sorts failures first and filters by business, name or code', () => {
  expect(authorizedPages('production', admin)).toHaveLength(9)
  expect(authorizedPages('equipment', admin)).toHaveLength(2)
  expect(authorizedPages('production', { ...admin, role: 'user' })).toEqual([])
  const failed: Source = { ...sample, category: '其他', state: 'failed',
    records: [...sample.records!, { label: '故障', result: 'failed', at: null }] }
  expect(matchingSources([sample, failed], undefined, ' dr ')).toEqual([failed, sample])
  expect(matchingSources([sample, failed], '排产计划', '菌素')).toEqual([sample])
  expect(matchingSources([sample], undefined, 'FA')).toEqual([])
  expect(latestRecord(failed)?.label).toBe('故障')
})

it.each([
  ['equipment:inspection', '101-1', '/equipment?module=inspection&workshop=101-1'],
  ['equipment:maintenance', '203', '/equipment?module=maintenance&workshop=203'],
  ['production:plan:sales-plan', 'sales', '/production/plan?tab=sales'],
  ['production:plan:scheduling', 'FA', '/production/scheduling?product=FA'],
  ['production:plan:scheduling', 'MC', '/production/scheduling?product=MC'],
  ['production:overview', 'FL', '/production?product=FL'],
  ['production:overview', 'LV', '/production/batches/data/lovastatin'],
  ['production:overview', 'MV', '/production/batches/data/mevastatin'],
  ['production:batches:workshop-103:ws103-phenylalanine', 'FA', '/production/batches/workshop/103/phenylalanine'],
  ['production:batches:workshop-201-2', 'MC', '/production/batches/workshop/201-2'],
  ['production:batches:workshop-101-1', 'LN', '/production/batches/workshop/101-1?product=lincomycin'],
  ['production:batches:workshop-101-1', 'DR', '/production/batches/workshop/101-1?product=doramectin'],
  ['production:shift-log:shift-log-quality', 'ipc', '/production/shift-log/quality'],
])('opens the correct business page for %s %s', (page, code, path) => {
  expect(businessLink({ ...sample, page, code })).toBe(path)
})

it('sends explicit page context and rejects unusable results', async () => {
  const fetcher = vi.fn().mockResolvedValueOnce(Response.json({ code: 200, data: [sample] }))
    .mockResolvedValueOnce(Response.json({ code: 200, data: null }))
  vi.stubGlobal('fetch', fetcher)
  const signal = new AbortController().signal
  expect(await readSources(sample.page, signal)).toEqual([sample])
  expect(fetcher).toHaveBeenCalledWith('/api/v1/production/feishu/sync-overview',
    expect.objectContaining({ headers: { 'X-Dazah-Page-Key': sample.page } }))
  await expect(readSources(sample.page, signal)).rejects.toThrow()
})

it('shows yield management only on the production dashboard with scheduling authorization', async () => {
  vi.stubGlobal('fetch', async () => Response.json({ code: 200, data: [] }))
  useAuthStore.getState().setUser(admin)
  const container = document.createElement('div')
  const root = createRoot(container)
  try {
    await act(async () => { root.render(<App><ProductionSyncPage /></App>) })
    expect(container.textContent).toContain('产量填报管理')
    await act(async () => {
      useAuthStore.getState().setUser({ ...admin, role: 'user', page_permissions: [] })
    })
    expect(container.textContent).not.toContain('产量填报管理')
    await act(async () => {
      useAuthStore.getState().setUser(admin)
      root.render(<App><FeishuSyncDashboard domain="equipment" /></App>)
    })
    expect(container.textContent).not.toContain('产量填报管理')
  } finally {
    await act(async () => root.unmount())
  }
})

it('keeps inspection visible if maintenance fails and refreshes without triggering sync', async () => {
  const fetcher = vi.fn(async (url: string) => url.includes('/repair/')
    ? new Response(null, { status: 503 })
    : Response.json({ code: 200, data: [{ ...sample, code: '103', name: '103车间', category: '巡检', state: 'configured', records: [] }] }))
  vi.stubGlobal('fetch', fetcher)
  useAuthStore.getState().setUser(admin)
  const container = document.createElement('div')
  const root = createRoot(container)
  try {
    await act(async () => { root.render(<FeishuSyncDashboard domain="equipment" />) })
    await vi.waitFor(() => expect(container.textContent).toContain('103车间'))
    expect(container.textContent).toContain('设备检修的状态加载失败')
    expect(container.textContent).toContain('暂无同步记录')
    expect(container.querySelector('a')?.getAttribute('href')).toBe('/equipment?module=inspection&workshop=103')
    act(() => Array.from(container.querySelectorAll('button')).find(button => button.textContent?.includes('刷新状态'))!.click())
    await vi.waitFor(() => expect(fetcher).toHaveBeenCalledTimes(4))
    expect(fetcher.mock.calls.every(([url]) => url.startsWith('/api/v1/equipment/') && url.endsWith('/sync-overview'))).toBe(true)
  } finally {
    act(() => root.unmount())
  }
})

it('combines the status tab with a workshop search and opens the matching record', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => Response.json({ code: 200, data: url.includes('/repair/') ? [
    { ...sample, code: '101-1', name: '101一车间', category: '检修', state: 'failed', issue: '找不到数据表，请核对链接',
      records: [{ label: '检修记录', result: 'failed', at: null, issue: '找不到数据表，请核对链接' }] },
  ] : [{ ...sample, code: '101-1', name: '101一车间', category: '巡检', state: 'missing', records: [] }] })))
  useAuthStore.getState().setUser(admin)
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  try {
    await act(async () => { root.render(<FeishuSyncDashboard domain="equipment" />) })
    await vi.waitFor(() => expect(container.textContent).toContain('同步失败 (1)'))
    act(() => Array.from(container.querySelectorAll<HTMLElement>('[role="tab"]')).find(tab => tab.textContent?.includes('同步失败'))!.click())
    const input = container.querySelector<HTMLInputElement>('[placeholder="车间名称或编号"]')!
    act(() => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, '101-1')
      input.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(container.querySelectorAll('tbody a')).toHaveLength(1)
    expect(container.querySelector('tbody a')?.getAttribute('href')).toContain('module=maintenance')
    act(() => Array.from(container.querySelectorAll<HTMLButtonElement>('tbody button')).find(button => button.textContent?.includes('查看记录'))!.click())
    await vi.waitFor(() => expect(document.body.textContent).toContain('最近一次同步'))
    expect(document.body.textContent).toContain('找不到数据表，请核对链接')
  } finally {
    act(() => root.unmount())
    container.remove()
  }
})

it('keeps query-only scheduling manual while protecting frequency and disabled connections', () => {
  const viewer = { ...admin, role: 'user', page_permissions: [
    { page_key: sample.page, permissions: ['access', 'query'] },
  ] } as Parameters<typeof syncAccess>[0]
  expect(syncAccess(viewer, sample)).toMatchObject({ edit: false, run: true })
  expect(syncAccess(admin, { ...sample, state: 'disabled' })).toMatchObject({ edit: false, run: false })
  expect(syncAccess(admin, { ...sample, page: 'production:overview', code: 'MV', records: [] }).edit).toBe(false)
  expect(syncAccess(admin, { ...sample, code: 'ipc', event_only: true }).run).toBe(false)
})

it.each([['浅色', theme.defaultAlgorithm], ['深色', theme.darkAlgorithm]] as const)(
  '%s下排产表单有未保存输入时，两个入口仍可互改同一产品的同步方式',
  async (_, algorithm) => {
    const page = 'production:plan:scheduling'
    const fa = { ...sample, code: 'FA', name: 'L-苯丙氨酸', minutes: 10 }
    const config = { id: 'saved-fa', product_name: fa.name, sync_target: 'schedule_excel',
      app_id: 'fixture-app', app_secret_configured: true, bitable_app_token: 'workbook', table_id: 'sheet' }
    useAuthStore.getState().setUser({ ...admin, role: 'user', page_permissions: [{
      page_key: page, module_code: 'production', source: 'user', data_scope: { scope_type: 'all' },
      permissions: ['access', 'query', 'operate'], sensitive_actions: ['sync_config'],
    }] })
    const fetcher = vi.fn(async (url: string) => Response.json({
      code: 200, data: url.endsWith('/feishu-configs') ? [config] : [sample, fa],
    }))
    vi.stubGlobal('fetch', fetcher)
    const save = vi.mocked(updateSource).mockReset().mockImplementation(async (_, code, change) => {
      if (code === 'FA' && change !== 'run' && change.enabled != null) fa.automatic = change.enabled
      return { ok: true, message: '设置已保存' }
    })
    const container = document.createElement('div')
    document.body.append(container)
    const root = createRoot(container)
    const toggle = (name: string) => document.querySelector<HTMLButtonElement>(`button[aria-label="${name}自动同步"]`)
    const dialog = () => toggle(fa.name)
    const dashboard = () => toggle(fa.name + fa.category)
    try {
      await act(async () => {
        root.render(<ConfigProvider theme={{ algorithm }}><App>
          <SyncSettingsButton productName={fa.name} syncTarget="schedule_excel" pageKey={page} />
          <FeishuSyncDashboard domain="production" />
        </App></ConfigProvider>)
      })
      await vi.waitFor(() => expect(dashboard()?.getAttribute('aria-checked')).toBe('true'))
      await act(async () => { container.querySelector<HTMLButtonElement>('button[title="同步设置"]')?.click() })
      await vi.waitFor(() => expect(dialog()?.disabled).toBe(false))
      const draft = document.querySelector<HTMLInputElement>('.ant-modal input#app_secret')
      if (!draft) throw new Error('未找到排产应用密钥输入框')
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(draft, 'fixture-draft')
        draft.dispatchEvent(new Event('input', { bubbles: true }))
      })
      expect(dialog()?.disabled).toBe(false)
      expect(document.querySelector('.ant-modal .ant-select-disabled')).toBeNull()
      await act(async () => { dialog()?.click() })
      expect(save).toHaveBeenCalledWith(page, 'FA', { enabled: false })
      await vi.waitFor(() => expect(dashboard()?.getAttribute('aria-checked')).toBe('false'))
      expect(toggle(sample.name + sample.category)?.getAttribute('aria-checked')).toBe('true')
      await act(async () => { dashboard()?.click() })
      await vi.waitFor(() => expect(dialog()?.getAttribute('aria-checked')).toBe('true'))
      expect(save).toHaveBeenLastCalledWith(page, 'FA', { enabled: true })
      save.mockResolvedValueOnce({ ok: false, message: '设置未保存' })
      await act(async () => { dialog()?.click() })
      expect(document.body.textContent).toContain('设置未保存')
      expect(dialog()?.getAttribute('aria-checked')).toBe('true')
      expect(dashboard()?.getAttribute('aria-checked')).toBe('true')
      expect(draft.value).toBe('fixture-draft')
      expect(save).toHaveBeenCalledTimes(3)
      expect(fetcher.mock.calls.every(([url]) => url.endsWith('/feishu-configs') || url.endsWith('/sync-overview'))).toBe(true)
    } finally {
      await act(async () => root.unmount())
      container.remove()
      save.mockReset()
    }
  },
)

it('changes the selected workshop only and rereads the saved policy in both views', async () => {
  const first = { ...sample, page: 'equipment:inspection', category: '巡检', code: '103', name: '103车间', minutes: 10 }
  const other = { ...first, code: '203', name: '203车间' }
  vi.stubGlobal('fetch', vi.fn(async (url: string) => Response.json({
    code: 200, data: url.includes('/repair/') ? [] : [first, other],
  })))
  const save = vi.mocked(updateSource).mockImplementation(async (_page, _code, change) => {
    if (change !== 'run' && change.enabled != null) first.automatic = change.enabled
    return { ok: true, message: '保存成功' }
  })
  useAuthStore.getState().setUser(admin)
  const container = document.createElement('div')
  document.body.appendChild(container)
  const root = createRoot(container)
  const toggle = (name: string) => container.querySelector<HTMLButtonElement>(`[aria-label="${name}自动同步"]`)
  try {
    await act(async () => { root.render(<App><SourceSchedule page={first.page} code="103" /><FeishuSyncDashboard domain="equipment" /></App>) })
    await vi.waitFor(() => expect(toggle('103车间巡检')?.getAttribute('aria-checked')).toBe('true'))
    await act(async () => { toggle('103车间')!.click() })
    expect(save).toHaveBeenCalledWith(first.page, '103', { enabled: false })
    await vi.waitFor(() => expect(toggle('103车间巡检')?.getAttribute('aria-checked')).toBe('false'))
    expect(toggle('203车间巡检')?.getAttribute('aria-checked')).toBe('true')
    await act(async () => { toggle('103车间巡检')!.click() })
    await vi.waitFor(() => expect(toggle('103车间')?.getAttribute('aria-checked')).toBe('true'))
    expect(save).toHaveBeenCalledTimes(2)
    act(() => container.querySelector<HTMLInputElement>('tr[data-row-key="equipment:inspection/103"] input[type=checkbox]')!.click())
    const choice = Array.from(container.querySelectorAll('button')).find(b => b.textContent?.includes('批量关闭'))!
    await act(async () => { choice.click() })
    await vi.waitFor(() => expect(document.querySelector('.ant-modal')?.textContent).toContain('103车间'))
    expect(document.querySelector('.ant-modal')?.textContent).not.toContain('203车间')
    expect(save).toHaveBeenCalledTimes(2)
    await act(async () => { document.querySelector<HTMLButtonElement>('.ant-modal .ant-btn-primary')!.click() })
    expect(save).toHaveBeenCalledTimes(3)
    expect(save).toHaveBeenLastCalledWith(first.page, '103', { enabled: false })
  } finally {
    act(() => root.unmount())
    container.remove()
  }
})
