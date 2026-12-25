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
import dayjs from 'dayjs'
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
    if (path.startsWith('/entry-card-calendar?')) return []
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
async function openDailyPlans() {
  await openTab('飞书填报计划')
  await chooseRadio(document, '日常计划')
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
  const tab = [...document.querySelectorAll<HTMLElement>('[role=tab]')].find(node => node.textContent?.replace(/未保存$/, '') === label)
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
  await openTab('飞书配置')
  expect(botRegion().querySelector<HTMLInputElement>('input')?.disabled).toBe(true)
  expect(botRegion().querySelector('input[type=password]')).toBeNull()
  expect(button('保存机器人配置')).toBeUndefined()
  await openTab('飞书填报计划')
  expect(document.querySelector('[role="group"][aria-label="数据表与月份"]')).not.toBeNull()
  for (const name of ['快捷选日', '月排班模板', '所选日期操作']) {
    expect(document.querySelector(`[role="group"][aria-label="${name}"]`)).toBeNull()
  }
  expect(button('保存填报计划')).toBeUndefined()
  expect(button('发送填报卡片')).toBeUndefined()
  await openTab('消息记录')
  expect(document.body.textContent).toContain('发送失败')
  expect(button('重试')).toBeUndefined()
})
it.each([false, true])('shows only Feishu settings and sends no retired requests (dark=%s)', async dark => {
  await render(true, dark)
  expect(document.querySelector('[role=tab][aria-selected="true"]')?.textContent).toBe('飞书填报计划')
  const modes = [...document.querySelectorAll<HTMLInputElement>('[aria-labelledby="energy-entry-card-heading"] input[type=radio]')]
  expect(modes.map(input => [input.closest('label')?.textContent, input.checked])).toEqual([
    ['按日排班', true], ['日常计划', false],
  ])
  const group = (name: string) => document.querySelector(`[role="group"][aria-label="${name}"]`)
  expect(group('数据表与月份')?.querySelector('[aria-label="排班月份"]')).toBeTruthy()
  expect(group('月排班模板')?.querySelector('[aria-label="排班模板"]')).toBeTruthy()
  for (const [name, labels] of Object.entries({
    数据表与月份: ['本月'],
    快捷选日: ['全选可排日期', '周一至周五', '周末', '清空选择'],
    月排班模板: ['新建模板'],
    所选日期操作: ['设置所选日期', '复制排班'],
  })) {
    const buttons = Array.from(group(name)?.querySelectorAll('button') ?? [], node => node.textContent?.replace(/\s/g, ''))
    expect(buttons).toEqual(expect.arrayContaining(labels))
  }
  expect(button('设置所选日期')?.disabled).toBe(true)
  expect([...document.querySelectorAll('section h4')].map(node => node.textContent))
    .toEqual(['飞书填报计划'])
  expect([...document.querySelectorAll('[role=tab]')].map(node => node.textContent)).toEqual(['飞书填报计划', '消息记录', '飞书配置'])
  expect(document.querySelector('[aria-label="消息记录"]')).toBeNull()
  expect(document.body.textContent).not.toContain('了解访问规则')
  expect(document.body.textContent).not.toContain('Excel 导入')
  expect(document.body.textContent).not.toContain('待确认复核')
  expect(button('重新载入')).toBeUndefined()
  expect(button('重新载入已保存计划')).toBeUndefined()
  expect(vi.mocked(ledgerRequest).mock.calls.map(([path]) => path).sort()).toEqual([
    '/bot-config', expect.stringMatching(/^\/entry-card-calendar\?/), '/entry-card-settings',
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
  await openTab('飞书配置')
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
  expect(headers).toEqual(['消息', '收件人', '填报日期', '发送卡片', '发送时间', '填写保存', '保存时间', '尝试次数', '下次重试', '处理结果', '操作'])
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
  await openTab('飞书配置')
  await fill('平台 HTTPS 访问地址（选填）', 'https://unsaved.test')
  await openTab('消息记录')
  await openTab('飞书配置')
  expect(botRegion().querySelector<HTMLInputElement>('input[placeholder="https://平台域名"]')?.value).toBe('https://unsaved.test')
  expect(button('保存机器人配置', botRegion())?.disabled).toBe(false)
  expect(document.querySelector('[role=dialog]')).toBeNull()
})
it('updates a clean form when more recent saved settings arrive', async () => {
  await render()
  await openTab('飞书配置')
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
  await openTab('飞书配置')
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
  await openTab('飞书配置')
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
  await openTab('飞书配置')
  await fill('平台 HTTPS 访问地址（选填）', 'https://draft.test')
  expect(button('重新载入', botRegion())).toBeUndefined()
  await openTab('飞书填报计划')
  expect(document.querySelector('[role=tab][aria-selected=false][id$=configuration]')?.textContent).toContain('未保存')
  await openTab('飞书配置')
  expect(botRegion().querySelector<HTMLInputElement>('input[value="https://draft.test"]')).toBeTruthy()
  const unload = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(unload)
  expect(unload.defaultPrevented).toBe(true)
})
it('enables a bot with credentials and no webpage address', async () => {
  const enabled = { ...bot, definition: { ...bot.definition, base_url: '', enabled: true } }
  vi.mocked(actions.saveLedgerBot).mockResolvedValue({ ok: true, data: enabled })
  await render()
  await openTab('飞书配置')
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
    if (path.startsWith('/entry-card-settings?')) return {
      field_options: { 电量: [{ point_id: 'power', name: '电表', unit: '' }] },
    }
    return []
  })
  vi.mocked(actions.sendEnergyEntryCard)
    .mockResolvedValueOnce({ ok: false, message: '机器人暂不可用' })
    .mockResolvedValueOnce({
      ok: true,
      data: { id: 'card', status: 'pending', queued_count: 1, attempts: 0, is_entry_card: true, error: null, message_id: null, next_attempt_at: null },
    })
  await render(true, dark)
  await openDailyPlans()
  const schedule = document.querySelector('[aria-labelledby="energy-entry-card-heading"]')
  expect([...schedule!.querySelectorAll('tr[data-row-key]')].map(row => row.getAttribute('data-row-key')))
    .toEqual(['饮用水码', '冰水码', '蒸汽码', '循环水码', '空气码', '电量'])
  expect(schedule!.textContent).toContain('蒸汽填报员')
  expect(schedule!.textContent).toContain('发送前一天')
  expect(schedule!.querySelector('[data-row-key="电量"]')?.textContent).toContain('每日 07:40')
  expect(button('发送填报卡片', schedule!)).toBeUndefined()
  await click('指定日期单次发送', schedule!.querySelector('[data-row-key="电量"]')!)
  await act(async () => { await tick() })
  expect(document.querySelector('#energy-plan-reading-date')).not.toBeNull()
  await click('预览发送')
  const dialog = button('确认发送')!.closest('[role=dialog]')!
  expect(dialog?.textContent).toContain('电量填报员')
  expect(dialog?.textContent).not.toContain('蒸汽填报员')
  await click('确认发送', dialog!)
  expect(dialog?.textContent).toContain('机器人暂不可用')
  const payload = vi.mocked(actions.sendEnergyEntryCard).mock.calls[0][0]
  expect(payload).toEqual({
    request_id: expect.any(String), dataset: '电量', recipient_id: 'owner-1', reading_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
  })
  await click('确认发送', dialog!)
  expect(actions.sendEnergyEntryCard).toHaveBeenLastCalledWith(payload)
  expect(document.body.textContent).toContain('填报卡片已加入发送队列')
})

