/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Bot, EntryCardSettings } from '@/lib/api/energy-ledger'

const access = vi.hoisted(() => ({ query: true, configure: true }))
vi.mock('@/stores/auth', () => ({
  useAuthStore: (select: (state: { hasPagePermission: (key: string, level: string, action?: string) => boolean }) => boolean) =>
    select({ hasPagePermission: (key, level, action) => key === 'energy:settings' &&
      (level === 'query' ? access.query : level === 'operate' && action === 'sync_config' && access.configure) }),
}))

vi.mock('@/actions/energy-ledger', () => ({
  saveLedgerBot: vi.fn(), retryLedgerNotification: vi.fn(),
  saveEnergyEntryCardSettings: vi.fn(), sendEnergyEntryCard: vi.fn(),
  retryEnergyEntryCardReceipt: vi.fn(),
}))
vi.mock('@/lib/api/energy-ledger', async original => ({
  ...await original<typeof import('@/lib/api/energy-ledger')>(), ledgerRequest: vi.fn(),
}))
import * as actions from '@/actions/energy-ledger'
import { ledgerRequest } from '@/lib/api/energy-ledger'
import { EnergySettingsClient } from './EnergySettingsClient'

const bot: Bot = { version: 6, secret_configured: true, definition: { app_id: 'test-app', base_url: 'https://example.test', enabled: false } }
const cards: EntryCardSettings = {
  version: 3,
  schedules: [
    { dataset: '电量', recipient_id: 'owner-1', send_time: '07:40', previous_day: true },
    { dataset: '蒸汽码', recipient_id: 'owner-2', previous_day: false },
  ],
  people: [
    { id: 'owner-1', name: '电量填报员', department: '动力车间' },
    { id: 'owner-2', name: '蒸汽填报员', department: '锅炉房' },
  ],
}
const failedNotification = { id: 'notice-1', attempts: 2, status: 'failed', error: '发送超时', is_entry_card: false, message_id: null, next_attempt_at: null }
const firstNotificationPage = '/notification-runs?page=1&page_size=10'
let root: Root | undefined
let client: QueryClient
const tick = () => new Promise(resolve => setTimeout(resolve, 30))
beforeEach(() => {
  vi.clearAllMocks()
  access.query = true
  access.configure = true
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    const data: Record<string, unknown> = {
      '/input-fields': [], '/workbook-formulas': [], '/bot-config': bot, '/entry-card-settings': cards,
      [firstNotificationPage]: [failedNotification],
    }
    return data[path]
  })
})
afterEach(async () => { await act(async () => root?.unmount()); client?.clear(); root = undefined; document.body.replaceChildren() })
async function render(manager = true, dark = false) {
  access.configure = manager
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.createElement('div'); document.body.append(host); root = createRoot(host)
  await act(async () => {
    root?.render(<QueryClientProvider client={client}><ConfigProvider locale={zhCN} theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm, token: { motion: false } }}><App>
      <EnergySettingsClient options={{ is_manager: manager, people: [{ id: 'owner-1', name: '填报员', department: '101车间' }] }} />
    </App></ConfigProvider></QueryClientProvider>)
  })
  await act(async () => {
    if (vi.isFakeTimers()) await vi.advanceTimersByTimeAsync(30)
    else await tick()
  })
}
async function click(label: string, scope: ParentNode = document) {
  const button = [...scope.querySelectorAll<HTMLButtonElement>('button')].find(node => node.textContent?.replace(/\s/g, '') === label)
  expect(button, label).toBeDefined()
  await act(async () => { button!.click() })
  await act(async () => { await tick() })
}
async function confirmAction(label: string, confirm = '确认保存') {
  await click(label)
  const dialog = document.querySelector('[role=dialog]')
  expect(dialog).not.toBeNull()
  await click(confirm, dialog!)
}
async function openPlan(dataset: string) {
  const configure = document.querySelector<HTMLButtonElement>(`button[aria-label="配置${dataset}填报计划"]`)
  expect(configure).not.toBeNull()
  await act(async () => { configure?.click(); await tick() })
  return document.querySelector('[role=dialog]')!
}
async function chooseRadio(scope: ParentNode, label: string) {
  const input = [...scope.querySelectorAll('label')].find(item => item.textContent === label)?.querySelector('input')
  expect(input, label).toBeDefined()
  await act(async () => { input?.click(); await tick() })
}
async function chooseOption(id: string, label: string) {
  const input = document.getElementById(id)
  expect(input, id).not.toBeNull()
  await act(async () => { input?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })); await tick() })
  const option = [...document.querySelectorAll<HTMLElement>('.ant-select-dropdown:not(.ant-select-dropdown-hidden) .ant-select-item-option')]
    .find(node => node.textContent === label)
  expect(option, label).toBeDefined()
  await act(async () => { option?.click(); await tick() })
}
async function openTab(label: string) {
  const tab = [...document.querySelectorAll<HTMLElement>('[role=tab]')].find(node => node.textContent === label)
  expect(tab, label).toBeDefined()
  await act(async () => { tab?.click() })
  await act(async () => {
    if (vi.isFakeTimers()) await vi.advanceTimersByTimeAsync(30)
    else await tick()
  })
}
function botRegion() {
  return document.querySelector('[aria-labelledby="energy-bot-heading"]')!
}
function button(label: string, scope: ParentNode = document) {
  return [...scope.querySelectorAll<HTMLButtonElement>('button')].find(node => node.textContent?.replace(/\s/g, '') === label)
}
async function waitForNextPage(region: ParentNode) {
  await vi.waitFor(async () => {
    await act(async () => { await tick() })
    expect(button('下一页', region)?.disabled).toBe(false)
  }, { timeout: 2_500 })
}
async function fill(label: string, value: string) {
  const fieldLabel = [...botRegion().querySelectorAll('label')].find(node => node.textContent === label)
  const input = fieldLabel?.control
  expect(input).toBeInstanceOf(HTMLInputElement)
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, value)
    input?.dispatchEvent(new Event('input', { bubbles: true }))
    await tick()
  })
}
it('blocks access-only users and does not fetch configuration', async () => {
  access.query = false
  await render(false)
  expect(document.body.textContent).toContain('需要能源配置管理查看权限')
  expect(ledgerRequest).not.toHaveBeenCalled()
})
it.each([false, true])('shows configuration and message history without write controls to viewers (dark=%s)', async dark => {
  await render(false, dark)
  expect(botRegion().querySelector<HTMLInputElement>('input')?.disabled).toBe(true)
  expect(botRegion().querySelector('input[type=password]')).toBeNull()
  expect(button('保存机器人配置')).toBeUndefined()
  expect(button('保存填报计划')).toBeUndefined()
  expect(button('发送填报卡片')).toBeUndefined()
  await openTab('消息记录')
  expect(document.body.textContent).toContain('发送失败')
  expect(button('重试')).toBeUndefined()
})
it.each([false, true])('shows only Feishu settings and sends no retired requests (dark=%s)', async dark => {
  await render(true, dark)
  expect([...document.querySelectorAll('section h4')].map(node => node.textContent))
    .toEqual(['飞书机器人', '飞书填报计划'])
  expect([...document.querySelectorAll('[role=tab]')].map(node => node.textContent)).toEqual(['飞书配置', '消息记录'])
  expect(document.querySelector('[aria-label="消息记录"]')).toBeNull()
  expect(document.body.textContent).not.toContain('了解访问规则')
  expect(document.body.textContent).not.toContain('Excel 导入')
  expect(document.body.textContent).not.toContain('待确认复核')
  expect(button('重新载入')).toBeUndefined()
  expect(button('重新载入已保存计划')).toBeUndefined()
  expect(vi.mocked(ledgerRequest).mock.calls.map(([path]) => path).sort()).toEqual([
    '/bot-config', '/entry-card-settings',
  ])
  expect(document.querySelector('[role=dialog]')).toBeNull()
})
it('offers an original-card retry on completed rows after their update failed', async () => {
  const request = vi.mocked(ledgerRequest).getMockImplementation()!
  const failed = { ...failedNotification, status: 'completed', receipt_status: 'failed' as const, is_entry_card: true, error: null }
  const pending = { ...failed, receipt_status: 'pending' as const }
  let notification = failed as typeof failed | typeof pending
  vi.mocked(ledgerRequest).mockImplementation(async path => path === firstNotificationPage ? [notification] : request(path))
  vi.mocked(actions.retryEnergyEntryCardReceipt).mockImplementationOnce(async () => {
    notification = pending
    return { ok: true, data: pending }
  })
  await render()
  await openTab('消息记录')
  const row = document.querySelector('tr[data-row-key="notice-1"]')!
  expect(row.textContent).toContain('填报已保存')
  await click('重试更新卡片', row)
  expect(actions.retryEnergyEntryCardReceipt).toHaveBeenCalledWith('notice-1', 'settings')
  expect(actions.retryLedgerNotification).not.toHaveBeenCalled()
  expect(row.textContent).toContain('卡片待更新')
  expect(row.textContent).toContain('填报已保存')
})

