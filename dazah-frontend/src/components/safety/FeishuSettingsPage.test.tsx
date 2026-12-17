/* @vitest-environment happy-dom */

import type { CSSProperties, ReactNode } from 'react'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
}))

vi.mock('@/actions/safety', () => ({
  getSafetyFeishuSettings: vi.fn(async () => ({ code: 200, data: null })),
  saveSafetyFeishuSettings: vi.fn(async () => ({ code: 200, data: null })),
  testSafetyFeishuSettings: vi.fn(async () => ({ code: 200, data: null })),
  testRadarNotify: vi.fn(async () => ({ code: 200, data: { sent: 1 } })),
  getSafetyFeishuWsStatus: vi.fn(async () => ({ code: 200, data: null })),
  restartSafetyFeishuWs: vi.fn(async () => ({ code: 200, data: null })),
  getSafetyPageFeishuConfigs: vi.fn(async () => ({ code: 200, data: { items: [] } })),
  saveSafetyPageFeishuConfig: vi.fn(async () => ({ code: 200, data: null })),
  testSafetyPageFeishuConfig: vi.fn(async () => ({ code: 200, data: null })),
  resolveSafetyPageFeishuUrl: vi.fn(async () => ({ code: 200, data: null })),
}))

vi.mock('@ant-design/icons', () => {
  const Icon = () => null
  return {
    ApiOutlined: Icon,
    ArrowUpOutlined: Icon,
    SendOutlined: Icon,
    ReloadOutlined: Icon,
    SaveOutlined: Icon,
    SecurityScanOutlined: Icon,
  }
})

vi.mock('antd', async () => {
  const { createElement } = await import('react')

  type Props = {
    children?: ReactNode
    style?: CSSProperties
    title?: ReactNode
    extra?: ReactNode
    placeholder?: string
    value?: string
    disabled?: boolean
    onChange?: (event: { target: { value: string } }) => void
  }

  const Box = ({ children, style, title, extra, placeholder }: Props) =>
    createElement(
      'div',
      { style, 'data-placeholder': placeholder },
      title,
      extra,
      children
    )
  const Text = ({ children, style }: Props) => createElement('span', { style }, children)
  const Title = ({ children, style }: Props) => createElement('h1', { style }, children)
  const Select = ({ placeholder }: Props) =>
    createElement('div', { 'data-select': 'tags', 'data-placeholder': placeholder }, placeholder)
  // 可交互输入框：支持受控 value + onChange，便于测表单编辑
  const Input = Object.assign(
    ({ value, onChange, placeholder, disabled }: Props) =>
      createElement('input', {
        value: value ?? '',
        onChange,
        placeholder,
        disabled,
      }),
    {
      Password: ({ value, onChange, placeholder, disabled }: Props) =>
        createElement('input', {
          type: 'password',
          value: value ?? '',
          onChange,
          placeholder,
          disabled,
        }),
    },
  )

  return {
    Alert: Box,
    App: { useApp: () => ({ message: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } }) },
    Button: Box,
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
    InputNumber: Box,
    Modal: Box,
    Select,
    Space: Object.assign(Box, { Compact: Box }),
    Switch: Box,
    Tag: Text,
    Typography: { Paragraph: Text, Text, Title },
    theme: { useToken: () => ({ token: {} }) },
  }
})

import FeishuSettingsPage from './FeishuSettingsPage'