it.each([false, true])('sends only the selected row with a one-time recipient (dark=%s)', async dark => {
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    if (path === '/bot-config') return { ...bot, definition: { ...bot.definition, enabled: true } }
    if (path === '/entry-card-settings') return cards
    if (path.startsWith('/entry-card-settings?')) return {
      field_options: { 饮用水码: [{ point_id: 'water', name: '水表', unit: '' }] },
    }
    return []
  })
  vi.mocked(actions.sendEnergyEntryCard).mockResolvedValueOnce({
    ok: true,
    data: { id: 'card', status: 'pending', queued_count: 1, attempts: 0, is_entry_card: true, error: null, message_id: null, next_attempt_at: null },
  })
  await render(true, dark)
  await openDailyPlans()
  await click('指定日期单次发送', document.querySelector('[data-row-key="饮用水码"]')!)
  const drawer = document.querySelector('[role=dialog]')!
  expect(drawer.textContent).not.toContain('填报对象')
  expect(drawer.textContent).not.toContain('其他报表')
  expect(drawer.querySelector<HTMLInputElement>('[aria-label="收件方式"] input:checked')?.value).toBe('fields')
  await chooseRadio(drawer, '整表分配')
  await chooseOption('energy-plan-recipient', '蒸汽填报员 · 锅炉房')
  await chooseRadio(drawer, '日常计划')
  expect(drawer.textContent).not.toContain('蒸汽填报员')
  await chooseRadio(drawer, '指定日期')
  await act(async () => { await tick() })
  await click('预览发送', drawer)
  const dialog = button('确认发送')!.closest('[role=dialog]')!
  expect(dialog.textContent).toContain('饮用水码')
  expect(dialog.textContent).toContain('蒸汽填报员')
  await click('确认发送', dialog)
  expect(actions.sendEnergyEntryCard).toHaveBeenCalledWith({
    request_id: expect.any(String), dataset: '饮用水码', recipient_id: 'owner-2', reading_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
  })
  expect(ledgerRequest).not.toHaveBeenCalledWith(expect.stringContaining('/reporting/datasets?'))
  expect(actions.saveEnergyEntryCardSettings).not.toHaveBeenCalled()
})

it('exposes all 26 field options together with selected and unavailable fields', async () => {
  const fields = Array.from({ length: 26 }, (_, index) => ({
    point_id: String(index), name: `电表${index + 1}`, unit: 'kWh',
  }))
  const settings: EntryCardSettings = { ...cards, field_options: { 电量: fields },
    schedules: [{ dataset: '电量', previous_day: false, send_time: '08:00', assignments: [
      { recipient_id: 'owner-1', point_ids: ['0'] }, { recipient_id: 'owner-2', point_ids: ['1'] },
    ] }],
  }
  vi.mocked(ledgerRequest).mockImplementation(async path => path === '/bot-config' ? bot : settings)
  await render()
  await openDailyPlans()
  const drawer = await openPlan('电量')
  const input = drawer.querySelector('input[aria-label="第 1 组负责字段"]')
  await act(async () => { input?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })); await tick() })
  const options = document.querySelectorAll('[role=listbox] [role=option]')
  expect(options).toHaveLength(26)
  expect(options[0].getAttribute('aria-selected')).toBe('true')
  expect(options[1].getAttribute('aria-disabled')).toBe('true')
  expect(options[25].textContent).toContain('电表26')
  expect(drawer.querySelector('input#energy-plan-time')?.compareDocumentPosition(input ?? drawer))
    .toBe(Node.DOCUMENT_POSITION_FOLLOWING)
})

it('routes remaining fields to the active recipient and returns removed fields to the pool', async () => {
  const settings: EntryCardSettings = {
    ...cards,
    field_options: { 电量: ['东区', '南区', '西区', '北区'].map(name => ({ point_id: name, name, unit: 'kWh' })) },
    schedules: [{ dataset: '电量', previous_day: false, send_time: '08:00', assignments: [
      { recipient_id: 'owner-1', point_ids: ['东区'] }, { recipient_id: 'owner-2', point_ids: ['南区'] },
    ] }],
  }
  vi.mocked(ledgerRequest).mockImplementation(async path => path === '/bot-config' ? bot : settings)
  await render()
  await openDailyPlans()
  const drawer = await openPlan('电量')
  const pool = drawer.querySelector('[aria-label="未分配字段"]')!
  expect(pool.textContent).toContain('未分配 2 项')
  expect(pool.textContent).not.toContain('东区')
  await act(async () => drawer.querySelector<HTMLInputElement>('input[aria-label^="分配给蒸汽"]')!.click())
  expect(pool.textContent).toContain('点击字段分配给 蒸汽填报员')
  await click('西区', pool)
  expect(pool.textContent).toContain('未分配 1 项')
  expect(pool.textContent).not.toContain('西区')
  await act(async () => drawer.querySelector<HTMLButtonElement>('button[aria-label="移除收件人 2"]')!.click())
  expect(pool.textContent).toContain('未分配 3 项')
  await click('撤销移除', drawer)
  expect(pool.textContent).toContain('未分配 1 项')
  expect(pool.textContent).toContain('点击字段分配给 蒸汽填报员')
  await act(async () => drawer.querySelector<HTMLButtonElement>('button[aria-label="移除收件人 2"]')!.click())
  expect(pool.textContent).toContain('南区')
  expect(pool.textContent).toContain('西区')
  await click('分配全部剩余', pool)
  expect(pool.textContent).toContain('全部字段已分配')
  await click('撤销批量分配', drawer)
  expect(pool.textContent).toContain('未分配 3 项')
  await click('分配全部剩余', pool)
  expect(drawer.textContent).toContain('已分配 4/4 个字段')
  vi.mocked(actions.saveEnergyEntryCardSettings).mockResolvedValueOnce({ ok: true, data: settings })
  await confirmPlanSave()
  expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledWith(expect.objectContaining({
    schedules: expect.arrayContaining([expect.objectContaining({
      dataset: '电量', assignments: [{ recipient_id: 'owner-1', point_ids: ['东区', '南区', '西区', '北区'] }],
    })]),
  }))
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
  await openDailyPlans()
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
  await confirmPlanSave()
  expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledWith(expect.objectContaining({
    schedules: expect.arrayContaining([{ dataset: '电量', recipient_id: 'owner-2', assignments: [], send_time: '07:40', previous_day: false }]),
  }))
  expect(document.querySelector('tr[data-row-key="电量"]')?.textContent).toContain('蒸汽填报员')
})

