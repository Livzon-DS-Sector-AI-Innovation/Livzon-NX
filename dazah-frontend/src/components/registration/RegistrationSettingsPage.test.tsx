/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { App, ConfigProvider, theme } from 'antd'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const registrationActions = vi.hoisted(() => ({
  updateCertificateReminderSettings: vi.fn(),
  testCertificateReminderSettings: vi.fn(),
  fetchCertificateReminderDispatches: vi.fn(),
  reviewCertificateReminderDispatch: vi.fn(),
}))

const regulatoryActions = vi.hoisted(() => ({
  testRegulatoryTrackerNotificationSettings: vi.fn(),
  saveRegulatoryTrackerNotificationSettings: vi.fn(),
  fetchRegulatoryNotificationDispatches: vi.fn(),
  reviewRegulatoryNotificationDispatch: vi.fn(),
}))

const regulatoryClient = vi.hoisted(() => ({
  fetchRegulatoryTrackerNotificationRecipientsClient: vi.fn(),
  fetchRegulatoryTrackerNotificationSettingsClient: vi.fn(),
}))

const nextNavigation = vi.hoisted(() => {
  const refresh = vi.fn()
  return {
    refresh,
    useRouter: () => ({ refresh, push: vi.fn() }),
    usePathname: () => '/registration/settings',
  }
})

vi.mock('@/actions/registration', () => registrationActions)
vi.mock('@/actions/regulatory-tracker', () => regulatoryActions)
vi.mock('@/lib/api/client/regulatoryTracker', () => regulatoryClient)
vi.mock('next/navigation', () => nextNavigation)

import { RegistrationSettingsPage } from './RegistrationSettingsPage'
import { useAuthStore } from '@/stores/auth'

const REMINDER_SETTINGS = {
  is_enabled: true,
  reminder_days: 90,
  recipient_open_id: 'ou_zqz',
  recipient_name: '张起智',
  recipient_department: 'QA部',
  pending_count: 3,
  header_template: null as string | null,
  footer_template: null as string | null,
}

const REMINDER_RECIPIENTS = [
  { open_id: 'ou_zqz', name: '张起智', department: 'QA部', enterprise_email: null },
]

const REVIEW_DISPATCH = {
  dispatch_id: 'f55ce95f-ee1e-46ff-976b-15eaaccb7416', recipient_name: '核对测试通知人',
  attempted_at: '2026-11-30T08:00:00Z', record_count: 2,
}

const REGULATORY_DISPATCH = {
  ...REVIEW_DISPATCH,
  dispatch_id: '655ce95f-ee1e-46ff-976b-15eaaccb7416',
  card_title: '法规跟踪更新提醒',
  card_content: '测试法规的原始卡片正文',
  review_reason: 'retry_window_expired',
  reviewed_at: null,
  reviewer_name: null,
  review_note: null,
  message_id: null,
}

const NOTIFICATION_SETTINGS = {
  is_enabled: true,
  recent_days: 7,
  recipient_open_id: 'ou_zqz',
  recipient_name: '张起智',
  recipient_department: 'QA部',
  schedule_time: '10:00',
  pending_count: 2,
  header_template: '自定义法规开头 {count}' as string | null,
  footer_template: null as string | null,
}

function makeQueryClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
}

