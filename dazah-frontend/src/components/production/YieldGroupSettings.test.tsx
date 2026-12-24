/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import { afterEach, expect, it, vi } from 'vitest'
import { getYieldGroup, saveYieldGroup } from '@/actions/production-yield-group'
import { runYieldCommand } from '@/actions/production-yield-cards'
import YieldGroupSettings from './YieldGroupSettings'

vi.mock('@/actions/production-yield-group', () => ({
  getYieldGroup: vi.fn(), saveYieldGroup: vi.fn(),
}))

vi.mock('@/actions/production-yield-cards', () => ({ getYieldRecords: vi.fn(), runYieldCommand: vi.fn() }))

const config = { allowed: true, connected: true, development: true, auto_send: true, active_count: 0, chat_id: 'oc_demo', default_time: '23:30', app_ready: true, revision: null, app_id: 'cli_demo' }
afterEach(() => vi.resetAllMocks())

async function click(label: string) {
  const button = [...document.querySelectorAll('button')].find(el => el.textContent?.replace(/\s/g, '') === label)
  expect(button).toBeDefined()
  await act(async () => { button?.click() })
}

it.each([
  { algorithm: theme.defaultAlgorithm, product: 'DR', name: '多拉菌素', development: false },
  { algorithm: theme.darkAlgorithm, product: 'FA', name: 'L-苯丙氨酸', development: true },
])('在产量填报群查看分类注意事项，不保存配置或发卡 ($product)', async ({ algorithm, product, name, development }) => {
  const el = document.createElement('div')
  document.body.append(el)
  const root = createRoot(el)
  vi.mocked(getYieldGroup).mockResolvedValue({ ok: true, data: { ...config, development } })
  try {
    await act(async () => root.render(<ConfigProvider theme={{ algorithm, token: { motion: false } }}>
      <App><YieldGroupSettings product={product} name={name} /></App>
    </ConfigProvider>))
    await click('产量填报群')
    const trigger = document.querySelector<HTMLButtonElement>('button[aria-label="产量填报注意事项"]')
    expect(trigger?.getAttribute('aria-expanded')).toBe('false')
    await act(async () => trigger?.click())
    expect(trigger?.getAttribute('aria-expanded')).toBe('true')
    const guide = document.querySelector<HTMLElement>('[aria-label="产量填报说明分类"]')
    // Ant Design 弹窗的外层禁用了鼠标事件，挂在该层的浮窗需要显式恢复。
    expect(guide?.closest<HTMLElement>('.ant-popover')?.style.pointerEvents).toBe('auto')
    expect(guide?.textContent).toContain('临时停发')
    expect(guide?.textContent).toContain('更换 App ID')
    expect(guide?.textContent).toContain('重复保存')
    const checkSection = async (label: string, details: string[]) => {
      const header = [...guide!.querySelectorAll<HTMLElement>('[aria-expanded]')].find(n => n.textContent === label)
      expect(header, label).toBeDefined()
      await act(async () => header?.click())
      expect(header?.getAttribute('aria-expanded')).toBe('true')
      for (const text of details) expect(guide?.textContent).toContain(text)
    }
    await checkSection('绑定与权限', ['检测连接', '发酵产量录入权限'])
    await checkSection('推送时间与放罐时刻', ['北京时间', product === 'DR' ? '多拉菌素必须设置' : '留空会跳过'])
    await checkSection('填写与入账', ['255', '提交人', '0 kg', '本次填写的备注', '不显示原备注'])
    await checkSection('提醒与有效期', ['24 小时', '72 小时', '7 天', product === 'DR' ? '计划放罐时刻' : '2 小时'])
    await checkSection('查记录、补发与撤销', ['仅看可补发', '单批补发', '90 天', '10 分钟'])
    await checkSection('重复卡片与测试', ['测试群', '重复卡片'])
    expect(guide?.textContent).toContain('发送测试卡片')
    expect(guide?.textContent).toContain('最长有效 24 小时')
    expect(guide?.textContent).toContain('不计入')
    expect(guide?.textContent?.includes('【开发测试】')).toBe(development)
    expect(guide?.textContent).not.toContain('oc_demo')
    expect(guide?.textContent).not.toContain('cli_demo')
    await act(async () => trigger?.click())
    expect(trigger?.getAttribute('aria-expanded')).toBe('false')
    expect(document.querySelector<HTMLInputElement>('input[placeholder="oc_…"]')?.value).toBe('oc_demo')
    expect(saveYieldGroup).not.toHaveBeenCalled()
    expect(runYieldCommand).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
    el.remove()
  }
})