async function confirmPlanSave() {
  await click('保存填报计划')
  const confirmation = [...document.querySelectorAll('[role=dialog]')].find(node => button('确认保存', node))
  expect(confirmation?.textContent).toContain('替换')
  await click('确认保存', confirmation)
}

async function clearRecipient(dataset: '蒸汽码' | '电量') {
  const drawer = await openPlan(dataset)
  const clear = drawer.querySelector('.ant-select-clear')
  expect(clear).not.toBeNull()
  await act(async () => clear?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true })))
  await act(async () => { await tick() })
}

it('confirms discarding edits to an incomplete schedule before navigation', async () => {
  await render()
  await openDailyPlans()
  expect(button('保存填报计划')).toBeUndefined()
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
  expect(button('保存填报计划')).toBeUndefined()
  await chooseRadio(document, '日常计划')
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
  await openDailyPlans()
  await clearRecipient('电量')
  await confirmPlanSave()
  expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledWith(expect.objectContaining({
    version: 3, schedules: expect.arrayContaining(schedules),
  }))
  expect(document.querySelector('tr[data-row-key="电量"]')?.textContent).toContain('每日 07:40')
  expect(document.body.textContent).toContain('设置收件人后才会定时发送')
  expect(button('保存填报计划')).toBeUndefined()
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
  await openTab('飞书填报计划')
  expect(document.body.textContent).toContain('填报配置暂时不可用')
  await click('重试加载填报设置')
  await chooseRadio(document, '日常计划')
  expect(document.body.textContent).toContain('蒸汽填报员')
  await clearRecipient('蒸汽码')
  expect(button('重新载入已保存计划')).toBeUndefined()
  await confirmPlanSave()
  expect(document.body.textContent).toContain('版本已更新，请重试')
  await confirmPlanSave()
  expect(actions.saveEnergyEntryCardSettings).toHaveBeenLastCalledWith(expect.objectContaining({
    version: 3,
    schedules: expect.arrayContaining([expect.objectContaining({ dataset: '蒸汽码', recipient_id: null })]),
  }))
  expect(document.body.textContent).toContain('填报计划已保存')
})

it.each([false, true])('loads dated fields and sends once without replacing daily timing (dark=%s)', async dark => {
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    if (path === '/bot-config') return { ...bot, definition: { ...bot.definition, enabled: true } }
    if (path === '/entry-card-settings') return cards
    if (path.startsWith('/entry-card-settings?reading_date=')) return {
      ...cards, field_options: { 电量: [{ point_id: 'meter', name: '当月电表', unit: '' }] },
    }
    return []
  })
  await render(true, dark)
  await openDailyPlans()
  const drawer = await openPlan('电量')
  await chooseRadio(drawer, '指定日期')
  await act(async () => { await tick() })
  expect(drawer.textContent).not.toContain('填报月份')
  const date = drawer.querySelector<HTMLInputElement>('#energy-plan-reading-date')!.value
    .replace('年', '-').replace('月', '-').replace('日', '')
  expect(ledgerRequest).toHaveBeenCalledWith('/entry-card-settings?reading_date=' + date.slice(0, 7) + '-01')
  await chooseRadio(drawer, '按字段分配')
  await chooseOption('energy-assignment-fields-0', '当月电表')
  await click('预览发送', drawer)
  vi.mocked(actions.sendEnergyEntryCard).mockResolvedValueOnce({ ok: false, message: '发送失败' })
  await click('确认发送')
  expect(actions.sendEnergyEntryCard).toHaveBeenCalledWith({
    request_id: expect.any(String), dataset: '电量', reading_date: date, assignments: [{ recipient_id: 'owner-1', point_ids: ['meter'] }],
  })
  expect(actions.saveEnergyEntryCardSettings).not.toHaveBeenCalled()
  expect(document.body.textContent).toContain('每日 07:40')
})

it('retries a failed field request and reloads a different month without stale fields', async () => {
  let attempts = 0
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    if (path === '/bot-config') return { ...bot, definition: { ...bot.definition, enabled: true } }
    if (path === '/entry-card-settings') return cards
    if (path.startsWith('/entry-card-settings?reading_date=')) {
      if (++attempts === 1) throw new Error('unavailable')
      return { ...cards, field_options: { 电量: attempts === 2 ? [{ point_id: 'first', name: '电表', unit: '' }] : [] } }
    }
    return []
  })
  await render()
  await openDailyPlans()
  const drawer = await openPlan('电量')
  await chooseRadio(drawer, '指定日期')
  await act(async () => { await tick() })
  expect(button('预览发送', drawer)?.disabled).toBe(true)
  await click('字段加载失败，点击重试', drawer)
  expect(button('预览发送', drawer)?.disabled).toBe(false)
  const date = drawer.querySelector<HTMLInputElement>('#energy-plan-reading-date')!
  const previousMonth = dayjs(date.value.replace('年', '-').replace('月', '-').replace('日', '')).subtract(1, 'month').date(15)
  await act(async () => { date.click(); await tick() })
  const back = document.querySelector<HTMLButtonElement>('.ant-picker-header-prev-btn')!
  await act(async () => { back.click(); await tick() })
  const day = document.querySelector<HTMLElement>(`.ant-picker-cell[title="${previousMonth.format('YYYY-MM-DD')}"]`)!
  await act(async () => { day.click(); await tick() })
  await act(async () => { await tick() })
  expect(date.value).toBe(previousMonth.format('YYYY年MM月DD日'))
  expect(ledgerRequest).toHaveBeenCalledWith('/entry-card-settings?reading_date=' + previousMonth.format('YYYY-MM-01'))
  expect(drawer.textContent).toContain('当月无可填字段')
  expect(button('预览发送', drawer)?.disabled).toBe(true)
})

it.each([false, true])('defaults daily and one-time plans to fields and retains both saved routing modes (dark=%s)', async dark => {
  const settings: EntryCardSettings = {
    ...cards,
    schedules: [...cards.schedules, {
      dataset: '冰水码', previous_day: false, assignments: [{ recipient_id: 'owner-1', point_ids: ['ice'] }],
    }],
    field_options: {
      饮用水码: [{ point_id: 'water', name: '水表', unit: '吨' }],
      冰水码: [{ point_id: 'ice', name: '冰水表', unit: '吨' }],
    },
  }
  vi.mocked(ledgerRequest).mockImplementation(async path => path === '/bot-config' ? { ...bot, definition: { ...bot.definition, enabled: true } } : path.startsWith('/entry-card-calendar?') ? [] : settings)
  await render(true, dark)
  await openDailyPlans()
  for (const [dataset, mode, detail] of [
    ['饮用水码', 'fields', '已分配 0/1 个字段'],
    ['冰水码', 'fields', '已分配 1/1 个字段'],
    ['蒸汽码', 'whole', '蒸汽填报员'],
  ]) {
    const dialog = await openPlan(dataset)
    expect(dialog.querySelector<HTMLInputElement>('[aria-label="收件方式"] input:checked')?.value).toBe(mode)
    expect(dialog.textContent).toContain(detail)
    expect(document.querySelector('[role=tab][aria-selected=true]')?.textContent).not.toContain('未保存')
    await click('取消', dialog)
    const row = document.querySelector(`[data-row-key="${dataset}"]`)!
    await click('指定日期单次发送', row)
    const single = document.querySelector('[role=dialog]')!
    expect(single.querySelector('#energy-plan-reading-date')).toBeTruthy()
    expect(single.querySelector<HTMLInputElement>('[aria-label="收件方式"] input:checked')?.value).toBe(mode)
    expect(single.textContent).toContain(detail)
    await click('取消', single)
  }
  expect(actions.sendEnergyEntryCard).not.toHaveBeenCalled()
  expect(actions.saveEnergyEntryCardSettings).not.toHaveBeenCalled()
})