it('keeps configured secrets blank and scopes notification retry feedback to the row', async () => {
  vi.mocked(actions.retryLedgerNotification).mockResolvedValue({ ok: false, message: '通知仍不可达' })
  await render()
  expect(botRegion().querySelector<HTMLInputElement>('input[type=password]')?.value).toBe('')
  expect(button('保存机器人配置', botRegion())?.disabled).toBe(true)
  expect(actions.retryLedgerNotification).not.toHaveBeenCalled()
  await openTab('消息记录')
  await confirmAction('重试', '确认重试')
  expect(actions.retryLedgerNotification).toHaveBeenCalledWith('notice-1')
  expect(document.querySelector('tr[data-row-key="notice-1"] [aria-live="polite"]')?.textContent).toBe('通知仍不可达')
  expect(botRegion().querySelector('[role=alert]')).toBeNull()
})
it('refreshes the message row once a retry is queued', async () => {
  const queued = { ...failedNotification, status: 'pending' }
  vi.mocked(actions.retryLedgerNotification).mockResolvedValue({ ok: true, data: queued })
  await render()
  await openTab('消息记录')
  vi.mocked(ledgerRequest).mockResolvedValueOnce([queued])
  await confirmAction('重试', '确认重试')
  const row = document.querySelector('tr[data-row-key="notice-1"]')
  expect(row?.textContent).toContain('待发送')
  expect(row?.querySelector('button')).toBeNull()
  expect(document.body.textContent).toContain('消息已加入重试队列')
})
it.each([false, true])('shows separate send and save states and Shanghai times (dark=%s)', async dark => {
  const card = {
    ...failedNotification, error: null, is_entry_card: true, dataset: '电量', reading_date: '2026-12-03',
    sent_at: '2026-12-03T16:05:59Z',
  }
  const request = vi.mocked(ledgerRequest).getMockImplementation()!
  vi.mocked(ledgerRequest).mockImplementation(async path => path === firstNotificationPage ? [
    { ...card, id: 'saved', status: 'completed', saved_at: '2026-12-04T01:23:48Z' },
    { ...card, id: 'unsaved', status: 'sent' },
    { ...card, id: 'save-failed', status: 'submission_failed', error: '写入失败' },
    { ...card, id: 'historical', status: 'completed', sent_at: undefined },
    failedNotification,
  ] : request(path))

  await render(true, dark)
  await openTab('消息记录')
  const headers = [...document.querySelectorAll('[aria-label="消息记录"] th')]
    .map(cell => cell.textContent).filter(Boolean)
  expect(headers).toEqual(['消息', '收件人', '填报日期', '发送卡片', '发送时间', '填写保存', '保存时间', '尝试次数', '处理结果', '操作'])
  const stages = (id: string) => [...document.querySelectorAll(`tr[data-row-key="${id}"] td`)]
    .slice(2, 7).map(cell => cell.textContent)
  expect(stages('saved')).toEqual(['2026-12-03', '已发送', '2026-12-04 00:05', '填报已保存', '2026-12-04 09:23'])
  expect(stages('unsaved')).toEqual(['2026-12-03', '已发送', '2026-12-04 00:05', '未保存', '—'])
  expect(stages('save-failed')).toEqual(['2026-12-03', '已发送', '2026-12-04 00:05', '填报写入失败', '—'])
  expect(stages('historical')).toEqual(['2026-12-03', '已发送', '—', '填报已保存', '—'])
  expect(stages('notice-1')).toEqual(['—', '发送失败', '—', '—', '—'])
})
it('refreshes pending saves after two seconds and returns to idle polling after completion', async () => {
  const queued = { ...failedNotification, status: 'received', is_entry_card: true, dataset: '电量' }
  const finished = { ...queued, status: 'completed' }
  const request = vi.mocked(ledgerRequest).getMockImplementation()!
  let notification = queued
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    if (path === firstNotificationPage) return [notification]
    return request(path)
  })
  vi.useFakeTimers()
  try {
    await render()
    await openTab('消息记录')
    const requests = () => vi.mocked(ledgerRequest).mock.calls.filter(([path]) => path === firstNotificationPage).length
    expect(requests()).toBe(1)
    expect(document.body.textContent).toContain('已收件，待写入')
    notification = finished
    await act(async () => { await vi.advanceTimersByTimeAsync(2_005) })
    expect(requests()).toBe(2)
    expect(document.body.textContent).toContain('填报已保存')
    await act(async () => { await vi.advanceTimersByTimeAsync(2_000) })
    expect(requests()).toBe(2)
    await act(async () => { await vi.advanceTimersByTimeAsync(3_000) })
    expect(requests()).toBe(3)
    await openTab('飞书配置')
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000) })
    expect(requests()).toBe(3)
    await openTab('消息记录')
    expect(requests()).toBe(4)
  } finally {
    vi.useRealTimers()
  }
})
it('loads older notification pages and stops at a full final page', async () => {
  const request = vi.mocked(ledgerRequest).getMockImplementation()!
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    const [pathname, search] = path.split('?')
    if (pathname !== '/notification-runs') return request(path)
    const query = new URLSearchParams(search)
    const page = Number(query.get('page') ?? 1)
    const pageSize = Number(query.get('page_size') ?? 30)
    const offset = (page - 1) * pageSize
    return Array.from({ length: Math.min(pageSize, Math.max(40 - offset, 0)) }, (_, index) => ({
      ...failedNotification, id: `notice-${offset + index + 1}`, status: 'sent',
    }))
  })

  await render()
  await openTab('消息记录')
  const region = document.querySelector('[aria-label="消息记录"]')!
  await waitForNextPage(region)
  const visibleRows = () => [...region.querySelectorAll('tr[data-row-key]')].map(row => row.getAttribute('data-row-key'))
  expect(visibleRows()).toHaveLength(10)
  expect(visibleRows()[0]).toBe('notice-1')
  expect(button('上一页', region)?.disabled).toBe(true)

  await click('下一页', region)
  expect(visibleRows()[0]).toBe('notice-11')
  await waitForNextPage(region)
  await click('下一页', region)
  await waitForNextPage(region)
  await click('下一页', region)
  expect(ledgerRequest).toHaveBeenCalledWith('/notification-runs?page=4&page_size=10')
  expect(visibleRows()).toHaveLength(10)
  expect(visibleRows()[0]).toBe('notice-31')
  expect(visibleRows()[9]).toBe('notice-40')
  expect(button('下一页', region)?.disabled).toBe(true)

  await click('上一页', region)
  expect(visibleRows()[0]).toBe('notice-21')
})

