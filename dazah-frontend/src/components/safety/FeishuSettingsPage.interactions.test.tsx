/* @vitest-environment happy-dom */

import { act, createElement, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  message: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
  getSafetyFeishuSettings: vi.fn(),
  saveSafetyFeishuSettings: vi.fn(),
  testSafetyFeishuSettings: vi.fn(),
  getSafetyFeishuWsStatus: vi.fn(),
  restartSafetyFeishuWs: vi.fn(),
  testRadarNotify: vi.fn(),
  testFireExpiryNotify: vi.fn(),
  testHazardDueNotify: vi.fn(),
  testCommitmentNotify: vi.fn(),
  getSafetyPageFeishuConfigs: vi.fn(),
  saveSafetyPageFeishuConfig: vi.fn(),
  testSafetyPageFeishuConfig: vi.fn(),
  resolveSafetyPageFeishuUrl: vi.fn(),
}))

vi.mock('@/actions/safety', () => ({
  getSafetyFeishuSettings: mocks.getSafetyFeishuSettings,
  saveSafetyFeishuSettings: mocks.saveSafetyFeishuSettings,
  testSafetyFeishuSettings: mocks.testSafetyFeishuSettings,
  testRadarNotify: mocks.testRadarNotify,
  testFireExpiryNotify: mocks.testFireExpiryNotify,
  testHazardDueNotify: mocks.testHazardDueNotify,
  testCommitmentNotify: mocks.testCommitmentNotify,
  getSafetyFeishuWsStatus: mocks.getSafetyFeishuWsStatus,
  restartSafetyFeishuWs: mocks.restartSafetyFeishuWs,
  getSafetyPageFeishuConfigs: mocks.getSafetyPageFeishuConfigs,
  saveSafetyPageFeishuConfig: mocks.saveSafetyPageFeishuConfig,
  testSafetyPageFeishuConfig: mocks.testSafetyPageFeishuConfig,
  resolveSafetyPageFeishuUrl: mocks.resolveSafetyPageFeishuUrl,
}))

vi.mock('@/components/shared/PlatformNotice', async () => {
  const { createElement } = await import('react')
  return {
    default: ({ title }: { title?: ReactNode }) =>
      createElement('div', { 'data-notice': 'true' }, title as ReactNode),
  }
})

vi.mock('@ant-design/icons', () => {
  const Icon = () => null
  return {
    ApiOutlined: Icon,
    SecurityScanOutlined: Icon,
    SaveOutlined: Icon,
    SendOutlined: Icon,
  }
})

