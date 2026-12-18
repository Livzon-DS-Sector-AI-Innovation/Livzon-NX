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
      chat_id: 'oc_new', default_time: '23:30', revision: null, app_id: 'cli_demo',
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
