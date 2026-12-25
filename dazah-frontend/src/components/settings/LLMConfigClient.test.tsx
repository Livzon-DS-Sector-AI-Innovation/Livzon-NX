/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App, ConfigProvider } from 'antd'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import LLMConfigClient from './LLMConfigClient'

vi.mock('@/actions/settings-production-model', () => ({
  getProductionModel: async () => ({ ok: true, data: { status: 'unbound', eligible_ids: [], config_id: null } }),
}))

const actions = vi.hoisted(() => ({
  getLLMConfigs: vi.fn(), createLLMConfig: vi.fn(), updateLLMConfig: vi.fn(),
  deleteLLMConfig: vi.fn(), testLLMConnection: vi.fn(), testLLMConfig: vi.fn(), probeLLMConfig: vi.fn(),
}))
vi.mock('@/actions/settings', () => actions)
vi.mock('next/navigation', () => ({ useRouter: () => ({ back: vi.fn() }) }))

const prior = {
  id: 'config-1', config_name: '示例配置', api_base_url: 'https://provider.example.test/v1',
  model_name: 'fixture-model', is_active: false, temperature: 0, timeout_seconds: 30, notes: '', capabilities: [],
}
const technicalError = 'TypeError: internal model adapter'
const expected = '操作未完成，请稍后重试'
let host: HTMLDivElement
let root: Root

beforeEach(async () => {
  vi.resetAllMocks()
  actions.getLLMConfigs.mockResolvedValue({ data: [prior] })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  await act(async () => root.render(
    <ConfigProvider theme={{ token: { motion: false } }}><App><LLMConfigClient /></App></ConfigProvider>,
  ))
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

function button(label: string) {
  return Array.from(document.querySelectorAll('button')).find(el => el.textContent?.replace(/\s/g, '') === label)
}

async function click(element?: HTMLButtonElement | null) {
  expect(element?.disabled).toBe(false)
  await act(async () => element?.click())
}

it('centers the configuration dialog and keeps the actions outside the scrolling form', async () => {
  expect(host.textContent).toContain('生产管理 · 智能分析')
  expect(host.textContent).toContain('暂时没有可绑定的内部模型')
  expect(host.textContent).toContain('模型名称和接口地址')
  await click(button('新建配置'))
  const dialog = document.querySelector('[role="dialog"]')
  expect(dialog?.closest('.ant-modal-centered')).toBeTruthy()
  const body = dialog?.querySelector<HTMLElement>('.ant-modal-body')
  expect(body?.style.overflowY).toBe('auto')
  expect(body?.querySelector('form')).toBeTruthy()
  expect(button('保存')?.closest('.ant-modal-footer')).toBeTruthy()
})

it('reports probe and connection errors without refreshing or modifying a saved configuration', async () => {
  actions.testLLMConnection.mockRejectedValueOnce(new Error(technicalError))
  actions.testLLMConfig.mockRejectedValueOnce(new Error(technicalError))
  await click(button('测试连接'))
  expect(actions.testLLMConnection).toHaveBeenCalledOnce()
  expect(document.body.textContent).toContain(expected)
  const probe = host.querySelector('tbody [aria-label="api"]')?.closest('button')
  await click(probe)
  expect(actions.testLLMConfig).toHaveBeenCalledWith(prior.id)
  expect(actions.getLLMConfigs).toHaveBeenCalledOnce()
  expect(actions.updateLLMConfig).not.toHaveBeenCalled()
  expect(host.textContent).toContain(prior.config_name)
  expect(document.body.textContent).not.toContain(technicalError)
})

it('keeps the editor open after a rejected save and an unsuccessful draft probe', async () => {
  actions.updateLLMConfig.mockRejectedValueOnce(new Error(technicalError))
  actions.probeLLMConfig.mockRejectedValueOnce(new Error(technicalError))
  await click(host.querySelector('tbody [aria-label="edit"]')?.closest('button'))
  await click(button('保存'))
  expect(actions.updateLLMConfig).toHaveBeenCalledWith(prior.id, expect.objectContaining({ model_name: prior.model_name }))
  expect(actions.updateLLMConfig.mock.calls[0][1]).not.toHaveProperty('api_key')
  expect(document.body.textContent).toContain(expected)

  const draftValue = 'fixture-only-value'
  const key = document.querySelector<HTMLInputElement>('#api_key')
  expect(key).not.toBeNull()
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(key, draftValue)
    key?.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await click(button('测试URL'))
  expect(actions.probeLLMConfig).toHaveBeenCalledWith({
    probe_type: 'url', api_base_url: prior.api_base_url, api_key: draftValue, model_name: null, timeout_seconds: 30,
  })
  expect(document.body.textContent).toContain(expected)
  expect(document.body.textContent).not.toContain(technicalError)
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('编辑 LLM 配置')
  expect(actions.getLLMConfigs).toHaveBeenCalledOnce()
})


it.each(['text', 'partial'])('refreshes verified text tags after a %s probe', async mode => {
  expect(host.textContent).toContain('待检测')
  const status = mode === 'partial' ? 'partial' : 'ok'
  const detail = mode === 'partial' ? '文本检测通过，图片能力未确认。' : '模型连接正常'
  actions.getLLMConfigs.mockResolvedValueOnce({ data: [{ ...prior, capabilities: ['text', 'document'] }] })
  if (mode === 'partial') {
    actions.testLLMConfig.mockResolvedValueOnce({ data: { status, detail } })
    await click(host.querySelector('tbody [aria-label="api"]')?.closest('button'))
    expect(document.querySelector('.ant-message-info')?.textContent).toContain('图片能力未确认')
  } else {
    actions.testLLMConnection.mockResolvedValueOnce({ data: { status, detail } })
    await click(button('测试连接'))
  }
  expect(actions.getLLMConfigs).toHaveBeenCalledTimes(2)
  expect(host.textContent).not.toContain('待检测')
  expect(host.textContent).toContain('文本')
  expect(host.textContent).toContain('文档')
  expect(host.textContent).not.toContain('图片 / 视觉')
  expect(actions.updateLLMConfig).not.toHaveBeenCalled()
})
