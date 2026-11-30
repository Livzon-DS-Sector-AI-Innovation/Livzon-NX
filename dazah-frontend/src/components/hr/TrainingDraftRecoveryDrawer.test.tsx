/* @vitest-environment happy-dom */
/**
 * 培训资料「找回资料」抽屉回归：列表渲染与状态标签、关键字搜索、
 * 点击恢复写入 localStorage 并整页跳转到 ?session=，加载失败给出错误提示。
 */

import { act, createElement, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  fetchTrainingSessionDrafts: vi.fn(),
}))

vi.mock('@/lib/api/client/hr', () => api)

vi.mock('@ant-design/icons', () => {
  const stub = () => null
  return Object.fromEntries(
    ['HistoryOutlined', 'ReloadOutlined', 'SearchOutlined'].map((n) => [n, stub]),
  )
})

vi.mock('antd', async () => {
  const { createElement } = await import('react')
  const Button = ({
    children,
    onClick,
    'data-testid': testId,
  }: {
    children?: ReactNode
    onClick?: () => void
    'data-testid'?: string
  }) =>
    createElement('button', { onClick, 'data-testid': testId }, children)
  const Drawer = ({
    open,
    title,
    children,
  }: {
    open?: boolean
    title?: ReactNode
    children?: ReactNode
  }) =>
    open ? createElement('div', { 'data-testid': 'drawer' }, title, children) : null
  return {
    App: { useApp: () => ({ message: { error: vi.fn() } }) },
    Button,
    Drawer,
    Empty: ({ description }: { description?: ReactNode }) =>
      createElement('div', { 'data-testid': 'empty' }, description),
    Input: Object.assign(() => null, {
      Search: ({
        placeholder,
        onSearch,
      }: {
        placeholder?: string
        onSearch?: (v: string) => void
      }) =>
        createElement(
          'div',
          { 'data-testid': 'search' },
          createElement('input', {
            'data-testid': 'search-input',
            placeholder,
            onKeyDown: (e: { key: string; currentTarget: HTMLInputElement }) => {
              if (e.key === 'Enter') onSearch?.(e.currentTarget.value)
            },
          }),
        ),
    }),
    Pagination: () => null,
    Spin: () => createElement('div', { 'data-testid': 'spin' }),
    Tag: ({ children, color }: { children?: ReactNode; color?: string }) =>
      createElement('span', { 'data-tag': color || 'default' }, children),
    Typography: {
      Text: ({
        children,
        strong,
        type,
        title,
      }: {
        children?: ReactNode
        strong?: boolean
        type?: string
        title?: string
      }) =>
        createElement(
          strong ? 'strong' : 'span',
          { 'data-type': type, title },
          children,
        ),
    },
  }
})

import TrainingDraftRecoveryDrawer, {
  TRAINING_LAST_SESSION_KEY,
} from './TrainingDraftRecoveryDrawer'

const DRAFTS = [
  {
    id: 'sess-full',
    topic: 'GMP 基础培训',
    training_level: '部门级',
    department: '201二车间（MC）',
    training_date: '2026-11-20',
    trainee_count: 12,
    instructor: '王讲师',
    doc_types: ['evaluation', 'sign_in'],
    has_sign_in: true,
    in_ledger: false,
    created_by_name: '资料创建人甲',
    updated_at: '2026-11-20T03:12:00.000Z',
  },
  {
    id: 'sess-exam-only',
    topic: '仅口试卷资料',
    training_level: '公司级',
    trainee_count: 0,
    doc_types: ['oral_exam'],
    has_sign_in: false,
    in_ledger: true,
    updated_at: '2026-11-19T08:00:00.000Z',
  },
  {
    id: 'sess-empty',
    topic: null,
    training_level: '公司级',
    trainee_count: 0,
    doc_types: [],
    has_sign_in: false,
    in_ledger: false,
  },
]

