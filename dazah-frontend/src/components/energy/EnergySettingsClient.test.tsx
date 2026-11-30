/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Bot, EntryCardSettings } from '@/lib/api/energy-ledger'

vi.mock('@/actions/energy-ledger', () => ({

  saveLedgerBot: vi.fn(), retryLedgerNotification: vi.fn(),
  saveEnergyEntryCardSettings: vi.fn(), sendEnergyEntryCard: vi.fn(),
}))
vi.mock('@/lib/api/energy-ledger', async original => ({
  ...await original<typeof import('@/lib/api/energy-ledger')>(), ledgerRequest: vi.fn(),
}))
vi.mock('./EnergyImportClient', () => ({ EnergyImportClient: () => <div>能源历史导入</div> }))
vi.mock('./EnergyReviewClient', () => ({ EnergyReviewClient: () => <div>待确认复核</div> }))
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
let root: Root | undefined
let client: QueryClient
const tick = () => new Promise(resolve => setTimeout(resolve, 30))
beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    const data: Record<string, unknown> = {
      '/input-fields': [], '/workbook-formulas': [], '/bot-config': bot, '/entry-card-settings': cards,
      '/notification-runs': [{ id: 'notice-1', attempts: 2, status: 'failed', error: '发送超时' }],
    }
    return data[path]
  })
})
afterEach(async () => { await act(async () => root?.unmount()); client?.clear(); root = undefined; document.body.replaceChildren() })
async function render(manager = true, dark = false) {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const host = document.createElement('div'); document.body.append(host); root = createRoot(host)
  await act(async () => {
    root?.render(<QueryClientProvider client={client}><ConfigProvider locale={zhCN} theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm, token: { motion: false } }}><App>
      <EnergySettingsClient options={{ is_manager: manager, people: [{ id: 'owner-1', name: '填报员', department: '101车间' }] }} />
    </App></ConfigProvider></QueryClientProvider>)
    await tick()
  })
}
async function click(label: string, scope: ParentNode = document) {
  const button = [...scope.querySelectorAll<HTMLButtonElement>('button')].find(node => node.textContent?.replace(/\s/g, '') === label)
  expect(button, label).toBeDefined()
  await act(async () => { button!.click(); await tick() })
}
async function tab(label: string) {
  const target = [...document.querySelectorAll<HTMLElement>('[role=tab]')].find(node => node.textContent === label)
  expect(target).toBeDefined()
  await act(async () => { target!.click() })
  await act(async () => { await tick() })
}
it('blocks non-managers and does not fetch configuration', async () => {
  await render(false)
  expect(document.body.textContent).toContain('需要能源配置管理操作权限')
  expect(ledgerRequest).not.toHaveBeenCalled()
})
it.each([false, true])('keeps the retained tabs and avoids removed configuration requests (dark=%s)', async dark => {
  await render(true, dark)
  expect([...document.querySelectorAll('[role=tab]')].map(node => node.textContent)).toEqual(['飞书机器人', 'Excel 导入', '待确认复核'])
  expect(ledgerRequest).toHaveBeenCalledWith('/bot-config')
  expect(ledgerRequest).toHaveBeenCalledWith('/notification-runs')
  expect(ledgerRequest).not.toHaveBeenCalledWith('/input-fields')
  await tab('Excel 导入')
  expect(document.body.textContent).toContain('能源历史导入')
  expect(ledgerRequest).toHaveBeenCalledWith('/input-fields')
  expect(ledgerRequest).not.toHaveBeenCalledWith('/workbook-formulas')
  expect(ledgerRequest).not.toHaveBeenCalledWith('/entry-plans')
  expect(ledgerRequest).not.toHaveBeenCalledWith('/period-locks')
  for (const label of ['新增计量点', '新增计算指标', '新增填报分组', '试算该日', '重算该月', '封账该月', '应用人工调整']) expect(document.body.textContent).not.toContain(label)
  expect(document.querySelector('[role=dialog]')).toBeNull()
})
it('keeps configured bot secrets blank and retries only on explicit request', async () => {
  vi.mocked(actions.saveLedgerBot).mockResolvedValue({ ok: true, data: bot })
  vi.mocked(actions.retryLedgerNotification).mockResolvedValue({ ok: false, message: '通知仍不可达' })
  await render(); await tab('飞书机器人')
  expect(document.querySelector<HTMLInputElement>('input[type=password]')?.value).toBe('')
  await click('载入已保存配置'); await click('保存机器人配置')
  expect(actions.saveLedgerBot).toHaveBeenCalledWith({ definition: bot.definition, app_secret: undefined, version: 6 })
  await click('重试'); expect(actions.retryLedgerNotification).toHaveBeenCalledWith('notice-1')
  expect(document.body.textContent).toContain('通知仍不可达')
})
it('retains bot inputs after a failed save and permits a successful retry', async () => {
  vi.mocked(actions.saveLedgerBot).mockResolvedValueOnce({ ok: false, message: '机器人配置未保存' }).mockResolvedValueOnce({ ok: true, data: bot })
  await render()
  await click('保存机器人配置')
  expect(document.body.textContent).toContain('机器人配置未保存')
  expect(document.querySelector<HTMLInputElement>('input')?.value).toBe(bot.definition.app_id)
  await click('保存机器人配置')
  expect(actions.saveLedgerBot).toHaveBeenCalledTimes(2)
})
it.each([false, true])('keeps import configuration failures retryable without exposing removed pages (dark=%s)', async dark => {
  vi.mocked(ledgerRequest).mockImplementation(async path => {
    if (path === '/input-fields' || path === '/workbook-formulas') throw new Error('导入映射暂不可用')
    if (path === '/bot-config') return bot
    if (path === '/entry-card-settings') return cards
    return []
  })
  await render(true, dark)
  await tab('Excel 导入')
  expect(document.body.textContent).toContain('导入映射暂不可用')
  expect(document.body.textContent).not.toContain('能源历史导入')
  vi.mocked(ledgerRequest).mockResolvedValue([])
  await click('重试')
  expect(document.body.textContent).toContain('能源历史导入')
  expect([...document.querySelectorAll('[role=tab]')].map(node => node.textContent)).toEqual(['飞书机器人', 'Excel 导入', '待确认复核'])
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
      data: { id: 'card', status: 'pending', attempts: 0, is_entry_card: true, error: null, message_id: null, next_attempt_at: null },
    })
  await render(true, dark)
  const schedule = document.querySelector('[aria-labelledby="energy-entry-card-heading"]')
  expect([...schedule!.querySelectorAll('tr[data-row-key]')].map(row => row.getAttribute('data-row-key')))
    .toEqual(['饮用水码', '冰水码', '蒸汽码', '循环水码', '空气码', '电量'])
  expect(schedule!.textContent).toContain('蒸汽填报员')
  expect(schedule!.textContent).toContain('发送前一天')
  expect(document.querySelector<HTMLInputElement>('input[aria-label="电量每日发送时间"]')?.value).toBe('07:40')
  const send = document.querySelector<HTMLButtonElement>('button[aria-label="发送电量填报卡片"]')
  expect(send?.disabled).toBe(false)
  await act(async () => { send?.click(); await tick() })
  const dialog = document.querySelector('[role=dialog]')
  expect(dialog?.textContent).toContain('电量填报员')
  expect(dialog?.textContent).not.toContain('蒸汽填报员')
  await click('确认发送', dialog!)
  expect(dialog?.textContent).toContain('机器人暂不可用')
  const payload = vi.mocked(actions.sendEnergyEntryCard).mock.calls[0][0]
  expect(payload).toEqual({ dataset: '电量', reading_date: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/) })
  await click('确认发送', dialog!)
  expect(actions.sendEnergyEntryCard).toHaveBeenLastCalledWith(payload)
  expect(document.body.textContent).toContain('填报卡片已加入发送队列')
})