describe('RegistrationSettingsPage', () => {
  let root: Root
  let container: HTMLElement

  beforeEach(() => {
    useAuthStore.getState().setUser({ id: 'operator', name: '核对人员', role: 'admin' })
    registrationActions.updateCertificateReminderSettings.mockResolvedValue({
      ...REMINDER_SETTINGS,
    })
    registrationActions.testCertificateReminderSettings.mockResolvedValue({
      sent: true,
      recipient_name: '张起智',
      detail: '测试消息已发送至 张起智',
    })
    regulatoryClient.fetchRegulatoryTrackerNotificationRecipientsClient.mockResolvedValue(
      REMINDER_RECIPIENTS,
    )
    regulatoryActions.testRegulatoryTrackerNotificationSettings.mockResolvedValue({
      ok: true, data: {
        sent: true,
        recipient_name: '张起智',
        detail: '测试消息已发送至 张起智',
      },
    })
    regulatoryActions.saveRegulatoryTrackerNotificationSettings.mockResolvedValue({
      ok: true, data: NOTIFICATION_SETTINGS,
    })
    regulatoryClient.fetchRegulatoryTrackerNotificationSettingsClient.mockResolvedValue(NOTIFICATION_SETTINGS)
    container = document.createElement('div')
    document.body.appendChild(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    useAuthStore.getState().clearUser()
    container.remove()
    document.body
      .querySelectorAll('.ant-modal-root, .ant-select-dropdown, .ant-message')
      .forEach((node) => node.remove())
    vi.clearAllMocks()
  })

  async function renderPage(
    mode: 'light' | 'dark' = 'light', settings: typeof NOTIFICATION_SETTINGS | null = NOTIFICATION_SETTINGS,
  ) {
    act(() => {
      root.render(
        <QueryClientProvider client={makeQueryClient()}>
          <ConfigProvider theme={{ algorithm: mode === 'dark' ? theme.darkAlgorithm : theme.defaultAlgorithm }}>
            <App>
              <RegistrationSettingsPage
                reminderSettings={{ ...REMINDER_SETTINGS }}
                reminderRecipients={REMINDER_RECIPIENTS}
                notificationSettings={settings}
                notificationRecipients={REMINDER_RECIPIENTS}
              />
            </App>
          </ConfigProvider>
        </QueryClientProvider>,
      )
    })
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 60))
    })
  }

  function findButton(text: string, index = 0) {
    const matches = Array.from(container.querySelectorAll('button')).filter(
      (btn) => btn.textContent?.includes(text),
    )
    return matches[index]
  }

  async function waitForReviewUI(check: () => void) {
    await vi.waitFor(async () => {
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 0))
      })
      check()
    })
  }

  function dialogButton(text: string) {
    return Array.from(document.querySelectorAll<HTMLButtonElement>('[role=dialog] button'))
      .find((button) => button.textContent?.trim() === text)
  }

  async function confirmRegulatoryTestSend() {
    await act(async () => findButton('测试发送', 1)?.click())
    const confirm = () => Array.from(document.querySelectorAll<HTMLButtonElement>('.ant-popconfirm button'))
      .find((button) => button.textContent?.trim() === '确认试发')
    await waitForReviewUI(() => expect(confirm()).toBeDefined())
    await act(async () => confirm()?.click())
  }

  it('renders both notification cards with configured values', async () => {
    useAuthStore.getState().clearUser()
    await renderPage()
    const text = container.textContent || ''
    expect(text).toContain('注册设置')
    expect(text).toContain('通知设置')
    expect(text).toContain('证书到期提醒设置')
    expect(text).toContain('法规更新推送设置')
    expect(text).toContain('命中 3 份待提醒证书')
    expect(text).toContain('执行时间：每日 10:00')
    expect(text).toContain('命中 2 条待推送更新')
    expect(text).toContain('当前通知人：张起智 / QA部')
    expect(text).toContain('消息模板（开头语 / 结尾语）')
    expect(findButton('发送核对')).toBeUndefined()
  })

  it.each(['light', 'dark'] as const)('shows pending batches without review controls in %s mode for query grants', async (mode) => {
    useAuthStore.getState().setUser({
      id: 'reader', name: '只读人员', page_permissions: [{
        page_key: 'registration:registration-settings', permissions: ['access', 'query'],
        module_code: 'registration', source: 'user',
        sensitive_actions: [], data_scope: { scope_type: 'not_applicable' },
      }],
    })
    registrationActions.fetchCertificateReminderDispatches.mockResolvedValue({
      ok: true, data: { total: 1, items: [REVIEW_DISPATCH] },
    })

    await renderPage(mode)
    expect(findButton('发送核对')).toBeDefined()
    await act(async () => findButton('发送核对')?.click())
    await waitForReviewUI(() => expect(document.body.textContent).toContain(REVIEW_DISPATCH.dispatch_id))
    expect(document.querySelector('[role=dialog]')?.textContent).toContain('核对测试通知人')
    expect(document.querySelector('[role=dialog]')?.textContent).not.toContain('操作')
    expect(registrationActions.fetchCertificateReminderDispatches).toHaveBeenCalledWith(1)
  })

  it('requires evidence for a review and refreshes pending batches after saving', async () => {
    useAuthStore.getState().setUser({ id: 'operator', name: '核对人员', role: 'admin' })
    registrationActions.fetchCertificateReminderDispatches
      .mockResolvedValueOnce({ ok: true, data: { total: 1, items: [REVIEW_DISPATCH] } })
      .mockResolvedValue({ ok: true, data: { total: 0, items: [] } })
    registrationActions.reviewCertificateReminderDispatch.mockResolvedValue({ ok: true, data: {} })

    await renderPage()
    await act(async () => findButton('发送核对')?.click())
    await waitForReviewUI(() => expect(dialogButton('核对')).toBeDefined())
    await act(async () => dialogButton('核对')?.click())
    await act(async () => document.querySelector<HTMLInputElement>('input[value="not_sent"]')?.click())
    const submitLabel = '确认未发送，允许后续调度'
    expect(dialogButton(submitLabel)).toBeDefined()
    await act(async () => dialogButton(submitLabel)?.click())
    expect(registrationActions.reviewCertificateReminderDispatch).not.toHaveBeenCalled()
    const notes = document.querySelector<HTMLTextAreaElement>('[role=dialog] textarea')
    expect(notes).toBeTruthy()
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set?.call(notes, '已核对飞书，未发出')
      notes?.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await act(async () => dialogButton(submitLabel)?.click())
    await waitForReviewUI(() => expect(document.querySelector('[role=dialog]')?.textContent).toContain('暂无待核对批次'))
    expect(registrationActions.reviewCertificateReminderDispatch).toHaveBeenCalledWith(
      REVIEW_DISPATCH.dispatch_id, { outcome: 'not_sent', note: '已核对飞书，未发出' },
    )
    expect(nextNavigation.refresh).toHaveBeenCalledOnce()
  })

  it.each(['light', 'dark'] as const)('shows the regulatory notice and read-only details in %s mode', async (mode) => {
    useAuthStore.getState().setUser({
      id: 'reader', name: '只读人员', page_permissions: [{
        page_key: 'registration:registration-settings', permissions: ['access', 'query'],
        module_code: 'registration', source: 'user',
        sensitive_actions: [], data_scope: { scope_type: 'not_applicable' },
      }],
    })
    regulatoryActions.fetchRegulatoryNotificationDispatches.mockResolvedValue({
      ok: true, data: { total: 1, items: [REGULATORY_DISPATCH] },
    })

    await renderPage(mode)
    await act(async () => findButton('法规发送核对')?.click())
    await waitForReviewUI(() => expect(dialogButton('查看')).toBeDefined())
    await act(async () => dialogButton('查看')?.click())
    expect(document.querySelector('[role=dialog]')?.textContent).toContain('测试法规的原始卡片正文')
    expect(document.querySelector('[role=dialog]')?.textContent).toContain('发送恢复窗口已结束')
    expect(dialogButton('确认已发送')).toBeUndefined()
    expect(regulatoryActions.fetchRegulatoryNotificationDispatches).toHaveBeenCalledWith(1, 'pending')
  })

  it('keeps failed review input, then refreshes the count and shows the committed history', async () => {
    useAuthStore.getState().setUser({ id: 'operator', name: '核对人员', role: 'admin' })
    regulatoryActions.fetchRegulatoryNotificationDispatches
      .mockResolvedValueOnce({ ok: true, data: { total: 1, items: [REGULATORY_DISPATCH] } })
      .mockImplementation((_page: number, status: string) => Promise.resolve({
        ok: true,
        data: status === 'reviewed' ? {
          total: 1,
          items: [{
            ...REGULATORY_DISPATCH, reviewed_at: '2026-11-30T10:59:00Z',
            reviewer_name: '核对人员', review_note: '已核对飞书，未发出',
          }],
        } : { total: 0, items: [] },
      }))
    regulatoryActions.reviewRegulatoryNotificationDispatch
      .mockResolvedValueOnce({ ok: false, message: '操作未完成' })
      .mockResolvedValueOnce({ ok: true, data: { pending_count: 1 } })

    await renderPage()
    await act(async () => findButton('法规发送核对')?.click())
    await waitForReviewUI(() => expect(dialogButton('核对')).toBeDefined())
    await act(async () => dialogButton('核对')?.click())
    await act(async () => document.querySelector<HTMLInputElement>('input[value="not_sent"]')?.click())
    const notes = document.querySelector<HTMLTextAreaElement>('[role=dialog] textarea')
    expect(notes).toBeTruthy()
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set?.call(notes, '已核对飞书，未发出')
      notes?.dispatchEvent(new Event('input', { bubbles: true }))
    })
    const submit = '确认未发送，允许后续调度'
    await act(async () => dialogButton(submit)?.click())
    await waitForReviewUI(() => expect(document.body.textContent).toContain('操作未完成'))
    expect(notes?.value).toBe('已核对飞书，未发出')

    await act(async () => dialogButton(submit)?.click())
    await waitForReviewUI(() => expect(container.textContent).toContain('命中 1 条待推送更新'))
    expect(regulatoryActions.reviewRegulatoryNotificationDispatch).toHaveBeenLastCalledWith(
      REGULATORY_DISPATCH.dispatch_id, { outcome: 'not_sent', note: '已核对飞书，未发出' },
    )
    await waitForReviewUI(() => expect(document.querySelector('[role=dialog]')?.textContent).toContain('暂无待核对批次'))
    const historyTab = Array.from(document.querySelectorAll<HTMLLabelElement>('[role=dialog] label'))
      .find((label) => label.textContent?.trim() === '核对记录')
      ?.querySelector<HTMLInputElement>('input')
    expect(historyTab).toBeTruthy()
    await act(async () => historyTab?.click())
    await waitForReviewUI(() => expect(dialogButton('查看')).toBeDefined())
    await act(async () => dialogButton('查看')?.click())
    expect(document.querySelector('[role=dialog]')?.textContent).toContain('核对依据：已核对飞书，未发出')
    expect(regulatoryActions.fetchRegulatoryNotificationDispatches).toHaveBeenCalledWith(1, 'reviewed')
    expect(nextNavigation.refresh).not.toHaveBeenCalled()
  })

  it('saves certificate reminder settings with template draft values', async () => {
    await renderPage()
    const saveButton = findButton('保存设置', 0)
    expect(saveButton).toBeTruthy()
    await act(async () => {
      saveButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await new Promise((resolve) => setTimeout(resolve, 60))
    })
    expect(
      registrationActions.updateCertificateReminderSettings,
    ).toHaveBeenCalledWith(
      expect.objectContaining({
        is_enabled: true,
        reminder_days: 90,
        recipient_open_id: 'ou_zqz',
        header_template: null,
        footer_template: null,
      }),
    )
  })

  it('sends certificate reminder test message to selected recipient', async () => {
    await renderPage()
    const testButton = findButton('测试发送', 0)
    expect(testButton).toBeTruthy()
    await act(async () => {
      testButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await new Promise((resolve) => setTimeout(resolve, 60))
    })
    expect(
      registrationActions.testCertificateReminderSettings,
    ).toHaveBeenCalledWith({
      recipient_open_id: 'ou_zqz',
      header_template: null,
      footer_template: null,
    })
    expect(document.body.textContent).toContain('测试消息已发送至 张起智')
  })

  it('sends regulation push test message with saved template', async () => {
    await renderPage()
    await confirmRegulatoryTestSend()
    expect(
      regulatoryActions.testRegulatoryTrackerNotificationSettings,
    ).toHaveBeenCalledWith({
      recipient_open_id: 'ou_zqz',
      header_template: '自定义法规开头 {count}',
      footer_template: null,
    })
  })

  it('saves regulation push settings carrying template fields', async () => {
    await renderPage()
    const saveButton = findButton('保存设置', 1)
    expect(saveButton).toBeTruthy()
    await act(async () => {
      saveButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await new Promise((resolve) => setTimeout(resolve, 60))
    })
    expect(
      regulatoryActions.saveRegulatoryTrackerNotificationSettings,
    ).toHaveBeenCalledWith(
      expect.objectContaining({
        is_enabled: true,
        recent_days: 7,
        recipient_open_id: 'ou_zqz',
        header_template: '自定义法规开头 {count}',
        footer_template: null,
      }),
    )
  })

  it('surfaces test-send failure detail as warning', async () => {
    regulatoryActions.testRegulatoryTrackerNotificationSettings.mockResolvedValue(
      { ok: true, data: {
        sent: false, recipient_name: '张起智',
        detail: '质量模块飞书应用未配置或已停用，无法发送测试消息',
      } },
    )
    await renderPage()
    await confirmRegulatoryTestSend()
    expect(document.body.textContent).toContain(
      '质量模块飞书应用未配置或已停用，无法发送测试消息',
    )
  })

  it('shows certificate save and test failures', async () => {
    await renderPage()
    registrationActions.updateCertificateReminderSettings.mockRejectedValue(
      new Error('服务暂不可用'),
    )
    const saveButton = findButton('保存设置', 0)
    await act(async () => {
      saveButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await new Promise((resolve) => setTimeout(resolve, 60))
    })
    expect(document.body.textContent).toContain('服务暂不可用')

    registrationActions.testCertificateReminderSettings.mockRejectedValue(
      new Error('测试发送网络错误'),
    )
    const testButton = findButton('测试发送', 0)
    await act(async () => {
      testButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await new Promise((resolve) => setTimeout(resolve, 60))
    })
    expect(document.body.textContent).toContain('测试发送网络错误')
  })

  it('shows regulation save failure', async () => {
    await renderPage()
    regulatoryActions.saveRegulatoryTrackerNotificationSettings.mockResolvedValue(
      { ok: false, message: '法规服务超时' },
    )
    const saveButton = findButton('保存设置', 1)
    await act(async () => {
      saveButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      await new Promise((resolve) => setTimeout(resolve, 60))
    })
    expect(document.body.textContent).toContain('法规服务超时')
  })

  it('keeps the regulatory configuration closed until a failed initial read is retried', async () => {
    await renderPage('light', null)
    expect(container.textContent).toContain('法规通知配置暂不可用')
    expect(findButton('保存设置', 1)).toBeUndefined()
    expect(findButton('法规发送核对')).toBeDefined()
    const retry = Array.from(container.querySelectorAll('button'))
      .find((button) => button.textContent?.replace(/\s/g, '') === '重试')
    expect(retry).toBeDefined()
    await act(async () => retry?.click())
    await waitForReviewUI(() => expect(findButton('保存设置', 1)).toBeDefined())
    expect(regulatoryClient.fetchRegulatoryTrackerNotificationSettingsClient).toHaveBeenCalledOnce()
    expect(container.textContent).toContain('命中 2 条待推送更新')
  })
})
