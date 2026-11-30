/* @vitest-environment happy-dom */
/**
 * 岗位培训清单：翻页与清单定位回归。
 *
 * 修复的缺陷：
 * 1. 后端按"清单"分页、表格按"明细"分页，翻页时把表格页码发给后端 → 明细数超过
 *    一页清单数的部门点"下一页"拿到空页、分页器消失。修复后按部门一次拉全，
 *    翻页纯前端完成，不再请求后端。
 * 2. 编辑/删除/新增一律取部门第一份清单（page_size=1 → data[0]），多清单部门
 *    （如 103车间 = 值班员工 + 值班班长）改第二份清单的行会落到第一份上。
 * 3. 切换部门页签不清岗位筛选，旧部门的岗位名把新部门数据滤空。
 */

import { act, createElement, type ReactNode } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  fetchPositionTrainingLists: vi.fn(),
  fetchTrainingDepartments: vi.fn(),
}))

const actions = vi.hoisted(() => ({
  createPositionTrainingList: vi.fn(),
  batchUpdatePositionTrainingListItems: vi.fn(),
  importPositionTrainingLists: vi.fn(),
  clearPositionTrainingListsByDept: vi.fn(),
}))

const ui = vi.hoisted(() => ({
  message: { error: vi.fn(), success: vi.fn(), warning: vi.fn() },
}))

vi.mock('@/hooks/usePagePermissions', () => ({
  usePagePermissions: () => ({
    canOperate: true,
    canDelete: true,
    canImport: true,
    canExport: true,
  }),
}))
vi.mock('@/lib/api/client/hr', () => api)
vi.mock('@/actions/hr', () => actions)
vi.mock('@ant-design/icons', () => ({
  PlusOutlined: () => null,
  UploadOutlined: () => null,
  DownloadOutlined: () => null,
  DeleteOutlined: () => null,
}))

type Row = Record<string, unknown>
type Col = { title?: ReactNode; dataIndex?: string; key?: string; render?: (v: unknown, r: Row) => ReactNode }

vi.mock('antd', async () => {
  const { createElement } = await import('react')
  const Wrapper = ({ children }: { children?: ReactNode }) => createElement('div', null, children)
  const Button = ({
    children,
    disabled,
    loading,
    danger,
    onClick,
  }: {
    children?: ReactNode
    disabled?: boolean
    loading?: boolean
    danger?: boolean
    onClick?: () => void
  }) =>
    createElement(
      'button',
      { disabled: disabled || loading, 'data-danger': danger ? '1' : undefined, onClick },
      children,
    )
  // 表格桩：按 pagination.current/pageSize 做前端切片，与真实 antd 分页行为一致
  const Table = ({
    columns = [],
    dataSource = [],
    rowKey,
    pagination,
  }: {
    columns?: Col[]
    dataSource?: Row[]
    rowKey?: string
    pagination?: { current: number; pageSize: number; total: number; onChange?: (p: number, ps: number) => void }
  }) => {
    const current = pagination?.current ?? 1
    const pageSize = pagination?.pageSize ?? 10
    const slice = dataSource.slice((current - 1) * pageSize, current * pageSize)
    return createElement(
      'div',
      { 'data-testid': 'table' },
      createElement(
        'tbody',
        null,
        slice.map((record) =>
          createElement(
            'tr',
            { key: rowKey ? String(record[rowKey]) : undefined, 'data-testid': 'row' },
            columns.map((column, ci) =>
              createElement(
                'td',
                { key: ci, 'data-col': String(column.dataIndex ?? column.key ?? ci) },
                column.render ? column.render(record[column.dataIndex ?? ''], record) : String(record[column.dataIndex ?? ''] ?? ''),
              ),
            ),
          ),
        ),
      ),
      createElement(
        'div',
        { 'data-testid': 'pager' },
        createElement('button', { 'data-testid': 'next-page', onClick: () => pagination?.onChange?.(current + 1, pageSize) }, '下一页'),
        createElement('span', { 'data-testid': 'page-total' }, String(pagination?.total ?? 0)),
      ),
    )
  }
  const Popconfirm = ({ children, onConfirm }: { children?: ReactNode; onConfirm?: () => void }) =>
    createElement('span', { 'data-testid': 'popconfirm', onClick: () => onConfirm?.() }, children)
  return {
    App: { useApp: () => ({ message: ui.message }) },
    Button,
    Card: Wrapper,
    Form: Object.assign(({ children }: { children?: ReactNode }) => createElement('div', null, children), {
      Item: ({ children }: { children?: ReactNode }) => createElement('div', null, children),
      useForm: () => [
        {
          resetFields: vi.fn(),
          setFieldsValue: vi.fn(),
          validateFields: vi.fn(async () => ({})),
        },
      ],
    }),
    Input: () => null,
    Modal: () => null,
    Popconfirm,
    Select: ({ value, onChange, options = [] }: { value?: unknown; onChange?: (v: unknown) => void; options?: Array<{ label: string; value: string }> }) =>
      createElement(
        'div',
        { 'data-testid': 'position-select' },
        createElement('span', { 'data-testid': 'position-select-value' }, String(value ?? '')),
        options.map((o) =>
          createElement('button', { key: o.value, 'data-testid': 'position-option', onClick: () => onChange?.(o.value) }, o.label),
        ),
      ),
    Space: Wrapper,
    Table,
    Upload: ({ children }: { children?: ReactNode }) => createElement('div', null, children),
  }
})