it('makes the next page available when matching records arrive during polling', async () => {
  const request = vi.mocked(ledgerRequest).getMockImplementation()!
  let moreRecords = false
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    if (path === firstNotificationPage) return Array.from({ length: 10 }, (_, index) => ({ ...failedNotification, id: `notice-${index + 1}` }))
    if (path === '/notification-runs?page=2&page_size=10') return moreRecords ? [{ ...failedNotification, id: 'notice-11' }] : []
    return request(path)
  })
  vi.useFakeTimers()
  try {
    await render()
    await openTab('消息记录')
    await act(async () => { await vi.advanceTimersByTimeAsync(60) })
    expect(ledgerRequest).toHaveBeenCalledWith('/notification-runs?page=2&page_size=10')
    expect(button('下一页')).toBeUndefined()
    moreRecords = true
    await act(async () => { await vi.advanceTimersByTimeAsync(5_005) })
    expect(button('下一页')?.disabled).toBe(false)
  } finally {
    vi.useRealTimers()
  }
})
it('reloads a failed notification page without returning to the first page', async () => {
  const request = vi.mocked(ledgerRequest).getMockImplementation()!
  let pageAvailable = false
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    if (path === firstNotificationPage) {
      return Array.from({ length: 10 }, (_, index) => ({ ...failedNotification, id: `notice-${index + 1}` }))
    }
    if (path === '/notification-runs?page=2&page_size=10') {
      if (!pageAvailable) throw new Error('记录暂不可用')
      return [{ ...failedNotification, id: 'notice-11' }]
    }
    return request(path)
  })

  await render()
  await openTab('消息记录')
  const region = document.querySelector('[aria-label="消息记录"]')!
  await waitForNextPage(region)
  await click('下一页', region)
  expect(region.querySelector('[data-platform-notice="error"]')?.textContent).toContain('记录暂不可用')
  expect(button('上一页', region)?.disabled).toBe(false)

  pageAvailable = true
  await click('重新加载记录', region)
  expect(region.querySelector('tr[data-row-key="notice-11"]')).not.toBeNull()
  expect(region.querySelector('[role=alert]')).toBeNull()
})