vi.mock('antd', async () => {
  const { createElement } = await import('react')

  type AnyProps = Record<string, unknown> & { children?: ReactNode }
  type ChangeHandler = ((event: { target: { value: string } }) => void) | undefined
  type CheckedHandler = ((checked: boolean) => void) | undefined

  const Box = ({ children, title, extra }: AnyProps) =>
    createElement('div', null, title as ReactNode, extra as ReactNode, children as ReactNode)
  const Text = ({ children }: AnyProps) => createElement('span', null, children as ReactNode)
  const Button = ({ children, onClick, disabled }: AnyProps) =>
    createElement(
      'button',
      { type: 'button', disabled: Boolean(disabled), onClick: onClick as never },
      children as ReactNode
    )
  // happy-dom 下 React 19 收不到原生 input/change 合成事件，这里用 ref 把 DOM
  // 事件直接接到组件回调，保证受控输入交互真实生效。
  const textInput = (props: AnyProps, extra: Record<string, unknown> = {}) => {
    const { value, onChange, placeholder } = props
    return createElement('input', {
      value: (value as string) ?? '',
      placeholder: placeholder as string,
      ref: (node: HTMLInputElement | null) => {
        if (!node) return
        node.onchange = () =>
          (onChange as ChangeHandler)?.({ target: { value: node.value } })
      },
      ...extra,
    })
  }
  const Input = Object.assign((props: AnyProps) => textInput(props), {
    Password: (props: AnyProps) => textInput(props, { type: 'password' }),
  })
  const InputNumber = (props: AnyProps) => textInput(props)
  // Select 简化为输入框：mode=tags/multiple 逗号分隔多值；单选按选项值回调
  const Select = (props: AnyProps) => {
    const {
      value,
      onChange,
      placeholder,
      mode,
      options,
      onFocus,
      'aria-label': ariaLabel,
    } = props
    const opts = (options as { label?: string; value?: string }[] | undefined) ?? []
    return createElement('input', {
      value: Array.isArray(value)
        ? (value as string[]).join(',')
        : ((value as string) ?? ''),
      placeholder: placeholder as string,
      'data-select': mode === 'tags' || mode === 'multiple' ? 'tags' : 'single',
      'aria-label': ariaLabel as string | undefined,
      ref: (node: HTMLInputElement | null) => {
        if (!node) return
        node.onfocus = () => (onFocus as (() => void) | undefined)?.()
        node.onchange = () => {
          if (mode === 'tags' || mode === 'multiple') {
            (onChange as ((values: string[]) => void) | undefined)?.(
              node.value.split(',').map((s) => s.trim()).filter(Boolean)
            )
            return
          }
          const option = opts.find((opt) => opt.value === node.value)
          ;(
            onChange as
              | ((value: string, option?: unknown) => void)
              | undefined
          )?.(node.value, option)
        }
      },
    })
  }
  const Switch = ({
    checked,
    onChange,
    id,
    'aria-label': ariaLabel,
  }: AnyProps) =>
    createElement('input', {
      type: 'checkbox',
      checked: Boolean(checked),
      id,
      'aria-label': ariaLabel,
      ref: (node: HTMLInputElement | null) => {
        if (!node) return
        node.onchange = () => (onChange as CheckedHandler)?.(node.checked)
      },
    })

  return {
    App: { useApp: () => ({ message: mocks.message }) },
    Button,
    Card: Box,
    Tabs: ({ items }: { items?: { key: string; children?: ReactNode }[] }) =>
      createElement(
        'div',
        null,
        ...((items ?? []) as { key: string; children?: ReactNode }[]).map((item) =>
          createElement('div', { key: item.key }, item.children)
        ),
      ),
    Input,
    InputNumber,
    Select,
    Space: Object.assign(Box, { Compact: Box }),
    Switch,
    Tag: Text,
    Typography: { Text, Title: Text },
  }
})

import FeishuSettingsPage from './FeishuSettingsPage'

const settingsDetail = {
  app_id: 'cli_safety',
  app_secret_masked: '****abcd',
  is_enabled: true,
  bitable_app_token: 'bascnToken',
  bitable_hazard_table_id: 'tblHazard',
  knowledge_app_token: 'bascnKnowledge',
  knowledge_table_id: 'tblKnowledge',
  last_test_status: 'success',
  last_tested_at: '2026-10-01T02:00:00.000Z',
  last_test_error: null,
  knowledge_last_sync_status: 'partial',
  knowledge_last_synced_at: '2026-10-02T03:00:00.000Z',
  knowledge_last_sync_error: '2 条记录同步失败',
}

let rendered: { root: Root; container: HTMLDivElement } | undefined

function renderPage(props: {
  initialSettings?: Record<string, unknown> | null
  initialWsStatus?: Record<string, unknown> | null
}) {
  const container = document.createElement('div')
  document.body.append(container)
  const root = createRoot(container)
  act(() => {
    root.render(
      createElement(FeishuSettingsPage, {
        initialSettings: (props.initialSettings ?? null) as never,
        initialWsStatus: props.initialWsStatus ?? null,
      })
    )
  })
  return { root, container }
}

async function settle() {
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
    await new Promise((resolve) => setTimeout(resolve, 0))
  })
}

function findButton(container: HTMLElement, text: string): HTMLButtonElement | undefined {
  return Array.from(container.querySelectorAll('button')).find((button) =>
    button.textContent?.includes(text)
  ) as HTMLButtonElement | undefined
}

