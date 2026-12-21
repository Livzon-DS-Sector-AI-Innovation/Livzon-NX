/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import { afterEach, expect, it, vi } from 'vitest'
import { getYieldRecords, runYieldCommand } from '@/actions/production-yield-cards'
import YieldRecords from './YieldRecords'

vi.mock('@/actions/production-yield-cards', () => ({ getYieldRecords: vi.fn(), runYieldCommand: vi.fn() }))
const time = '2026-12-19T10:00:00'
const row = { batch: 'FA-TEST', tank: 'A123', status: '待填报', reason: '', planned_at: time,
  push_at: time, sent_at: time, expires_at: time, key: 'abc', submitted_at: null,
  submitter: '', quantity: null, retry_at: null, last_reminder: null, active: true, can_send: true,
  reported: false, resend_block_reason: '' }
const data = { revision: 'test', connected: true, development: true, allowed: true, auto_send: false,
  more: false, group_suffix: 'demo', rows: [row, { ...row, batch: 'FA-DONE', status: '已填报',
    quantity: 0, submitter: '模拟', active: false, can_send: false, reported: true,
    resend_block_reason: '已录入产量，无需补发' }],
  events: [{ kind: '手动补发', actor: '甲', batch: row.batch, occurred_at: time, note: '核对', tank: 'A123', environment: 'development' }] }

afterEach(() => {
  vi.unstubAllGlobals()
  vi.resetAllMocks()
})

async function click(label: string) {
  const button = Array.from(document.querySelectorAll('button')).find(b => b.textContent?.replace(/\s/g, '') === label)
  expect(button, label).toBeDefined()
  await act(async () => button?.click())
}

it.each([theme.defaultAlgorithm, theme.darkAlgorithm])('操作入口、已录零产量及单批记录 (%#)', async algorithm => {
  const el = document.createElement('div')
  document.body.append(el)
  const root = createRoot(el)
  vi.mocked(getYieldRecords).mockResolvedValue({ ok: true, data })
  vi.mocked(runYieldCommand).mockResolvedValue({ ok: true, data: '完成' })
  try {
    await act(async () => root.render(<ConfigProvider theme={{ algorithm }}>
      <App><YieldRecords product="FA" /></App></ConfigProvider>))
    await click('产量填报管理')
    expect(document.body.textContent).toContain('0.00')
    expect(document.body.textContent).toContain('自动推送未运行')
    expect(document.body.textContent).toContain('撤销')
    expect(document.body.textContent).toContain('提醒')
    await click('单批补发')
    expect(runYieldCommand).not.toHaveBeenCalled()
    await click('确认补发')
    expect(runYieldCommand).toHaveBeenCalledWith('FA', expect.objectContaining({
      action: 'resend', expected_key: row.key, batch: row.batch, planned_at: time, revision: 'test',
    }))
    await click('FA-TEST')
    expect(getYieldRecords).toHaveBeenLastCalledWith('FA', row.batch)
    expect(document.body.textContent).toContain('手动补发')
  } finally {
    await act(async () => root.unmount())
    el.remove()
  }
})

it('浏览器没有 randomUUID 时仍能确认补发并发送独立的请求编号', async () => {
  vi.stubGlobal('crypto', { getRandomValues: crypto.getRandomValues.bind(crypto) })
  const el = document.createElement('div')
  document.body.append(el)
  const root = createRoot(el)
  vi.mocked(getYieldRecords).mockResolvedValue({ ok: true, data })
  vi.mocked(runYieldCommand).mockResolvedValue({ ok: true, data: '完成' })
  try {
    await act(async () => root.render(<App><YieldRecords product="FA" /></App>))
    await click('产量填报管理')
    await click('单批补发')
    await click('确认补发')
    const request = vi.mocked(runYieldCommand).mock.calls[0][1]
    expect(request.request_id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i)
  } finally {
    await act(async () => root.unmount())
    el.remove()
  }
})

it('快捷筛选使用填报状态，保留置灰原因和单批操作，区分无权查看产量和未填报', async () => {
  const el = document.createElement('div')
  document.body.append(el)
  const root = createRoot(el)
  vi.mocked(getYieldRecords).mockResolvedValue({ ok: true, data: {
    ...data, rows: [
      { ...row, status: '已过期', reason: '已超过填报截止时间', active: false },
      { ...row, batch: 'FA-LATER', status: '待发送', active: false, can_send: false,
        resend_block_reason: '未到计划放罐时间' },
      { ...data.rows[1], quantity: null, submitter: '' },
    ],
  } })
  const filter = async (label: string) => {
    const option = Array.from(document.querySelectorAll('label')).find(l => l.textContent === label)
    expect(option).toBeDefined()
    await act(async () => option?.querySelector('input')?.click())
  }
  const rows = () => document.querySelector('tbody')?.textContent
  try {
    await act(async () => root.render(<App><YieldRecords product="FA" products={['FA', 'DR']} /></App>))
    await click('产量填报管理')
    expect(document.body.textContent).toContain('原因说明')
    expect(rows()).toContain('已超过填报截止时间')
    expect(rows()).toContain('FA-DONE')
    const disabled = document.querySelector('[aria-label="无法单批补发，未到计划放罐时间"]')
    expect(disabled?.querySelector('button')?.disabled).toBe(true)
    await act(async () => disabled?.querySelector('button')?.click())
    expect(document.body.textContent).not.toContain('确认补发')
    await filter('仅看未填报')
    expect(rows()).not.toContain('FA-DONE')
    expect(rows()).toContain('FA-LATER')
    await filter('仅看可补发')
    expect(rows()).not.toContain('FA-LATER')
    expect(rows()).toContain('FA-TEST')
    await filter('全部批次')
    expect(rows()).toContain('FA-DONE')
    expect(runYieldCommand).not.toHaveBeenCalled()
    expect(getYieldRecords).toHaveBeenCalledTimes(1)
  } finally {
    await act(async () => root.unmount())
    el.remove()
  }
})

it('区分无绑定、无匹配和刷新失败，不保留过期的可补发行', async () => {
  const el = document.createElement('div')
  document.body.append(el)
  const root = createRoot(el)
  vi.mocked(getYieldRecords)
    .mockResolvedValueOnce({ ok: true, data: { ...data, group_suffix: '', rows: [] } })
    .mockResolvedValueOnce({ ok: true, data: { ...data, rows: [data.rows[1]] } })
    .mockResolvedValueOnce({ ok: true, data })
    .mockResolvedValueOnce({ ok: false, message: '暂无查看权限' })
  try {
    await act(async () => root.render(<App><YieldRecords product="FA" /></App>))
    await click('产量填报管理')
    expect(document.body.textContent).toContain('尚未绑定产量填报群')
    await click('刷新')
    await act(async () => document.querySelector<HTMLInputElement>('input[value="resend"]')?.click())
    expect(document.body.textContent).toContain('暂无匹配批次')
    await click('刷新')
    expect(document.body.textContent).toContain('FA-TEST')
    expect(document.body.textContent).not.toContain('FA-DONE')
    await click('刷新')
    expect(document.body.textContent).toContain('暂无查看权限')
    expect(document.body.textContent).not.toContain('单批补发')
    expect(document.body.textContent).not.toContain('FA-TEST')
    expect(runYieldCommand).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
    el.remove()
  }
})