it.each([false, true])('saves a new schedule from the dialog and sends from the saved row (dark=%s)', async dark => {
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    if (path === '/bot-config') return { ...bot, definition: { ...bot.definition, enabled: true } }
    return cards
  })
  vi.mocked(actions.saveEnergyEntryCardSettings).mockResolvedValueOnce({
    ok: true, data: { ...cards, version: 4, schedules: [
      ...cards.schedules, { dataset: '饮用水码', recipient_id: 'owner-1', previous_day: false },
    ] },
  })
  await render(true, dark)
  await openDailyPlans()
  const row = document.querySelector('[data-row-key="饮用水码"]')!
  expect(button('设置收件人', row)).toBeDefined()
  expect(button('保存填报计划')).toBeUndefined()
  const drawer = await openPlan('饮用水码')
  expect(drawer.querySelector('#energy-plan-time')).toBeNull()
  expect(drawer.querySelector<HTMLInputElement>('[aria-label="收件方式"] input:checked')?.value).toBe('fields')
  expect(document.querySelector('[role=tab][aria-selected=true]')?.textContent).not.toContain('未保存')
  await chooseRadio(drawer, '整表分配')
  await click('保存填报计划', drawer)
  expect(drawer.textContent).toContain('请选择可用的飞书收件人')
  await chooseOption('energy-plan-recipient', '电量填报员 · 动力车间')
  await chooseRadio(drawer, '每日定时发送')
  await click('保存填报计划', drawer)
  expect(drawer.textContent).toContain('请选择每日发送时间')
  await chooseRadio(drawer, '仅手动发送')
  await click('保存填报计划', drawer)
  expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledTimes(1)
  expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledWith({
    version: 3, schedules: expect.arrayContaining([
      ...cards.schedules, expect.objectContaining({ dataset: '饮用水码', recipient_id: 'owner-1', send_time: null }),
    ]),
  })
  expect(button('保存填报计划')).toBeUndefined()
  expect(row.textContent).toContain('仅手动发送')
  await click('指定日期单次发送', row)
  const dialog = document.querySelector('[role=dialog]')!
  expect(dialog.querySelector('#energy-plan-reading-date')).not.toBeNull()
  expect(dialog.textContent).toContain('饮用水码')
  expect(dialog.textContent).toContain('电量填报员')
  await click('取消', dialog)
  expect(actions.sendEnergyEntryCard).not.toHaveBeenCalled()
  expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledTimes(1)
})

it.each([false, true])('defaults empty selected dates to field assignment without changing saved plans (dark=%s)', async dark => {
  vi.setSystemTime(new Date('2027-01-01T00:00:00+08:00'))
  try {
    const settings: EntryCardSettings = {
      ...cards, field_options: { 饮用水码: [{ point_id: 'east', name: '东区', unit: '吨' }] },
    }
    vi.mocked(ledgerRequest).mockImplementation(async path => path.startsWith('/entry-card-calendar?') ? [] : path === '/bot-config' ? bot : settings)
    await render(true, dark)
    await act(async () => document.querySelector<HTMLButtonElement>('button[aria-label^="2027-01-02 "]')?.click())
    await click('设置所选日期')
    const mode = () => document.querySelector<HTMLInputElement>('[aria-label="收件方式"] input:checked')?.value
    expect(mode()).toBe('fields')
    expect(document.querySelector('[aria-label="第 1 组负责字段"]')).toBeTruthy()
    expect(document.querySelector('[role=tab][aria-selected=true]')?.textContent).not.toContain('未保存')
    await chooseRadio(document, '整表分配')
    expect(mode()).toBe('whole')
    expect(document.querySelector('#energy-plan-recipient')).toBeTruthy()
    await click('取消')
    expect(actions.saveEnergyEntryCardSettings).not.toHaveBeenCalled()
  } finally {
    vi.useRealTimers()
  }
})

it.each([false, true])('stops only the selected day after removing the last field recipient (dark=%s)', async dark => {
  vi.setSystemTime(new Date('2027-01-01T00:00:00+08:00'))
  try {
    const dataset = '饮用水码'
    const settings: EntryCardSettings = {
      ...cards, schedules: [{ dataset, previous_day: false, send_time: '08:00', assignments: [{ recipient_id: 'owner-1', point_ids: ['east'] }] }],
      field_options: { [dataset]: [{ point_id: 'east', name: '东区', unit: '吨' }] },
    }
    const send_date = '2027-01-02'
    const empty: EntryCardSettings['schedules'][number] = { dataset, recipient_id: null, assignments: [], send_time: null, previous_day: false }
    vi.mocked(ledgerRequest).mockImplementation(async path => path.startsWith('/entry-card-calendar?') ? [] : path === '/bot-config' ? bot : settings)
    vi.mocked(actions.saveEnergyEntryCardSettings)
      .mockResolvedValueOnce({ ok: false, message: '排班未保存' })
      .mockResolvedValueOnce({ ok: true, data: { ...settings, version: 4, dated_schedules: [{ ...empty, send_date }] } })
    await render(true, dark)
    await openTab('飞书填报计划')
    const day = (date: string) => document.querySelector<HTMLButtonElement>(`button[aria-label^="${date} "]`)!
    await act(async () => day(send_date).click())
    await click('设置所选日期')
    await act(async () => document.querySelector<HTMLButtonElement>('button[aria-label="移除收件人 1"]')!.click())
    expect(button('保存填报计划')?.disabled).toBe(false)
    await click('保存填报计划')
    expect(document.body.textContent).toContain('不发送')
    expect(actions.saveEnergyEntryCardSettings).not.toHaveBeenCalled()
    await click('确认清空')
    expect(document.body.textContent).toContain('排班未保存')
    await click('保存填报计划')
    await click('确认清空')
    expect(actions.saveEnergyEntryCardSettings).toHaveBeenLastCalledWith({ version: 3, schedules: [empty], send_dates: [send_date] })
    expect(day(send_date).textContent).toContain('停发')
    expect(day('2027-01-03').getAttribute('aria-label')).toContain('电量填报员')
    expect(button('恢复日常计划')).toBeDefined()
  } finally {
    vi.useRealTimers()
  }
})

