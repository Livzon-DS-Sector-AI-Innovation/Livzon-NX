// @vitest-environment happy-dom
import { act, StrictMode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { ConfigProvider, theme } from 'antd'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ReportingApps } from './ReportingApps'
import type { Flow } from './reportingConfig'

const initial: Flow = {
  version: 0, mode: '停用', notify_on_rejection: false, testers: [], alerts: [], general: [], major: [], exceptions: [],
  rejection_message: '', settings: {}, additions: [], workshops: [],
}
const app = { app_id: 'cli_mock', name: '测试应用' }
let root: Root

afterEach(async () => {
  await act(async () => root.unmount())
})

async function show(mode: 'new' | 'draft' | 'saved') {
  const onChange = vi.fn()
  const flow = mode === 'new' ? initial : { ...initial, apps: [app] }
  const host = document.createElement('div')
  root = createRoot(host)
  await act(async () => root.render(<StrictMode><ConfigProvider theme={{
    algorithm: mode === 'saved' ? theme.darkAlgorithm : theme.defaultAlgorithm, token: { motion: false },
  }}>
    <ReportingApps flow={flow} savedIds={mode === 'saved' ? [app.app_id] : []}
      secrets={mode === 'draft' ? { [app.app_id]: 'mock-pending' } : {}}
      usage={['初次核查', '车间派单']} onChange={onChange} />
  </ConfigProvider></StrictMode>))
  const open = () => act(async () => host.querySelector('button')?.click())
  await open()
  return { onChange, open }
}

function input(key: string) {
  const field = document.querySelector<HTMLInputElement>('#reporting-app_' + key)
  if (!field) throw new Error('找不到字段 ' + key)
  return field
}

async function type(key: string, value: string) {
  await act(async () => {
    const field = input(key)
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(field, value)
    field.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

async function click(label: string) {
  const button = Array.from(document.querySelectorAll('button')).find(b => b.textContent?.replace(/\s/g, '') === label)
  if (!button) throw new Error('找不到按钮 ' + label)
  await act(async () => button.click())
  // Ant Design 将同一字段的错误更新推迟到下一次事件循环。
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
}

async function expectValidation(...messages: string[]) {
  await vi.waitFor(async () => {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 5)) })
    for (const message of messages) expect(document.body.textContent).toContain(message)
  })
}

describe('隐患台账专属应用', () => {
  it('只向流程草稿传递一个应用，凭证与流程数据分开', async () => {
    const { onChange } = await show('new')
    expect(document.body.textContent).toContain('未配置')
    expect(document.body.textContent).toContain('车间派单')
    expect(document.body.textContent).toContain('保存流程')
    expect(document.body.textContent).toContain('保存流程后将锁定 App ID')
    expect(input('name').value).toBe('隐患台账上报')
    expect(input('secret').type).toBe('password')
    await type('app_id', ' cli_mock ')
    await type('secret', ' mock-new ')
    expect(document.body.textContent).not.toContain('mock-new')
    await click('应用到草稿')
    expect(onChange).toHaveBeenCalledWith({ apps: [{ name: '隐患台账上报', app_id: 'cli_mock' }] }, { cli_mock: 'mock-new' })
  })

  it('无效 ID、空白字段和超长密钥保留输入，修正后可提交', async () => {
    const { onChange } = await show('new')
    await type('name', '  ')
    await type('app_id', 'bad-id')
    await type('secret', ' ')
    await click('应用到草稿')
    expect(onChange).not.toHaveBeenCalled()
    await expectValidation('请输入应用名称', '有效 App ID', '请输入 App Secret')
    expect(input('app_id').value).toBe('bad-id')
    await type('name', app.name)
    await type('app_id', app.app_id)
    await type('secret', 'x'.repeat(513))
    await click('应用到草稿')
    expect(onChange).not.toHaveBeenCalled()
    await expectValidation('512')
    await type('secret', 'mock-fixed')
    await click('应用到草稿')
    expect(onChange).toHaveBeenCalledWith({ apps: [app] }, { cli_mock: 'mock-fixed' })
  })

  it('草稿密钥不回显，改用新 ID 须重新填写密钥', async () => {
    const { onChange } = await show('draft')
    expect(input('secret').value).toBe('')
    await type('app_id', 'cli_other')
    await click('应用到草稿')
    expect(onChange).not.toHaveBeenCalled()
    await type('app_id', app.app_id)
    await click('应用到草稿')
    expect(onChange).toHaveBeenCalledWith({ apps: [app] }, { cli_mock: 'mock-pending' })
  })

  it('已保存的 ID 不可改，取消不保留新密钥，留空保持原密钥', async () => {
    const { onChange, open } = await show('saved')
    expect(input('app_id').readOnly).toBe(true)
    await type('secret', 'mock-cancel')
    await click('取消')
    expect(onChange).not.toHaveBeenCalled()
    await open()
    expect(input('secret').value).toBe('')
    await type('name', '更名')
    await type('secret', 'mock-cleared')
    await type('secret', '')
    await click('应用到草稿')
    expect(onChange).toHaveBeenCalledWith({ apps: [{ ...app, name: '更名' }] }, {})
  })

  it('支持同一 App ID 更换密钥', async () => {
    const { onChange } = await show('saved')
    await type('secret', 'mock-rotation')
    await click('应用到草稿')
    expect(onChange).toHaveBeenCalledWith({ apps: [app] }, { cli_mock: 'mock-rotation' })
  })
})