it('applies recipient filtering to the first page and clears an empty filtered result', async () => {
  const request = vi.mocked(ledgerRequest).getMockImplementation()!
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    if (path === firstNotificationPage) return Array.from({ length: 10 }, (_, index) => ({ ...failedNotification, id: `notice-${index + 1}` }))
    if (path === '/notification-runs?page=2&page_size=10') return [{ ...failedNotification, id: 'notice-11' }]
    if (path.includes('recipient=')) return []
    return request(path)
  })
  await render()
  await openTab('消息记录')
  const region = document.querySelector('[aria-label="消息记录"]')!
  await waitForNextPage(region)
  await click('下一页', region)
  expect(region.querySelector('tr[data-row-key="notice-11"]')).not.toBeNull()
  const input = region.querySelector<HTMLInputElement>('#energy-notification-recipient')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, ' 李工 ')
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await vi.waitFor(async () => {
    await act(async () => { await tick() })
    expect(ledgerRequest).toHaveBeenCalledWith(`${firstNotificationPage}&recipient=${encodeURIComponent('李工')}`)
    expect(region.textContent).toContain('没有符合筛选条件的记录')
  }, { timeout: 2_500 })
  await click('清空筛选', region)
  expect(input.value).toBe('')
  expect(region.querySelector('tr[data-row-key="notice-1"]')).not.toBeNull()
})

