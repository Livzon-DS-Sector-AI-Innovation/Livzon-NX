/* @vitest-environment happy-dom */

import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  getWorkPermits: vi.fn(),
  getWorkPermitStats: vi.fn(),
  syncMiaoPermits: vi.fn(),
  canOperate: true,
  canAccess: true,
  message: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

vi.mock('@/actions/safety', () => ({
  getWorkPermits: mocks.getWorkPermits,
  getWorkPermitStats: mocks.getWorkPermitStats,
  syncMiaoPermits: mocks.syncMiaoPermits,
}))

vi.mock('@/hooks/usePagePermissions', () => ({
  usePagePermissions: () => ({
    canAccess: mocks.canAccess,
    canQuery: mocks.canAccess,
    canOperate: mocks.canOperate,
  }),
}))

vi.mock('antd', async (importOriginal) => {
  const actual = await importOriginal<typeof import('antd')>()
  const { createElement } = await import('react')
  const DatePickerStub = (props: Record<string, unknown>) =>
    createElement('input', {
      'data-testid': 'date-picker-stub',
      value: (props.value as string) ?? '',
      onChange: props.onChange,
    })
  return {
    ...actual,
    DatePicker: Object.assign(DatePickerStub, { RangePicker: DatePickerStub }),
    message: mocks.message,
  }
})

import { WorkPermitListPanel } from './WorkPermitListPanel'

const LIST = {
  items: [
    {
      id: 'p-1',
      permit_no: 'DH20261203-002',
      permit_type: 'DH',
      permit_type_label: '动火',
      status: 'approved',
      status_label: '已通过',
      applicant_unit: '一车间',
      work_unit: '检修班',
      content: '动火作业补焊砂眼',
      location: '管廊',
      planned_start: '',
      planned_end: '',
      created_at_miao: '2026-12-03T00:57:27.186Z',
      applicant_name: '田成',
      current_step: 10,
      steps: [],
    },
  ],
  total: 1,
  page: 1,
  page_size: 20,
}

const STATS = {
  total: 9,
  by_status: {
    signing: 1,
    pending: 3,
    approved: 2,
    rejected: 1,
    completed: 1,
    cancelled: 1,
  },
  by_type: { DH: 6, MB: 2, LD: 1 },
}

let root: Root | undefined

function flush(ms = 80) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

async function renderPanel(props: Record<string, unknown> = {}) {
  const container = document.body.appendChild(document.createElement('div'))
  await act(async () => {
    root = createRoot(container)
    root.render(
      <WorkPermitListPanel
        initialList={(props.initialList ?? LIST) as never}
        initialStats={(props.initialStats ?? STATS) as never}
        initialError={(props.initialError ?? null) as never}
      />,
    )
  })
  await flush()
}

beforeEach(() => {
  mocks.getWorkPermits.mockResolvedValue({ code: 200, data: LIST })
  mocks.getWorkPermitStats.mockResolvedValue({ code: 200, data: STATS })
  mocks.syncMiaoPermits.mockResolvedValue({
    code: 200,
    data: { status: 'ok', synced: 2, removed: 0, error: null },
  })
})

afterEach(async () => {
  if (root) {
    await act(async () => {
      root!.unmount()
    })
    root = undefined
  }
  document.body.replaceChildren()
  vi.clearAllMocks()
})

describe('作业票台账（妙搭镜像只读）', () => {
  it('渲染统计卡与镜像列表行', async () => {
    await renderPanel()
    const text = document.body.textContent ?? ''
    expect(text).toContain('全部')
    expect(text).toContain('待签字')
    expect(text).toContain('审批中')
    expect(text).toContain('DH20261203-002')
    expect(text).toContain('动火')
    expect(text).toContain('田成')
    expect(text).toContain('管廊')
    const links = Array.from(document.body.querySelectorAll('a'))
    expect(
      links.some((a) =>
        (a.getAttribute('href') ?? '').includes('/safety/work-permits/p-1'),
      ),
    ).toBe(true)
  })

  it('发起作业票为妙搭外链', async () => {
    await renderPanel()
    const link = Array.from(document.body.querySelectorAll('a')).find((a) =>
      (a.textContent ?? '').includes('发起作业票'),
    )
    expect(link).toBeTruthy()
    expect(link!.getAttribute('href')).toContain('/permits/new')
    expect(link!.getAttribute('target')).toBe('_blank')
  })

  it('立即同步调用镜像同步并提示结果', async () => {
    await renderPanel()
    const button = Array.from(
      document.body.querySelectorAll<HTMLButtonElement>('button'),
    ).find((b) => (b.textContent ?? '').replace(/\s/g, '').includes('立即同步'))
    expect(button).toBeTruthy()
    await act(async () => {
      button!.click()
    })
    await flush(80)
    expect(mocks.syncMiaoPermits).toHaveBeenCalled()
    expect(mocks.message.success).toHaveBeenCalledWith(
      expect.stringContaining('同步完成'),
    )
  })

  it('未启用同步时给出提示', async () => {
    mocks.syncMiaoPermits.mockResolvedValue({
      code: 200,
      data: { status: 'skipped', synced: 0, removed: 0, error: null },
    })
    await renderPanel()
    const button = Array.from(
      document.body.querySelectorAll<HTMLButtonElement>('button'),
    ).find((b) => (b.textContent ?? '').replace(/\s/g, '').includes('立即同步'))
    await act(async () => {
      button!.click()
    })
    await flush(80)
    expect(mocks.message.warning).toHaveBeenCalled()
  })

  it('无操作权限时不显示立即同步', async () => {
    mocks.canOperate = false
    await renderPanel()
    const button = Array.from(
      document.body.querySelectorAll<HTMLButtonElement>('button'),
    ).find((b) => (b.textContent ?? '').replace(/\s/g, '').includes('立即同步'))
    expect(button).toBeUndefined()
    mocks.canOperate = true
  })

  it('加载失败时展示错误提示', async () => {
    await renderPanel({ initialList: null, initialError: '后端异常' })
    expect(document.body.textContent).toContain('后端异常')
  })
})