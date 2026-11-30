/* @vitest-environment happy-dom */
/**
 * 培训资料「导入表格」确认后的名单合并链路回归：
 * 弹窗确认回传的人员与现有签到名单合并且不去重，部门映射同步写入，
 * 成功提示带双方人数。
 */

import { act, createElement, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  fetchAnnualTrainingPlans: vi.fn(),
  fetchPlanItems: vi.fn(),
  fetchPlanAttachmentSections: vi.fn(),
  fetchUsedTrainingContent: vi.fn(),
  fetchTrainingSession: vi.fn(),
  fetchSessionDocuments: vi.fn(),
  fetchNewHires: vi.fn(),
  fetchTrainingPersonnelConfigs: vi.fn(),
  fetchTrainingDepartments: vi.fn(),
}))

const actions = vi.hoisted(() => ({
  createTrainingLedger: vi.fn(),
  markTrainingContentUsed: vi.fn(),
  upsertTrainingSession: vi.fn(),
  upsertTrainingDocument: vi.fn(),
  updateTrainingLedger: vi.fn(),
  resolveDocumentEntryContent: vi.fn(),
}))

const ui = vi.hoisted(() => ({
  message: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
  modal: { confirm: vi.fn(), error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

const rosterModal = vi.hoisted(() => ({ renders: [] as Array<Record<string, unknown>> }))
const sheetDom = vi.hoisted(() => ({ renders: [] as Array<Record<string, unknown>> }))

vi.mock('@/lib/api/client/hr', () => api)
vi.mock('@/actions/hr', () => actions)
vi.mock('@/actions/quality', () => ({ resolveDocumentEntryContent: actions.resolveDocumentEntryContent }))
vi.mock('@/lib/download', () => ({ downloadZip: vi.fn() }))
vi.mock('./trainingDept', () => ({
  with201SubDepts: (list: string[]) => list,
  unify201Dept: (d: string) => d,
  ensureDeptMappings: vi.fn(async () => undefined),
  useDeptMappings: () => ({ version: 0 }),
}))

vi.mock('./SignInSheetClient', async () => {
  const { createElement } = await import('react')
  return {
    default: (props: { sessionData?: { employee_names?: string[] } }) => {
      sheetDom.renders.push(props as Record<string, unknown>)
      const names = (props.sessionData?.employee_names || []).join(',')
      return createElement('div', { 'data-testid': 'sheet-names' }, names)
    },
  }
})
vi.mock('./TrainingEvaluationListClient', () => ({ default: () => null }))
vi.mock('./TrainingNotificationClient', () => ({ default: () => null }))
vi.mock('./TrainingPersonnelConfigModal', () => ({ default: () => null }))
vi.mock('./DocumentCatalogPickerModal', () => ({ default: () => null }))
vi.mock('./OralExamSheetClient', () => ({ default: () => null }))
vi.mock('./PracticalExamSheetClient', () => ({ default: () => null }))
vi.mock('./AiWrittenExamClient', () => ({ default: () => null }))
vi.mock('./TrainingAttachmentClient', () => ({ default: () => null }))

vi.mock('./AttachmentContentModal', () => ({ default: () => null }))

// 捕获导入弹窗 props；open 时渲染触发按钮，点击即以固定名单回调 onConfirm
vi.mock('./TrainingDraftRecoveryDrawer', () => ({ default: () => null }))
vi.mock('./TrainingSignInImportModal', async () => {
  const { createElement } = await import('react')
  return {
    default: (props: { open?: boolean; onConfirm?: (people: Array<{ name: string; department?: string }>) => void }) => {
      rosterModal.renders.push(props as Record<string, unknown>)
      if (!props?.open) return null
      return createElement(
        'button',
        {
          'data-testid': 'roster-confirm-trigger',
          onClick: () =>
            props.onConfirm?.([
              { name: '张三丰', department: '201二车间' },
              { name: '李四', department: '质量部' },
            ]),
        },
        '触发确认导入',
      )
    },
  }
})

vi.mock('@ant-design/icons', () => {
  const stub = () => null
  return Object.fromEntries(
    [
      'FormOutlined',
      'CheckSquareOutlined',
      'BellOutlined',
      'SettingOutlined',
      'BookOutlined',
      'SaveOutlined',
      'AuditOutlined',
      'ToolOutlined',
      'FileAddOutlined',
      'FolderOpenOutlined',
      'RobotOutlined',
      'UserAddOutlined',
      'PaperClipOutlined',
      'ImportOutlined',
    'HistoryOutlined',
    ].map((name) => [name, stub]),
  )
})

vi.mock('antd', async () => {
  const { createElement } = await import('react')
  const Wrapper = ({ children }: { children?: ReactNode }) => createElement('div', null, children)
  const Button = ({
    children,
    disabled,
    loading,
    onClick,
  }: {
    children?: ReactNode
    disabled?: boolean
    loading?: boolean
    onClick?: () => void
  }) => createElement('button', { disabled: disabled || loading, onClick }, children)
  const Select = ({
    value,
    onChange,
    placeholder,
    options = [],
    mode,
  }: {
    value?: unknown
    onChange?: (v: unknown) => void
    placeholder?: string
    options?: Array<{ label?: ReactNode; value: unknown }>
    mode?: string
  }) =>
    createElement(
      'div',
      { 'data-select': placeholder || mode || 'select' },
      createElement('input', { readOnly: true, value: String(value ?? '') }),
      options.map((option) =>
        createElement(
          'button',
          {
            key: String(option.value),
            className: 'select-option',
            onClick: () => onChange?.(mode === 'multiple' ? [option.value] : option.value),
          },
          String(option.label ?? option.value),
        ),
      ),
    )
  return {
    App: { useApp: () => ({ message: ui.message, modal: ui.modal }) },
    AutoComplete: ({
      value,
      onChange,
      options = [],
    }: {
      value?: unknown
      onChange?: (v: string) => void
      options?: Array<{ value: string }>
    }) =>
      createElement(
        'div',
        { 'data-autocomplete': 'dept' },
        createElement('input', { readOnly: true, value: String(value ?? '') }),
        options.map((option) =>
          createElement(
            'button',
            { key: option.value, className: 'select-option', onClick: () => onChange?.(option.value) },
            option.value,
          ),
        ),
      ),
    Button,
    Card: Wrapper,
    Checkbox: Wrapper,
    Modal: ({ open, title, children }: { open?: boolean; title?: ReactNode; children?: ReactNode }) =>
      (open ? createElement('div', { 'data-testid': 'antd-modal' }, title, children) : null),
    Segmented: ({
      onChange,
      options = [],
    }: {
      onChange?: (v: unknown) => void
      options?: Array<{ label?: ReactNode; value: unknown }>
    }) =>
      createElement(
        'div',
        null,
        options.map((option) =>
          createElement(
            'button',
            { key: String(option.value), className: 'segmented-option', onClick: () => onChange?.(option.value) },
            String(option.label ?? option.value),
          ),
        ),
      ),
    Select,
    Space: Wrapper,
    Switch: ({ checked }: { checked?: boolean }) => createElement('input', { type: 'checkbox', checked: !!checked }),
    Tabs: ({ items = [] }: { items?: Array<{ key: string; children?: ReactNode }> }) =>
      createElement('div', null, items.map((item) => createElement('div', { key: item.key }, item.children))),
  }
})

import TrainingSignInTabsClient from './TrainingSignInTabsClient'

const PLAN = { id: 'plan-1', department: '201二车间（MC）', year: 2026, plan_level: '部门级' }

describe('培训资料：导入表格确认后的名单合并', () => {
  let container: HTMLDivElement
  let root: Root

  beforeEach(() => {
    vi.clearAllMocks()
    rosterModal.renders.length = 0
    sheetDom.renders.length = 0
    api.fetchAnnualTrainingPlans.mockResolvedValue({ code: 200, data: [PLAN] })
    api.fetchPlanItems.mockResolvedValue({ code: 200, data: [] })
    api.fetchUsedTrainingContent.mockResolvedValue([])
    api.fetchTrainingPersonnelConfigs.mockResolvedValue({ code: 200, data: [] })
    api.fetchTrainingDepartments.mockResolvedValue(['201二车间（MC）'])
    api.fetchTrainingSession.mockResolvedValue({})
    api.fetchSessionDocuments.mockResolvedValue([])
    api.fetchNewHires.mockResolvedValue({ code: 200, data: [] })
    actions.upsertTrainingSession.mockResolvedValue('session-1')
    actions.upsertTrainingDocument.mockResolvedValue(undefined)
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container.remove()
  })

  it('弹窗确认回传名单后与现有人员合并，提示双方人数并写入签到表', async () => {
    await act(async () => {
      root.render(createElement(TrainingSignInTabsClient))
    })
    await act(async () => {})

    // 打开导入弹窗
    const importBtn = Array.from(container.querySelectorAll('button')).find(
      (b) => b.textContent?.includes('导入表格'),
    )
    expect(importBtn, '找不到导入表格按钮').toBeTruthy()
    await act(async () => {
      importBtn!.click()
    })
    await act(async () => {})
    const latest = rosterModal.renders.at(-1) as { open?: boolean } | undefined
    expect(latest?.open).toBe(true)

    // 弹窗确认回传名单
    const trigger = container.querySelector('[data-testid="roster-confirm-trigger"]') as HTMLButtonElement
    expect(trigger).toBeTruthy()
    await act(async () => {
      trigger.click()
    })
    await act(async () => {})

    expect(ui.message.success).toHaveBeenCalledWith('已导入 2 名参训人员（共 2 人）')
    const sheet = container.querySelector('[data-testid="sheet-names"]')
    expect(sheet?.textContent).toBe('张三丰,李四')
    // 部门映射同步写入（签到表部门列直接可显）
    const lastSheet = sheetDom.renders.at(-1) as {
      sessionData?: { employee_dept_map?: Record<string, string> }
    } | undefined
    expect(lastSheet?.sessionData?.employee_dept_map).toEqual({
      张三丰: '201二车间',
      李四: '质量部',
    })
  })
})
