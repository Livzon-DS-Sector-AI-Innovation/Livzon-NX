/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import { afterEach, expect, it, vi } from 'vitest'
import { getYieldGroup, saveYieldGroup } from '@/actions/production-yield-group'
import YieldGroupSettings from './YieldGroupSettings'

vi.mock('@/actions/production-yield-group', () => ({
  getYieldGroup: vi.fn(), saveYieldGroup: vi.fn(),
}))

const config = { chat_id: 'oc_demo', default_time: '23:30', app_ready: true, revision: null, app_id: 'cli_demo' }
afterEach(() => vi.resetAllMocks())

async function click(label: string) {
  const button = [...document.querySelectorAll('button')].find(el => el.textContent?.replace(/\s/g, '') === label)
  expect(button).toBeDefined()
  await act(async () => { button?.click() })
}

it.each([theme.defaultAlgorithm, theme.darkAlgorithm])('加载失败可重试，校验群 ID、确认变更并保存 (%#)', async (algorithm) => {
  const el = document.createElement('div')
  document.body.append(el)
  const root = createRoot(el)
  vi.mocked(getYieldGroup).mockResolvedValueOnce({ ok: false, message: '加载失败' })
    .mockResolvedValue({ ok: true, data: config })
  vi.mocked(saveYieldGroup).mockResolvedValueOnce({ ok: false, message: '保存失败' })
    .mockResolvedValue({ ok: true, data: config })
  try {
    await act(async () => root.render(<ConfigProvider theme={{ algorithm }}>
      <App><YieldGroupSettings product="DR" name="多拉菌素" /></App>
    </ConfigProvider>))
    await click('产量填报群')
    expect(document.body.textContent).toContain('加载失败')
    await click('重试')
    expect(document.body.textContent).toContain('按计划放罐时间发送')
    expect(document.body.textContent).not.toContain('最近修改')
    const input = document.querySelector<HTMLInputElement>('input[placeholder="oc_…"]')
    expect(input?.value).toBe('oc_demo')
    expect(document.querySelector<HTMLInputElement>('input[placeholder="cli_…"]')?.value).toBe('cli_demo')
    expect(document.querySelector<HTMLInputElement>('input[type="password"]')?.value).toBe('')
    async function fill(value: string) {
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(input, value)
        input?.dispatchEvent(new Event('input', { bubbles: true }))
      })
    }
    await fill('ou_wrong')
    await click('保存')
    expect(document.body.textContent).toContain('请输入以 oc_ 开头')
    await fill('oc_new')
    await click('保存')
    expect(saveYieldGroup).not.toHaveBeenCalled()
    await click('确认保存')
    expect(saveYieldGroup).toHaveBeenCalledWith('DR', {
      chat_id: 'oc_new', default_time: '23:30', push_time: null, revision: null, app_id: 'cli_demo',
    })
    expect(input?.value).toBe('oc_new')
    await click('保存')
    await click('确认保存')
    expect(saveYieldGroup).toHaveBeenCalledTimes(2)
  } finally {
    await act(async () => root.unmount())
    el.remove()
  }
})

it.each([
  { algorithm: theme.defaultAlgorithm, before: null, after: '14:00' },
  { algorithm: theme.darkAlgorithm, before: null, after: '14:00' },
  { algorithm: theme.defaultAlgorithm, before: '14:00', after: null },
  { algorithm: theme.darkAlgorithm, before: '14:00', after: null },
])('苯丙氨酸单独调整推送时间 $before → $after，保留已发正式卡 (%#)', async ({ algorithm, before, after }) => {
  const el = document.createElement('div')
  document.body.append(el)
  const root = createRoot(el)
  const data = {
    ...config, default_time: null, push_time: before, updated_by_name: '甲班',
    updated_at: '2026-12-21T01:15:00Z',
  }
  vi.mocked(getYieldGroup).mockResolvedValue({ ok: true, data })
  vi.mocked(saveYieldGroup).mockResolvedValue({ ok: true, data: { ...data, push_time: after } })
  try {
    await act(async () => root.render(<ConfigProvider theme={{ algorithm }}>
      <App><YieldGroupSettings product="FA" name="L-苯丙氨酸" /></App>
    </ConfigProvider>))
    await click('产量填报群')
    expect(document.body.textContent).toContain('填报卡推送时间')
    expect(document.body.textContent).toContain('最近修改')
    expect(document.body.textContent).toContain('甲班')
    expect(document.body.textContent).toContain('2026-12-21 09:15')
    expect(document.querySelector<HTMLInputElement>('input[placeholder="cli_…"]')?.value).toBe('cli_demo')
    expect(document.querySelector<HTMLInputElement>('input[placeholder="oc_…"]')?.value).toBe('oc_demo')
    const password = document.querySelector<HTMLInputElement>('input[type="password"]')
    expect(password?.value).toBe('')
    expect(password?.placeholder).toContain('已配置')
    const picker = document.querySelector<HTMLInputElement>('input[placeholder="跟随计划放罐时间"]')
    expect(picker?.value).toBe(before ?? '')
    if (after) {
      await act(async () => { picker?.click() })
      for (const [index, unit] of after.split(':').entries()) {
        const column = document.querySelectorAll('.ant-picker-time-panel-column')[index]
        const option = [...column.querySelectorAll<HTMLElement>('li')].find(item => item.textContent === unit)
        expect(option).toBeTruthy()
        await act(async () => { option?.click() })
      }
      await act(async () => { picker?.blur() })
    } else {
      const clear = picker?.closest('.ant-picker')?.querySelector<HTMLElement>('.ant-picker-clear')
      expect(clear).toBeTruthy()
      await act(async () => { clear?.click() })
    }
    expect(picker?.value).toBe(after ?? '')
    await click('保存')
    expect(document.body.textContent).toContain('已发出的正式卡仍可提交')
    await click('确认保存')
    expect(saveYieldGroup).toHaveBeenCalledWith('FA', {
      chat_id: 'oc_demo', default_time: null, push_time: after, revision: null, app_id: 'cli_demo',
    })
  } finally {
    await act(async () => root.unmount())
    el.remove()
  }
})