describe('TrainingDraftRecoveryDrawer', () => {
  let container: HTMLElement
  let root: Root
  const onClose = vi.fn()
  const onRestore = vi.fn()

  async function mount(open = true) {
    await act(async () => {
      root.render(
        createElement(TrainingDraftRecoveryDrawer, { open, onClose, onRestore }),
      )
    })
    // 等列表请求落地
    for (let i = 0; i < 20; i++) {
      await act(async () => {
        await new Promise((r) => setTimeout(r, 5))
      })
      if (container.querySelector('strong') || container.querySelector('[data-testid="empty"]')) break
    }
  }

  const text = () => container.textContent ?? ''
  const restoreButtons = () =>
    Array.from(container.querySelectorAll('button')).filter((b) => b.textContent?.includes('恢复'))

  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    api.fetchTrainingSessionDrafts.mockResolvedValue({ data: DRAFTS, total: 3 })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container.remove()
  })

  it('打开时拉取列表并展示题目、范围、人数、保存时间与资料类型标签', async () => {
    await mount()
    expect(api.fetchTrainingSessionDrafts).toHaveBeenCalledTimes(1)
    expect(api.fetchTrainingSessionDrafts).toHaveBeenCalledWith({
      keyword: undefined,
      page: 1,
      page_size: 20,
    })

    expect(text()).toContain('GMP 基础培训')
    expect(text()).toContain('201二车间（MC）')
    expect(text()).toContain('12 人')
    expect(text()).toContain('王讲师')
    expect(text()).toContain('资料创建人甲')
    expect(text()).toContain('签到表')
    expect(text()).toContain('评估表')
    // 未填写题目的会话给出占位，不渲染成空白行
    expect(text()).toContain('（未填写培训题目）')
    expect(text()).toContain('仅培训信息')
  })

  it('状态标签：已入台账、仅试卷', async () => {
    await mount()
    expect(text()).toContain('已入台账')
    expect(text()).toContain('仅试卷')
    expect(text()).toContain('口试')
    // 完整资料不带"仅试卷"
    expect(Array.from(container.querySelectorAll('[data-tag="orange"]'))).toHaveLength(1)
    expect(Array.from(container.querySelectorAll('[data-tag="green"]'))).toHaveLength(1)
  })

  it('点击恢复：写入最后会话指针并回调 onRestore(sessionId)', async () => {
    await mount()
    const buttons = restoreButtons()
    expect(buttons).toHaveLength(3)

    await act(async () => {
      buttons[0].click()
    })

    expect(localStorage.getItem(TRAINING_LAST_SESSION_KEY)).toBe('sess-full')
    // 原地恢复：交给培训资料页重置并恢复该会话，不做整页跳转
    expect(onRestore).toHaveBeenCalledWith('sess-full')
    expect(onClose).toHaveBeenCalled()
  })

  it('关键字搜索：按输入值发起请求、回到第 1 页并带 keyword', async () => {
    await mount()
    api.fetchTrainingSessionDrafts.mockClear()

    const input = container.querySelector('[data-testid="search-input"]') as HTMLInputElement
    await act(async () => {
      input.value = '  GMP  '
      input.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }),
      )
    })
    await act(async () => {})

    expect(api.fetchTrainingSessionDrafts).toHaveBeenCalledTimes(1)
    expect(api.fetchTrainingSessionDrafts).toHaveBeenCalledWith({
      keyword: 'GMP',
      page: 1,
      page_size: 20,
    })
  })

  it('加载失败：提示错误且不显示空态误导', async () => {
    api.fetchTrainingSessionDrafts.mockRejectedValue(new Error('获取培训资料历史列表失败'))
    await mount()
    expect(text()).toContain('获取培训资料历史列表失败')
    expect(container.querySelector('[data-testid="empty"]')).toBeNull()
  })

  it('空列表：显示空态', async () => {
    api.fetchTrainingSessionDrafts.mockResolvedValue({ data: [], total: 0 })
    await mount()
    expect(container.querySelector('[data-testid="empty"]')?.textContent).toBe(
      '暂无可找回的培训资料',
    )
    expect(restoreButtons()).toHaveLength(0)
  })

  it('未打开时不请求', async () => {
    await mount(false)
    expect(api.fetchTrainingSessionDrafts).not.toHaveBeenCalled()
    expect(container.querySelector('[data-testid="drawer"]')).toBeNull()
  })
})