it('preserves unsaved configuration when switching to history and back', async () => {
  await render()
  await fill('平台 HTTPS 访问地址（选填）', 'https://unsaved.test')
  await openTab('消息记录')
  await openTab('飞书配置')
  expect(botRegion().querySelector<HTMLInputElement>('input[placeholder="https://平台域名"]')?.value).toBe('https://unsaved.test')
  expect(button('保存机器人配置', botRegion())?.disabled).toBe(false)
  expect(document.querySelector('[role=dialog]')).toBeNull()
})
it('updates a clean form when more recent saved settings arrive', async () => {
  await render()
  const latest = { ...bot, version: 7, definition: { ...bot.definition, base_url: 'https://latest.test' } }
  await act(async () => { client.setQueryData(['energy-ledger', 'bot'], latest); await tick() })
  expect(botRegion().querySelector<HTMLInputElement>('input[placeholder="https://平台域名"]')?.value).toBe('https://latest.test')
  expect(button('保存机器人配置', botRegion())?.disabled).toBe(true)
})
it('preserves bot input and its original version on failure, then clears the secret after saving', async () => {
  const latest = { ...bot, version: 7 }
  const updated = { ...bot, version: 8, definition: { ...bot.definition, base_url: 'https://updated.test' } }
  vi.mocked(actions.saveLedgerBot)
    .mockResolvedValueOnce({ ok: false, message: '机器人配置未保存' })
    .mockResolvedValueOnce({ ok: true, data: updated })
  await render()
  await fill('平台 HTTPS 访问地址（选填）', 'https://updated.test')
  await fill('应用密钥', 'new-test-secret')
  await act(async () => { client.setQueryData(['energy-ledger', 'bot'], latest); await tick() })
  await click('保存机器人配置')
  expect(actions.saveLedgerBot).not.toHaveBeenCalled()
  await click('确认保存', document.querySelector('[role=dialog]')!)
  expect(botRegion().textContent).toContain('机器人配置未保存')
  expect(botRegion().querySelector<HTMLInputElement>('input[type=password]')?.value).toBe('new-test-secret')
  expect(actions.saveLedgerBot).toHaveBeenLastCalledWith({
    definition: updated.definition, app_secret: 'new-test-secret', version: 6,
  })
  await confirmAction('保存机器人配置')
  expect(actions.saveLedgerBot).toHaveBeenCalledTimes(2)
  expect(botRegion().querySelector<HTMLInputElement>('input[type=password]')?.value).toBe('')
  expect(button('保存机器人配置', botRegion())?.disabled).toBe(true)
  expect(client.getQueryData(['energy-ledger', 'bot'])).toEqual(updated)
})
it('validates replacement credentials and HTTPS next to their fields', async () => {
  await render()
  await fill('能源应用 App ID', 'different-test-app')
  await fill('平台 HTTPS 访问地址（选填）', 'http://example.test')
  await click('保存机器人配置')
  await act(async () => { await tick() })
  expect(botRegion().textContent).toContain('请输入当前应用的密钥')
  expect(botRegion().textContent).toContain('请输入不含账号、查询参数或片段的 HTTPS 地址')
  expect(actions.saveLedgerBot).not.toHaveBeenCalled()
})
it('warns before leaving with unsaved bot settings', async () => {
  await render()
  await fill('平台 HTTPS 访问地址（选填）', 'https://draft.test')
  expect(button('重新载入', botRegion())).toBeUndefined()
  const unload = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(unload)
  expect(unload.defaultPrevented).toBe(true)
})
it('enables a bot with credentials and no webpage address', async () => {
  const enabled = { ...bot, definition: { ...bot.definition, base_url: '', enabled: true } }
  vi.mocked(actions.saveLedgerBot).mockResolvedValue({ ok: true, data: enabled })
  await render()
  await fill('平台 HTTPS 访问地址（选填）', '')
  const toggle = botRegion().querySelector<HTMLButtonElement>('[role=switch]')
  expect(toggle?.getAttribute('aria-checked')).toBe('false')
  await act(async () => { toggle?.click() })
  await confirmAction('保存机器人配置')
  expect(actions.saveLedgerBot).toHaveBeenCalledWith({
    definition: enabled.definition, app_secret: undefined, version: 6,
  })
  expect(botRegion().querySelector('[role=switch]')?.getAttribute('aria-checked')).toBe('true')
})
it('distinguishes individually sent parts in the notification list', async () => {
  const request = vi.mocked(ledgerRequest).getMockImplementation()!
  vi.mocked(ledgerRequest).mockImplementation(async path => path === firstNotificationPage
    ? [
      { ...failedNotification, is_entry_card: true, dataset: '电量', part_number: 1, part_count: 2 },
      { ...failedNotification, id: 'notice-2', is_entry_card: true, dataset: '电量', part_number: 2, part_count: 2, status: 'sent' },
    ]
    : request(path))
  await render()
  await openTab('消息记录')
  expect(document.querySelector('tr[data-row-key="notice-1"]')?.textContent).toContain('电量填报（1/2）')
  expect(document.querySelector('tr[data-row-key="notice-2"]')?.textContent).toContain('电量填报（2/2）')
  expect(document.querySelector('tr[data-row-key="notice-1"] button')).not.toBeNull()
  expect(document.querySelector('tr[data-row-key="notice-2"] button')).toBeNull()
})
it.each([false, true])('shows six independent plans and retains a failed send for retry (dark=%s)', async dark => {
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    if (path === '/bot-config') return { ...bot, definition: { ...bot.definition, enabled: true } }
    if (path === '/entry-card-settings') return cards
    return []
  })
  vi.mocked(actions.sendEnergyEntryCard)
    .mockResolvedValueOnce({ ok: false, message: '机器人暂不可用' })
    .mockResolvedValueOnce({
      ok: true,
      data: { id: 'card', status: 'pending', queued_count: 1, attempts: 0, is_entry_card: true, error: null, message_id: null, next_attempt_at: null },
    })
  await render(true, dark)
  const schedule = document.querySelector('[aria-labelledby="energy-entry-card-heading"]')
  expect([...schedule!.querySelectorAll('tr[data-row-key]')].map(row => row.getAttribute('data-row-key')))
    .toEqual(['饮用水码', '冰水码', '蒸汽码', '循环水码', '空气码', '电量'])
  expect(schedule!.textContent).toContain('蒸汽填报员')
  expect(schedule!.textContent).toContain('发送前一天')
  expect(schedule!.querySelector('[data-row-key="电量"]')?.textContent).toContain('每日 07:40')
  await click('发送填报卡片', schedule!)
  const dialog = document.querySelector('[role=dialog]')!
  expect(button('确认发送', dialog)?.disabled).toBe(true)
  await chooseOption('energy-entry-card-report', '电量')
  expect(dialog?.textContent).toContain('电量填报员')
  expect(dialog?.textContent).not.toContain('蒸汽填报员')
  await click('确认发送', dialog!)
  expect(dialog?.textContent).toContain('机器人暂不可用')
  const payload = vi.mocked(actions.sendEnergyEntryCard).mock.calls[0][0]
  expect(payload).toEqual({
    dataset: '电量', recipient_id: 'owner-1', reading_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
  })
  await click('确认发送', dialog!)
  expect(actions.sendEnergyEntryCard).toHaveBeenLastCalledWith(payload)
  expect(document.body.textContent).toContain('填报卡片已加入发送队列')
})