describe('FeishuSettingsPage', () => {
  it('渲染应用凭证、多维表格绑定与事件订阅三块配置', () => {
    const markup = renderToStaticMarkup(<FeishuSettingsPage initialSettings={null} initialWsStatus={null} />)

    expect(markup).toContain('飞书应用信息')
    expect(markup).toContain('App ID')
    expect(markup).toContain('App Secret')
    expect(markup).toContain('隐患多维表格绑定')
    expect(markup).toContain('飞书事件订阅（WebSocket）')
    expect(markup).toContain('保存配置')
    expect(markup).toContain('测试连接')
    expect(markup).toContain('重连事件订阅')
  })

  it('每个设置卡片都有独立保存按钮', () => {
    const markup = renderToStaticMarkup(
      <FeishuSettingsPage initialSettings={null} initialWsStatus={null} />
    )

    const saveCount = markup.split('保存配置').length - 1
    expect(saveCount).toBeGreaterThanOrEqual(10)
    for (const title of [
      '飞书应用信息',
      '隐患多维表格绑定',
      '法规雷达通知',
      '隐患到期提醒',
      '消防器材有效期提醒',
      '妙搭作业票系统对接',
      '特种作业证件到期提醒',
      '安全承诺填报',
      'EHS 法规库绑定',
      '飞书事件订阅',
    ]) {
      expect(markup).toContain(title)
    }
  })

  it('说明 Secret 掩码回显且留空保持不变', () => {
    const markup = renderToStaticMarkup(<FeishuSettingsPage initialSettings={null} initialWsStatus={null} />)

    expect(markup).toContain('留空则保持当前 Secret 不变')
    expect(markup).toContain('加密存储')
  })

  it('渲染安全承诺填报配置卡（开关/推送时间/安全部/测试发送）', () => {
    const markup = renderToStaticMarkup(<FeishuSettingsPage initialSettings={null} initialWsStatus={null} />)

    expect(markup).toContain('安全承诺填报')
    expect(markup).toContain('启用每日填报推送')
    expect(markup).toContain('推送时间')
    expect(markup).toContain('安全部人员')
    expect(markup).toContain('发送测试填报卡')
  })

  it('推送个人按姓名搜索选人，不再手填 open_id', () => {
    const markup = renderToStaticMarkup(<FeishuSettingsPage initialSettings={null} initialWsStatus={null} />)

    expect(markup).toContain('搜索姓名选择通知个人')
    expect(markup).toContain('搜索姓名选择提醒个人')
    expect(markup).not.toContain('个人 open_id')
  })

  it('修改汇总推送时间写入表单状态', async () => {
    const container = document.createElement('div')
    document.body.appendChild(container)
    const root = createRoot(container)
    try {
      await act(async () => {
        root.render(
          <FeishuSettingsPage initialSettings={null} initialWsStatus={null} />,
        )
      })
      const findInput = () =>
        container.querySelector<HTMLInputElement>(
          'input[placeholder*="汇总内容推送安全部的时间"]',
        )
      const input = findInput()
      expect(input).not.toBeNull()
      expect(input!.value).toBe('14:00')
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(
          HTMLInputElement.prototype,
          'value',
        )?.set
        setter?.call(input, '15:30')
        input!.dispatchEvent(new Event('input', { bubbles: true }))
      })
      // 受控值随表单状态更新，说明 onChange 已写入 commitment_summary_push_time
      expect(findInput()!.value).toBe('15:30')
    } finally {
      await act(async () => {
        root.unmount()
      })
      container.remove()
    }
  })

  it('签署人可填公示电话并写入表单状态', async () => {
    const container = document.createElement('div')
    document.body.appendChild(container)
    const root = createRoot(container)
    try {
      await act(async () => {
        root.render(
          <FeishuSettingsPage
            initialSettings={
              {
                commitment_signers: [
                  {
                    role: '主要负责人',
                    name: '王总',
                    open_id: 'ou-1',
                    phone: '13900000000',
                  },
                ],
              } as never
            }
            initialWsStatus={null}
          />,
        )
      })
      const findInput = () =>
        container.querySelector<HTMLInputElement>('input[placeholder="公示电话"]')
      const input = findInput()
      expect(input).not.toBeNull()
      // 已配置的公示电话回显
      expect(input!.value).toBe('13900000000')
      await act(async () => {
        const setter = Object.getOwnPropertyDescriptor(
          HTMLInputElement.prototype,
          'value',
        )?.set
        setter?.call(input, '13800000000')
        input!.dispatchEvent(new Event('input', { bubbles: true }))
      })
      expect(findInput()!.value).toBe('13800000000')
    } finally {
      await act(async () => {
        root.unmount()
      })
      container.remove()
    }
  })
})