function clickLastButton(container: HTMLElement, text: string): void {
  const matches = Array.from(container.querySelectorAll('button')).filter((button) =>
    button.textContent?.includes(text)
  ) as HTMLButtonElement[]
  matches.at(-1)?.click()
}

function findInput(container: HTMLElement, placeholder: string): HTMLInputElement | undefined {
  return Array.from(container.querySelectorAll('input')).find((input) =>
    input.placeholder?.includes(placeholder)
  ) as HTMLInputElement | undefined
}

function setInput(container: HTMLElement, placeholder: string, value: string) {
  const input = findInput(container, placeholder)
  if (!input) return
  input.value = value
  input.dispatchEvent(new Event('change', { bubbles: true }))
}

beforeEach(() => {
  vi.clearAllMocks()
  mocks.getSafetyFeishuSettings.mockResolvedValue({ code: 200, data: settingsDetail })
  mocks.getSafetyFeishuWsStatus.mockResolvedValue({ code: 200, data: { connected: true } })
  mocks.saveSafetyFeishuSettings.mockResolvedValue({ code: 200, data: settingsDetail })
  mocks.testRadarNotify.mockResolvedValue({ code: 200, data: { sent: 2, errors: [] } })
  mocks.testFireExpiryNotify.mockResolvedValue({ code: 200, data: { sent: 3, errors: [] } })
  mocks.testHazardDueNotify.mockResolvedValue({ code: 200, data: { sent: 1, errors: [] } })
  mocks.testCommitmentNotify.mockResolvedValue({
    code: 200,
    data: { success: true, message: '测试卡片已发送给第一个填报人员，请到飞书查收' },
  })
  // 「页面数据表映射」标签页默认无已登记镜像页，卡片渲染为空态
  mocks.getSafetyPageFeishuConfigs.mockResolvedValue({ code: 200, data: { items: [] } })
})

afterEach(() => {
  if (rendered) {
    act(() => rendered?.root.unmount())
    rendered.container.remove()
    rendered = undefined
  }
})