it('uses the same send dialog to choose a configured report and a one-time recipient', async () => {
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    if (path === '/bot-config') return { ...bot, definition: { ...bot.definition, enabled: true } }
    if (path === '/entry-card-settings') return cards
    if (path.startsWith('/reporting/datasets?')) return [
      { name: '车间补录表', feishu_configured: true }, { name: '仅供查看', feishu_configured: false },
    ]
    return []
  })
  vi.mocked(actions.sendEnergyEntryCard).mockResolvedValueOnce({
    ok: true,
    data: { id: 'card', status: 'pending', queued_count: 1, attempts: 0, is_entry_card: true, error: null, message_id: null, next_attempt_at: null },
  })
  await render()
  await click('发送填报卡片')
  const dialog = document.querySelector('[role=dialog]')!
  await chooseOption('energy-entry-card-report', '电量')
  expect(button('确认发送', dialog)?.disabled).toBe(false)
  await chooseRadio(dialog, '指定报表和收件人')
  expect(button('确认发送', dialog)?.disabled).toBe(true)
  await chooseOption('energy-entry-card-report', '车间补录表')
  expect(button('确认发送', dialog)?.disabled).toBe(true)
  await chooseOption('energy-entry-card-recipient', '蒸汽填报员 · 锅炉房')
  await click('确认发送', dialog)
  expect(actions.sendEnergyEntryCard).toHaveBeenCalledWith({
    dataset: '车间补录表', recipient_id: 'owner-2', reading_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
  })
  expect(actions.saveEnergyEntryCardSettings).not.toHaveBeenCalled()
})

