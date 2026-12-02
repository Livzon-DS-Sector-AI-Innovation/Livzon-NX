/* @vitest-environment happy-dom */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { App } from 'antd'
import { act, type ComponentProps } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ValidationLedgerPage } from './ValidationLedgerPage'
import type { ValidationTable } from './ValidationTable'
import type { ValidationEditModal } from './ValidationEditModal'

const mocks = vi.hoisted(() => ({
  permissions: vi.fn(() => ({ canOperate: true, canDelete: true })),
  deleteRecords: vi.fn(),
  updateRecord: vi.fn(),
  confirm: vi.fn<(options: { content: string; onOk: () => Promise<void> }) => void>(),
  warning: vi.fn(),
  success: vi.fn(),
  error: vi.fn(),
}))

vi.mock('@/actions/quality', () => ({
  deleteFeishuValidationRecordsAction: mocks.deleteRecords,
  updateFeishuValidationAction: mocks.updateRecord,
}))
vi.mock('@/hooks/usePagePermissions', () => ({ usePagePermissions: mocks.permissions }))
vi.mock('./ValidationEditModal', () => ({
  ValidationEditModal: ({ open, onSubmit, sourceLabel }: ComponentProps<typeof ValidationEditModal>) => (
    open && <button onClick={() => onSubmit({ title: '更新确认名称' })}>{`保存到${sourceLabel}`}</button>
  ),
}))
vi.mock('antd', async (importOriginal) => {
  const actual = await importOriginal<typeof import('antd')>()
  return {
    ...actual,
    App: Object.assign(({ children }: ComponentProps<typeof actual.App>) => children, {
      useApp: () => ({
        modal: { confirm: mocks.confirm, warning: mocks.warning },
        message: { success: mocks.success, error: mocks.error },
      }),
    }),
  }
})
vi.mock('./ValidationTable', async (importOriginal) => ({
  ...await importOriginal<typeof import('./ValidationTable')>(),
  ValidationTable: ({
    items, onFilterChange, onSelectionChange, selectedRecordIds, onCreate, onEdit, onDelete, onBatchDelete,
  }: ComponentProps<typeof ValidationTable>) => (
    <>
      <output>{selectedRecordIds?.join(',')}</output>
      <button onClick={() => onFilterChange({
        year: '2026',
        keyword: 'REPORT-01',
        validation_type: 'equipment_qualification',
        planned_end_date_from: '2026-07-01',
        drafted_at_to: '2026-06-01',
      })}>更新筛选</button>
      <button onClick={() => onFilterChange({ validation_type: 'process_validation' })}>分类筛选</button>
      {onSelectionChange && <button onClick={() => onSelectionChange(items.map((item) => item.record_id))}>选中本页</button>}
      {onCreate && <button onClick={onCreate}>新增</button>}
      {onEdit && items[0] && <button onClick={() => onEdit(items[0])}>编辑</button>}
      {onDelete && items[0] && <button onClick={() => onDelete(items[0])}>删除</button>}
      {onBatchDelete && Boolean(selectedRecordIds?.length) && <button onClick={onBatchDelete}>批量删除</button>}
    </>
  ),
}))

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
  mocks.permissions.mockReturnValue({ canOperate: true, canDelete: true })
})

const rows = [
  { record_id: 'rec1', title: '确认一' },
  { record_id: 'rec2', title: '确认二' },
  { record_id: 'rec3', title: '确认三' },
]

async function withLedger(
  mode: 'master' | 'child',
  test: (container: HTMLElement, queryClient: QueryClient) => Promise<void>,
) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const container = document.createElement('div')
  document.body.append(container)
  const root = createRoot(container)
  try {
    await act(async () => {
      root.render(
        <QueryClientProvider client={queryClient}>
          <App>
            <ValidationLedgerPage
              mode={mode}
              validationType={mode === 'child' ? 'process_validation' : undefined}
              title="验证台账"
              description=""
            />
          </App>
        </QueryClientProvider>,
      )
    })
    await test(container, queryClient)
  } finally {
    act(() => root.unmount())
    queryClient.clear()
    container.remove()
  }
}

function button(container: HTMLElement, text: string) {
  return Array.from(container.querySelectorAll('button')).find((item) => item.textContent === text)
}

async function click(container: HTMLElement, text: string) {
  const control = button(container, text)
  expect(control).toBeDefined()
  await act(async () => control?.click())
}

function stubLedger() {
  const requests: URL[] = []
  vi.stubGlobal('fetch', vi.fn(async (input: string) => {
    const url = new URL(input, 'http://test')
    if (url.pathname === '/api/v1/quality/feishu/validations') {
      requests.push(url)
      return Response.json({ data: rows, meta: { total: rows.length } })
    }
    return Response.json({ data: [] })
  }))
  return requests
}