it('keeps daily timing when saving without any field recipients', async () => {
  const settings: EntryCardSettings = {
    ...cards, schedules: [{ dataset: '电量', previous_day: true, send_time: '08:00',
      assignments: [{ recipient_id: 'owner-1', point_ids: ['east'] }] }],
  }
  const paused: EntryCardSettings['schedules'][number] = {
    dataset: '电量', previous_day: true, send_time: '08:00', recipient_id: null, assignments: [],
  }
  vi.mocked(ledgerRequest).mockImplementation(async path => path === '/bot-config' ? bot : settings)
  vi.mocked(actions.saveEnergyEntryCardSettings).mockResolvedValueOnce({
    ok: true, data: { ...settings, version: 4, schedules: [paused] },
  })
  await render()
  await openDailyPlans()
  const drawer = await openPlan('电量')
  await act(async () => drawer.querySelector<HTMLButtonElement>('button[aria-label="移除收件人 1"]')!.click())
  await confirmPlanSave()
  expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledWith({
    version: 3, schedules: expect.arrayContaining([paused]),
  })
  expect(document.body.textContent).toContain('设置收件人后才会定时发送')
})

it('clears daily timing and routing only after confirmation', async () => {
  vi.mocked(actions.saveEnergyEntryCardSettings).mockResolvedValueOnce({ ok: true, data: { ...cards, schedules: cards.schedules.slice(1) } })
  await render()
  await openDailyPlans()
  await openPlan('电量')
  await click('清空填报计划')
  await click('继续编辑')
  expect(actions.saveEnergyEntryCardSettings).not.toHaveBeenCalled()
  await click('清空填报计划')
  await click('确认清空')
  expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledWith({
    version: 3, schedules: expect.arrayContaining([cards.schedules[1],
      { dataset: '电量', recipient_id: null, assignments: [], send_time: null, previous_day: false }]),
  })
})