it('switches a saved field assignment to whole-sheet sending and saves the selected recipient', async () => {
  const split: EntryCardSettings = {
    ...cards,
    schedules: [{ dataset: '电量', send_time: '07:40', previous_day: true, assignments: [
      { recipient_id: 'owner-1', point_ids: ['east'] },
      { recipient_id: 'owner-2', point_ids: ['west'] },
    ] }],
    field_options: { 电量: [
      { point_id: 'east', name: '东区电量', unit: 'kWh' },
      { point_id: 'west', name: '西区电量', unit: 'kWh' },
    ] },
  }
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    if (path === '/entry-card-settings') return split
    if (path === '/bot-config') return bot
    return []
  })
  vi.mocked(actions.saveEnergyEntryCardSettings).mockResolvedValueOnce({
    ok: true, data: { ...split, version: 4, schedules: [{ dataset: '电量', recipient_id: 'owner-2', send_time: '07:40', previous_day: false }] },
  })
  await render()
  const drawer = await openPlan('电量')
  expect(drawer?.textContent).toContain('已分配 2/2 个字段')
  const fields = drawer?.querySelector<HTMLInputElement>('input[aria-label="第 1 组负责字段"]')
  await act(async () => { fields?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })); await tick() })
  expect(Array.from(document.querySelectorAll('.ant-select-item-option')).map(node => node.textContent))
    .toEqual(['东区电量', '西区电量'])
  await chooseRadio(drawer, '整表分配')
  expect(drawer.querySelector<HTMLInputElement>('#energy-plan-time')?.value).toBe('07:40')
  await chooseOption('energy-plan-recipient', '蒸汽填报员 · 锅炉房')
  await chooseOption('energy-plan-date', '发送当天')
  await click('应用配置', drawer)
  await confirmAction('保存填报计划')
  expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledWith(expect.objectContaining({
    schedules: expect.arrayContaining([{ dataset: '电量', recipient_id: 'owner-2', assignments: [], send_time: '07:40', previous_day: false }]),
  }))
  expect(document.querySelector('tr[data-row-key="电量"]')?.textContent).toContain('蒸汽填报员')
})