describe('validation ledger page queries', () => {
  it.each([
    ['master', { validation_type: 'equipment_qualification', planned_end_date_from: '2026-07-01' }],
    ['child', { validation_type: 'process_validation', drafted_at_to: '2026-06-01' }],
  ] as const)('requests the selected year and date filter for %s', async (mode, expected) => {
    const requests: Array<Record<string, string>> = []
    vi.stubGlobal('fetch', vi.fn(async (input: string) => {
      const url = new URL(input, 'http://test')
      if (url.pathname === '/api/v1/quality/feishu/validations') {
        requests.push(Object.fromEntries(url.searchParams))
      }
      return Response.json({ data: [], meta: { total: 0 } })
    }))
    await withLedger(mode, async (container) => {
      await expect.poll(() => requests.length).toBe(1)
      expect(requests[0].year).toBe(mode === 'child' ? String(new Date().getFullYear()) : undefined)
      await click(container, '更新筛选')
      await expect.poll(() => requests[1]).toEqual({
        ...expected,
        year: '2026',
        keyword: 'REPORT-01',
        page: '1',
        page_size: '20',
      })
    })
  })

  it('clears selection when the annual source changes even if the new table contains the same record IDs', async () => {
    const requests = stubLedger()
    mocks.deleteRecords.mockResolvedValueOnce({ ok: true, data: { deletedIds: ['rec1', 'rec2', 'rec3'], issues: [] } })
    await withLedger('master', async (container, queryClient) => {
      await expect.poll(() => Boolean(button(container, '删除'))).toBe(true)
      await click(container, '选中本页')
      expect(button(container, '批量删除')).toBeDefined()
      await click(container, '更新筛选')
      await expect.poll(() => requests[1]?.searchParams.get('year')).toBe('2026')
      await expect.poll(() => Boolean(button(container, '删除'))).toBe(true)
      expect(button(container, '批量删除')).toBeUndefined()
      await click(container, '选中本页')
      await click(container, '批量删除')
      const confirm = mocks.confirm.mock.lastCall?.[0]
      expect(confirm?.content).toContain('2026 年度台账')
      expect(mocks.deleteRecords).not.toHaveBeenCalled()
      const invalidate = vi.spyOn(queryClient, 'invalidateQueries')
      await act(async () => confirm?.onOk())
      expect(mocks.deleteRecords).toHaveBeenCalledExactlyOnceWith(
        ['rec1', 'rec2', 'rec3'], 'equipment_qualification', 2026,
      )
      expect(mocks.success).toHaveBeenCalledExactlyOnceWith('已删除 3 条记录')
      expect(invalidate).toHaveBeenCalledExactlyOnceWith({ queryKey: ['quality-validation'] })
    })
  })

  it('keeps an open edit bound to the category source it came from', async () => {
    const requests = stubLedger()
    mocks.updateRecord.mockResolvedValueOnce(null)
    await withLedger('master', async (container) => {
      await click(container, '分类筛选')
      await expect.poll(() => requests.find((url) => url.searchParams.has('validation_type'))?.searchParams.get('validation_type'))
        .toBe('process_validation')
      await expect.poll(() => Boolean(button(container, '编辑'))).toBe(true)
      await click(container, '编辑')
      await click(container, '更新筛选')
      await expect.poll(() => requests.some((url) => url.searchParams.get('year') === '2026')).toBe(true)
      await click(container, '保存到工艺验证台账')
      expect(mocks.updateRecord).toHaveBeenCalledExactlyOnceWith(
        'rec1', { title: '更新确认名称' }, 'process_validation', undefined,
      )
    })
  })

  it('writes to the selected category source and keeps only confirmed failures selected', async () => {
    const requests = stubLedger()
    mocks.deleteRecords.mockResolvedValueOnce({
      ok: true,
      data: {
        deletedIds: ['rec1'],
        issues: [
          { recordId: 'rec2', outcome: 'failed', message: '没有权限' },
          { recordId: 'rec3', outcome: 'unknown', message: '请先核对记录' },
        ],
      },
    })
    await withLedger('master', async (container) => {
      await click(container, '分类筛选')
      await expect.poll(() => requests.find((url) => url.searchParams.has('validation_type'))?.searchParams.get('validation_type'))
        .toBe('process_validation')
      await expect.poll(() => Boolean(button(container, '删除'))).toBe(true)
      await click(container, '选中本页')
      await click(container, '批量删除')
      const confirm = mocks.confirm.mock.lastCall?.[0]
      expect(confirm?.content).toContain('工艺验证台账')
      await act(async () => confirm?.onOk())
      expect(mocks.deleteRecords).toHaveBeenCalledExactlyOnceWith(
        ['rec1', 'rec2', 'rec3'], 'process_validation', undefined,
      )
      expect(container.querySelector('output')?.textContent).toBe('rec2')
      expect(mocks.success).not.toHaveBeenCalled()
      const display = JSON.stringify(mocks.warning.mock.lastCall?.[0].content)
      expect(display).toContain('已删除 1 条，失败 1 条，待核对 1 条')
      expect(display).toContain('确认二：没有权限')
      expect(display).toContain('确认三：请先核对记录')
    })
  })

  it.each([['master', false], ['child', true]] as const)(
    'hides write controls for %s mode with a master edit grant of %s',
    async (mode, grant) => {
      const requests = stubLedger()
      mocks.permissions.mockReturnValue({ canOperate: grant, canDelete: grant })
      await withLedger(mode, async (container) => {
        await expect.poll(() => requests.length).toBe(1)
        for (const label of ['新增', '编辑', '删除', '选中本页']) {
          expect(button(container, label)).toBeUndefined()
        }
      })
    },
  )
})