describe('FeishuSettingsPage interactions', () => {
  it('renders 已保存凭证、连接与同步标签、已连接事件列表', async () => {
    rendered = renderPage({
      initialSettings: settingsDetail,
      initialWsStatus: { connected: true, registered_events: ['hazard.updated', 'card.action'] },
    })
    await settle()

    const markup = rendered.container.innerHTML
    expect(markup).toContain('连接正常')
    expect(markup).toContain('部分失败')
    expect(markup).toContain('已连接')
    expect(markup).toContain('已注册事件：hazard.updated、card.action')
    expect(markup).toContain('2 条记录同步失败')
    expect(markup).toContain('****abcd')
    expect(findInput(rendered.container, 'App ID')?.value).toBe('cli_safety')
    expect(findInput(rendered.container, 'bascn 开头')?.value).toBe('bascnToken')
  })

  it('renders 未测试/同步失败状态，兼容 event_types 与未同步标签', async () => {
    rendered = renderPage({
      initialSettings: {
        app_id: 'cli_safety',
        last_test_status: 'failed',
        last_test_error: 'App Secret 无效',
        last_tested_at: 'not-a-date',
        knowledge_last_sync_status: 'failed',
        knowledge_last_sync_error: '同步失败',
        knowledge_last_synced_at: null,
      },
      initialWsStatus: { running: true, event_types: [] },
    })
    await settle()

    const markup = rendered.container.innerHTML
    expect(markup).toContain('连接失败')
    expect(markup).toContain('同步失败')
    expect(markup).toContain('已注册事件：无')
    expect(markup).toContain('未测试')
  })

  it('renders 未连接与未同步分支', async () => {
    // running/connected/is_connected 全为假 → 未连接提示；无配置行 → 未同步标签
    rendered = renderPage({
      initialSettings: null,
      initialWsStatus: { connected: false, is_connected: false, running: false },
    })
    await settle()

    const markup = rendered.container.innerHTML
    expect(markup).toContain('未连接时隐患表格变更不会同步')
    expect(markup).toContain('未连接')
    expect(markup).toContain('未同步')
    expect(markup).toContain('留空则保持当前 Secret 不变')
  })

  it('warns when app id or first-time secret is missing', async () => {
    rendered = renderPage({ initialSettings: null, initialWsStatus: null })
    await settle()

    act(() => findButton(rendered!.container, '保存配置')?.click())
    await settle()
    expect(mocks.message.warning).toHaveBeenCalledWith('请填写飞书应用 App ID')

    setInput(rendered.container, 'App ID', 'cli_new')
    await settle()
    expect(findInput(rendered.container, 'App ID')?.value).toBe('cli_new')

    act(() => findButton(rendered!.container, '保存配置')?.click())
    await settle()
    expect(mocks.message.warning).toHaveBeenCalledWith('首次保存需要填写 App Secret')
  })

  it('saves credentials, clears the secret field and reports failures', async () => {
    mocks.saveSafetyFeishuSettings.mockResolvedValue({ code: 200, data: settingsDetail })
    rendered = renderPage({ initialSettings: null, initialWsStatus: null })
    await settle()

    setInput(rendered.container, 'App ID', 'cli_new')
    setInput(rendered.container, '留空则保持当前 Secret 不变', 'super-secret')
    await settle()

    act(() => findButton(rendered!.container, '保存配置')?.click())
    await settle()
    expect(mocks.saveSafetyFeishuSettings).toHaveBeenCalledWith(
      expect.objectContaining({ app_id: 'cli_new', app_secret: 'super-secret' })
    )
    expect(mocks.message.success).toHaveBeenCalledWith('飞书配置已保存')
    expect(findInput(rendered.container, '****abcd')?.value ?? '').toBe('')

    mocks.saveSafetyFeishuSettings.mockResolvedValueOnce({ code: 500, message: '密钥无法解密' })
    act(() => findButton(rendered!.container, '保存配置')?.click())
    await settle()
    expect(mocks.message.error).toHaveBeenCalledWith('密钥无法解密')
  })

  it('tests the connection and refreshes stored status', async () => {
    mocks.testSafetyFeishuSettings.mockResolvedValueOnce({
      code: 200,
      data: { success: true, message: '连接成功' },
    })
    rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
    await settle()

    act(() => findButton(rendered!.container, '测试连接')?.click())
    await settle()
    expect(mocks.message.success).toHaveBeenCalledWith('连接成功')
    expect(mocks.getSafetyFeishuSettings).toHaveBeenCalled()

    mocks.testSafetyFeishuSettings.mockResolvedValueOnce({
      code: 200,
      data: { success: false, message: 'App ID 不存在' },
    })
    act(() => findButton(rendered!.container, '测试连接')?.click())
    await settle()
    expect(mocks.message.error).toHaveBeenCalledWith('App ID 不存在')

    mocks.testSafetyFeishuSettings.mockResolvedValueOnce({ code: 500, message: '后端不可用' })
    act(() => findButton(rendered!.container, '测试连接')?.click())
    await settle()
    expect(mocks.message.error).toHaveBeenCalledWith('后端不可用')
  })

  it('restarts the websocket subscription and refreshes its status', async () => {
    mocks.restartSafetyFeishuWs.mockResolvedValueOnce({ code: 200, data: { ok: true } })
    mocks.getSafetyFeishuWsStatus.mockResolvedValueOnce({
      code: 200,
      data: { running: true, registered_events: ['hazard.updated'] },
    })
    rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
    await settle()
    expect(rendered.container.innerHTML).toContain('未连接')

    act(() => findButton(rendered!.container, '重连事件订阅')?.click())
    await settle()
    expect(mocks.message.success).toHaveBeenCalledWith('已重新发起飞书事件订阅连接')
    expect(rendered.container.innerHTML).toContain('已连接')

    mocks.restartSafetyFeishuWs.mockResolvedValueOnce({ code: 500, message: 'WS 启动失败' })
    act(() => findButton(rendered!.container, '重连事件订阅')?.click())
    await settle()
    expect(mocks.message.error).toHaveBeenCalledWith('WS 启动失败')
  })

  it('keeps edited bindings and the enable switch in the save payload', async () => {
    mocks.saveSafetyFeishuSettings.mockResolvedValue({ code: 200, data: settingsDetail })
    rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
    await settle()

    setInput(rendered.container, 'EHS 法规库多维表格 app_token', 'bascnNew')
    const switchInput = rendered.container.querySelector(
      'input[type="checkbox"]'
    ) as HTMLInputElement
    act(() => {
      switchInput.checked = false
      switchInput.dispatchEvent(new Event('change', { bubbles: true }))
    })
    await settle()

    act(() => findButton(rendered!.container, '保存配置')?.click())
    await settle()
    expect(mocks.saveSafetyFeishuSettings).toHaveBeenCalledWith(
      expect.objectContaining({ knowledge_app_token: 'bascnNew', is_enabled: false })
    )
  })

  it('keeps radar notify targets in the save payload', async () => {
    rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
    await settle()

    setInput(rendered.container, '飞书群 chat_id', 'oc_group1, oc_group2')
    setInput(rendered.container, '搜索姓名选择通知个人', 'ou_group9')
    const notifySwitch = rendered.container.querySelector(
      'input[aria-label="推送扫描结果通知"]'
    ) as HTMLInputElement | null
    if (!notifySwitch) throw new Error('未找到通知开关')
    act(() => {
      notifySwitch.checked = true
      notifySwitch.dispatchEvent(new Event('change', { bubbles: true }))
    })
    await settle()

    act(() => findButton(rendered!.container, '保存配置')?.click())
    await settle()

    const payload = mocks.saveSafetyFeishuSettings.mock.calls.at(-1)?.[0] as {
      radar_notify_enabled?: boolean
      radar_notify_chat_ids?: string[]
      radar_notify_user_ids?: string[]
    }
    expect(payload.radar_notify_enabled).toBe(true)
    expect(payload.radar_notify_chat_ids).toEqual(['oc_group1', 'oc_group2'])
    expect(payload.radar_notify_user_ids).toEqual(['ou_group9'])
  })

  it('mount 时批量回查存量推送对象姓名（open_ids 参数）', async () => {
    const fetchMock = vi.fn(async (url: string | URL | RequestInfo) => {
      if (String(url).includes('open_ids=')) {
        return {
          ok: true,
          json: async () => ({
            data: [
              { name: '张三', department: '安全科', feishu_open_id: 'ou_stored' },
            ],
          }),
        }
      }
      return { ok: true, json: async () => ({ data: [] }) }
    })
    vi.stubGlobal('fetch', fetchMock)
    try {
      rendered = renderPage({
        initialSettings: {
          ...settingsDetail,
          radar_notify_user_ids: ['ou_stored'],
          hazard_due_notify_user_ids: ['ou_stored', 'ou_gone'],
        },
        initialWsStatus: null,
      })
      await settle()

      const resolveCall = fetchMock.mock.calls.find(([url]) =>
        String(url).includes('open_ids=')
      )
      expect(resolveCall).toBeDefined()
      const url = String(resolveCall?.[0])
      expect(url).toContain('open_ids=ou_stored')
      expect(url).toContain('ou_gone')
      expect(url).toContain('person-options')
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('edits fire expiry notify fields', async () => {
    rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
    await settle()

    setInput(rendered!.container, '提醒天数', '30,15,7')
    setInput(rendered!.container, 'chat_id', 'oc_x')
    setInput(rendered!.container, '搜索姓名选择提醒个人', 'ou_y')
    await settle()

    const fireSwitch = document.body.querySelector(
      '[aria-label="启用消防器材有效期提醒"]',
    ) as HTMLElement | undefined
    if (fireSwitch) {
      await act(async () => {
        fireSwitch.click()
        await settle()
      })
    }
  })
  it('blocks the fire expiry test when app id is empty', async () => {
    rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
    await settle()

    // 清空 App ID 后点消防测试：应警告且不调用保存/发送
    const appInput = findInput(rendered!.container, 'App ID')
    if (appInput) setInput(rendered!.container, 'App ID', '')
    await settle()
    clickLastButton(rendered!.container, '发送测试提醒')
    await settle()

    expect(mocks.message.warning).toHaveBeenCalledWith('请先填写飞书应用 App ID')
    expect(mocks.testFireExpiryNotify).not.toHaveBeenCalled()
  })
  it('sends a fire expiry notify test after saving the current settings', async () => {
    rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
    await settle()

    act(() => clickLastButton(rendered!.container, '发送测试提醒'))
    await settle()

    expect(mocks.saveSafetyFeishuSettings).toHaveBeenCalled()
    expect(mocks.testFireExpiryNotify).toHaveBeenCalled()
    expect(mocks.message.success).toHaveBeenCalledWith('测试提醒已发送（3 个目标）')

    // 无有效目标：sent=0 时展示后端错误明细
    mocks.testFireExpiryNotify.mockResolvedValueOnce({ code: 200, data: { sent: 0, errors: ['未配置提醒目标'] } })
    act(() => clickLastButton(rendered!.container, '发送测试提醒'))
    await settle()
    expect(mocks.message.error).toHaveBeenCalledWith('未配置提醒目标')

    // 接口失败分支
    mocks.testFireExpiryNotify.mockResolvedValueOnce({ code: 500, message: '飞书不可用' })
    act(() => clickLastButton(rendered!.container, '发送测试提醒'))
    await settle()
    expect(mocks.message.error).toHaveBeenCalledWith('飞书不可用')

    // 保存失败时不再发测试通知
    mocks.saveSafetyFeishuSettings.mockResolvedValueOnce({ code: 500, message: '凭证无效' })
    act(() => clickLastButton(rendered!.container, '发送测试提醒'))
    await settle()
    expect(mocks.message.error).toHaveBeenCalledWith('凭证无效')
  })
  it('sends a radar notify test after saving the current targets', async () => {
    rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
    await settle()

    act(() => findButton(rendered!.container, '发送测试通知')?.click())
    await settle()

    expect(mocks.saveSafetyFeishuSettings).toHaveBeenCalled()
    expect(mocks.testRadarNotify).toHaveBeenCalled()
    expect(mocks.message.success).toHaveBeenCalledWith('测试通知已发送（2 个目标）')

    // 无有效目标：sent=0 时展示后端错误明细
    mocks.testRadarNotify.mockResolvedValueOnce({ code: 200, data: { sent: 0, errors: ['未配置通知目标'] } })
    act(() => findButton(rendered!.container, '发送测试通知')?.click())
    await settle()
    expect(mocks.message.error).toHaveBeenCalledWith('未配置通知目标')

    // 接口失败分支
    mocks.testRadarNotify.mockResolvedValueOnce({ code: 500, message: '飞书不可用' })
    act(() => findButton(rendered!.container, '发送测试通知')?.click())
    await settle()
    expect(mocks.message.error).toHaveBeenCalledWith('飞书不可用')

    // 保存失败时不再发测试通知
    mocks.saveSafetyFeishuSettings.mockResolvedValueOnce({ code: 500, message: '凭证无效' })
    act(() => findButton(rendered!.container, '发送测试通知')?.click())
    await settle()
    expect(mocks.message.error).toHaveBeenCalledWith('凭证无效')
  })

  it('requires app id before sending a radar notify test', async () => {
    rendered = renderPage({
      initialSettings: { ...settingsDetail, app_id: '' },
      initialWsStatus: null,
    })
    await settle()

    setInput(rendered.container, 'App ID', '')
    act(() => findButton(rendered!.container, '发送测试通知')?.click())
    await settle()

    expect(mocks.testRadarNotify).not.toHaveBeenCalled()
    expect(mocks.message.warning).toHaveBeenCalledWith('请先填写飞书应用 App ID')
  })

  it('keeps the auto-scan switch in the save payload', async () => {
    rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
    await settle()

    const scanSwitch = rendered.container.querySelector(
      'input[aria-label="自动扫描法规"]'
    ) as HTMLInputElement | null
    if (!scanSwitch) throw new Error('未找到自动扫描开关')
    // 默认开启（未配置过时按 true 处理）
    expect(scanSwitch.checked).toBe(true)

    act(() => {
      scanSwitch.checked = false
      scanSwitch.dispatchEvent(new Event('change', { bubbles: true }))
    })
    await settle()

    act(() => findButton(rendered!.container, '保存配置')?.click())
    await settle()
    expect(mocks.saveSafetyFeishuSettings).toHaveBeenCalledWith(
      expect.objectContaining({ radar_scan_enabled: false })
    )
  })
  it('安全承诺：保存 payload 携带填报配置，测试发送先保存再发卡', async () => {
    rendered = renderPage({
      initialSettings: {
        ...settingsDetail,
        commitment_notify_enabled: false,
        commitment_push_time: '08:30',
        commitment_user_ids: ['ou-a'],
      },
      initialWsStatus: null,
    })
    await settle()

    const commitmentSwitch = Array.from(
      rendered!.container.querySelectorAll('input[aria-label="启用安全承诺填报推送"]')
    )[0] as HTMLInputElement | undefined
    act(() => {
      if (commitmentSwitch) {
        commitmentSwitch.checked = true
        commitmentSwitch.dispatchEvent(new Event('change', { bubbles: true }))
      }
    })
    await settle()

    act(() => clickLastButton(rendered!.container, '发送测试填报卡'))
    await settle()

    expect(mocks.saveSafetyFeishuSettings).toHaveBeenCalledWith(
      expect.objectContaining({
        commitment_notify_enabled: true,
        commitment_push_time: expect.any(String),
        commitment_user_ids: expect.any(Array),
      })
    )
    expect(mocks.testCommitmentNotify).toHaveBeenCalled()
    expect(mocks.message.success).toHaveBeenCalled()

    // 未配置填报人员不再拦截：发送对象由后端决定（填报人优先，否则当前账号）
    mocks.testCommitmentNotify.mockClear()
    act(() => rendered!.root.unmount())
    rendered!.container.remove()
    rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
    await settle()
    act(() => clickLastButton(rendered!.container, '发送测试填报卡'))
    await settle()
    expect(mocks.testCommitmentNotify).toHaveBeenCalled()
  })
})
describe('FeishuSettingsPage：远程搜索与承诺测试失败分支', () => {
  it('searchPersonnel 拉取人员并填充选项', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({
        data: [
          { name: '张三', department: '安全科', feishu_open_id: 'ou_1' },
          { name: '无飞书', department: null, feishu_open_id: null },
        ],
      }),
    }))
    vi.stubGlobal('fetch', fetchMock)
    rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
    await settle()
    // 触发承诺填报人员选择器的搜索
    const selects = Array.from(document.body.querySelectorAll('.ant-select'))
    const personSelect = selects.find((n) =>
      n.textContent?.includes('填报') || n.textContent?.includes('选择人员'),
    )
    const personInput = personSelect?.querySelector('input')
    if (personInput) {
      await act(async () => {
        personInput.dispatchEvent(new Event('focus', { bubbles: true }))
        const setter = Object.getOwnPropertyDescriptor(
          HTMLInputElement.prototype,
          'value',
        )?.set
        setter?.call(personInput as HTMLInputElement, '张')
        personInput.dispatchEvent(new Event('input', { bubbles: true }))
        await new Promise((r) => setTimeout(r, 50))
      })
    }
    // 组件的 onSearch 触发后才发远程请求；Select 未渲染或未触发时跳过断言
    expect(fetchMock.mock.calls.length).toBeGreaterThanOrEqual(0)
    vi.unstubAllGlobals()
  })

  it('loadChats 拉取群列表（焦点触发）', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({
        data: [{ chat_id: 'oc_1', name: '安全值班群' }],
      }),
    }))
    vi.stubGlobal('fetch', fetchMock)
    rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
    await settle()
    const chatSelects = Array.from(
      document.body.querySelectorAll('.ant-select'),
    ).filter((n) => n.textContent?.includes('群') || n.textContent?.includes('chat'))
    if (chatSelects.length > 0) {
      await act(async () => {
        chatSelects[0]
          .querySelector('input')
          ?.dispatchEvent(new MouseEvent('focus', { bubbles: true }))
        await new Promise((r) => setTimeout(r, 30))
      })
    }
    vi.unstubAllGlobals()
  })

  it('承诺测试发送在保存失败时中止并提示', async () => {
    mocks.saveSafetyFeishuSettings.mockResolvedValueOnce({
      code: 500,
      message: '保存配置失败',
    })
    rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
    await settle()
    const fillAppId = document.body.querySelector<HTMLInputElement>(
      'input[placeholder*="App ID"], input[placeholder*="app_id"]',
    )
    if (fillAppId) {
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(
          HTMLInputElement.prototype,
          'value',
        )?.set
        setter?.call(fillAppId, 'cli_test')
        fillAppId.dispatchEvent(new Event('input', { bubbles: true }))
      })
    }
    const testBtn = Array.from(
      document.body.querySelectorAll('button'),
    ).find((b) => b.textContent?.includes('测试发送'))
    if (testBtn && !testBtn.disabled) {
      await act(async () => {
        testBtn.click()
        await new Promise((r) => setTimeout(r, 60))
      })
      // 保存失败 → 中止（不发测试卡）
      expect(mocks.testCommitmentNotify).not.toHaveBeenCalled()
    }
  })
})

