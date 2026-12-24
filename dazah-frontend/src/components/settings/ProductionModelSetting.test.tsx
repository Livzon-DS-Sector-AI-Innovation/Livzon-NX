/* @vitest-environment happy-dom */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App, ConfigProvider } from 'antd'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { LLMConfig } from '@/actions/settings'
import ProductionModelSetting from './ProductionModelSetting'

const actions = vi.hoisted(() => ({ getProductionModel: vi.fn(), setProductionModel: vi.fn() }))
vi.mock('@/actions/settings-production-model', () => actions)
const local = { id: 'a', config_name: '内网连接', model_name: 'test-a', updated_at: 'stamp', is_active: false } as LLMConfig
const other = { ...local, id: 'b', config_name: '全局模型样例', model_name: 'test-b', is_active: true }
const bound = { ok: true, data: { status: 'bound', config_id: 'a', eligible_ids: ['a'] } }
const empty = { ok: true, data: { status: 'unbound', config_id: null, eligible_ids: ['a'] } }
const refresh = vi.fn()
let root: Root
let host: HTMLDivElement
beforeEach(() => {
  vi.resetAllMocks()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

async function render(result: object) {
  actions.getProductionModel.mockResolvedValue(result)
  await act(async () => root.render(<ConfigProvider theme={{ token: { motion: false } }}><App>
    <ProductionModelSetting configs={[other, local]} refresh={refresh} />
  </App></ConfigProvider>))
}
async function press(selector: string, event: 'click' | 'mousedown') {
  const target = document.querySelector<HTMLElement>(selector)
  expect(target, selector).toBeTruthy()
  await act(async () => { target?.dispatchEvent(new MouseEvent(event, { bubbles: true })) })
}

it('offers only eligible connections and saves an independent inactive configuration', async () => {
  await render(empty)
  expect(host.querySelector('button')?.disabled).toBe(true)
  await press('.ant-select', 'mousedown')
  expect(document.body.textContent).not.toContain('全局模型样例')
  expect(document.body.textContent).toContain('内网连接')
  await press('.ant-select-item-option', 'click')
  actions.setProductionModel.mockResolvedValue(bound)
  await press('section button', 'click')
  expect(actions.setProductionModel).toHaveBeenCalledWith({ config_id: 'a', updated_at: 'stamp' })
  expect(host.textContent).toContain('已绑定')
  expect(host.textContent).toContain('批号、罐号、日期和产量')
  expect(host.textContent).not.toContain('脱敏摘要')
  expect(host.textContent).toContain('不会切换到全局模型')
})

it.each([bound, empty])('shows the same scope boundaries before and after binding a production model', async result => {
  await render(result)
  expect(host.textContent).toContain('各产品按车间和工段隔离')
  expect(host.textContent).toContain('独立于全局模型')
  expect(host.textContent).not.toContain('103 车间')
  expect(host.textContent).not.toContain('L-苯丙氨酸')
  expect(actions.setProductionModel).not.toHaveBeenCalled()
})

it('clears a binding explicitly without changing the global activation', async () => {
  await render(bound)
  expect(host.textContent).toContain('内网连接')
  await press('.ant-select-clear', 'mousedown')
  expect(host.textContent).toContain('解除绑定')
  actions.setProductionModel.mockResolvedValue(empty)
  await press('section button', 'click')
  expect(actions.setProductionModel).toHaveBeenCalledWith({ config_id: null })
  expect(host.textContent).toContain('未绑定')
})

it('does not treat a failed load as an empty binding', async () => {
  await render({ ok: false, message: 'private' })
  expect(host.textContent).not.toContain('private')
  await press('section button', 'click')
  expect(refresh).toHaveBeenCalledOnce()
  expect(actions.setProductionModel).not.toHaveBeenCalled()
})

it('allows clearing an invalid binding and refreshes if a concurrent change was rejected', async () => {
  await render({ ok: true, data: { status: 'blocked', config_id: null, eligible_ids: [] } })
  expect(host.textContent).toContain('连接已失效')
  actions.setProductionModel.mockResolvedValue({ ok: false, message: '请刷新' })
  await press('section button', 'click')
  expect(refresh).toHaveBeenCalledOnce()
  expect(host.textContent).not.toContain('已绑定')
})