import PositionTrainingListClient from './PositionTrainingListClient'

const LIST_A = 'list-a' // 103车间 / 值班员工
const LIST_B = 'list-b' // 103车间 / 值班班长

function listItem(id: string, listId: string, position: string, name: string) {
  return {
    id,
    list_id: listId,
    level: '岗位级',
    sort_order: 0,
    textbook_name: name,
    textbook_code: null,
    assessment_method: null,
    remarks: null,
  }
}

// 103车间：值班员工 25 条 + 值班班长 2 条 = 27 条明细，分布在 2 份清单
function dept103Lists() {
  return [
    {
      id: LIST_A,
      department: '103车间',
      position: '值班员工',
      items: Array.from({ length: 25 }, (_, i) => listItem(`a${i}`, LIST_A, '值班员工', `员工教材${i + 1}`)),
    },
    {
      id: LIST_B,
      department: '103车间',
      position: '值班班长',
      items: [listItem('b0', LIST_B, '值班班长', '班长教材一'), listItem('b1', LIST_B, '值班班长', '班长教材二')],
    },
  ]
}

describe('岗位培训清单：翻页与清单定位', () => {
  let container: HTMLDivElement
  let root: Root

  const rows = () => Array.from(container.querySelectorAll('[data-testid="row"]'))
  const rowTexts = () => rows().map((r) => r.textContent ?? '')
  const findButton = (label: string) =>
    Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.replace(/\s/g, '') === label)

  async function mount() {
    await act(async () => {
      root.render(createElement(PositionTrainingListClient))
    })
    // 等部门列表 + 首个部门数据加载完
    for (let i = 0; i < 20 && rows().length === 0; i++) {
      await act(async () => {
        await new Promise((r) => setTimeout(r, 5))
      })
    }
  }

  beforeEach(() => {
    vi.clearAllMocks()
    api.fetchTrainingDepartments.mockResolvedValue(['103车间', '201一车间'])
    api.fetchPositionTrainingLists.mockImplementation(async (params: { department?: string }) =>
      params.department === '103车间' ? { code: 200, data: dept103Lists(), meta: { total: 2 } } : { code: 200, data: [], meta: { total: 0 } },
    )
    actions.batchUpdatePositionTrainingListItems.mockResolvedValue({ ok: true, data: undefined })
    container = document.createElement('div')
    document.body.append(container)
    root = createRoot(container)
  })

  afterEach(() => {
    act(() => root.unmount())
    container.remove()
  })

  it('按部门一次拉全：请求参数固定 page=1/page_size=100，不发表格页码', async () => {
    await mount()
    expect(api.fetchPositionTrainingLists).toHaveBeenCalledTimes(1)
    expect(api.fetchPositionTrainingLists).toHaveBeenCalledWith({
      department: '103车间',
      page: 1,
      page_size: 100,
    })
    expect(rows()).toHaveLength(20) // 第 1 页 20 条
    expect(container.querySelector('[data-testid="page-total"]')?.textContent).toBe('27')
  })

  it('点下一页：仍显示明细且不重新请求后端（修复：翻页后表格空白）', async () => {
    await mount()
    expect(rows()).toHaveLength(20)

    await act(async () => {
      container.querySelector('[data-testid="next-page"]')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await act(async () => {})

    expect(rows()).toHaveLength(7) // 27 - 20
    expect(rowTexts().join()).toContain('员工教材21')
    expect(api.fetchPositionTrainingLists).toHaveBeenCalledTimes(1) // 翻页不发请求
    expect(ui.message.error).not.toHaveBeenCalled()
  })

  it('删除第二份清单的明细：batchUpdate 落到该明细所属清单，而非部门第一份', async () => {
    await mount()
    // 翻到第 2 页，定位"值班班长"那一行
    await act(async () => {
      container.querySelector('[data-testid="next-page"]')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await act(async () => {})
    const target = rows().find((r) => (r.textContent ?? '').includes('班长教材二'))
    expect(target, '第 2 页应有值班班长明细').toBeTruthy()

    await act(async () => {
      target!.querySelector('[data-testid="popconfirm"]')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await act(async () => {})

    expect(actions.batchUpdatePositionTrainingListItems).toHaveBeenCalledTimes(1)
    const [listId, items] = actions.batchUpdatePositionTrainingListItems.mock.calls[0] as [string, Array<{ textbook_name?: string }>]
    expect(listId).toBe(LIST_B)
    expect(items.map((i) => i.textbook_name)).toEqual(['班长教材一']) // 只删了"班长教材二"
  })

  it('切换部门页签：清空岗位筛选并重置到第 1 页', async () => {
    await mount()
    // 先选岗位"值班员工"并翻到第 2 页
    const option = Array.from(container.querySelectorAll('[data-testid="position-option"]')).find(
      (o) => o.textContent === '值班员工',
    )
    expect(option).toBeTruthy()
    await act(async () => {
      option!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    await act(async () => {})
    expect(container.querySelector('[data-testid="position-select-value"]')?.textContent).toBe('值班员工')

    // 切到另一个部门
    const other = findButton('201一车间')
    expect(other).toBeTruthy()
    await act(async () => {
      other!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    for (let i = 0; i < 20; i++) {
      await act(async () => {
        await new Promise((r) => setTimeout(r, 5))
      })
    }

    expect(container.querySelector('[data-testid="position-select-value"]')?.textContent).toBe('')
    expect(api.fetchPositionTrainingLists).toHaveBeenLastCalledWith({ department: '201一车间', page: 1, page_size: 100 })
  })

  it('快速连续切换部门：旧部门的迟到响应不会覆盖新部门数据', async () => {
    let resolveSlow: (v: unknown) => void = () => {}
    api.fetchPositionTrainingLists.mockImplementation((params: { department?: string }) => {
      if (params.department === '103车间') return new Promise((r) => { resolveSlow = r })
      return Promise.resolve({
        code: 200,
        data: [{ id: 'list-201', department: '201一车间', position: '操作工', items: [listItem('c0', 'list-201', '操作工', '201教材')] }],
        meta: { total: 1 },
      })
    })
    await mount() // 103车间请求挂起

    await act(async () => {
      findButton('201一车间')!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })
    for (let i = 0; i < 20 && rows().length === 0; i++) {
      await act(async () => {
        await new Promise((r) => setTimeout(r, 5))
      })
    }
    expect(rowTexts().join()).toContain('201教材')

    // 103车间的旧响应这时才到，必须被丢弃
    await act(async () => {
      resolveSlow({ code: 200, data: dept103Lists(), meta: { total: 2 } })
      await new Promise((r) => setTimeout(r, 5))
    })
    expect(rowTexts().join()).toContain('201教材')
    expect(rowTexts().join()).not.toContain('员工教材1')
  })
})