async function clearRecipient(dataset: '蒸汽码' | '电量') {
  const row = [...document.querySelectorAll('tr[data-row-key]')]
    .find(item => item.getAttribute('data-row-key') === dataset)
  const clear = row?.querySelector('.ant-select-clear')
  expect(clear).toBeDefined()
  await act(async () => clear?.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true })))
}

it('keeps an incomplete schedule unsaved and confirms discarding it before navigation', async () => {
  await render()
  await clearRecipient('电量')
  expect(document.body.textContent).toContain('请为设置了发送时间的表选择收件人')
  const save = [...document.querySelectorAll('button')].find(node => node.textContent === '保存填报计划')
  expect(save?.disabled).toBe(true)
  const unload = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(unload)
  expect(unload.defaultPrevented).toBe(true)

  const link = document.createElement('a')
  link.href = '#energy-entry-card-heading'
  document.body.append(link)
  await act(async () => link.click())
  expect(document.body.textContent).toContain('本次修改尚未保存')
  await click('继续编辑')
  expect(save?.disabled).toBe(true)
  await act(async () => link.click())
  await click('放弃并离开')
  expect(document.body.textContent).not.toContain('请为设置了发送时间的表选择收件人')
  expect(document.body.textContent).toContain('电量填报员')
  expect(actions.saveEnergyEntryCardSettings).not.toHaveBeenCalled()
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
  await click('保存填报计划')
  expect(document.body.textContent).toContain('版本已更新，请重试')
  expect(document.body.textContent).toContain('重新载入已保存计划')
  await click('保存填报计划')
  expect(actions.saveEnergyEntryCardSettings).toHaveBeenLastCalledWith(expect.objectContaining({
    version: 3,
    schedules: expect.arrayContaining([expect.objectContaining({ dataset: '蒸汽码', recipient_id: null })]),
  }))
  expect(document.body.textContent).toContain('填报计划已保存')
})