it.each([
  { development: true, algorithm: theme.defaultAlgorithm },
  { development: false, algorithm: theme.defaultAlgorithm },
  { development: false, algorithm: theme.darkAlgorithm },
])('确认群和产品后才试发，取消不发送，开发环境 $development (%#)', async ({ development, algorithm }) => {
  vi.stubGlobal('crypto', { getRandomValues: crypto.getRandomValues.bind(crypto) })
  const el = document.createElement('div')
  document.body.append(el)
  const root = createRoot(el)
  vi.mocked(getYieldGroup).mockResolvedValue({ ok: true, data: { ...config, development, revision: 'saved' } })
  vi.mocked(runYieldCommand).mockResolvedValue({ ok: true, data: '完成' })
  try {
    await act(async () => root.render(<ConfigProvider theme={{ algorithm, token: { motion: false } }}>
      <App><YieldGroupSettings product="FA" name="苯丙氨酸" /></App>
    </ConfigProvider>))
    await click('产量填报群')
    await click('检测连接')
    await click('发送测试卡片')
    const dialog = document.querySelector('.ant-modal-confirm')
    expect(dialog?.textContent).toContain('苯丙氨酸')
    expect(dialog?.textContent).toContain(development ? '测试群' : '正式填报群')
    expect(dialog?.textContent).toContain('尾号 demo')
    expect(dialog?.textContent).toContain('群成员')
    expect(dialog?.textContent).toContain('不计入')
    expect(dialog?.textContent).not.toContain('oc_demo')
    const cancel = [...(dialog?.querySelectorAll('button') ?? [])].find(button => button.textContent?.replace(/\s/g, '') === '取消')
    expect(cancel).toBeDefined()
    await act(async () => cancel?.click())
    await click('发送测试卡片')
    expect(runYieldCommand).toHaveBeenCalledTimes(1)
    await click('发送')
    const calls = vi.mocked(runYieldCommand).mock.calls.map(([, cmd]) => cmd)
    expect(calls.map(cmd => cmd.action)).toEqual(['check', 'trial'])
    expect(calls[0].request_id).not.toBe(calls[1].request_id)
    expect(calls[1]).toMatchObject({ action: 'trial', revision: 'saved', batch: '' })
    expect(saveYieldGroup).not.toHaveBeenCalled()
  } finally {
    vi.unstubAllGlobals()
    await act(async () => root.unmount())
    el.remove()
  }
})

it.each([false, true])('正式群试发失败或未绑定时不会改配置或发正式卡，允许试发 %s', async allowed => {
  const el = document.createElement('div')
  document.body.append(el)
  const root = createRoot(el)
  vi.mocked(getYieldGroup).mockResolvedValue({ ok: true, data: {
    ...config, development: false, chat_id: allowed ? 'oc_demo' : '', allowed, revision: 'saved',
  } })
  vi.mocked(runYieldCommand).mockResolvedValue({ ok: false, message: '暂无可试填批次' })
  try {
    await act(async () => root.render(<App><YieldGroupSettings product="FA" name="苯丙氨酸" /></App>))
    await click('产量填报群')
    const button = [...document.querySelectorAll('button')].find(b => b.textContent === '发送测试卡片')
    expect(button?.disabled).toBe(!allowed)
    await click('发送测试卡片')
    if (allowed) {
      await click('发送')
      expect(document.body.textContent).toContain('暂无可试填批次')
      expect(vi.mocked(runYieldCommand).mock.calls.map(([, cmd]) => cmd.action)).toEqual(['trial'])
    } else {
      expect(document.body.textContent).not.toContain('确认发送测试卡片')
      expect(runYieldCommand).not.toHaveBeenCalled()
    }
    expect(saveYieldGroup).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
    el.remove()
  }
})

it.each([theme.defaultAlgorithm, theme.darkAlgorithm])('加载失败可重试，校验群 ID、确认变更并保存 (%#)', async (algorithm) => {
  const el = document.createElement('div')
  document.body.append(el)
  const root = createRoot(el)
  vi.mocked(getYieldGroup).mockResolvedValueOnce({ ok: false, message: '加载失败' })
    .mockResolvedValue({ ok: true, data: { ...config, revision: 'saved' } })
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
    expect(document.body.textContent).toContain('自动推送')
    expect(document.body.textContent).toContain('检测连接')
    expect(document.body.textContent).toContain('发送测试卡片')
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
    await click('发送测试卡片')
    expect(document.body.textContent).toContain('请先保存新的应用和群配置')
    expect(runYieldCommand).not.toHaveBeenCalled()
    await click('保存')
    expect(saveYieldGroup).not.toHaveBeenCalled()
    await click('确认保存')
    expect(saveYieldGroup).toHaveBeenCalledWith('DR', {
      chat_id: 'oc_new', default_time: '23:30', push_time: null, revision: 'saved', app_id: 'cli_demo',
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