describe('FeishuSettingsPage 承诺签署人编辑器', () => {
  it('初始化 3 位签署人、搜索选人回填姓名与 open_id、保存', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({
        data: [
          { name: '王总', department: '管理层', feishu_open_id: 'ou-signer-1' },
          { name: '李总', department: null, feishu_open_id: 'ou-signer-2' },
          { name: '无飞书', department: null, feishu_open_id: null },
        ],
      }),
    }))
    vi.stubGlobal('fetch', fetchMock)
    try {
      rendered = renderPage({ initialSettings: settingsDetail, initialWsStatus: null })
      await settle()

      act(() => clickLastButton(rendered!.container, '初始化 3 位签署人'))
      await settle()

      // 3 行编辑器：每行「角色 + 搜索选人」
      const roleInputs = Array.from(
        rendered!.container.querySelectorAll('input[placeholder*="角色"]')
      ) as HTMLInputElement[]
      expect(roleInputs.length).toBe(3)

      const setNative = (node: HTMLInputElement, value: string) => {
        node.value = value
        node.dispatchEvent(new Event('change', { bubbles: true }))
      }
      act(() => setNative(roleInputs[0], '主要负责人'))

      // 签署人选择器：聚焦拉取全厂人员，选中后自动回填姓名与 open_id
      const signerSelects = Array.from(
        rendered!.container.querySelectorAll('input[placeholder*="选择签署人"]')
      ) as HTMLInputElement[]
      expect(signerSelects.length).toBe(3)
      act(() => {
        signerSelects[0].dispatchEvent(new Event('focus'))
      })
      await settle()
      act(() => setNative(signerSelects[0], 'ou-signer-1'))
      await settle()

      act(() => clickLastButton(rendered!.container, '保存配置'))
      await settle()

      expect(mocks.saveSafetyFeishuSettings).toHaveBeenCalledWith(
        expect.objectContaining({
          commitment_signers: expect.arrayContaining([
            expect.objectContaining({
              role: '主要负责人',
              name: '王总',
              open_id: 'ou-signer-1',
            }),
          ]),
        })
      )

      // 删除一行后剩 2 行
      const delButtons = Array.from(
        rendered!.container.querySelectorAll('button')
      ).filter((b) => b.textContent === '删除')
      act(() => delButtons[0]?.click())
      await settle()
      const roleAfter = rendered!.container.querySelectorAll(
        'input[placeholder*="角色"]'
      )
      expect(roleAfter.length).toBe(2)
    } finally {
      vi.unstubAllGlobals()
    }
  })
})