it.each([false, true])('edits selected send dates and restores the daily plan (dark=%s)', async dark => {
  vi.setSystemTime(new Date('2027-01-01T00:00:00+08:00'))
  try {
    const daily = { dataset: '饮用水码', previous_day: true, send_time: '08:00', recipient_id: 'owner-1' } as const
    const settings = { ...cards, schedules: [daily] }
    const dates = ['2027-01-01', '2027-01-03']
    const changed = { ...daily, recipient_id: 'owner-2' }
    vi.mocked(ledgerRequest).mockImplementation(async path => path.startsWith('/entry-card-calendar?') ? [] : path === '/bot-config' ? bot : settings)
    vi.mocked(actions.saveEnergyEntryCardSettings)
      .mockResolvedValueOnce({ ok: false, message: '排班未保存' })
      .mockResolvedValueOnce({ ok: true, data: { ...settings, version: 4,
        dated_schedules: dates.map(send_date => ({ ...changed, send_date })) } })
      .mockResolvedValueOnce({ ok: true, data: { ...settings, version: 5 } })
    await render(true, dark)
    await openTab('飞书填报计划')
    const day = (date: string) => document.querySelector<HTMLButtonElement>(`button[aria-label^="${date} "]`)
    await vi.waitFor(async () => {
      await act(async () => { await tick() })
      expect(day(dates[0])?.disabled).toBe(false)
    })
    for (const date of dates) {
      expect(day(date)).toBeTruthy()
      await act(async () => { day(date)?.dispatchEvent(new MouseEvent('click', { bubbles: true, ctrlKey: true })) })
    }
    const selection = document.querySelector('[aria-label="所选日期操作"]')
    const firstDay = day(dates[0])
    if (!selection || !firstDay) throw new Error('未找到所选日期操作或日期按钮')
    expect(selection.textContent).toContain('已选 2 天')
    expect(selection.compareDocumentPosition(firstDay)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
    await click('设置所选日期', selection)
    expect(document.querySelector<HTMLInputElement>('[aria-label="收件方式"] input:checked')?.value).toBe('whole')
    expect(ledgerRequest).toHaveBeenCalledWith('/entry-card-settings?reading_date=2026-12-01')
    expect(ledgerRequest).toHaveBeenCalledWith('/entry-card-settings?reading_date=2027-01-01')
    await chooseOption('energy-plan-recipient', '蒸汽填报员 · 锅炉房')
    await click('保存填报计划')
    await click('确认保存')
    expect(document.body.textContent).toContain('排班未保存')
    await click('保存填报计划')
    await click('确认保存')
    expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledWith({
      version: 3, schedules: [changed], send_dates: dates,
    })
    expect(day(dates[0])?.getAttribute('aria-label')).toContain('蒸汽填报员')
    expect(day('2027-01-02')?.getAttribute('aria-label')).toContain('电量填报员')
    await confirmAction('恢复日常计划', '确认恢复')
    expect(actions.saveEnergyEntryCardSettings).toHaveBeenLastCalledWith(expect.objectContaining({
      version: 4, restore_default: true, send_dates: dates,
    }))
    expect(day(dates[0])?.getAttribute('aria-label')).toContain('电量填报员')
  } finally {
    vi.useRealTimers()
  }
})

it.each([false, true])('copies a dated assignment and guides template use without changing the source day (dark=%s)', async dark => {
  vi.setSystemTime(new Date('2027-02-01T00:00:00+08:00'))
  try {
    const schedule = { dataset: '饮用水码', previous_day: false, send_time: '08:00',
      assignments: [{ recipient_id: 'owner-1', point_ids: ['one', 'two'] }] } as const
    const evening = { dataset: '饮用水码', previous_day: false, send_time: '18:00', recipient_id: 'owner-2' } as const
    const settings: EntryCardSettings = {
      ...cards, dated_schedules: [{ ...schedule, assignments: [{ recipient_id: 'owner-1', point_ids: ['one', 'two'] }], send_date: '2027-02-02' }],
      field_options: { 饮用水码: [
        { point_id: 'one', name: '水表', column: 3, unit: '吨' },
        { point_id: 'two', name: '水表', column: 4, unit: '吨' },
      ] },
      templates: [{ name: '晚班', schedule: evening, daily_schedules: Array.from({ length: 28 }, () => evening) }],
    }
    vi.mocked(ledgerRequest).mockImplementation(async path => path.startsWith('/entry-card-calendar?') ? [] : path === '/bot-config' ? bot : settings)
    await render(true, dark)
    await openTab('飞书填报计划')
    const day = (n: number) => document.querySelector<HTMLButtonElement>(`button[aria-label^="2027-02-0${n} "]`)
    expect(day(2)?.textContent).toContain('调整')
    expect(day(3)?.textContent).not.toContain('无定时')
    await act(async () => day(2)?.click())
    expect(document.querySelector('[aria-label="所选日期操作"]')?.textContent).toContain('2027-02-02 · 08:00')
    await click('复制排班')
    expect(document.querySelector('#energy-template-hint')).toBeNull()
    expect(day(2)?.disabled).toBe(true)
    await act(async () => day(3)?.click())
    await act(async () => { day(5)?.dispatchEvent(new MouseEvent('click', { bubbles: true, ctrlKey: true })) })
    await click('复制到所选日期')
    const drawer = document.querySelector('[role=dialog]')
    expect(drawer?.textContent).toContain('水表（C 列）')
    expect(drawer?.textContent).toContain('水表（D 列）')
    vi.mocked(actions.saveEnergyEntryCardSettings).mockResolvedValueOnce({ ok: true, data: { ...settings, version: 4 } })
    await click('保存填报计划')
    await click('确认保存')
    expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledWith({
      version: 3, send_dates: ['2027-02-03', '2027-02-05'], schedules: [{ ...schedule, recipient_id: null }],
    })
    await click('取消复制')
    await chooseOption('energy-plan-template', '晚班 · 28 天')
    const tools = document.querySelector('[aria-label="月排班模板"]')
    if (!tools) throw new Error('未找到模板操作')
    expect(day(3)?.textContent).toContain('18:00 · 蒸汽填报员')
    expect(day(3)?.textContent).toContain('模板预览')
    expect(day(5)?.textContent).toContain('模板预览')
    expect(button('设置所选日期')).toBeUndefined()
    await click('周末')
    await click('取消选择模板')
    expect(day(3)?.getAttribute('aria-pressed')).toBe('true')
    expect(day(5)?.getAttribute('aria-pressed')).toBe('true')
    expect(day(3)?.textContent).not.toContain('模板预览')
    await chooseOption('energy-plan-template', '晚班 · 28 天')
    await click('清空选择')
    expect(button('核对并应用模板')?.disabled).toBe(true)
    expect(document.body.textContent).toContain('请选择发送日期')
    await act(async () => day(3)?.click())
    await click('核对并应用模板')
    expect(document.querySelector('[role=dialog]')?.textContent).toContain('应用饮用水码模板「晚班」')
    expect(document.querySelector('[role=dialog]')?.textContent).toContain('2027-02-03 · 18:00')
    await click('取消')
    await click('编辑模板')
    expect(document.querySelector('[aria-label=月排班模板编辑]')).toBeTruthy()
    await click('保存模板')
    vi.mocked(actions.saveEnergyEntryCardSettings).mockResolvedValueOnce({ ok: true, data: { ...settings, version: 5 } })
    await click('确认覆盖')
    expect(actions.saveEnergyEntryCardSettings).toHaveBeenLastCalledWith({
      version: 4, schedules: settings.templates?.[0].daily_schedules, template: { action: 'save', field_month: '2027-02-01', name: '晚班' },
    })
    await click('删除模板', tools)
    expect(document.querySelector('[role=dialog]')?.textContent).toContain('删除饮用水码模板「晚班」')
    vi.mocked(actions.saveEnergyEntryCardSettings).mockResolvedValueOnce({ ok: true, data: { ...settings, version: 6, templates: [] } })
    await click('确认删除')
    expect(actions.saveEnergyEntryCardSettings).toHaveBeenLastCalledWith({
      version: 5, schedules: [{ dataset: '饮用水码', previous_day: false }],
      template: { action: 'delete', field_month: '2027-02-01', name: '晚班' },
    })
    expect(button('核对并应用模板')).toBeUndefined()
    expect(button('新建模板')).toBeDefined()
  } finally {
    vi.useRealTimers()
  }
})

it.each([false, true])('shows actual scheduled card progress separately from relative dates and selection (dark=%s)', async dark => {
  vi.setSystemTime(new Date('2027-02-08T00:00:00+08:00'))
  try {
    const plan = { dataset: '饮用水码', recipient_id: 'owner-1', send_time: '08:00', previous_day: true } as const
    const settings = { ...cards, schedules: [plan], dated_schedules: [{ ...plan, send_date: '2027-02-09' }] }
    const progress = [
      { send_date: '2027-02-01', total: 3, completed: 3, failed: 0, pending: 0 },
      { send_date: '2027-02-02', total: 3, completed: 1, failed: 0, pending: 0 },
      { send_date: '2027-02-03', total: 1, completed: 0, failed: 1, pending: 0 },
      { send_date: '2027-02-04', total: 1, completed: 0, failed: 0, pending: 1 },
      { send_date: '2027-02-08', total: 2, completed: 0, failed: 0, pending: 0 },
    ]
    let unavailable = true
    vi.mocked(ledgerRequest).mockImplementation(async path => {
      if (path === '/bot-config') return bot
      if (!path.startsWith('/entry-card-calendar?')) return settings
      if (unavailable) throw new Error('offline')
      return progress
    })
    await render(true, dark)
    await openTab('飞书填报计划')
    const day = (n: number) => document.querySelector<HTMLButtonElement>(`button[aria-label^="2027-02-${String(n).padStart(2, '0')} "]`)
    await act(async () => { await tick() })
    expect(day(1)?.textContent).toContain('进度未知')
    expect(document.querySelector('[data-platform-notice="error"]')?.textContent).toContain('本月填报进度加载失败')
    expect(day(8)?.disabled).toBe(true)
    unavailable = false
    await click('重新加载进度')
    expect(ledgerRequest).toHaveBeenCalledWith('/entry-card-calendar?dataset=' + encodeURIComponent('饮用水码') + '&year=2027&month=2')
    expect(day(1)?.textContent).toContain('已完成')
    expect(document.body.textContent).not.toContain('本月填报进度加载失败')
    expect(day(1)?.disabled).toBe(true)
    expect(day(2)?.textContent).toContain('已填 1/3')
    expect(day(3)?.textContent).toContain('填报异常')
    expect(day(4)?.textContent).toContain('发送中')
    expect(day(5)?.getAttribute('aria-label')).toContain('已过 · 无发送记录')
    expect(day(8)?.getAttribute('aria-current')).toBe('date')
    expect(day(8)?.textContent).toContain('待填报')
    expect(day(9)?.textContent).toContain('调整排班')
    expect(day(10)?.getAttribute('aria-label')).toContain('未来 · 日常排班')
    await click('全选可排日期')
    expect(day(8)?.getAttribute('aria-pressed')).toBe('false')
    expect(day(9)?.getAttribute('aria-pressed')).toBe('true')
    expect(document.body.textContent).toContain('已选 20 天')
  } finally {
    vi.useRealTimers()
  }
})

it('selects one day by default and supports Ctrl selection without a persistent mode', async () => {
  vi.setSystemTime(new Date('2027-02-01T00:00:00+08:00'))
  try {
    await render()
    await openTab('飞书填报计划')
    const pick = async (n: number, ctrlKey = false) => {
      const day = document.querySelector<HTMLButtonElement>(`button[aria-label^="2027-02-0${n} "]`)!
      await act(async () => { day.dispatchEvent(new MouseEvent('click', { bubbles: true, ctrlKey })) })
    }
    const selected = () => Array.from(document.querySelectorAll('button[aria-label^="2027-02-"][aria-pressed="true"]'),
      day => day.getAttribute('aria-label')?.slice(8, 10))
    expect(button('多选')).toBeUndefined()
    expect(document.querySelector('[aria-label="快捷选日"]')?.textContent).toContain('按住 Ctrl 点击日期可多选')
    await pick(2)
    await pick(2)
    expect(selected()).toEqual([])
    await pick(2)
    await pick(4)
    expect(selected()).toEqual(['04'])
    await pick(6, true)
    expect(selected()).toEqual(['04', '06'])
    await pick(4, true)
    expect(selected()).toEqual(['06'])
    await pick(5, true)
    await pick(3)
    expect(selected()).toEqual(['03'])
    await click('周末')
    await pick(6, true)
    expect(selected()).toHaveLength(7)
    await pick(8)
    expect(selected()).toEqual(['08'])
  } finally {
    vi.useRealTimers()
  }
})

it('selects ranges and weekends, protects custom dates and clears selection across months', async () => {
  vi.setSystemTime(new Date('2027-02-01T00:00:00+08:00'))
  try {
    const plan = { dataset: '饮用水码', recipient_id: 'owner-1', send_time: '08:00', previous_day: false } as const
    const settings = { ...cards, schedules: [plan], dated_schedules: [{ ...plan, send_date: '2027-02-06', send_time: '09:00' }] }
    vi.mocked(ledgerRequest).mockImplementation(async path => path.startsWith('/entry-card-calendar?') ? [] : path === '/bot-config' ? bot : settings)
    await render()
    await openTab('飞书填报计划')
    const day = (n: number) => document.querySelector<HTMLButtonElement>(`button[aria-label^="2027-02-0${n} "]`)!
    await click('周末')
    expect(document.body.textContent).toContain('已选 8 天')
    expect(day(6).textContent).toContain('09:00')
    await click('排除单独安排')
    expect(day(6).getAttribute('aria-pressed')).toBe('false')
    expect(document.body.textContent).toContain('已选 7 天')
    await click('清空选择')
    await act(async () => day(7).click())
    await act(async () => { day(5).dispatchEvent(new MouseEvent('click', { bubbles: true, shiftKey: true })) })
    expect(document.body.textContent).toContain('2027年2月5–7日 · 以 2027-02-05 的日常计划为基础')
    await click('设置所选日期')
    await click('保存填报计划')
    expect(document.body.textContent).toContain('将覆盖单独安排 · 2027年2月6日')
    await click('继续编辑')
    await click('取消')
    await act(async () => document.querySelector<HTMLButtonElement>('button[aria-label="下个月"]')!.click())
    expect(day(6)).toBeNull()
    expect(document.body.textContent).toContain('已选 0 天')
    await click('本月')
    expect(day(6).getAttribute('aria-pressed')).toBe('false')
    expect(actions.saveEnergyEntryCardSettings).not.toHaveBeenCalled()
  } finally {
    vi.useRealTimers()
  }
})

it.each([false, true])('previews monthly template ranges and commits only confirmed dates (dark=%s)', async dark => {
  vi.setSystemTime(new Date('2027-02-02T10:00:00+08:00'))
  try {
    const morning = { dataset: '饮用水码', previous_day: false, recipient_id: 'owner-1', send_time: '08:00' } as const
    const evening = { ...morning, recipient_id: 'owner-2', send_time: '18:00' }
    const settings: EntryCardSettings = {
      ...cards, templates: [
        { name: '早班', schedule: morning, daily_schedules: Array.from({ length: 28 }, () => morning) },
        { name: '晚班', schedule: evening, daily_schedules: Array.from({ length: 28 }, (_, i) => i === 6 ? morning : evening) },
        { name: '闰月', schedule: morning, daily_schedules: Array.from({ length: 29 }, () => morning) },
      ],
      dated_schedules: [{ ...morning, send_date: '2027-02-06' }],
    }
    vi.mocked(ledgerRequest).mockImplementation(async path => path.startsWith('/entry-card-calendar?') ? [] : path === '/bot-config' ? bot : settings)
    await render(true, dark)
    const day = (n: number) => document.querySelector<HTMLButtonElement>(`button[aria-label^="2027-02-0${n} "]`)
    const picked = () => document.querySelectorAll('[aria-label="发送日期（北京时间）"] button[aria-pressed=true]').length
    await chooseOption('energy-plan-template', '闰月 · 29 天')
    expect(document.body.textContent).toContain('2027年2月有 28 天，与模板的 29 天不匹配')
    expect(button('核对并应用模板')?.disabled).toBe(true)
    expect(picked()).toBe(0)
    await chooseOption('energy-plan-template', '早班 · 28 天')
    expect(picked()).toBe(26)
    expect(day(1)?.disabled).toBe(true)
    expect(day(2)?.disabled).toBe(true)
    expect(day(6)?.textContent).toContain('预览 · 覆盖')
    expect(document.body.textContent).toContain('将覆盖单独安排 · 2027年2月6日')
    await click('周一至周五')
    expect(picked()).toBe(18)
    await chooseOption('energy-plan-template', '晚班 · 28 天')
    expect(picked()).toBe(19)
    expect(day(2)?.textContent).toContain('18:00')
    await click('周末')
    expect(picked()).toBe(8)
    await click('排除单独安排')
    expect(picked()).toBe(7)
    expect(day(6)?.textContent).toContain('08:00')
    await click('全月')
    expect(picked()).toBe(27)
    await click('自选日期')
    for (const n of [3, 6, 7, 3]) await act(async () => day(n)?.click())
    await click('自选日期')
    expect(picked()).toBe(2)
    await click('核对并应用模板')
    expect(document.querySelector('[role=dialog]')?.textContent).toContain('2027-02-06 · 18:00')
    expect(document.querySelector('[role=dialog]')?.textContent).toContain('2027-02-07 · 08:00')
    expect(button('确认保存')?.closest('[role=dialog]')?.textContent).toContain('将覆盖单独安排 · 2027年2月6日')
    expect(actions.saveEnergyEntryCardSettings).not.toHaveBeenCalled()
    vi.mocked(actions.saveEnergyEntryCardSettings)
      .mockResolvedValueOnce({ ok: false, message: '排班未保存' })
      .mockResolvedValueOnce({ ok: true, data: { ...settings, version: 4 } })
    await click('确认保存')
    expect(document.body.textContent).toContain('排班未保存')
    expect(picked()).toBe(2)
    await click('核对并应用模板')
    await click('确认保存')
    expect(actions.saveEnergyEntryCardSettings).toHaveBeenLastCalledWith({
      version: 3, apply_template: '晚班', schedules: [{ dataset: '饮用水码', previous_day: false }], send_dates: ['2027-02-06', '2027-02-07'],
    })
    expect(button('取消选择模板')).toBeUndefined()
    await chooseOption('energy-plan-template', '早班 · 28 天')
    await act(async () => document.querySelector<HTMLButtonElement>('button[aria-label="下个月"]')?.click())
    expect(button('取消选择模板')).toBeUndefined()
    expect(picked()).toBe(0)
  } finally {
    vi.useRealTimers()
  }
})

it.each([false, true])('builds a named template from individual days before saving (dark=%s)', async dark => {
  vi.setSystemTime(new Date('2028-01-01T00:00:00+08:00'))
  try {
    const seed = { dataset: '饮用水码', previous_day: false, send_time: '08:00', recipient_id: 'owner-1' } as const
    const settings: EntryCardSettings = { ...cards, schedules: [seed], field_options: {
      饮用水码: [{ point_id: 'east', name: '东区', unit: '吨' }],
    }, templates: [{ name: '旧班次', schedule: seed }] }
    vi.mocked(ledgerRequest).mockImplementation(async path => path.startsWith('/entry-card-calendar?') ? [] : path === '/bot-config' ? bot : settings)
    await render(true, dark)
    await chooseOption('energy-plan-template', '旧班次 · 未设置月份')
    expect(button('核对并应用模板')?.disabled).toBe(true)
    await click('编辑模板')
    await chooseRadio(document, '4月')
    await click('下一步')
    expect(document.body.textContent).toContain('已填写 30/30 天')
    await click('退出编辑')
    await click('放弃修改')
    await click('取消选择模板')
    await click('新建模板')
    expect(document.querySelector('[role=dialog] #energy-template-name')).toBeTruthy()
    expect(document.querySelector('#energy-plan-time')).toBeNull()
    await click('下一步')
    expect(document.body.textContent).toContain('请填写模板名称')
    expect(document.body.textContent).toContain('请选择模板月份')
    const input = document.querySelector('#energy-template-name')
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, '二月轮班')
      input?.dispatchEvent(new Event('input', { bubbles: true }))
    })
    expect(document.body.textContent).toContain('2028 年模板月份')
    expect(document.querySelectorAll('[aria-label="模板月份"] input').length).toBe(12)
    await chooseRadio(document, '2月')
    await click('下一步')
    expect(button('保存模板')?.disabled).toBe(true)
    const day = (n: number) => document.querySelector<HTMLButtonElement>(`button[aria-label^="2月${n}日 周"]`)
    expect(day(29)?.getAttribute('aria-label')).toContain('2月29日 周二')
    expect(day(30)).toBeNull()
    expect(document.querySelector('[role=dialog]')).toBeNull()
    expect(document.querySelector('[aria-label="当天排班配置"] #energy-plan-time')).toBeTruthy()
    expect(day(1)?.getAttribute('aria-pressed')).toBe('true')
    expect(document.querySelector('[role=tab][aria-selected=true]')?.textContent).toContain('未保存')
    const routing = () => document.querySelector<HTMLInputElement>('[aria-label="收件方式"] input:checked')?.value
    expect(routing()).toBe('fields')
    expect(document.body.textContent).toContain('2月1日 周二')
    expect(ledgerRequest).toHaveBeenCalledWith('/entry-card-settings?reading_date=2028-02-01')
    await chooseOption('energy-plan-date', '发送前一天')
    expect(ledgerRequest).toHaveBeenCalledWith('/entry-card-settings?reading_date=2028-01-01')
    await act(async () => day(2)?.click())
    expect(document.querySelector('[role=dialog]')?.textContent).toContain('切换到2月2日')
    await click('继续编辑')
    expect(day(1)?.getAttribute('aria-pressed')).toBe('true')
    await chooseOption('energy-plan-date', '发送当天')
    await chooseRadio(document, '整表分配')
    await click('完成当天排班')
    expect(day(2)?.getAttribute('aria-pressed')).toBe('true')
    expect(document.querySelector('[aria-label="当天排班配置"]')?.textContent).toContain('2月2日 周三')
    await act(async () => day(1)?.click())
    expect(routing()).toBe('whole')
    await click('完成当天排班')
    await act(async () => day(2)?.click())
    expect(routing()).toBe('fields')
    await chooseRadio(document, '整表分配')
    await chooseOption('energy-plan-recipient', '蒸汽填报员 · 锅炉房')
    await click('完成当天排班')
    await click('用2月2日填充未排日期')
    await click('确认填充')
    expect(day(1)?.textContent).toContain('电量填报员')
    expect(day(29)?.textContent).toContain('蒸汽填报员')
    expect(actions.saveEnergyEntryCardSettings).not.toHaveBeenCalled()
    const plans = Array.from({ length: 29 }, (_, i) => i ? { ...seed, recipient_id: 'owner-2' } : seed)
    vi.mocked(actions.saveEnergyEntryCardSettings).mockResolvedValueOnce({ ok: false, message: '模板保存失败' })
    await click('保存模板')
    expect(actions.saveEnergyEntryCardSettings).not.toHaveBeenCalled()
    await click('确认保存')
    expect(document.querySelector('[aria-label="月排班模板编辑"]')?.textContent).toContain('模板保存失败')
    expect(day(29)?.textContent).toContain('蒸汽填报员')
    vi.mocked(actions.saveEnergyEntryCardSettings).mockResolvedValueOnce({ ok: true, data: {
      ...settings, version: 4, templates: [{ name: '二月轮班', field_month: '2028-02-01', schedule: seed, daily_schedules: plans }],
    } })
    await click('保存模板')
    expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledTimes(1)
    await click('确认保存')
    expect(actions.saveEnergyEntryCardSettings).toHaveBeenCalledWith({
      version: 3, schedules: plans, template: { action: 'save', name: '二月轮班', field_month: '2028-02-01' },
    })
    expect(document.querySelector('[role=tab][aria-selected=true]')?.textContent).not.toContain('未保存')
    await chooseOption('energy-plan-template', '二月轮班 · 2028年2月 · 29 天')
    expect(button('核对并应用模板')?.disabled).toBe(true)
    await click('编辑模板')
    expect(day(29)?.getAttribute('aria-label')).toContain('2月29日 周二')
    await click('退出编辑')
    await act(async () => document.querySelector<HTMLButtonElement>('button[aria-label="下个月"]')?.click())
    await chooseOption('energy-plan-template', '二月轮班 · 2028年2月 · 29 天')
    expect(button('核对并应用模板')?.disabled).toBe(false)
  } finally {
    vi.useRealTimers()
  }
})

it.each([true, false])('requires review before resending an uncertain message, dark=%s', async dark => {
  const source = vi.mocked(ledgerRequest).getMockImplementation()
  vi.mocked(ledgerRequest).mockImplementation(async path => path === firstNotificationPage
    ? [{ ...failedNotification, status: 'unknown' }] : source?.(path))
  await render(true, dark)
  await openTab('消息记录')
  expect(button('重试')).toBeUndefined()
  await click('核验结果')
  expect(button('确认未收到并补发')?.disabled).toBe(true)
  expect(actions.retryLedgerNotification).not.toHaveBeenCalled()
})