async function clearRecipient(dataset: '蒸汽码' | '电量') {
  const drawer = await openPlan(dataset)
  const clear = drawer.querySelector('.ant-select-clear')
  expect(clear).not.toBeNull()
  await act(async () => clear?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true })))
  await click('应用配置', drawer)
}

it('confirms discarding edits to an incomplete schedule before navigation', async () => {
  await render()
  expect(button('保存填报计划')?.disabled).toBe(true)
  await clearRecipient('电量')
  expect(button('保存填报计划')?.disabled).toBe(false)
  const unload = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(unload)
  expect(unload.defaultPrevented).toBe(true)

  const link = document.createElement('a')
  link.href = '#energy-entry-card-heading'
  document.body.append(link)
  await act(async () => link.click())
  expect(document.body.textContent).toContain('本次修改尚未保存')
  await click('继续编辑')
  expect(button('保存填报计划')?.disabled).toBe(false)
  await act(async () => link.click())
  await click('放弃并离开')
  expect(button('保存填报计划')?.disabled).toBe(true)
  expect(document.body.textContent).toContain('电量填报员')
  expect(actions.saveEnergyEntryCardSettings).not.toHaveBeenCalled()
})

it('saves a single schedule edit even when that schedule has no recipient', async () => {
  const schedules = cards.schedules.map(row => row.dataset === '电量'
    ? { ...row, recipient_id: null } : row)
  vi.mocked(actions.saveEnergyEntryCardSettings).mockResolvedValueOnce({
    ok: true, data: { ...cards, version: 4, schedules },
  })
  await render()
  await clearRecipient('电量')
  await confirmAction('保存填报计划')
  expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledWith(expect.objectContaining({
    version: 3, schedules: expect.arrayContaining(schedules),
  }))
  expect(document.querySelector('tr[data-row-key="电量"]')?.textContent).toContain('每日 07:40')
  expect(document.body.textContent).toContain('设置收件人后才会定时发送')
  expect(button('保存填报计划')?.disabled).toBe(true)
})

it('recovers from a schedule load error and retains the draft if saving fails', async () => {
  const request = vi.mocked(ledgerRequest).getMockImplementation()!
  let failed = false
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    if (path === '/entry-card-settings' && !failed) {
      failed = true
      throw new Error('填报配置暂时不可用')
    }
    return request(path)
  })
  vi.mocked(actions.saveEnergyEntryCardSettings)
    .mockResolvedValueOnce({ ok: false, message: '版本已更新，请重试' })
    .mockResolvedValueOnce({
      ok: true,
      data: {
        ...cards, version: 4,
        schedules: cards.schedules.map(row => row.dataset === '蒸汽码'
          ? { ...row, recipient_id: null } : row),
      },
    })
  await render()
  expect(document.body.textContent).toContain('填报配置暂时不可用')
  await click('重试加载填报设置')
  expect(document.body.textContent).toContain('蒸汽填报员')
  await clearRecipient('蒸汽码')
  expect(button('重新载入已保存计划')).toBeUndefined()
  await confirmAction('保存填报计划')
  expect(document.body.textContent).toContain('版本已更新，请重试')
  await confirmAction('保存填报计划')
  expect(actions.saveEnergyEntryCardSettings).toHaveBeenLastCalledWith(expect.objectContaining({
    version: 3,
    schedules: expect.arrayContaining([expect.objectContaining({ dataset: '蒸汽码', recipient_id: null })]),
  }))
  expect(document.body.textContent).toContain('填报计划已保存')
})
